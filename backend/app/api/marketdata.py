"""Market data, scrip master search, candles, option chain, and watchlists."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import AppContainer, get_container
from app.broker.base import BrokerError, FeedMode
from app.models.database import get_db
from app.models.tables import WatchlistItem
from app.services.candle_service import Timeframe

router = APIRouter(prefix="/api/marketdata", tags=["marketdata"])


class SubscribeRequest(BaseModel):
    instrument_ids: list[int]
    mode: FeedMode = "QUOTE"


class WatchlistAddRequest(BaseModel):
    watchlist_name: str = "Default"
    instrument_id: int
    symbol: str
    exchange_segment: str


@router.get("/instruments/search")
async def search_instruments(
    q: str = Query(default="", max_length=64),
    segment: str | None = Query(default=None),
    instrument_type: str | None = Query(default=None),
    category: str | None = Query(default=None),
    expiry: str | None = Query(default=None),
    option_type: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    """Smart token-based search over local scrip master database."""
    res = await container.instrument_service.search_with_meta(
        db,
        query=q,
        segment=segment,
        instrument_type=instrument_type,
        category=category,
        expiry=expiry,
        option_type=option_type,
        limit=limit,
    )
    rows = res["instruments"]
    return {
        "instruments": [
            {
                "id": r.id,
                "isin": r.isin,
                "symbol": r.symbol,
                "company_name": r.company_name,
                "series": r.series,
                "underlying_symbol": r.underlying_symbol,
                "exchange": r.exchange,
                "segment": r.segment,
                "instrument_type": r.instrument_type,
                "option_type": r.option_type,
                "expiry_date": r.expiry_date,
                "strike_price": r.strike_price,
                "lot_size": r.lot_size,
                "tick_size": r.tick_size,
                "freeze_quantity": r.freeze_quantity,
            }
            for r in rows
        ],
        "expiries": res["expiries"],
        "total_matches": res["total_matches"],
        "total_loaded": container.instrument_service.status["count"],
    }


@router.post("/instruments/refresh")
async def refresh_instruments(
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    """Force refresh scrip master CSV from Sahi CDN."""
    try:
        count = await container.instrument_service.refresh_scrip_master(force=True)
        return {"ok": True, "count": count, "status": container.instrument_service.status}
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail={"code": "SCRIP_MASTER_FAILED", "message": str(exc)},
        ) from exc


@router.post("/subscribe")
async def subscribe_instruments(
    body: SubscribeRequest,
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    """Subscribe instruments on the shared SahiFeed stream."""
    try:
        await container.marketdata_service.subscribe(body.instrument_ids, mode=body.mode)
        return {"ok": True, "subscribed": len(body.instrument_ids)}
    except BrokerError as exc:
        raise HTTPException(
            status_code=exc.status or 400,
            detail={"code": exc.code or "SUBSCRIBE_ERROR", "message": exc.message},
        ) from exc


class UnsubscribeRequest(BaseModel):
    instrument_ids: list[int]


@router.post("/unsubscribe")
async def unsubscribe_instruments(
    body: UnsubscribeRequest,
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    """Unsubscribe instruments from the shared SahiFeed stream."""
    await container.marketdata_service.unsubscribe(body.instrument_ids)
    return {"ok": True, "unsubscribed": len(body.instrument_ids)}


@router.get("/ticks")
async def get_cached_ticks(container: AppContainer = Depends(get_container)) -> dict[str, object]:
    """Return latest cached tick snapshots in rupees."""
    ticks = container.marketdata_service.get_all_ticks()
    return {"ticks": {str(k): v.model_dump() for k, v in ticks.items()}}


@router.get("/candles")
async def get_candles(
    instrument_id: int = Query(gt=0),
    timeframe: Timeframe = Query(default="5m"),
    days: int = Query(default=5, ge=1, le=365),
    oi: bool = Query(default=False),
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    """Return historical + live-stitched OHLCV candles in rupees."""
    try:
        candles = await container.candle_service.get_candles(
            instrument_id, timeframe, days=days, oi=oi
        )
        return {
            "instrument_id": instrument_id,
            "timeframe": timeframe,
            "candles": [c.model_dump() for c in candles],
        }
    except BrokerError as exc:
        raise HTTPException(
            status_code=exc.status or 400,
            detail={"code": exc.code or "CANDLES_ERROR", "message": exc.message},
        ) from exc


@router.get("/optionchain/expiries")
async def get_option_expiries(
    underlying_id: int = Query(gt=0),
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    """Return unexpired option expiries for an underlying instrument_id."""
    if not container.auth_service.is_authenticated:
        return {"expiries": []}
    try:
        expiries = await container.broker.get_option_expiries(underlying_id)
        return {"expiries": expiries}
    except BrokerError as exc:
        raise HTTPException(
            status_code=exc.status or 400,
            detail={"code": exc.code or "EXPIRIES_ERROR", "message": exc.message},
        ) from exc


@router.get("/optionchain")
async def get_option_chain(
    underlying_id: int = Query(gt=0),
    expiry: str | None = Query(default=None),
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    """Return live option chain with IV and Greeks."""
    if not container.auth_service.is_authenticated:
        return {"underlying_id": underlying_id, "expiry": expiry or "", "last_price": None, "strikes": []}
    try:
        chain = await container.broker.get_option_chain(underlying_id, expiry=expiry)
        return chain.model_dump()
    except BrokerError as exc:
        raise HTTPException(
            status_code=exc.status or 400,
            detail={"code": exc.code or "OPTIONCHAIN_ERROR", "message": exc.message},
        ) from exc


@router.get("/watchlist")
async def get_watchlist(
    watchlist_name: str = Query(default="Default"),
    db: AsyncSession = Depends(get_db),
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    """Return saved watchlist items enriched with cached ticks."""
    res = await db.execute(
        select(WatchlistItem)
        .where(WatchlistItem.watchlist_name == watchlist_name)
        .order_by(WatchlistItem.sort_order.asc(), WatchlistItem.id.asc())
    )
    items = list(res.scalars().all())
    ticks = container.marketdata_service.get_all_ticks()
    return {
        "items": [
            {
                "id": it.id,
                "watchlist_name": it.watchlist_name,
                "instrument_id": it.instrument_id,
                "symbol": it.symbol,
                "exchange_segment": it.exchange_segment,
                "tick": ticks[it.instrument_id].model_dump() if it.instrument_id in ticks else None,
            }
            for it in items
        ]
    }


@router.post("/watchlist")
async def add_watchlist_item(
    body: WatchlistAddRequest,
    db: AsyncSession = Depends(get_db),
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    """Add instrument to watchlist and subscribe DEPTH feed for hover depth."""
    existing = await db.execute(
        select(WatchlistItem).where(
            WatchlistItem.watchlist_name == body.watchlist_name,
            WatchlistItem.instrument_id == body.instrument_id,
        )
    )
    item = existing.scalar_one_or_none()
    if item is None:
        item = WatchlistItem(
            watchlist_name=body.watchlist_name,
            instrument_id=body.instrument_id,
            symbol=body.symbol,
            exchange_segment=body.exchange_segment,
        )
        db.add(item)
        await db.commit()
    try:
        await container.marketdata_service.subscribe([body.instrument_id], mode="DEPTH")
    except BrokerError:
        pass
    return {"ok": True, "instrument_id": body.instrument_id}


@router.delete("/watchlist/{instrument_id}")
async def remove_watchlist_item(
    instrument_id: int,
    watchlist_name: str = Query(default="Default"),
    db: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    """Remove instrument from watchlist."""
    await db.execute(
        delete(WatchlistItem).where(
            WatchlistItem.watchlist_name == watchlist_name,
            WatchlistItem.instrument_id == instrument_id,
        )
    )
    await db.commit()
    return {"ok": True}


@router.get("/feed-diagnostics")
async def get_feed_diagnostics(
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    """Return full market-data feed state machine, WS errors, and per-instrument tick timestamps."""
    return container.marketdata_service.get_diagnostics()


@router.post("/reconnect")
async def reconnect_market_feed(
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    """Manually trigger WebSocket feed reconnect, re-subscription, and REST warmup."""
    health = await container.marketdata_service.reconnect()
    return {"ok": bool(health.get("market_feed_connected")), "feed": health}
