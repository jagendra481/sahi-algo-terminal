"""Portfolio positions, holdings, and square-off endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.api.deps import AppContainer, get_container
from app.broker.base import BrokerError

router = APIRouter(prefix="/api/portfolio", tags=["portfolio"])


class SquareOffRequest(BaseModel):
    exchange_segment: str
    symbol: str
    product: str
    net_qty: int


class SquareOffAllRequest(BaseModel):
    confirm: bool = False


@router.get("/positions")
async def get_positions(container: AppContainer = Depends(get_container)) -> dict[str, object]:
    try:
        positions = await container.portfolio_service.get_positions()
        return {"positions": [p.model_dump() for p in positions]}
    except BrokerError as exc:
        raise HTTPException(
            status_code=exc.status or 400,
            detail={"code": exc.code or "POSITIONS_ERROR", "message": exc.message},
        ) from exc


@router.get("/holdings")
async def get_holdings(container: AppContainer = Depends(get_container)) -> dict[str, object]:
    try:
        holdings = await container.portfolio_service.get_holdings()
        return {"holdings": [h.model_dump() for h in holdings]}
    except BrokerError as exc:
        raise HTTPException(
            status_code=exc.status or 400,
            detail={"code": exc.code or "HOLDINGS_ERROR", "message": exc.message},
        ) from exc


@router.post("/square-off")
async def square_off_one(
    body: SquareOffRequest,
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    try:
        order_ids = await container.portfolio_service.square_off_position(
            exchange_segment=body.exchange_segment,
            symbol=body.symbol,
            product=body.product,
            net_qty=body.net_qty,
        )
        return {"ok": True, "order_ids": order_ids}
    except BrokerError as exc:
        raise HTTPException(
            status_code=exc.status or 400,
            detail={"code": exc.code or "SQUARE_OFF_ERROR", "message": exc.message, "hint": exc.hint},
        ) from exc


@router.post("/square-off-all")
async def square_off_all(
    body: SquareOffAllRequest,
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    if not body.confirm:
        raise HTTPException(
            status_code=400,
            detail={"code": "CONFIRMATION_REQUIRED", "message": "Square-off ALL requires confirm=true."},
        )
    try:
        positions = await container.portfolio_service.get_positions()
        results: list[dict[str, object]] = []
        for pos in positions:
            if pos.net_qty != 0:
                oids = await container.portfolio_service.square_off_position(
                    exchange_segment=pos.exchange_segment,
                    symbol=pos.symbol,
                    product=pos.product,
                    net_qty=pos.net_qty,
                )
                results.append({"symbol": pos.symbol, "order_ids": oids})
        return {"ok": True, "squared_off": results}
    except BrokerError as exc:
        raise HTTPException(
            status_code=exc.status or 400,
            detail={"code": exc.code or "SQUARE_OFF_ALL_ERROR", "message": exc.message, "hint": exc.hint},
        ) from exc


@router.post("/reconcile")
async def reconcile_now(container: AppContainer = Depends(get_container)) -> dict[str, object]:
    """Reconcile broker positions and order book immediately."""
    return await container.reconciliation_service.reconcile_now()
