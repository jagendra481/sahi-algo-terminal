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

from app.broker.base import CandleDTO, OrderRequestDTO, ProtectiveSpec, TickDTO
from app.models.database import get_session_factory
from app.models.tables import Strategy, StrategySignal
from app.services.candle_service import CandleService, Timeframe
from app.services.event_bus import EventBus
from app.services.order_manager import OrderManager
from app.strategy_engine.base import BaseStrategy, NoTradeDecision, StrategyContext, StrategySignalEvent
from app.strategy_engine.indicators import atr as calc_atr
from app.strategy_engine.regime import RegimeEvaluation, evaluate_market_regime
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
    leg_group: str | None = None
    last_price: float = 0.0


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
    group_peak_pnl: dict[str, float] = field(default_factory=dict)
    realised_pnl: float = 0.0
    last_decision: str = "IDLE"  # IDLE | BUY | SELL | NO_TRADE
    last_state_reason: str = ""
    last_regime: str = "UNKNOWN"
    last_adx: float = 0.0
    last_atr_pct: float = 0.0
    filter_block_counts: dict[str, int] = field(default_factory=dict)
    last_no_trade_log_key: str = ""
    state_updated_at_ms: int = 0


class StrategyRunner:
    """Runs multiple active strategies concurrently over shared market data."""

    def __init__(
        self,
        candle_service: CandleService,
        order_manager: OrderManager,
        bus: EventBus,
        options_service: Any = None,
    ) -> None:
        self._candles = candle_service
        self._om = order_manager
        self._bus = bus
        self._options = options_service
        self._active: dict[int, _RunningStrategyState] = {}
        self._eval_lock = asyncio.Lock()
        self._risk_checker: Any = None  # attached in Phase 4
        self._protective: Any = None
        self._approval_service: Any = None
        self._ai_analyst: Any = None
        self.auto_place_broker_sl: bool = False

    def attach_risk_engine(self, risk_engine: Any) -> None:
        self._risk_checker = risk_engine

    def attach_protective_manager(self, protective: Any) -> None:
        self._protective = protective
        self.auto_place_broker_sl = protective is not None

    def attach_approval_service(self, approval_service: Any) -> None:
        self._approval_service = approval_service
        approval_service.attach_callbacks(on_approved_leg=self.on_approved_leg, risk_engine=self._risk_checker)

    def attach_ai_analyst(self, ai_analyst: Any) -> None:
        self._ai_analyst = ai_analyst

    def sync_bracket_exit(self, strategy_id: int, symbol: str, reason: str) -> None:
        """Close local strategy leg tracking when broker-side SL or Target completes."""
        st = self._active.get(strategy_id)
        if st is not None:
            st.open_legs.pop(symbol, None)
            self._bus.emit_log(
                "INFO",
                "STRATEGY",
                f"[{st.strategy.name}] Closed {symbol} leg on broker OCO ({reason}).",
            )

    @property
    def active_count(self) -> int:
        return sum(1 for st in self._active.values() if st.strategy.status == "RUNNING")

    def get_runtime_snapshot(self, strategy_id: int) -> dict[str, Any]:
        st = self._active.get(strategy_id)
        if not st:
            return {
                "running": False,
                "open_positions": {},
                "realised_pnl": 0.0,
                "decision": "IDLE",
                "state_reason": "Strategy stopped",
                "regime": "UNKNOWN",
                "adx": 0.0,
                "atr_pct": 0.0,
                "filter_block_counts": {},
            }
        return {
            "strategy_id": st.strategy.id,
            "strategy_name": st.strategy.name,
            "running": st.strategy.status == "RUNNING",
            "status": st.strategy.status,
            "open_positions": {k: v.qty for k, v in st.open_legs.items()},
            "realised_pnl": round(st.realised_pnl, 2),
            "decision": st.last_decision,
            "state_reason": st.last_state_reason,
            "regime": st.last_regime,
            "adx": st.last_adx,
            "atr_pct": st.last_atr_pct,
            "filter_block_counts": dict(st.filter_block_counts),
            "updated_at_ms": st.state_updated_at_ms,
        }

    def get_all_states(self) -> list[dict[str, Any]]:
        return [self.get_runtime_snapshot(sid) for sid in sorted(self._active.keys())]

    def _emit_strategy_state(self, st: _RunningStrategyState) -> None:
        st.state_updated_at_ms = int(time.time() * 1000)
        self._bus.publish("strategy_state", self.get_runtime_snapshot(st.strategy.id))

    async def on_approved_leg(self, approval: Any, order_ids: list[str]) -> None:
        """Update strategy open_legs state once an operator approves an entry signal."""
        st = self._active.get(approval.strategy_id)
        if st is None:
            return
        signed = approval.qty if approval.txn_type == "B" else -approval.qty
        existing = st.open_legs.get(approval.symbol)
        if existing is None or existing.qty == 0:
            st.open_legs[approval.symbol] = _OpenLegState(
                symbol=approval.symbol,
                exchange_segment=approval.exchange_segment,
                product=approval.product,
                qty=signed,
                entry_price=approval.entry_price,
                entered_at_ms=int(time.time() * 1000),
                peak_price=approval.entry_price,
                trough_price=approval.entry_price,
                leg_group=approval.leg_group,
                last_price=approval.entry_price,
            )
        else:
            new_qty = existing.qty + signed
            if new_qty == 0:
                st.open_legs.pop(approval.symbol, None)
            else:
                existing.qty = new_qty
        st.last_decision = "BUY" if approval.txn_type == "B" else "SELL"
        st.last_state_reason = f"Approved execution ({', '.join(approval.reasons)})"
        self._emit_strategy_state(st)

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
        ltp_by_sym: dict[str, float] = {}
        for item in st.symbols:
            sym = item["symbol"]
            iid = int(item["instrument_id"])
            seg_by_sym[sym] = item.get("exchange_segment", "NSE")
            bars = self._candles.get_cached_candles(iid, tf)
            if bars:
                ltp_by_sym[sym] = bars[-1].close
            candles_by_sym[sym] = (
                pd.DataFrame([b.model_dump() for b in bars])
                if bars
                else pd.DataFrame(columns=["timestamp", "open", "high", "low", "close", "volume", "open_interest"])
            )
        pos_by_sym = {k: v.qty for k, v in st.open_legs.items()}
        groups_by_sym = {k: v.leg_group for k, v in st.open_legs.items()}
        option_chains: dict[str, dict[str, Any]] = {}
        if self._options is not None:
            for (u_sym, exp), cached in getattr(self._options, "_last_chain_cache", {}).items():
                option_chains[f"{u_sym}:{exp}"] = cached
        return StrategyContext(
            strategy_id=st.strategy.id,
            strategy_name=st.strategy.name,
            params=st.params,
            candles_by_symbol=candles_by_sym,
            positions_by_symbol=pos_by_sym,
            segment_by_symbol=seg_by_sym,
            option_chains=option_chains,
            ltp_by_symbol=ltp_by_sym,
            leg_groups_by_symbol=groups_by_sym,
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
                            ordered_sigs = sorted(
                                ctx.signals,
                                key=lambda s: (0 if s.is_exit else 1, 0 if s.txn_type == "B" else 1),
                            )
                            for sig in ordered_sigs:
                                await self._execute_signal(st, sig, ref_price=tick.last_trade_price)
                        except Exception as exc:
                            self._bus.emit_log("ERROR", "STRATEGY", f"Strategy #{st.strategy.id} on_tick error: {exc}")

    async def _record_no_trade(
        self,
        st: _RunningStrategyState,
        symbol: str,
        *,
        reason: str,
        filter_key: str,
        regime: str = "SIDEWAYS",
        adx: float = 0.0,
        atr_pct: float = 0.0,
        ref_price: float = 0.0,
        persist_throttle_key: str = "",
    ) -> None:
        st.filter_block_counts[filter_key] = st.filter_block_counts.get(filter_key, 0) + 1
        st.last_decision = "NO_TRADE"
        st.last_state_reason = f"NO TRADE: {reason}"
        st.last_regime = regime
        st.last_adx = adx
        st.last_atr_pct = atr_pct
        self._emit_strategy_state(st)

        t_key = persist_throttle_key or f"{symbol}:{filter_key}:{reason}"
        if st.last_no_trade_log_key != t_key:
            st.last_no_trade_log_key = t_key
            sig_id = f"NOTRD-{st.strategy.id}-{int(time.time() * 1000)}-{uuid.uuid4().hex[:5]}"
            factory = get_session_factory()
            async with factory() as session:
                session.add(
                    StrategySignal(
                        signal_id=sig_id,
                        strategy_id=st.strategy.id,
                        symbol=symbol,
                        txn_type="-",
                        qty=0,
                        price=ref_price,
                        reason=f"NO TRADE ({filter_key}): {reason}",
                        status="NO_TRADE",
                        order_ids_json="[]",
                    )
                )
                await session.commit()
            self._bus.emit_log(
                "INFO",
                "NO_TRADE",
                f"[{st.strategy.name}] {symbol} NO TRADE ({filter_key}): {reason}",
                {"strategy_id": st.strategy.id, "filter_key": filter_key, "count": st.filter_block_counts[filter_key]},
            )

    async def _evaluate_strategy_on_candle(
        self, st: _RunningStrategyState, symbol: str, candle: CandleDTO
    ) -> None:
        ctx = self._build_ctx(st)
        df = ctx.get_candles(symbol)
        if df.empty:
            return

        # Compute live market-regime metrics cleanly for dashboard visibility & filter checks
        regime_cfg = dict(st.params.get("regime_filter") or {})
        regime_ev = evaluate_market_regime(
            df,
            thresholds=regime_cfg,
            now_ist=datetime.now(IST),
            day_pnl=st.realised_pnl,
        )
        st.last_regime = regime_ev.regime
        st.last_adx = regime_ev.adx
        st.last_atr_pct = regime_ev.atr_pct
        regime_enabled = bool(regime_cfg.get("enabled", False))

        # Trigger AI Analyst on candle close if enabled (never per tick)
        if self._ai_analyst is not None and self._ai_analyst.auto_on_candle_close:
            iid_cc = next(
                (int(s.get("instrument_id") or 0) for s in st.symbols if s.get("symbol") == symbol),
                0,
            )
            seg_cc = ctx._segments.get(symbol, "NSE")
            try:
                asyncio.create_task(
                    self._ai_analyst.analyze(
                        instrument_id=iid_cc,
                        symbol=symbol,
                        exchange_segment=seg_cc,
                        timeframe=st.strategy.timeframe,
                        trigger_type="CANDLE_CLOSE",
                        strategy_id=st.strategy.id,
                        strategy_name=st.strategy.name,
                    )
                )
            except RuntimeError:
                pass

        if st.strategy.kind == "PYTHON" and st.compiled is not None:
            try:
                run_hook_with_timeout(st.compiled.on_candle, ctx, symbol, candle, timeout_s=1.0)
                for log_line in ctx.logs:
                    self._bus.emit_log("INFO", f"STRAT-{st.strategy.id}", log_line)
                ordered_sigs = sorted(
                    ctx.signals,
                    key=lambda s: (0 if s.is_exit else 1, 0 if s.txn_type == "B" else 1),
                )
                # Always execute protective exits; block entries if strategy or enabled regime filter emits NO_TRADE
                for sig in ordered_sigs:
                    if sig.is_exit:
                        await self._execute_signal(st, sig, ref_price=candle.close)
                entry_sigs = [s for s in ordered_sigs if not s.is_exit]
                if ctx.no_trade_decisions:
                    nt = ctx.no_trade_decisions[-1]
                    await self._record_no_trade(
                        st,
                        nt.symbol,
                        reason=nt.reason,
                        filter_key=nt.filter_key,
                        regime=nt.regime or regime_ev.regime,
                        adx=nt.adx or regime_ev.adx,
                        atr_pct=nt.atr_pct or regime_ev.atr_pct,
                        ref_price=candle.close,
                        persist_throttle_key=f"{nt.symbol}:{nt.filter_key}:{candle.timestamp}",
                    )
                elif regime_enabled and not regime_ev.allow_trade and entry_sigs:
                    await self._record_no_trade(
                        st,
                        symbol,
                        reason=regime_ev.reason,
                        filter_key=regime_ev.failed_filters[0] if regime_ev.failed_filters else "regime_blocked",
                        regime=regime_ev.regime,
                        adx=regime_ev.adx,
                        atr_pct=regime_ev.atr_pct,
                        ref_price=candle.close,
                        persist_throttle_key=f"{symbol}:{regime_ev.failed_filters}:{candle.timestamp}",
                    )
                else:
                    for sig in entry_sigs:
                        await self._execute_signal(st, sig, ref_price=candle.close)
                    if not entry_sigs and not ctx.signals:
                        st.last_state_reason = f"Scanning ({regime_ev.regime}, ADX {regime_ev.adx:.0f})"
                        self._emit_strategy_state(st)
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

        for exit_sig in [s for s in ctx.signals if s.is_exit]:
            await self._execute_signal(st, exit_sig, ref_price=candle.close)

        has_exit = any(s.is_exit for s in ctx.signals)
        if not has_exit:
            wants_long = pos <= 0 and direction in ("LONG", "BOTH") and evaluate_rule_latest(df, st.rules.get("entry_long"))
            wants_short = not wants_long and pos >= 0 and direction in ("SHORT", "BOTH") and evaluate_rule_latest(df, st.rules.get("entry_short"))
            if regime_enabled and not regime_ev.allow_trade:
                if wants_long or wants_short or pos == 0:
                    await self._record_no_trade(
                        st,
                        symbol,
                        reason=regime_ev.reason,
                        filter_key=regime_ev.failed_filters[0] if regime_ev.failed_filters else "regime_blocked",
                        regime=regime_ev.regime,
                        adx=regime_ev.adx,
                        atr_pct=regime_ev.atr_pct,
                        ref_price=candle.close,
                        persist_throttle_key=f"{symbol}:{regime_ev.failed_filters}:{candle.timestamp}",
                    )
                return

            if wants_long:
                if pos < 0:
                    await self._execute_signal(
                        st,
                        StrategySignalEvent(symbol=symbol, exchange_segment=st.symbols[0].get("exchange_segment", "NSE"), txn_type="B", qty=abs(pos), product=st.strategy.product, reason="signal_reversal", is_exit=True),  # type: ignore[arg-type]
                        ref_price=candle.close,
                    )
                entry_sig = StrategySignalEvent(
                    symbol=symbol,
                    exchange_segment=ctx._segments.get(symbol, "NSE"),  # type: ignore[arg-type]
                    txn_type="B",
                    order_type=st.strategy.entry_order_type,  # type: ignore[arg-type]
                    product=st.strategy.product,  # type: ignore[arg-type]
                    reason=f"visual_entry_long ({regime_ev.regime}, ADX {regime_ev.adx:.0f})",
                )
                await self._execute_signal(st, entry_sig, ref_price=candle.close)
            elif wants_short:
                if pos > 0:
                    await self._execute_signal(
                        st,
                        StrategySignalEvent(symbol=symbol, exchange_segment=ctx._segments.get(symbol, "NSE"), txn_type="S", qty=abs(pos), product=st.strategy.product, reason="signal_reversal", is_exit=True),  # type: ignore[arg-type]
                        ref_price=candle.close,
                    )
                entry_sig = StrategySignalEvent(
                    symbol=symbol,
                    exchange_segment=ctx._segments.get(symbol, "NSE"),  # type: ignore[arg-type]
                    txn_type="S",
                    order_type=st.strategy.entry_order_type,  # type: ignore[arg-type]
                    product=st.strategy.product,  # type: ignore[arg-type]
                    reason=f"visual_entry_short ({regime_ev.regime}, ADX {regime_ev.adx:.0f})",
                )
                await self._execute_signal(st, entry_sig, ref_price=candle.close)
            else:
                st.last_state_reason = f"Scanning ({regime_ev.regime}, ADX {regime_ev.adx:.0f})"
                self._emit_strategy_state(st)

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
        leg.last_price = ltp
        leg.peak_price = max(leg.peak_price, ltp)
        leg.trough_price = min(leg.trough_price, ltp)
        cfg = st.exit_config or {}
        reason: str | None = None

        # Combined multi-leg SL / Target / Trailing SL across leg_group
        if leg.leg_group:
            group_legs = [g for g in st.open_legs.values() if g.leg_group == leg.leg_group and g.qty != 0]
            group_pnl = sum(
                (g.last_price - g.entry_price) * g.qty
                for g in group_legs
                if g.last_price > 0
            )
            prev_peak = st.group_peak_pnl.get(leg.leg_group, group_pnl)
            st.group_peak_pnl[leg.leg_group] = max(prev_peak, group_pnl)
            group_reason: str | None = None
            if cfg.get("combined_sl_inr") and group_pnl <= -abs(float(cfg["combined_sl_inr"])):
                group_reason = f"combined_sl_{cfg['combined_sl_inr']}inr"
            elif cfg.get("combined_target_inr") and group_pnl >= abs(float(cfg["combined_target_inr"])):
                group_reason = f"combined_target_{cfg['combined_target_inr']}inr"
            elif cfg.get("combined_trailing_sl_inr"):
                drawdown = st.group_peak_pnl[leg.leg_group] - group_pnl
                if drawdown >= abs(float(cfg["combined_trailing_sl_inr"])):
                    group_reason = f"combined_tsl_{cfg['combined_trailing_sl_inr']}inr"
            if group_reason:
                for gl in list(group_legs):
                    g_sig = StrategySignalEvent(
                        symbol=gl.symbol,
                        exchange_segment=gl.exchange_segment,  # type: ignore[arg-type]
                        txn_type="S" if gl.qty > 0 else "B",
                        qty=abs(gl.qty),
                        order_type="MKT",
                        product=gl.product,  # type: ignore[arg-type]
                        reason=group_reason,
                        is_exit=True,
                        leg_group=leg.leg_group,
                    )
                    await self._execute_signal(st, g_sig, ref_price=gl.last_price or gl.entry_price)
                st.group_peak_pnl.pop(leg.leg_group, None)
                return

        # Expiry-day exit rule (e.g. "15:00" on contract expiry day)
        exp_sqoff = cfg.get("expiry_squareoff_ist")
        if exp_sqoff and cfg.get("is_expiry_day") and now_ist.strftime("%H:%M") >= str(exp_sqoff):
            reason = f"expiry_day_squareoff_{exp_sqoff}"

        # EOD square-off
        eod = cfg.get("eod_squareoff")
        if not reason and eod and now_ist.strftime("%H:%M") >= str(eod):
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
            if self._protective is not None:
                sq_ids = await self._protective.square_off_by_time(
                    strategy_id=st.strategy.id,
                    symbol=symbol,
                    reason=reason,
                )
                if sq_ids:
                    st.open_legs.pop(symbol, None)
                    return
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
            self._risk_checker.validate_order(
                req,
                strategy_id=st.strategy.id,
                ltp=ref_price,
                is_exit=sig.is_exit,
            )

        protective_spec: ProtectiveSpec | None = None
        if not sig.is_exit and self._protective is not None:
            cfg = st.exit_config or {}
            sl_pct = float(cfg.get("sl_pct") or 0.0)
            sl_pts = float(cfg.get("sl_pts") or 0.0)
            if sl_pct <= 0 and sl_pts <= 0:
                sl_pct = 10.0  # mandatory protective SL fallback
            protective_spec = ProtectiveSpec(
                enabled=True,
                sl_order_type=str(cfg.get("sl_order_type") or "SL-MKT"),  # type: ignore[arg-type]
                sl_pct=sl_pct,
                sl_pts=sl_pts,
                sl_limit_buffer_pct=float(cfg.get("sl_limit_buffer_pct") or 2.0),
                target_pct=float(cfg.get("target_pct") or 0.0),
                target_pts=float(cfg.get("target_pts") or 0.0),
                trailing_sl_pct=float(cfg.get("trailing_sl_pct") or 0.0),
                trailing_sl_pts=float(cfg.get("trailing_sl_pts") or 0.0),
            )

        signal_id = f"STRAT-{st.strategy.id}-{int(time.time() * 1000)}-{uuid.uuid4().hex[:6]}"
        st.last_decision = "BUY" if sig.txn_type == "B" else "SELL"
        st.last_state_reason = sig.reason
        st.last_no_trade_log_key = ""
        self._emit_strategy_state(st)

        # AI Analyst second opinion on non-exit strategy signals (optional / never blocks if AI unavailable)
        ai_opinion: str | None = None
        ai_opinion_reason: str | None = None
        ai_confidence: int | None = None
        ai_suggestion_id: str | None = None
        if not sig.is_exit and self._ai_analyst is not None and self._ai_analyst.auto_on_strategy_signal:
            try:
                iid = next(
                    (int(s.get("instrument_id") or 0) for s in st.symbols if s.get("symbol") == sig.symbol),
                    0,
                )
                ai_res = await self._ai_analyst.analyze(
                    instrument_id=iid,
                    symbol=sig.symbol,
                    exchange_segment=sig.exchange_segment,
                    timeframe=st.strategy.timeframe,
                    trigger_type="SIGNAL",
                    strategy_id=st.strategy.id,
                    strategy_name=st.strategy.name,
                    signal_id=signal_id,
                    strategy_signal={
                        "txn_type": sig.txn_type,
                        "qty": qty,
                        "price": ref_price or sig.price,
                        "reason": sig.reason,
                    },
                )
                if ai_res.get("available"):
                    ai_opinion = ai_res.get("second_opinion")
                    ai_opinion_reason = ai_res.get("second_opinion_reason")
                    ai_confidence = int(ai_res.get("confidence") or 0)
                    ai_suggestion_id = ai_res.get("suggestion_id")
                    if (
                        self._ai_analyst.second_opinion_mode == "block_strong_disagree"
                        and ai_opinion == "DISAGREE"
                        and ai_confidence >= self._ai_analyst.disagree_confidence_threshold
                    ):
                        if self._approval_service is not None:
                            await self._approval_service.record_blocked_ai_disagree(
                                signal_id=signal_id,
                                strategy_id=st.strategy.id,
                                strategy_name=st.strategy.name,
                                symbol=sig.symbol,
                                txn_type=sig.txn_type,
                                qty=qty,
                                price=ref_price or sig.price,
                                reason=sig.reason,
                                ai_reason=ai_opinion_reason or "AI strong disagree",
                            )
                        return []
                else:
                    ai_opinion_reason = ai_res.get("error") or "AI unavailable"
            except Exception as exc:
                logger.warning("AI second opinion skipped safely: %s", exc)
                ai_opinion_reason = "AI unavailable"

        # User-Approved Execution gate for strategy entry signals (OFF | APPROVE | AUTO)
        if not sig.is_exit and self._approval_service is not None:
            mode = self._approval_service.placement_mode
            if mode == "OFF":
                await self._approval_service.record_blocked_off_mode(
                    signal_id=signal_id,
                    strategy_id=st.strategy.id,
                    strategy_name=st.strategy.name,
                    symbol=sig.symbol,
                    txn_type=sig.txn_type,
                    qty=qty,
                    price=ref_price or sig.price,
                    reason=sig.reason,
                )
                return []
            if mode == "APPROVE":
                spec_for_card = protective_spec or ProtectiveSpec(sl_order_type="SL-MKT", sl_pct=10.0)
                await self._approval_service.queue_signal_for_approval(
                    signal_id=signal_id,
                    strategy_id=st.strategy.id,
                    strategy_name=st.strategy.name,
                    req=req,
                    reference_ltp=ref_price or sig.price,
                    reasons=[sig.reason] if sig.reason else ["strategy_signal"],
                    protective_spec=spec_for_card,
                    strategy_pnl=st.realised_pnl,
                    open_legs_map={k: v.qty for k, v in st.open_legs.items()},
                    leg_group=sig.leg_group,
                    ai_opinion=ai_opinion,
                    ai_opinion_reason=ai_opinion_reason,
                    ai_confidence=ai_confidence,
                    ai_suggestion_id=ai_suggestion_id,
                )
                return []

        order_ids = await self._om.place_order(
            req,
            signal_id=signal_id,
            strategy_id=st.strategy.id,
            reference_ltp=ref_price,
            is_exit=sig.is_exit,
            protective=protective_spec,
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
                leg_group=sig.leg_group,
                last_price=ref_price or sig.price,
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
