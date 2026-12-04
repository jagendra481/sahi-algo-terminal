"""Options Analytics API endpoints (Chain, Expiries, Contract Bundles, Structure, Payoff & Basket)."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import AppContainer, get_container
from app.broker.base import BrokerError
from app.models.database import get_db
from app.services.candle_service import Timeframe

router = APIRouter(prefix="/api/options", tags=["options"])


class OptionConfigBody(BaseModel):
    risk_free_rate: float | None = Field(default=None, ge=0.0, le=0.25)
    dividend_yield: float | None = Field(default=None, ge=0.0, le=0.20)


class SubscribeWindowBody(BaseModel):
    instrument_ids: list[int]
    mode: Literal["LTP", "QUOTE", "DEPTH"] = "DEPTH"


class PayoffLegInput(BaseModel):
    txn_type: Literal["B", "S"]
    option_type: Literal["CE", "PE", "FUT", "EQ"] = "CE"
    strike: float = Field(ge=0.0)
    premium: float = Field(ge=0.0)
    qty: int = Field(gt=0)
    iv: float | None = Field(default=None, ge=0.1, le=500.0)
    expiry_date: str = ""


class PayoffRequestBody(BaseModel):
    legs: list[PayoffLegInput]
    spot: float = Field(ge=0.0)
    days_offset: float = Field(default=0.0, ge=0.0, le=365.0)
    spot_range_pct: float = Field(default=0.12, ge=0.02, le=0.50)


class BasketLegInput(BaseModel):
    exchange_segment: Literal["NSE", "NFO", "BSE", "BFO"] = "NFO"
    symbol: str
    txn_type: Literal["B", "S"]
    qty: int = Field(gt=0)
    order_type: Literal["MKT", "LMT", "SL-LMT", "SL-MKT"] = "MKT"
    product: Literal["C", "I", "M", "F"] = "M"
    price: float = Field(default=0.0, ge=0.0)
    reference_ltp: float = Field(default=0.0, ge=0.0)
    strike: float = Field(default=0.0, ge=0.0)


class BasketMarginRequestBody(BaseModel):
    legs: list[BasketLegInput] = Field(min_length=1, max_length=20)


class BasketOrderRequestBody(BaseModel):
    legs: list[BasketLegInput] = Field(min_length=1, max_length=20)
    confirm_live: bool = False


@router.get("/underlyings")
async def list_option_underlyings(
    q: str = Query(default="", max_length=32),
    limit: int = Query(default=40, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    return await container.options_service.list_underlyings(db, query=q, limit=limit)


@router.get("/expiries")
async def list_option_expiries(
    underlying_id: int = Query(default=0, ge=0),
    underlying_symbol: str = Query(default="NIFTY"),
    db: AsyncSession = Depends(get_db),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    return await container.options_service.get_expiries(
        db, underlying_id=underlying_id, underlying_symbol=underlying_symbol
    )


@router.get("/chain")
async def get_enriched_option_chain(
    underlying_id: int = Query(default=0, ge=0),
    underlying_symbol: str = Query(default="NIFTY"),
    expiry: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    return await container.options_service.get_option_chain(
        db,
        underlying_id=underlying_id,
        underlying_symbol=underlying_symbol,
        expiry=expiry,
    )


@router.get("/structure")
async def get_option_structure(
    underlying_id: int = Query(default=0, ge=0),
    underlying_symbol: str = Query(default="NIFTY"),
    expiry: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    return await container.options_service.get_structure_analytics(
        db,
        underlying_id=underlying_id,
        underlying_symbol=underlying_symbol,
        expiry=expiry,
    )


@router.get("/config")
async def get_options_config(container: AppContainer = Depends(get_container)) -> dict[str, float]:
    return container.options_service.get_config()


@router.put("/config")
async def update_options_config(
    body: OptionConfigBody,
    container: AppContainer = Depends(get_container),
) -> dict[str, float]:
    return container.options_service.update_config(
        risk_free_rate=body.risk_free_rate,
        dividend_yield=body.dividend_yield,
    )


@router.post("/subscribe-window")
async def subscribe_options_window(
    body: SubscribeWindowBody,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    return await container.options_service.subscribe_window(body.instrument_ids, mode=body.mode)


@router.post("/unsubscribe")
async def unsubscribe_options_window(
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    return await container.options_service.unsubscribe_all()


@router.post("/payoff")
async def calculate_strategy_payoff(
    body: PayoffRequestBody,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    return container.options_service.calculate_payoff(
        legs=[l.model_dump() for l in body.legs],
        spot=body.spot,
        days_offset=body.days_offset,
        spot_range_pct=body.spot_range_pct,
    )


@router.post("/basket/margin")
async def quote_option_basket_margin(
    body: BasketMarginRequestBody,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    return await container.options_service.quote_basket_margin(
        [l.model_dump() for l in body.legs]
    )


@router.post("/basket/order")
async def place_option_basket(
    body: BasketOrderRequestBody,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    try:
        return await container.options_service.place_basket_orders(
            legs=[l.model_dump() for l in body.legs],
            confirm_live=body.confirm_live,
        )
    except BrokerError as exc:
        raise HTTPException(
            status_code=exc.status or 400,
            detail={"code": exc.code or "BASKET_ORDER_ERROR", "message": exc.message, "hint": exc.hint},
        ) from exc


@router.get("/candles-bundle")
async def get_option_candles_bundle(
    spot_id: int = Query(default=0, ge=0),
    ce_id: int = Query(default=0, ge=0),
    pe_id: int = Query(default=0, ge=0),
    timeframe: Timeframe = Query(default="5m"),
    days: int = Query(default=3, ge=1, le=30),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    """Fetch aligned Spot, CE, PE candles plus combined straddle/strangle premium OHLCV."""
    spot_candles = (
        await container.candle_service.get_candles(spot_id, timeframe, days=days, oi=False)
        if spot_id > 0
        else []
    )
    ce_candles = (
        await container.candle_service.get_candles(ce_id, timeframe, days=days, oi=True)
        if ce_id > 0
        else []
    )
    pe_candles = (
        await container.candle_service.get_candles(pe_id, timeframe, days=days, oi=True)
        if pe_id > 0
        else []
    )

    ce_by_ts = {c.timestamp: c for c in ce_candles}
    pe_by_ts = {c.timestamp: c for c in pe_candles}
    common_ts = sorted(set(ce_by_ts.keys()) & set(pe_by_ts.keys()))
    combined = [
        {
            "timestamp": ts,
            "open": round(ce_by_ts[ts].open + pe_by_ts[ts].open, 2),
            "high": round(ce_by_ts[ts].high + pe_by_ts[ts].high, 2),
            "low": round(ce_by_ts[ts].low + pe_by_ts[ts].low, 2),
            "close": round(ce_by_ts[ts].close + pe_by_ts[ts].close, 2),
            "volume": ce_by_ts[ts].volume + pe_by_ts[ts].volume,
            "open_interest": ce_by_ts[ts].open_interest + pe_by_ts[ts].open_interest,
        }
        for ts in common_ts
    ]

    return {
        "timeframe": timeframe,
        "spot_candles": [c.model_dump() for c in spot_candles],
        "ce_candles": [c.model_dump() for c in ce_candles],
        "pe_candles": [c.model_dump() for c in pe_candles],
        "combined_candles": combined,
    }
