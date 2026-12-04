"""Order book, trade book, manual order ticket, and pre-trade margin endpoints."""

from __future__ import annotations

import time
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.api.deps import AppContainer, get_container
from app.broker.base import (
    BrokerError,
    ModifyOrderRequestDTO,
    OrderRequestDTO,
    ProtectiveSpec,
    TickDTO,
)

router = APIRouter(prefix="/api/orders", tags=["orders"])


class PlaceOrderBody(OrderRequestDTO):
    signal_id: str | None = None
    reference_ltp: float = Field(default=0.0, ge=0.0)
    protective: ProtectiveSpec | None = None


class PaperTickSimBody(BaseModel):
    instrument_id: int = 0
    symbol: str = ""
    ltp: float = Field(gt=0.0)


class PaperPartialFillBody(BaseModel):
    order_id: str
    fill_qty: int = Field(gt=0)
    fill_price: float | None = Field(default=None, gt=0.0)


class PaperLifecycleTestBody(BaseModel):
    symbol: str = "RELIANCE"
    exchange_segment: str = "NSE"
    qty: int = Field(default=10, gt=0)
    entry_price: float = Field(default=1000.0, gt=0.0)
    sl_pct: float = Field(default=2.0, gt=0.0)
    target_pct: float = Field(default=4.0, gt=0.0)
    trailing_sl_pct: float = Field(default=1.5, ge=0.0)
    sl_order_type: str = "SL-MKT"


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
        req = OrderRequestDTO.model_validate(
            body.model_dump(exclude={"signal_id", "reference_ltp", "protective"})
        )
        order_ids = await container.order_manager.place_order(
            req,
            signal_id=body.signal_id,
            reference_ltp=body.reference_ltp,
            protective=body.protective,
        )
        return {
            "ok": True,
            "execution_mode": container.auth_service.execution_mode,
            "order_ids": order_ids,
            "brackets": container.protective_manager.list_brackets() if body.protective else [],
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


@router.get("/brackets")
async def list_protective_brackets(
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    """Return tracked broker-side SL/Target OCO brackets."""
    return {"brackets": container.protective_manager.list_brackets()}


@router.post("/brackets/reconcile")
async def reconcile_protective_brackets(
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    """Re-attach resting SL/Target orders from broker book and recover unprotected positions."""
    return await container.protective_manager.reconcile_startup_brackets()


@router.post("/paper/simulate-tick")
async def simulate_paper_tick(
    body: PaperTickSimBody,
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    """PAPER-only helper: inject a synthetic price tick to trigger resting PAPER SL/Target/Trailing SL."""
    if container.auth_service.execution_mode != "PAPER":
        raise HTTPException(
            status_code=400,
            detail={"code": "PAPER_ONLY", "message": "Simulated ticks are restricted to PAPER mode."},
        )
    iid = body.instrument_id
    if iid <= 0 and body.symbol:
        for order in container.paper_broker.get_orders():
            if order.symbol == body.symbol:
                iid = container.paper_broker._instrument_ids.get((order.exchange_segment, order.symbol), 0)
                if iid > 0:
                    break
        if iid <= 0:
            iid, _, _, _ = await container.order_manager._resolve_instrument_detail("NSE", body.symbol)
    tick = TickDTO(instrument_id=iid, last_trade_price=body.ltp, source="paper_sim")
    container.paper_broker.on_tick(tick)
    await container.protective_manager.on_tick(tick)
    await container.protective_manager.drain_pending_tasks()
    return {
        "ok": True,
        "instrument_id": iid,
        "ltp": body.ltp,
        "brackets": container.protective_manager.list_brackets(),
        "orders": [o.model_dump() for o in container.paper_broker.get_orders()[:10]],
    }


@router.post("/paper/simulate-partial-fill")
async def simulate_paper_partial_fill(
    body: PaperPartialFillBody,
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    """PAPER-only helper: simulate a partial fill on an open PAPER entry order."""
    if container.auth_service.execution_mode != "PAPER":
        raise HTTPException(
            status_code=400,
            detail={"code": "PAPER_ONLY", "message": "Simulated partial fills are restricted to PAPER mode."},
        )
    try:
        updated = container.paper_broker.simulate_partial_fill(
            body.order_id, body.fill_qty, body.fill_price
        )
        await container.protective_manager.process_order_update(updated)
        await container.protective_manager.drain_pending_tasks()
        return {
            "ok": True,
            "order": updated.model_dump(),
            "brackets": container.protective_manager.list_brackets(),
        }
    except BrokerError as exc:
        raise HTTPException(
            status_code=exc.status or 400,
            detail={"code": exc.code or "SIM_FILL_ERROR", "message": exc.message},
        ) from exc


@router.post("/paper/test-lifecycle")
async def run_paper_protective_lifecycle_test(
    body: PaperLifecycleTestBody,
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    """PAPER-only zero-risk end-to-end test: partial fill -> SL placed -> trailing SL modify -> target OCO cancels SL."""
    if container.auth_service.execution_mode != "PAPER":
        raise HTTPException(
            status_code=400,
            detail={"code": "PAPER_ONLY", "message": "Lifecycle test simulation is restricted to PAPER mode."},
        )

    steps: list[dict[str, object]] = []
    sym = body.symbol
    seg = body.exchange_segment
    px = body.entry_price
    half_qty = max(1, body.qty // 2)
    rest_qty = body.qty - half_qty

    # Seed resting LMT below market? Place LMT right at entry_price while market starts higher so it opens
    iid, _, _, _ = await container.order_manager._resolve_instrument_detail(seg, sym)
    if iid <= 0:
        iid = abs(hash((seg, sym))) % 900_000 + 100_000
    container.paper_broker._instrument_ids[(seg, sym)] = iid  # type: ignore[arg-type]

    # Seed synthetic PAPER tick cleanly inside MarketDataService & save risk stale toggle
    prev_tick = container.marketdata_service._latest_ticks.get(iid)
    prev_tick_at = container.marketdata_service._last_tick_at_by_id.get(iid)
    prev_block_stale = container.risk_engine.limits.block_on_stale_feed
    container.marketdata_service._latest_ticks[iid] = TickDTO(
        instrument_id=iid,
        exchange_segment=seg,
        last_trade_price=px * 1.01,
        source="paper_sim",
        received_at_ms=int(time.time() * 1000),
    )
    container.marketdata_service._last_tick_at_by_id[iid] = datetime.now(timezone.utc)
    container.risk_engine.limits.block_on_stale_feed = False

    try:
        spec = ProtectiveSpec(
            enabled=True,
            sl_order_type=body.sl_order_type,  # type: ignore[arg-type]
            sl_pct=body.sl_pct,
            target_pct=body.target_pct,
            trailing_sl_pct=body.trailing_sl_pct,
        )
        entry_req = OrderRequestDTO(
            exchange_segment=seg,  # type: ignore[arg-type]
            symbol=sym,
            txn_type="B",
            qty=body.qty,
            order_type="LMT",
            product="I",
            validity="DAY",
            price=px,
        )
        entry_ids = await container.order_manager.place_order(
            entry_req,
            signal_id=f"PAPER-SIM-{uuid.uuid4().hex[:8]}",
            reference_ltp=px * 1.01,
            protective=spec,
        )
    finally:
        container.risk_engine.limits.block_on_stale_feed = prev_block_stale
        if prev_tick is None:
            container.marketdata_service._latest_ticks.pop(iid, None)
        else:
            container.marketdata_service._latest_ticks[iid] = prev_tick
        if prev_tick_at is None:
            container.marketdata_service._last_tick_at_by_id.pop(iid, None)
        else:
            container.marketdata_service._last_tick_at_by_id[iid] = prev_tick_at
    entry_id = entry_ids[0]
    steps.append({"step": "1_entry_placed", "entry_order_id": entry_id, "qty": body.qty, "limit_price": px})

    # Partial fill #1
    o1 = container.paper_broker.simulate_partial_fill(entry_id, half_qty, px)
    await container.protective_manager.process_order_update(o1)
    await container.protective_manager.drain_pending_tasks()
    brk = next(b for b in container.protective_manager.list_brackets() if entry_id in (b.get("sl_order_ids") or []) or b["symbol"] == sym)
    steps.append({
        "step": "2_partial_fill_sl_placed",
        "filled_qty": half_qty,
        "sl_order_ids": brk["sl_order_ids"],
        "sl_protected_qty": brk["sl_protected_qty"],
        "sl_trigger_price": brk["sl_trigger_price"],
        "target_order_ids": brk["target_order_ids"],
    })

    # Final fill -> modifies resting SL & Target to full qty
    if rest_qty > 0:
        o2 = container.paper_broker.simulate_partial_fill(entry_id, rest_qty, px)
        await container.protective_manager.process_order_update(o2)
        await container.protective_manager.drain_pending_tasks()
        brk = next(b for b in container.protective_manager.list_brackets() if b["bracket_id"] == brk["bracket_id"])
        steps.append({
            "step": "3_full_fill_sl_resized",
            "filled_qty": body.qty,
            "sl_protected_qty": brk["sl_protected_qty"],
            "target_protected_qty": brk["target_protected_qty"],
        })

    # Favorable tick -> Trailing SL moves up at broker
    if body.trailing_sl_pct > 0:
        trail_up_px = round(px * (1.0 + (body.target_pct * 0.6) / 100.0), 2)
        t_up = TickDTO(instrument_id=iid, last_trade_price=trail_up_px, source="paper_sim")
        container.paper_broker.on_tick(t_up)
        await container.protective_manager.on_tick(t_up)
        brk = next(b for b in container.protective_manager.list_brackets() if b["bracket_id"] == brk["bracket_id"])
        steps.append({
            "step": "4_trailing_sl_modified",
            "ltp": trail_up_px,
            "new_sl_trigger": brk["sl_trigger_price"],
        })

    # Target hit tick -> Target fills and OCO cancels resting SL automatically!
    tgt_px = float(brk["target_price"]) or round(px * (1.0 + body.target_pct / 100.0), 2)
    t_tgt = TickDTO(instrument_id=iid, last_trade_price=tgt_px + 0.5, source="paper_sim")
    container.paper_broker.on_tick(t_tgt)
    await container.protective_manager.drain_pending_tasks()
    brk = next(b for b in container.protective_manager.list_brackets() if b["bracket_id"] == brk["bracket_id"])
    sl_ord = next((o for o in container.paper_broker.get_orders() if o.order_id in brk["sl_order_ids"]), None)
    steps.append({
        "step": "5_target_filled_oco_cancelled_sl",
        "bracket_status": brk["status"],
        "sl_final_status": sl_ord.status if sl_ord else "Unknown",
    })

    return {"ok": True, "execution_mode": "PAPER", "steps": steps, "bracket": brk}
