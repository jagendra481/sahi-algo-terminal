"""Backtest performance metrics, drawdown curve, and monthly returns heatmap."""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")


def compute_backtest_metrics(
    *,
    trades: list[dict[str, Any]],
    equity_curve: list[dict[str, Any]],
    initial_capital: float,
) -> dict[str, Any]:
    """Compute return, CAGR, win rate, profit factor, expectancy, drawdown, Sharpe/Sortino."""
    if not equity_curve:
        return {
            "initial_capital": initial_capital,
            "final_equity": initial_capital,
            "net_pnl": 0.0,
            "total_return_pct": 0.0,
            "cagr_pct": 0.0,
            "total_trades": 0,
            "win_rate_pct": 0.0,
            "profit_factor": 0.0,
            "expectancy": 0.0,
            "max_drawdown_pct": 0.0,
            "max_drawdown_inr": 0.0,
            "sharpe_ratio": 0.0,
            "sortino_ratio": 0.0,
            "avg_win": 0.0,
            "avg_loss": 0.0,
            "monthly_returns": [],
        }

    final_equity = float(equity_curve[-1]["equity"])
    net_pnl = round(final_equity - initial_capital, 2)
    total_return_pct = round((net_pnl / initial_capital) * 100.0, 2) if initial_capital > 0 else 0.0

    # CAGR over calendar days
    t0 = equity_curve[0]["timestamp"]
    t1 = equity_curve[-1]["timestamp"]
    days = max(1.0, (t1 - t0) / 86_400_000.0)
    years = max(days / 365.25, 1.0 / 365.25)
    cagr_pct = (
        round(((max(final_equity, 1.0) / initial_capital) ** (1.0 / years) - 1.0) * 100.0, 2)
        if initial_capital > 0 and final_equity > 0
        else -100.0
    )

    # Max drawdown
    peak = initial_capital
    max_dd_inr = 0.0
    max_dd_pct = 0.0
    for pt in equity_curve:
        eq = float(pt["equity"])
        if eq > peak:
            peak = eq
        dd_inr = peak - eq
        dd_pct = (dd_inr / peak) * 100.0 if peak > 0 else 0.0
        pt["drawdown_pct"] = round(-dd_pct, 2)
        if dd_inr > max_dd_inr:
            max_dd_inr = dd_inr
        if dd_pct > max_dd_pct:
            max_dd_pct = dd_pct

    # Trade stats
    pnls = [float(t["net_pnl"]) for t in trades]
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p < 0]
    total_trades = len(pnls)
    win_rate_pct = round((len(wins) / total_trades) * 100.0, 2) if total_trades > 0 else 0.0
    gross_win = sum(wins)
    gross_loss = abs(sum(losses))
    profit_factor = round(gross_win / gross_loss, 2) if gross_loss > 0 else (99.99 if gross_win > 0 else 0.0)
    avg_win = round(gross_win / len(wins), 2) if wins else 0.0
    avg_loss = round(sum(losses) / len(losses), 2) if losses else 0.0
    expectancy = round(sum(pnls) / total_trades, 2) if total_trades > 0 else 0.0

    # Daily equity returns for Sharpe & Sortino (annualized 252 trading days)
    daily_eq: dict[str, float] = {}
    for pt in equity_curve:
        d_str = datetime.fromtimestamp(pt["timestamp"] / 1000.0, tz=IST).strftime("%Y-%m-%d")
        daily_eq[d_str] = float(pt["equity"])
    eq_vals = list(daily_eq.values())
    daily_rets = [
        (eq_vals[i] - eq_vals[i - 1]) / eq_vals[i - 1]
        for i in range(1, len(eq_vals))
        if eq_vals[i - 1] > 0
    ]

    sharpe = 0.0
    sortino = 0.0
    if len(daily_rets) >= 2:
        mean_r = sum(daily_rets) / len(daily_rets)
        var_r = sum((r - mean_r) ** 2 for r in daily_rets) / (len(daily_rets) - 1)
        std_r = math.sqrt(var_r)
        if std_r > 0:
            sharpe = round((mean_r / std_r) * math.sqrt(252.0), 2)
        downside = [r for r in daily_rets if r < 0]
        if downside:
            down_dev = math.sqrt(sum(r ** 2 for r in downside) / len(downside))
            if down_dev > 0:
                sortino = round((mean_r / down_dev) * math.sqrt(252.0), 2)

    # Monthly returns heatmap
    monthly_buckets: dict[tuple[int, int], list[float]] = defaultdict(list)
    for d_str, eq in daily_eq.items():
        y, m, _ = map(int, d_str.split("-"))
        monthly_buckets[(y, m)].append(eq)

    monthly_returns: list[dict[str, Any]] = []
    prev_end_eq = initial_capital
    for (y, m) in sorted(monthly_buckets.keys()):
        end_eq = monthly_buckets[(y, m)][-1]
        ret = ((end_eq - prev_end_eq) / prev_end_eq) * 100.0 if prev_end_eq > 0 else 0.0
        monthly_returns.append({"year": y, "month": m, "return_pct": round(ret, 2)})
        prev_end_eq = end_eq

    return {
        "initial_capital": round(initial_capital, 2),
        "final_equity": round(final_equity, 2),
        "net_pnl": net_pnl,
        "total_return_pct": total_return_pct,
        "cagr_pct": cagr_pct,
        "total_trades": total_trades,
        "win_rate_pct": win_rate_pct,
        "profit_factor": profit_factor,
        "expectancy": expectancy,
        "max_drawdown_pct": round(max_dd_pct, 2),
        "max_drawdown_inr": round(max_dd_inr, 2),
        "sharpe_ratio": sharpe,
        "sortino_ratio": sortino,
        "avg_win": avg_win,
        "avg_loss": avg_loss,
        "monthly_returns": monthly_returns,
    }
