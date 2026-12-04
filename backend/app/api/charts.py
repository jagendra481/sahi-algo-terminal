"""Multi-Chart Layouts, Presets, Drawings, Price Alerts & Deduplicated WS Subscriptions API."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import AppContainer, get_container
from app.models.database import get_db
from app.services.multichart_service import BUILTIN_PRESETS

router = APIRouter(prefix="/api/charts", tags=["charts"])


class SaveLayoutBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    layout_type: str = "2x2"
    panels: list[dict[str, Any]]
    sync: dict[str, Any] = Field(default_factory=dict)
    split_ratios: dict[str, Any] = Field(default_factory=dict)
    set_active: bool = True


class SaveDrawingsBody(BaseModel):
    instrument_id: int = 0
    drawings: list[dict[str, Any]]


class CreateAlertBody(BaseModel):
    instrument_id: int = Field(gt=0)
    symbol: str
    exchange_segment: str = "NSE"
    target_price: float = Field(gt=0)
    condition: Literal["ABOVE", "BELOW"] = "ABOVE"
    note: str = ""


class SyncSubscribeBody(BaseModel):
    instrument_ids: list[int]


@router.get("/presets")
async def get_chart_presets() -> dict[str, Any]:
    return {"presets": BUILTIN_PRESETS}


@router.get("/market-bar")
async def get_market_bar(
    db: AsyncSession = Depends(get_db),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    items = await container.multichart_service.resolve_market_bar_instruments(db)
    return {"items": items}


@router.post("/subscribe-sync")
async def sync_chart_subscriptions(
    body: SyncSubscribeBody,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    return await container.multichart_service.sync_subscriptions(body.instrument_ids)


@router.post("/unsubscribe")
async def unsubscribe_all_charts(
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    return await container.multichart_service.unsubscribe_all()


@router.get("/layouts")
async def list_chart_layouts(
    db: AsyncSession = Depends(get_db),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    layouts = await container.multichart_service.list_layouts(db)
    return {"layouts": layouts}


@router.post("/layouts")
async def save_chart_layout(
    body: SaveLayoutBody,
    db: AsyncSession = Depends(get_db),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    saved = await container.multichart_service.save_layout(
        db,
        name=body.name,
        layout_type=body.layout_type,
        panels=body.panels,
        sync=body.sync,
        split_ratios=body.split_ratios,
        set_active=body.set_active,
    )
    return {"layout": saved}


@router.delete("/layouts/{layout_id}")
async def delete_chart_layout(
    layout_id: int,
    db: AsyncSession = Depends(get_db),
    container: AppContainer = Depends(get_container),
) -> dict[str, bool]:
    await container.multichart_service.delete_layout(db, layout_id)
    return {"ok": True}


@router.get("/drawings/{symbol}")
async def get_symbol_drawings(
    symbol: str,
    db: AsyncSession = Depends(get_db),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    drawings = await container.multichart_service.get_drawings(db, symbol)
    return {"symbol": symbol, "drawings": drawings}


@router.put("/drawings/{symbol}")
async def save_symbol_drawings(
    symbol: str,
    body: SaveDrawingsBody,
    db: AsyncSession = Depends(get_db),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    saved = await container.multichart_service.save_drawings(
        db, symbol=symbol, instrument_id=body.instrument_id, drawings=body.drawings
    )
    return {"symbol": symbol, "drawings": saved}


@router.get("/alerts")
async def list_price_alerts(
    symbol: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    alerts = await container.multichart_service.list_alerts(db, symbol=symbol)
    return {"alerts": alerts}


@router.post("/alerts")
async def create_price_alert(
    body: CreateAlertBody,
    db: AsyncSession = Depends(get_db),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    alert = await container.multichart_service.create_alert(
        db,
        instrument_id=body.instrument_id,
        symbol=body.symbol,
        exchange_segment=body.exchange_segment,
        target_price=body.target_price,
        condition=body.condition,
        note=body.note,
    )
    return {"alert": alert}


@router.delete("/alerts/{alert_id}")
async def delete_price_alert(
    alert_id: int,
    db: AsyncSession = Depends(get_db),
    container: AppContainer = Depends(get_container),
) -> dict[str, bool]:
    await container.multichart_service.delete_alert(db, alert_id)
    return {"ok": True}
