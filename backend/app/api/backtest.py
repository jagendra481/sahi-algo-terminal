"""Backtesting and Grid Search optimization endpoints."""

from __future__ import annotations

import json
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import AppContainer, get_container
from app.backtest.engine import run_backtest
from app.backtest.optimizer import optimize_strategy_grid
from app.models.database import get_db
from app.models.tables import BacktestRun, Strategy
from app.services.candle_service import Timeframe

router = APIRouter(prefix="/api/backtest", tags=["backtest"])


class BacktestRequest(BaseModel):
    strategy_id: int | None = None
    strategy_name: str = "Ad-hoc Backtest"
    instrument_id: int = 12027
    symbol: str = "RELIANCE"
    exchange_segment: str = "NSE"
    product: str = "I"
    timeframe: Timeframe = "5m"
    days: int = Field(default=30, ge=1, le=365)
    kind: Literal["VISUAL", "PYTHON"] = "VISUAL"
    direction: str = "BOTH"
    rules: dict[str, Any] = Field(default_factory=dict)
    python_code: str = ""
    params: dict[str, Any] = Field(default_factory=dict)
    sizing: dict[str, Any] = Field(default_factory=lambda: {"mode": "fixed_qty", "qty": 10})
    exit_config: dict[str, Any] = Field(default_factory=dict)
    initial_capital: float = Field(default=500_000.0, gt=0)
    slippage_bps: float = Field(default=2.0, ge=0)
    candles: list[dict[str, Any]] | None = None
    compare_filters: bool = True


class OptimizeRequest(BacktestRequest):
    param_grid: dict[str, list[Any]]
    metric: str = "sharpe_ratio"


async def _resolve_strategy_and_candles(
    body: BacktestRequest,
    db: AsyncSession,
    container: AppContainer,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    cfg: dict[str, Any] = {
        "name": body.strategy_name,
        "kind": body.kind,
        "direction": body.direction,
        "rules": body.rules,
        "python_code": body.python_code,
        "params": body.params,
        "sizing": body.sizing,
        "exit_config": body.exit_config,
        "product": body.product,
    }
    if body.strategy_id is not None:
        row = await db.get(Strategy, body.strategy_id)
        if row is None:
            raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "Strategy not found."})
        cfg = {
            "name": row.name,
            "kind": row.kind,
            "direction": row.direction,
            "rules": json.loads(row.rules_json or "{}"),
            "python_code": row.python_code,
            "params": json.loads(row.params_json or "{}"),
            "sizing": json.loads(row.sizing_json or '{"mode":"fixed_qty","qty":10}'),
            "exit_config": json.loads(row.exit_config_json or "{}"),
            "product": row.product,
        }

    if body.candles:
        candles = body.candles
    else:
        fetched = await container.candle_service.get_candles(
            body.instrument_id, body.timeframe, days=body.days
        )
        candles = [c.model_dump() for c in fetched]
        if len(candles) < 5 and body.exchange_segment in ("NFO", "BFO"):
            raise HTTPException(
                status_code=400,
                detail={
                    "code": "HISTORICAL_OPTION_DATA_UNAVAILABLE",
                    "message": (
                        f"Sahi API returned {len(candles)} historical candles for {body.symbol} ({body.exchange_segment}). "
                        "Sahi's scrip master and /v1/marketdata/candles only provide data for currently active contracts "
                        "(expired historical option archives are not served by Sahi API)."
                    ),
                },
            )
    return cfg, candles


@router.post("/run")
async def run_backtest_endpoint(
    body: BacktestRequest,
    db: AsyncSession = Depends(get_db),
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    cfg, candles = await _resolve_strategy_and_candles(body, db, container)
    try:
        result = run_backtest(
            candles=candles,
            symbol=body.symbol,
            exchange_segment=body.exchange_segment,
            product=cfg["product"],
            kind=cfg["kind"],
            direction=cfg["direction"],
            rules=cfg["rules"],
            python_code=cfg["python_code"],
            params=cfg["params"],
            sizing=cfg["sizing"],
            exit_config=cfg["exit_config"],
            initial_capital=body.initial_capital,
            slippage_bps=body.slippage_bps,
            compare_filters=body.compare_filters,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail={"code": "BACKTEST_ERROR", "message": str(exc)}) from exc

    m = result["metrics"]
    db.add(
        BacktestRun(
            strategy_name=cfg["name"],
            symbol=body.symbol,
            timeframe=body.timeframe,
            total_return_pct=m["total_return_pct"],
            sharpe_ratio=m["sharpe_ratio"],
            max_drawdown_pct=m["max_drawdown_pct"],
            win_rate_pct=m["win_rate_pct"],
            total_trades=m["total_trades"],
            metrics_json=json.dumps(m),
        )
    )
    await db.commit()
    return result


@router.post("/optimize")
async def optimize_backtest_endpoint(
    body: OptimizeRequest,
    db: AsyncSession = Depends(get_db),
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    cfg, candles = await _resolve_strategy_and_candles(body, db, container)
    try:
        return optimize_strategy_grid(
            candles=candles,
            symbol=body.symbol,
            exchange_segment=body.exchange_segment,
            product=cfg["product"],
            kind=cfg["kind"],
            direction=cfg["direction"],
            rules=cfg["rules"],
            python_code=cfg["python_code"],
            base_params=cfg["params"],
            param_grid=body.param_grid,
            sizing=cfg["sizing"],
            exit_config=cfg["exit_config"],
            initial_capital=body.initial_capital,
            slippage_bps=body.slippage_bps,
            metric=body.metric,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail={"code": "OPTIMIZE_ERROR", "message": str(exc)}) from exc


@router.get("/history")
async def backtest_history(db: AsyncSession = Depends(get_db)) -> dict[str, object]:
    res = await db.execute(select(BacktestRun).order_by(BacktestRun.id.desc()).limit(30))
    runs = list(res.scalars().all())
    return {
        "runs": [
            {
                "id": r.id,
                "strategy_name": r.strategy_name,
                "symbol": r.symbol,
                "timeframe": r.timeframe,
                "total_return_pct": r.total_return_pct,
                "sharpe_ratio": r.sharpe_ratio,
                "max_drawdown_pct": r.max_drawdown_pct,
                "win_rate_pct": r.win_rate_pct,
                "total_trades": r.total_trades,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in runs
        ]
    }
