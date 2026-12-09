"""Event-driven bar-by-bar backtesting engine with slippage and Indian charges."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd

from app.backtest.metrics import compute_backtest_metrics
from app.broker.base import CandleDTO
from app.broker.paper_broker import estimate_indian_charges
from app.strategy_engine.base import StrategyContext
from app.strategy_engine.indicators import atr as calc_atr
from app.strategy_engine.regime import compute_regime_series, evaluate_market_regime
from app.strategy_engine.rule_evaluator import evaluate_condition
from app.strategy_engine.runner import compute_position_qty
from app.strategy_engine.sandbox import compile_sandboxed_strategy, run_hook_with_timeout

IST = ZoneInfo("Asia/Kolkata")


def run_backtest(
    *,
    candles: list[dict[str, Any]],
    symbol: str,
    exchange_segment: str = "NSE",
    product: str = "I",
    kind: str = "VISUAL",
    direction: str = "BOTH",
    rules: dict[str, Any] | None = None,
    python_code: str = "",
    params: dict[str, Any] | None = None,
    sizing: dict[str, Any] | None = None,
    exit_config: dict[str, Any] | None = None,
    initial_capital: float = 500_000.0,
    slippage_bps: float = 2.0,
    lot_size: int = 1,
    compare_filters: bool = False,
) -> dict[str, Any]:
    """Run a realistic bar-by-bar backtest over historical OHLCV candles (with & without filters)."""
    params = params or {}
    regime_cfg = dict(params.get("regime_filter") or {})
    regime_enabled = bool(regime_cfg.get("enabled", False))

    filtered = _run_single_backtest_pass(
        candles=candles,
        symbol=symbol,
        exchange_segment=exchange_segment,
        product=product,
        kind=kind,
        direction=direction,
        rules=rules,
        python_code=python_code,
        params=params,
        sizing=sizing,
        exit_config=exit_config,
        initial_capital=initial_capital,
        slippage_bps=slippage_bps,
        lot_size=lot_size,
        apply_filters=True,
    )

    if regime_enabled or compare_filters or filtered["filter_block_counts"]:
        baseline = _run_single_backtest_pass(
            candles=candles,
            symbol=symbol,
            exchange_segment=exchange_segment,
            product=product,
            kind=kind,
            direction=direction,
            rules=rules,
            python_code=python_code,
            params=params,
            sizing=sizing,
            exit_config=exit_config,
            initial_capital=initial_capital,
            slippage_bps=slippage_bps,
            lot_size=lot_size,
            apply_filters=False,
        )
        m_f = filtered["metrics"]
        m_b = baseline["metrics"]
        filtered["comparison"] = {
            "enabled": regime_enabled,
            "with_filters": m_f,
            "without_filters": m_b,
            "filter_block_counts": filtered["filter_block_counts"],
            "bars_blocked": sum(filtered["filter_block_counts"].values()),
            "trades_blocked_by_filter": max(0, m_b["total_trades"] - m_f["total_trades"]),
            "net_return_diff_pct": round(m_f["total_return_pct"] - m_b["total_return_pct"], 2),
            "sharpe_diff": round(m_f["sharpe_ratio"] - m_b["sharpe_ratio"], 2),
            "drawdown_diff_pct": round(m_f["max_drawdown_pct"] - m_b["max_drawdown_pct"], 2),
        }
    return filtered


def _run_single_backtest_pass(
    *,
    candles: list[dict[str, Any]],
    symbol: str,
    exchange_segment: str = "NSE",
    product: str = "I",
    kind: str = "VISUAL",
    direction: str = "BOTH",
    rules: dict[str, Any] | None = None,
    python_code: str = "",
    params: dict[str, Any] | None = None,
    sizing: dict[str, Any] | None = None,
    exit_config: dict[str, Any] | None = None,
    initial_capital: float = 500_000.0,
    slippage_bps: float = 2.0,
    lot_size: int = 1,
    apply_filters: bool = True,
) -> dict[str, Any]:
    """Execute one deterministic bar-by-bar pass (either filtered or raw baseline)."""
    if len(candles) < 5:
        raise ValueError("At least 5 candles are required to run a backtest.")

    df = pd.DataFrame(candles).sort_values("timestamp").reset_index(drop=True)
    rules = rules or {}
    params = params or {}
    sizing = sizing or {"mode": "fixed_qty", "qty": 10}
    exit_cfg = exit_config or {}
    regime_cfg = dict(params.get("regime_filter") or {})
    regime_enabled = apply_filters and bool(regime_cfg.get("enabled", False))
    regime_cache = compute_regime_series(df, regime_cfg) if regime_enabled else None
    filter_block_counts: dict[str, int] = {}

    effective_params = (
        params
        if apply_filters
        else {**params, "regime_filter": {**regime_cfg, "enabled": False}}
    )

    compiled = compile_sandboxed_strategy(python_code) if kind == "PYTHON" else None
    if compiled is not None:
        init_ctx = StrategyContext(
            strategy_id=0,
            strategy_name="Backtest",
            params=effective_params,
            candles_by_symbol={symbol: df},
            positions_by_symbol={symbol: 0},
            segment_by_symbol={symbol: exchange_segment},
        )
        run_hook_with_timeout(compiled.on_init, init_ctx, timeout_s=1.0)

    # Pre-evaluate vectorized visual rules when kind == VISUAL
    sig_entry_long = (
        evaluate_condition(df, rules["entry_long"])
        if kind == "VISUAL" and rules.get("entry_long")
        else pd.Series(False, index=df.index)
    )
    sig_exit_long = (
        evaluate_condition(df, rules["exit_long"])
        if kind == "VISUAL" and rules.get("exit_long")
        else pd.Series(False, index=df.index)
    )
    sig_entry_short = (
        evaluate_condition(df, rules["entry_short"])
        if kind == "VISUAL" and rules.get("entry_short")
        else pd.Series(False, index=df.index)
    )
    sig_exit_short = (
        evaluate_condition(df, rules["exit_short"])
        if kind == "VISUAL" and rules.get("exit_short")
        else pd.Series(False, index=df.index)
    )

    atr_series = calc_atr(df, 14)

    cash = float(initial_capital)
    pos_qty = 0
    entry_price = 0.0
    entry_ts = 0
    entry_bar_idx = 0
    entry_charges = 0.0
    peak_price = 0.0
    trough_price = 0.0

    trades: list[dict[str, Any]] = []
    equity_curve: list[dict[str, Any]] = []

    def _apply_slippage(price: float, side: str) -> float:
        slip = price * (slippage_bps / 10_000.0)
        return round(price + slip if side == "B" else max(0.05, price - slip), 2)

    def _close_position(exit_px_raw: float, ts_ms: int, reason: str) -> None:
        nonlocal cash, pos_qty, entry_price, entry_ts, entry_charges
        if pos_qty == 0:
            return
        exit_side = "S" if pos_qty > 0 else "B"
        exit_px = _apply_slippage(exit_px_raw, exit_side)
        abs_q = abs(pos_qty)
        exit_chg = estimate_indian_charges(
            turnover=exit_px * abs_q,
            txn_type=exit_side,
            segment=exchange_segment,
            product=product,
        )
        direction_sign = 1 if pos_qty > 0 else -1
        gross_pnl = abs_q * (exit_px - entry_price) * direction_sign
        total_chg = round(entry_charges + exit_chg, 2)
        net_pnl = round(gross_pnl - total_chg, 2)
        cash = round(cash + gross_pnl - exit_chg, 2)

        trades.append(
            {
                "symbol": symbol,
                "side": "LONG" if pos_qty > 0 else "SHORT",
                "qty": abs_q,
                "entry_time": entry_ts,
                "exit_time": ts_ms,
                "entry_price": entry_price,
                "exit_price": exit_px,
                "gross_pnl": round(gross_pnl, 2),
                "charges": total_chg,
                "net_pnl": net_pnl,
                "reason": reason,
            }
        )
        pos_qty = 0
        entry_price = 0.0
        entry_ts = 0
        entry_charges = 0.0

    def _open_position(side: str, qty: int, px_raw: float, ts_ms: int, bar_i: int) -> None:
        nonlocal cash, pos_qty, entry_price, entry_ts, entry_bar_idx, entry_charges, peak_price, trough_price
        fill_px = _apply_slippage(px_raw, side)
        chg = estimate_indian_charges(
            turnover=fill_px * qty,
            txn_type=side,
            segment=exchange_segment,
            product=product,
        )
        cash = round(cash - chg, 2)
        pos_qty = qty if side == "B" else -qty
        entry_price = fill_px
        entry_ts = ts_ms
        entry_bar_idx = bar_i
        entry_charges = chg
        peak_price = fill_px
        trough_price = fill_px

    for i in range(len(df)):
        row = df.iloc[i]
        ts_ms = int(row["timestamp"])
        high = float(row["high"])
        low = float(row["low"])
        close = float(row["close"])

        # 1. Check SL / Target / Trailing SL / Time / EOD exits on open position
        if pos_qty != 0:
            peak_price = max(peak_price, high)
            trough_price = min(trough_price, low)
            is_long = pos_qty > 0
            exit_reason: str | None = None
            exit_px_raw = close

            if exit_cfg.get("sl_pct"):
                sl_dist = entry_price * (float(exit_cfg["sl_pct"]) / 100.0)
                if is_long and low <= entry_price - sl_dist:
                    exit_reason = "stop_loss"
                    exit_px_raw = entry_price - sl_dist
                elif not is_long and high >= entry_price + sl_dist:
                    exit_reason = "stop_loss"
                    exit_px_raw = entry_price + sl_dist

            if not exit_reason and exit_cfg.get("target_pct"):
                tp_dist = entry_price * (float(exit_cfg["target_pct"]) / 100.0)
                if is_long and high >= entry_price + tp_dist:
                    exit_reason = "target"
                    exit_px_raw = entry_price + tp_dist
                elif not is_long and low <= entry_price - tp_dist:
                    exit_reason = "target"
                    exit_px_raw = entry_price - tp_dist

            if not exit_reason and exit_cfg.get("trailing_sl_pct"):
                tsl = float(exit_cfg["trailing_sl_pct"]) / 100.0
                if is_long and low <= peak_price * (1.0 - tsl):
                    exit_reason = "trailing_sl"
                    exit_px_raw = peak_price * (1.0 - tsl)
                elif not is_long and high >= trough_price * (1.0 + tsl):
                    exit_reason = "trailing_sl"
                    exit_px_raw = trough_price * (1.0 + tsl)

            if not exit_reason and exit_cfg.get("trailing_sl_atr_mult"):
                dist = float(atr_series.iloc[i]) * float(exit_cfg["trailing_sl_atr_mult"])
                if is_long and low <= peak_price - dist:
                    exit_reason = "trailing_sl_atr"
                    exit_px_raw = peak_price - dist
                elif not is_long and high >= trough_price + dist:
                    exit_reason = "trailing_sl_atr"
                    exit_px_raw = trough_price + dist

            if not exit_reason and exit_cfg.get("time_exit_bars"):
                if i - entry_bar_idx >= int(exit_cfg["time_exit_bars"]):
                    exit_reason = "time_exit"
                    exit_px_raw = close

            if not exit_reason and exit_cfg.get("eod_squareoff"):
                bar_dt = datetime.fromtimestamp(ts_ms / 1000.0, tz=IST)
                if bar_dt.strftime("%H:%M") >= str(exit_cfg["eod_squareoff"]):
                    exit_reason = "eod_squareoff"
                    exit_px_raw = close

            if exit_reason:
                _close_position(exit_px_raw, ts_ms, exit_reason)

        # 2. Evaluate strategy entry/exit signals (honoring NO_TRADE & market regime filters when enabled)
        block_entry_bar = False
        if regime_enabled:
            ev = evaluate_market_regime(
                df,
                thresholds=regime_cfg,
                series_cache=regime_cache,
                bar_idx=i,
                day_pnl=round(cash - float(initial_capital), 2),
            )
            if not ev.allow_trade:
                block_entry_bar = True
                fk = ev.failed_filters[0] if ev.failed_filters else "regime_blocked"
                filter_block_counts[fk] = filter_block_counts.get(fk, 0) + 1

        if kind == "VISUAL":
            if pos_qty > 0 and bool(sig_exit_long.iloc[i]):
                _close_position(close, ts_ms, "signal_exit_long")
            elif pos_qty < 0 and bool(sig_exit_short.iloc[i]):
                _close_position(close, ts_ms, "signal_exit_short")

            if not block_entry_bar:
                if direction in ("LONG", "BOTH") and bool(sig_entry_long.iloc[i]):
                    if pos_qty < 0:
                        _close_position(close, ts_ms, "reversal")
                    if pos_qty == 0:
                        qty = compute_position_qty(
                            sizing, entry_price=close, lot_size=lot_size, account_capital=cash
                        )
                        _open_position("B", qty, close, ts_ms, i)
                elif direction in ("SHORT", "BOTH") and bool(sig_entry_short.iloc[i]):
                    if pos_qty > 0:
                        _close_position(close, ts_ms, "reversal")
                    if pos_qty == 0:
                        qty = compute_position_qty(
                            sizing, entry_price=close, lot_size=lot_size, account_capital=cash
                        )
                        _open_position("S", qty, close, ts_ms, i)
        elif compiled is not None:
            slice_df = df.iloc[: i + 1]
            ctx = StrategyContext(
                strategy_id=0,
                strategy_name="Backtest",
                params=effective_params,
                candles_by_symbol={symbol: slice_df},
                positions_by_symbol={symbol: pos_qty},
                segment_by_symbol={symbol: exchange_segment},
            )
            bar_dto = CandleDTO(
                timestamp=ts_ms,
                open=float(row["open"]),
                high=high,
                low=low,
                close=close,
                volume=int(row.get("volume", 0)),
            )
            run_hook_with_timeout(compiled.on_candle, ctx, symbol, bar_dto, timeout_s=0.5)
            for nt in ctx.no_trade_decisions:
                if apply_filters:
                    filter_block_counts[nt.filter_key] = filter_block_counts.get(nt.filter_key, 0) + 1
                    block_entry_bar = True
            for sig in ctx.signals:
                if sig.is_exit and pos_qty != 0:
                    _close_position(close, ts_ms, sig.reason)
                elif not sig.is_exit and not block_entry_bar:
                    if sig.txn_type == "B" and pos_qty <= 0:
                        if pos_qty < 0:
                            _close_position(close, ts_ms, "reversal")
                        qty = sig.qty or compute_position_qty(
                            sizing, entry_price=close, lot_size=lot_size, account_capital=cash
                        )
                        _open_position("B", qty, close, ts_ms, i)
                    elif sig.txn_type == "S" and pos_qty >= 0:
                        if pos_qty > 0:
                            _close_position(close, ts_ms, "reversal")
                        qty = sig.qty or compute_position_qty(
                            sizing, entry_price=close, lot_size=lot_size, account_capital=cash
                        )
                        _open_position("S", qty, close, ts_ms, i)

        # Mark-to-market equity at bar close
        unrealised = (
            pos_qty * (close - entry_price) if pos_qty != 0 else 0.0
        )
        equity_curve.append(
            {
                "timestamp": ts_ms,
                "equity": round(cash + unrealised, 2),
                "drawdown_pct": 0.0,
            }
        )

    # Close any residual open position on final bar for clean reporting
    if pos_qty != 0:
        last_row = df.iloc[-1]
        _close_position(float(last_row["close"]), int(last_row["timestamp"]), "backtest_end")
        equity_curve[-1]["equity"] = round(cash, 2)

    metrics = compute_backtest_metrics(
        trades=trades,
        equity_curve=equity_curve,
        initial_capital=initial_capital,
    )
    return {
        "metrics": metrics,
        "trades": trades,
        "equity_curve": equity_curve,
        "filter_block_counts": filter_block_counts,
    }
