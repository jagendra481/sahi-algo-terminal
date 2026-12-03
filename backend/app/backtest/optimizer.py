"""Grid search parameter optimizer with overfitting safeguards."""

from __future__ import annotations

import itertools
from typing import Any

from app.backtest.engine import run_backtest


def optimize_strategy_grid(
    *,
    candles: list[dict[str, Any]],
    symbol: str,
    exchange_segment: str = "NSE",
    product: str = "I",
    kind: str = "PYTHON",
    direction: str = "BOTH",
    rules: dict[str, Any] | None = None,
    python_code: str = "",
    base_params: dict[str, Any] | None = None,
    param_grid: dict[str, list[Any]],
    sizing: dict[str, Any] | None = None,
    exit_config: dict[str, Any] | None = None,
    initial_capital: float = 500_000.0,
    slippage_bps: float = 2.0,
    metric: str = "sharpe_ratio",
    max_combinations: int = 100,
) -> dict[str, Any]:
    """Run grid search across parameter combinations and flag overfitting risks."""
    keys = list(param_grid.keys())
    value_lists = [param_grid[k] for k in keys]
    combos = list(itertools.product(*value_lists))
    if len(combos) > max_combinations:
        raise ValueError(
            f"Grid size ({len(combos)}) exceeds max_combinations ({max_combinations}). Narrow parameter ranges."
        )

    results: list[dict[str, Any]] = []
    for combo in combos:
        merged_params = {**(base_params or {}), **dict(zip(keys, combo))}
        bt = run_backtest(
            candles=candles,
            symbol=symbol,
            exchange_segment=exchange_segment,
            product=product,
            kind=kind,
            direction=direction,
            rules=rules,
            python_code=python_code,
            params=merged_params,
            sizing=sizing,
            exit_config=exit_config,
            initial_capital=initial_capital,
            slippage_bps=slippage_bps,
        )
        m = bt["metrics"]
        results.append(
            {
                "params": dict(zip(keys, combo)),
                "sharpe_ratio": m["sharpe_ratio"],
                "total_return_pct": m["total_return_pct"],
                "max_drawdown_pct": m["max_drawdown_pct"],
                "win_rate_pct": m["win_rate_pct"],
                "profit_factor": m["profit_factor"],
                "total_trades": m["total_trades"],
            }
        )

    results.sort(key=lambda r: float(r.get(metric, 0.0)), reverse=True)
    best = results[0] if results else None

    warnings: list[str] = [
        "Grid search optimizes in-sample parameters. Validate top parameters out-of-sample (walk-forward) before deploying LIVE."
    ]
    if len(combos) >= 20:
        warnings.append(
            f"High multiple-testing risk: {len(combos)} parameter combinations evaluated."
        )
    if best and best["total_trades"] < 30:
        warnings.append(
            f"Low statistical significance: best parameter set executed only {best['total_trades']} trades (< 30)."
        )

    return {
        "evaluated": len(results),
        "metric": metric,
        "best": best,
        "results": results,
        "overfitting_warnings": warnings,
    }
