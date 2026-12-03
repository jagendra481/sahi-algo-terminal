"""Multi-strategy, multi-symbol execution runner with exits and position sizing."""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
from sqlalchemy import select

from app.broker.base import CandleDTO, OrderRequestDTO, TickDTO
from app.models.database import get_session_factory
from app.models.tables import Strategy, StrategySignal
from app.services.candle_service import CandleService, Timeframe
from app.services.event_bus import EventBus
from app.services.order_manager import OrderManager
from app.strategy_engine.base import BaseStrategy, StrategyContext, StrategySignalEvent
from app.strategy_engine.indicators import atr as calc_atr
from app.strategy_engine.rule_evaluator import evaluate_rule_latest
from app.strategy_engine.sandbox import compile_sandboxed_strategy, run_hook_with_timeout

logger = logging.getLogger(__name__)
IST = ZoneInfo("Asia/Kolkata")


def compute_position_qty(
    sizing: dict[str, Any],
    *,
    entry_price: float,
    sl_distance: float = 0.0,
    lot_size: int = 1,
    account_capital: float = 1_000_000.0,
) -> int:
    """Compute order quantity from fixed_qty, fixed_capital, pct_capital, or risk_per_trade."""
    mode = str(sizing.get("mode", "fixed_qty"))
    lot = max(1, int(lot_size))
    if mode == "fixed_qty":
        raw = int(sizing.get("qty", 1))
    elif mode == "fixed_capital":
        cap = float(sizing.get("capital", 50_000.0))
        raw = int(cap // max(entry_price, 0.05))
    elif mode == "pct_capital":
        pct = float(sizing.get("pct", 10.0)) / 100.0
        raw = int((account_capital * pct) // max(entry_price, 0.05))
    elif mode == "risk_per_trade":
        risk_inr = float(sizing.get("risk_inr", 2000.0))
        dist = sl_distance if sl_distance > 0 else entry_price * (float(sizing.get("sl_pct", 1.0)) / 100.0)
        raw = int(risk_inr // max(dist, 0.05))
    else:
        raw = int(sizing.get("qty", 1))

    if raw <= 0:
        return lot
    if lot > 1:
        return max(lot, (raw // lot) * lot)
    return raw


@dataclass
class _OpenLegState:
    symbol: str
    exchange_segment: str
    product: str
    qty: int  # signed
    entry_price: float
    entered_at_ms: int
    peak_price: float
    trough_price: float


@dataclass
class _RunningStrategyState:
    strategy: Strategy
    symbols: list[dict[str, Any]]
    params: dict[str, Any]
    rules: dict[str, Any]
    sizing: dict[str, Any]
    exit_config: dict[str, Any]
    compiled: BaseStrategy | None = None
    open_legs: dict[str, _OpenLegState] = field(default_factory=dict)
    last_bar_ts: dict[str, int] = field(default_factory=dict)
    realised_pnl: float = 0.0


class StrategyRunner:
    """Runs multiple active strategies concurrently over shared market data."""

    def __init__(
        self,
        candle_service: CandleService,
        order_manager: OrderManager,
        bus: EventBus,
    ) -> None:
        self._candles = candle_service
        self._om = order_manager
        self._bus = bus
        self._active: dict[int, _RunningStrategyState] = {}
        self._eval_lock = asyncio.Lock()
        self._risk_checker: Any = None  # attached in Phase 4

    def attach_risk_engine(self, risk_engine: Any) -> None:
        self._risk_checker = risk_engine

    @property
    def active_count(self) -> int:
        return sum(1 for st in self._active.values() if st.strategy.status == "RUNNING")

    def get_runtime_snapshot(self, strategy_id: int) -> dict[str, Any]:
        st = self._active.get(strategy_id)
        if not st:
            return {"running": False, "open_positions": {}, "realised_pnl": 0.0}
        return {
            "running": st.strategy.status == "RUNNING",
            "status": st.strategy.status,
            "open_positions": {k: v.qty for k, v in st.open_legs.items()},
            "realised_pnl": round(st.realised_pnl, 2),
        }

    async def start_strategy(self, strategy_id: int) -> Strategy:
        factory = get_session_factory()
        async with factory() as session:
            row = await session.get(Strategy, strategy_id)
            if row is None:
                raise ValueError(f"Strategy {strategy_id} not found.")
            compiled = None
            if row.kind == "PYTHON":
                compiled = compile_sandboxed_strategy(row.python_code)

            row.status = "RUNNING"
            await session.commit()
            await session.refresh(row)

        state = _RunningStrategyState(
            strategy=row,
            symbols=json.loads(row.symbols_json or "[]"),
            params=json.loads(row.params_json or "{}"),
            rules=json.loads(row.rules_json or "{}"),
            sizing=json.loads(row.sizing_json or '{"mode":"fixed_qty","qty":1}'),
            exit_config=json.loads(row.exit_config_json or "{}"),
            compiled=compiled,
            realised_pnl=row.realised_pnl,
        )
        self._active[strategy_id] = state
        if compiled is not None:
            ctx = self._build_ctx(state)
            run_hook_with_timeout(compiled.on_init, ctx, timeout_s=1.0)
        self._bus.emit_log("INFO", "STRATEGY", f"Started strategy #{row.id} '{row.name}' ({row.kind}).")
        return row

    async def pause_strategy(self, strategy_id: int) -> Strategy:
        return await self._set_status(strategy_id, "PAUSED")

    async def stop_strategy(self, strategy_id: int) -> Strategy:
        row = await self._set_status(strategy_id, "STOPPED")
        self._active.pop(strategy_id, None)
        return row

    async def stop_all_strategies(self) -> list[int]:
        ids = list(self._active.keys())
        for sid in ids:
            await self.stop_strategy(sid)
        return ids

    async def _set_status(self, strategy_id: int, status: str) -> Strategy:
        factory = get_session_factory()
        async with factory() as session:
            row = await session.get(Strategy, strategy_id)
            if row is None:
                raise ValueError(f"Strategy {strategy_id} not found.")
            row.status = status
            await session.commit()
            await session.refresh(row)
        if strategy_id in self._active:
            self._active[strategy_id].strategy = row
        self._bus.emit_log("INFO", "STRATEGY", f"Strategy #{strategy_id} -> {status}.")
        return row

    async def square_off_strategy(self, strategy_id: int) -> list[str]:
        st = self._active.get(strategy_id)
        if not st:
            return []
        placed: list[str] = []
        for sym, leg in list(st.open_legs.items()):
            if leg.qty == 0:
                continue
            sig = StrategySignalEvent(
                symbol=sym,
                exchange_segment=leg.exchange_segment,  # type: ignore[arg-type]
                txn_type="S" if leg.qty > 0 else "B",
                qty=abs(leg.qty),
                order_type="MKT",
                product=leg.product,  # type: ignore[arg-type]
                reason="manual_strategy_squareoff",
                is_exit=True,
            )
            oids = await self._execute_signal(st, sig, ref_price=leg.peak_price or leg.entry_price)
            placed.extend(oids)
        return placed

    def _build_ctx(self, st: _RunningStrategyState) -> StrategyContext:
        tf: Timeframe = st.strategy.timeframe  # type: ignore[assignment]
        candles_by_sym: dict[str, pd.DataFrame] = {}
        seg_by_sym: dict[str, str] = {}
        for item in st.symbols:
            sym = item["symbol"]
            iid = int(item["instrument_id"])
            seg_by_sym[sym] = item.get("exchange_segment", "NSE")
            bars = self._candles.get_cached_candles(iid, tf)
            candles_by_sym[sym] = (
                pd.DataFrame([b.model_dump() for b in bars])
                if bars
                else pd.DataFrame(columns=["timestamp", "open", "high", "low", "close", "volume", "open_interest"])
            )
        pos_by_sym = {k: v.qty for k, v in st.open_legs.items()}
        return StrategyContext(
            strategy_id=st.strategy.id,
            strategy_name=st.strategy.name,
            params=st.params,
            candles_by_symbol=candles_by_sym,
            positions_by_symbol=pos_by_sym,
            segment_by_symbol=seg_by_sym,
        )

    async def on_tick(self, tick: TickDTO) -> None:
        """Evaluate tick-level exits (SL/Target/TSL/Time/EOD) and Python on_tick hooks."""
        if not self._active or tick.last_trade_price <= 0:
            return
        async with self._eval_lock:
            now_ist = datetime.now(IST)
            for st in list(self._active.values()):
                if st.strategy.status != "RUNNING":
                    continue
                for sym_cfg in st.symbols:
                    if int(sym_cfg["instrument_id"]) != tick.instrument_id:
                        continue
                    sym = sym_cfg["symbol"]
                    await self._check_exits(st, sym, tick.last_trade_price, now_ist)

                    # Evaluate candle hook when bar advances or on latest candle
                    tf: Timeframe = st.strategy.timeframe  # type: ignore[assignment]
                    bars = self._candles.get_cached_candles(tick.instrument_id, tf)
                    if bars:
                        latest_bar = bars[-1]
                        if st.last_bar_ts.get(sym) != latest_bar.timestamp:
                            st.last_bar_ts[sym] = latest_bar.timestamp
                            await self._evaluate_strategy_on_candle(st, sym, latest_bar)

                    if st.compiled is not None:
                        ctx = self._build_ctx(st)
                        try:
                            run_hook_with_timeout(st.compiled.on_tick, ctx, sym, tick, timeout_s=0.5)
                            for sig in ctx.signals:
                                await self._execute_signal(st, sig, ref_price=tick.last_trade_price)
                        except Exception as exc:
                            self._bus.emit_log("ERROR", "STRATEGY", f"Strategy #{st.strategy.id} on_tick error: {exc}")

    async def _evaluate_strategy_on_candle(
        self, st: _RunningStrategyState, symbol: str, candle: CandleDTO
    ) -> None:
        ctx = self._build_ctx(st)
        df = ctx.get_candles(symbol)
        if df.empty:
            return

        if st.strategy.kind == "PYTHON" and st.compiled is not None:
            try:
                run_hook_with_timeout(st.compiled.on_candle, ctx, symbol, candle, timeout_s=1.0)
                for log_line in ctx.logs:
                    self._bus.emit_log("INFO", f"STRAT-{st.strategy.id}", log_line)
                for sig in ctx.signals:
                    await self._execute_signal(st, sig, ref_price=candle.close)
            except Exception as exc:
                self._bus.emit_log("ERROR", "STRATEGY", f"Strategy #{st.strategy.id} on_candle error: {exc}")
            return

        # VISUAL rule evaluation
        pos = ctx.position(symbol)
        direction = st.strategy.direction

        if pos > 0 and evaluate_rule_latest(df, st.rules.get("exit_long")):
            ctx.exit_position(symbol, reason="visual_exit_long")
        elif pos < 0 and evaluate_rule_latest(df, st.rules.get("exit_short")):
            ctx.exit_position(symbol, reason="visual_exit_short")

        # Refresh pos after exit signal
        has_exit = any(s.is_exit for s in ctx.signals)
        if not has_exit:
            if pos <= 0 and direction in ("LONG", "BOTH") and evaluate_rule_latest(df, st.rules.get("entry_long")):
                if pos < 0:
                    ctx.exit_position(symbol, reason="signal_reversal")
                ctx.buy(symbol, order_type=st.strategy.entry_order_type, product=st.strategy.product, reason="visual_entry_long")  # type: ignore[arg-type]
            elif pos >= 0 and direction in ("SHORT", "BOTH") and evaluate_rule_latest(df, st.rules.get("entry_short")):
                if pos > 0:
                    ctx.exit_position(symbol, reason="signal_reversal")
                ctx.sell(symbol, order_type=st.strategy.entry_order_type, product=st.strategy.product, reason="visual_entry_short")  # type: ignore[arg-type]

        for sig in ctx.signals:
            await self._execute_signal(st, sig, ref_price=candle.close)

    async def _check_exits(
        self,
        st: _RunningStrategyState,
        symbol: str,
        ltp: float,
        now_ist: datetime,
    ) -> None:
        leg = st.open_legs.get(symbol)
        if leg is None or leg.qty == 0:
            return
        leg.peak_price = max(leg.peak_price, ltp)
        leg.trough_price = min(leg.trough_price, ltp)
        cfg = st.exit_config or {}
        reason: str | None = None

        # EOD square-off
        eod = cfg.get("eod_squareoff")
        if eod and now_ist.strftime("%H:%M") >= str(eod):
            reason = f"eod_squareoff_{eod}"

        # Time-based exit (minutes)
        max_min = cfg.get("time_exit_minutes")
        if not reason and max_min:
            held_min = (time.time() * 1000 - leg.entered_at_ms) / 60_000.0
            if held_min >= float(max_min):
                reason = f"time_exit_{max_min}m"

        is_long = leg.qty > 0
        move_pct = ((ltp - leg.entry_price) / leg.entry_price) * 100.0 * (1 if is_long else -1)
        move_pts = (ltp - leg.entry_price) * (1 if is_long else -1)

        if not reason and cfg.get("sl_pct") and move_pct <= -float(cfg["sl_pct"]):
            reason = f"stop_loss_{cfg['sl_pct']}%"
        if not reason and cfg.get("sl_pts") and move_pts <= -float(cfg["sl_pts"]):
            reason = f"stop_loss_{cfg['sl_pts']}pts"
        if not reason and cfg.get("target_pct") and move_pct >= float(cfg["target_pct"]):
            reason = f"target_{cfg['target_pct']}%"
        if not reason and cfg.get("target_pts") and move_pts >= float(cfg["target_pts"]):
            reason = f"target_{cfg['target_pts']}pts"

        # Trailing SL (% or pts or ATR)
        if not reason and cfg.get("trailing_sl_pct"):
            tsl_pct = float(cfg["trailing_sl_pct"]) / 100.0
            if is_long and ltp <= leg.peak_price * (1.0 - tsl_pct):
                reason = f"trailing_sl_{cfg['trailing_sl_pct']}%"
            elif not is_long and ltp >= leg.trough_price * (1.0 + tsl_pct):
                reason = f"trailing_sl_{cfg['trailing_sl_pct']}%"
        if not reason and cfg.get("trailing_sl_atr_mult"):
            ctx = self._build_ctx(st)
            df = ctx.get_candles(symbol)
            if len(df) >= 14:
                atr_val = float(calc_atr(df, 14).iloc[-1])
                dist = atr_val * float(cfg["trailing_sl_atr_mult"])
                if is_long and ltp <= leg.peak_price - dist:
                    reason = "trailing_sl_atr"
                elif not is_long and ltp >= leg.trough_price + dist:
                    reason = "trailing_sl_atr"

        if reason:
            sig = StrategySignalEvent(
                symbol=symbol,
                exchange_segment=leg.exchange_segment,  # type: ignore[arg-type]
                txn_type="S" if is_long else "B",
                qty=abs(leg.qty),
                order_type="MKT",
                product=leg.product,  # type: ignore[arg-type]
                reason=reason,
                is_exit=True,
            )
            await self._execute_signal(st, sig, ref_price=ltp)

    async def _execute_signal(
        self,
        st: _RunningStrategyState,
        sig: StrategySignalEvent,
        *,
        ref_price: float,
    ) -> list[str]:
        qty = sig.qty or compute_position_qty(
            st.sizing,
            entry_price=ref_price or sig.price or 100.0,
            lot_size=1,
        )
        req = OrderRequestDTO(
            exchange_segment=sig.exchange_segment,
            symbol=sig.symbol,
            txn_type=sig.txn_type,
            qty=qty,
            order_type=sig.order_type,
            product=sig.product,
            validity="DAY",
            price=sig.price,
            trigger_price=sig.trigger_price,
        )
        if self._risk_checker is not None:
            self._risk_checker.validate_order(req, strategy_id=st.strategy.id, ltp=ref_price)

        signal_id = f"STRAT-{st.strategy.id}-{int(time.time() * 1000)}-{uuid.uuid4().hex[:6]}"
        order_ids = await self._om.place_order(
            req,
            signal_id=signal_id,
            strategy_id=st.strategy.id,
            reference_ltp=ref_price,
        )

        # Update open leg state
        signed = qty if sig.txn_type == "B" else -qty
        existing = st.open_legs.get(sig.symbol)
        if existing is None or existing.qty == 0:
            st.open_legs[sig.symbol] = _OpenLegState(
                symbol=sig.symbol,
                exchange_segment=sig.exchange_segment,
                product=sig.product,
                qty=signed,
                entry_price=ref_price or sig.price,
                entered_at_ms=int(time.time() * 1000),
                peak_price=ref_price or sig.price,
                trough_price=ref_price or sig.price,
            )
        else:
            new_qty = existing.qty + signed
            if new_qty == 0:
                dir_sign = 1 if existing.qty > 0 else -1
                pnl = abs(existing.qty) * ((ref_price or existing.entry_price) - existing.entry_price) * dir_sign
                st.realised_pnl = round(st.realised_pnl + pnl, 2)
                st.open_legs.pop(sig.symbol, None)
            else:
                existing.qty = new_qty

        factory = get_session_factory()
        async with factory() as session:
            session.add(
                StrategySignal(
                    signal_id=signal_id,
                    strategy_id=st.strategy.id,
                    symbol=sig.symbol,
                    txn_type=sig.txn_type,
                    qty=qty,
                    price=ref_price or sig.price,
                    reason=sig.reason,
                    status="EXECUTED",
                    order_ids_json=json.dumps(order_ids),
                )
            )
            row = await session.get(Strategy, st.strategy.id)
            if row is not None:
                row.realised_pnl = st.realised_pnl
            await session.commit()

        self._bus.emit_log(
            "INFO",
            "SIGNAL",
            f"[{st.strategy.name}] {sig.txn_type} {qty} {sig.symbol} ({sig.reason}) -> {order_ids}",
        )
        return order_ids
