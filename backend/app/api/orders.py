"""Order book, trade book, manual order ticket, and pre-trade margin endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.api.deps import AppContainer, get_container
from app.broker.base import (
    BrokerError,
    ModifyOrderRequestDTO,
    OrderRequestDTO,
)

router = APIRouter(prefix="/api/orders", tags=["orders"])


class PlaceOrderBody(OrderRequestDTO):
    signal_id: str | None = None
    reference_ltp: float = Field(default=0.0, ge=0.0)


class BasketMarginBody(BaseModel):
    legs: list[OrderRequestDTO] = Field(min_length=1, max_length=10)


@router.get("")
async def list_orders(
    refresh: bool = Query(default=False),
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    """Return today's reconciled order book."""
    try:
        if refresh and container.auth_service.is_authenticated:
            orders = await container.portfolio_service.sync_orders()
        else:
            orders = container.portfolio_service.get_cached_orders()
        return {"orders": [o.model_dump() for o in orders]}
    except BrokerError as exc:
        raise HTTPException(
            status_code=exc.status or 400,
            detail={"code": exc.code or "ORDER_BOOK_ERROR", "message": exc.message},
        ) from exc


@router.post("")
async def place_order(
    body: PlaceOrderBody,
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    """Place a manual order (routed to PaperBroker in PAPER mode or Sahi in LIVE mode)."""
    try:
        req = OrderRequestDTO.model_validate(body.model_dump(exclude={"signal_id", "reference_ltp"}))
        order_ids = await container.order_manager.place_order(
            req,
            signal_id=body.signal_id,
            reference_ltp=body.reference_ltp,
        )
        return {
            "ok": True,
            "execution_mode": container.auth_service.execution_mode,
            "order_ids": order_ids,
        }
    except BrokerError as exc:
        raise HTTPException(
            status_code=exc.status or 400,
            detail={"code": exc.code or "ORDER_ERROR", "message": exc.message, "hint": exc.hint},
        ) from exc


@router.put("/{order_id}")
async def modify_order(
    order_id: str,
    body: ModifyOrderRequestDTO,
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    """Modify an open order."""
    try:
        modified_id = await container.order_manager.modify_order(order_id, body)
        return {"ok": True, "order_id": modified_id}
    except BrokerError as exc:
        raise HTTPException(
            status_code=exc.status or 400,
            detail={"code": exc.code or "MODIFY_ERROR", "message": exc.message, "hint": exc.hint},
        ) from exc


@router.delete("/{order_id}")
async def cancel_order(
    order_id: str,
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    """Cancel an open order."""
    try:
        await container.order_manager.cancel_order(order_id)
        return {"ok": True, "order_id": order_id}
    except BrokerError as exc:
        raise HTTPException(
            status_code=exc.status or 400,
            detail={"code": exc.code or "CANCEL_ERROR", "message": exc.message, "hint": exc.hint},
        ) from exc


@router.post("/margin")
async def quote_order_margin(
    body: OrderRequestDTO,
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    """Quote required and available margin before placing an order."""
    try:
        quote = await container.order_manager.quote_order_margin(body)
        return quote.model_dump()
    except BrokerError as exc:
        raise HTTPException(
            status_code=exc.status or 400,
            detail={"code": exc.code or "MARGIN_ERROR", "message": exc.message, "hint": exc.hint},
        ) from exc


@router.post("/basket-margin")
async def quote_basket_margin(
    body: BasketMarginBody,
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    """Quote netted margin for up to 10 legs."""
    try:
        quote = await container.order_manager.quote_basket_margin(body.legs)
        return quote.model_dump()
    except BrokerError as exc:
        raise HTTPException(
            status_code=exc.status or 400,
            detail={"code": exc.code or "BASKET_MARGIN_ERROR", "message": exc.message, "hint": exc.hint},
        ) from exc


@router.get("/{order_id}/trades")
async def list_trades_for_order(
    order_id: str,
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    """Return individual fills for an order."""
    if order_id.startswith("PAPER-"):
        trades = container.paper_broker.get_trades_for_order(order_id)
        return {"trades": [t.model_dump() for t in trades]}
    if not container.auth_service.is_authenticated:
        return {"trades": []}
    try:
        trades = await container.broker.get_trades_for_order(order_id)
        return {"trades": [t.model_dump() for t in trades]}
    except BrokerError as exc:
        raise HTTPException(
            status_code=exc.status or 400,
            detail={"code": exc.code or "TRADE_BOOK_ERROR", "message": exc.message},
        ) from exc
