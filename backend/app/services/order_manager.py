"""Unified Order Manager: idempotency, risk checks, freeze-qty slicing, timeout recovery."""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from typing import Any, Dict

from sqlalchemy import select

from app.broker.base import (
    BrokerAdapter,
    BrokerError,
    BrokerIpNotAllowedError,
    BrokerMaintenanceError,
    BrokerTimeoutError,
    BrokerValidationError,
    MarginQuoteDTO,
    ModifyOrderRequestDTO,
    OrderDTO,
    OrderRequestDTO,
    ProtectiveSpec,
)
from app.broker.paper_broker import PaperBroker
from app.models.database import get_session_factory
from app.models.tables import AuditLog, OrderRecord
from app.services.auth_service import AuthService
from app.services.event_bus import EventBus
from app.services.instrument_service import InstrumentService
from app.services.marketdata_service import MarketDataService

logger = logging.getLogger(__name__)


def lots_to_quantity(lots: int, lot_size: int) -> int:
    """Convert a positive lot count to total contract quantity."""
    if lots < 1 or int(lots) != lots:
        raise BrokerValidationError("Lots must be a positive integer (>= 1).")
    size = max(1, int(lot_size))
    return int(lots) * size


def validate_order_quantity(
    qty: int,
    lot_size: int,
    *,
    is_fno: bool = False,
    symbol: str = "",
) -> tuple[bool, str | None]:
    """Validate integer order quantity against lot size rules."""
    if qty < 1 or int(qty) != qty:
        return False, "Quantity must be a positive whole number."
    size = max(1, int(lot_size))
    if (is_fno or size > 1) and size > 1 and qty % size != 0:
        label = f" for {symbol}" if symbol else ""
        return False, f"Quantity ({qty}) must be a multiple of lot_size ({size}){label}."
    return True, None


def slice_quantity(qty: int, freeze_quantity: int) -> list[int]:
    """Split an order quantity into freeze-quantity compliant chunks."""
    if qty <= 0:
        return []
    if freeze_quantity <= 0 or qty <= freeze_quantity:
        return [qty]
    slices: list[int] = []
    remaining = qty
    while remaining > 0:
        chunk = min(remaining, freeze_quantity)
        slices.append(chunk)
        remaining -= chunk
    return slices


class OrderManager:
    """Routes orders to PaperBroker (default) or SahiBrokerAdapter (LIVE) with full safety."""

    def __init__(
        self,
        broker: BrokerAdapter,
        paper_broker: PaperBroker,
        auth_service: AuthService,
        instrument_service: InstrumentService,
        marketdata_service: MarketDataService,
        bus: EventBus,
    ) -> None:
        self._broker = broker
        self._paper = paper_broker
        self._auth = auth_service
        self._instruments = instrument_service
        self._md = marketdata_service
        self._bus = bus

        self._seen_signals: set[str] = set()
        self._locks: Dict[tuple[int | None, str], asyncio.Lock] = {}
        self._risk_engine: Any = None
        self._alert_service: Any = None
        self._protective: Any = None

    def attach_risk_and_alerts(self, risk_engine: Any, alert_service: Any) -> None:
        self._risk_engine = risk_engine
        self._alert_service = alert_service

    def attach_protective_manager(self, protective: Any) -> None:
        self._protective = protective

    def _get_lock(self, strategy_id: int | None, symbol: str) -> asyncio.Lock:
        key = (strategy_id, symbol)
        if key not in self._locks:
            self._locks[key] = asyncio.Lock()
        return self._locks[key]

    async def _resolve_instrument_meta(
        self, exchange_segment: str, symbol: str
    ) -> tuple[int, int, int]:
        """Return (instrument_id, freeze_quantity, lot_size) from scrip master DB."""
        iid, freeze_qty, lot_size, _ = await self._resolve_instrument_detail(
            exchange_segment, symbol
        )
        return iid, freeze_qty, lot_size

    async def _resolve_instrument_detail(
        self, exchange_segment: str, symbol: str
    ) -> tuple[int, int, int, str]:
        """Return (instrument_id, freeze_quantity, lot_size, instrument_type) from scrip master DB."""
        iid, freeze_qty, lot_size, inst_type, _ = await self._resolve_instrument_full(
            exchange_segment, symbol
        )
        return iid, freeze_qty, lot_size, inst_type

    async def _resolve_instrument_full(
        self, exchange_segment: str, symbol: str
    ) -> tuple[int, int, int, str, float]:
        """Return (instrument_id, freeze_quantity, lot_size, instrument_type, tick_size) from scrip master DB."""
        factory = get_session_factory()
        async with factory() as session:
            inst = await self._instruments.get_by_symbol(session, symbol, segment=exchange_segment)
            if inst is None:
                return 0, 0, 1, "", 0.05
            tick_sz = float(getattr(inst, "tick_size", 0.05) or 0.05)
            return inst.id, inst.freeze_quantity, max(1, inst.lot_size), (inst.instrument_type or ""), tick_sz

    async def _resolve_paper_ref_price(
        self, iid: int, explicit_price: float
    ) -> float:
        """Resolve rupee price for PAPER margin from explicit order price, tick cache, or read-only REST LTP."""
        if explicit_price > 0:
            return explicit_price
        tick = self._md.get_latest_tick(iid)
        if tick is not None and tick.last_trade_price > 0:
            return tick.last_trade_price
        if iid > 0 and self._auth.is_authenticated:
            try:
                quotes = await self._broker.get_quotes([iid])
                q = quotes.get(iid)
                if q is not None and q.last_trade_price > 0:
                    return q.last_trade_price
            except BrokerError:
                pass
        return 0.0

    async def quote_order_margin(self, req: OrderRequestDTO) -> MarginQuoteDTO:
        # STRICT ISOLATION: In PAPER mode, NEVER call live Sahi funds/margin endpoints
        # even when signed into Sahi for market data.
        if self._auth.execution_mode == "PAPER" or not self._auth.is_authenticated:
            iid, _, _, inst_type = await self._resolve_instrument_detail(
                req.exchange_segment, req.symbol
            )
            ref_price = await self._resolve_paper_ref_price(iid, req.price)
            return self._paper.quote_margin(req, ref_price, instrument_type=inst_type)

        try:
            quote = await self._broker.get_order_margin(req)
            if quote.qty == 0:
                quote.qty = req.qty
            if quote.price_used == 0.0 and req.price > 0:
                quote.price_used = req.price
            if quote.total_required == 0.0:
                quote.total_required = quote.required_margin
            quote.account_mode = "LIVE"
            return quote
        except BrokerMaintenanceError:
            self._bus.emit_log(
                "WARNING",
                "MAINTENANCE",
                "Margin endpoint unavailable during Sahi 04:45-07:00 IST maintenance.",
            )
            raise

    async def quote_basket_margin(self, legs: list[OrderRequestDTO]) -> MarginQuoteDTO:
        if self._auth.execution_mode == "LIVE" and self._auth.is_authenticated:
            quote = await self._broker.get_basket_margin(legs)
            quote.account_mode = "LIVE"
            return quote

        total_req = 0.0
        total_charges = 0.0
        total_qty = 0
        avail = self._paper.get_funds().intraday_and_fno_selling
        for leg in legs:
            iid, _, _, inst_type = await self._resolve_instrument_detail(
                leg.exchange_segment, leg.symbol
            )
            ref_price = await self._resolve_paper_ref_price(iid, leg.price)
            q = self._paper.quote_margin(leg, ref_price, instrument_type=inst_type)
            total_req += q.required_margin
            total_charges += q.charges
            total_qty += leg.qty
        total_req = round(total_req, 2)
        return MarginQuoteDTO(
            required_margin=total_req,
            available_margin=avail,
            affordable=avail >= total_req,
            qty=total_qty,
            charges=round(total_charges, 2),
            total_required=total_req,
            account_mode="PAPER",
            is_estimated=any(l.exchange_segment in ("NFO", "BFO") for l in legs),
            margin_note="PAPER simulated basket margin + est. charges",
        )

    async def place_order(
        self,
        req: OrderRequestDTO,
        *,
        signal_id: str | None = None,
        strategy_id: int | None = None,
        reference_ltp: float = 0.0,
        is_exit: bool = False,
        protective: ProtectiveSpec | None = None,
    ) -> list[str]:
        """Validate (including backend risk checks), deduplicate, slice, and submit order(s)."""
        sig = signal_id or f"MAN-{uuid.uuid4().hex[:12]}"
        lock = self._get_lock(strategy_id, req.symbol)

        async with lock:
            if sig in self._seen_signals:
                raise BrokerValidationError(f"Duplicate signal_id ignored: {sig}")

            factory = get_session_factory()
            async with factory() as session:
                existing = await session.execute(
                    select(OrderRecord.order_id).where(OrderRecord.signal_id == sig).limit(1)
                )
                if existing.scalar_one_or_none() is not None:
                    raise BrokerValidationError(f"Signal {sig} already executed.")

            iid, freeze_qty, lot_size, inst_type, tick_size = await self._resolve_instrument_full(
                req.exchange_segment, req.symbol
            )
            ok_qty, qty_err = validate_order_quantity(
                req.qty,
                lot_size,
                is_fno=req.exchange_segment in ("NFO", "BFO"),
                symbol=req.symbol,
            )
            if not ok_qty:
                raise BrokerValidationError(qty_err or f"Invalid quantity {req.qty} for {req.symbol}.")

            instrument_tick_fresh: bool | None = None
            feed_reason: str | None = None
            if (
                isinstance(self._md, MarketDataService)
                and self._risk_engine is not None
                and getattr(self._risk_engine.limits, "block_on_stale_feed", False)
                and not is_exit
            ):
                instrument_tick_fresh, fallback_tick, feed_reason = (
                    await self._md.ensure_fresh_quote(iid)
                )
                tick = fallback_tick or self._md.get_latest_tick(iid)
            else:
                tick = self._md.get_latest_tick(iid)
            ltp = tick.last_trade_price if tick and tick.last_trade_price > 0 else reference_ltp

            # Backend Risk Engine check (never bypassed)
            if self._risk_engine is not None:
                positions = self._paper.get_positions() if self._auth.execution_mode == "PAPER" else []
                day_pnl = sum(p.realised_pnl + p.unrealised_pnl for p in positions)
                open_cnt = sum(1 for p in positions if p.net_qty != 0)
                cur_qty = next((p.net_qty for p in positions if p.symbol == req.symbol), 0)
                self._risk_engine.validate_order(
                    req,
                    ltp=ltp,
                    strategy_id=strategy_id,
                    day_pnl=day_pnl,
                    open_positions_count=open_cnt,
                    current_symbol_qty=cur_qty,
                    is_exit=is_exit,
                    instrument_id=iid,
                    instrument_tick_fresh=instrument_tick_fresh,
                    feed_reason=feed_reason,
                )

            # Pre-order PAPER margin validation using ONLY local PaperBroker funds & estimate
            if self._auth.execution_mode == "PAPER" and not is_exit:
                paper_quote = self._paper.quote_margin(
                    req, ltp, instrument_type=inst_type
                )
                if paper_quote.required_margin > 0 and not paper_quote.affordable:
                    raise BrokerValidationError(
                        f"Insufficient PAPER funds: required ₹{paper_quote.required_margin:,.2f} exceeds available ₹{paper_quote.available_margin:,.2f}.",
                        status=400,
                        code="INSUFFICIENT_PAPER_FUNDS",
                    )

            slices = slice_quantity(req.qty, freeze_qty)
            if len(slices) > 1:
                self._bus.emit_log(
                    "INFO",
                    "ORDER_SLICER",
                    f"Sliced {req.symbol} qty {req.qty} into {len(slices)} freeze-compliant orders ({slices}).",
                )

            self._seen_signals.add(sig)
            placed_ids: list[str] = []

            for idx, slice_qty in enumerate(slices):
                slice_req = req.model_copy(update={"qty": slice_qty})
                if self._auth.execution_mode == "PAPER":
                    order = self._paper.place_order(slice_req, instrument_id=iid, ltp=ltp)
                    placed_ids.append(order.order_id)
                    await self._persist_order(
                        order,
                        signal_id=sig if idx == 0 else f"{sig}-{idx}",
                        strategy_id=strategy_id,
                        mode="PAPER",
                    )
                else:
                    ids = await self._submit_live_with_recovery(slice_req)
                    placed_ids.extend(ids)
                    await self._audit(
                        "WARNING",
                        "LIVE_ORDER",
                        f"Placed LIVE {slice_req.txn_type} {slice_qty} {slice_req.symbol} ({slice_req.order_type}) -> {ids}",
                        {"signal_id": sig, "strategy_id": strategy_id, "order_ids": ids},
                    )
                    if self._alert_service is not None:
                        await self._alert_service.send_alert(
                            "LIVE_ORDER",
                            f"{slice_req.txn_type} {slice_qty} {slice_req.symbol} ({slice_req.order_type}) -> {ids}",
                        )

            if self._protective is not None and not is_exit and placed_ids:
                eff_spec = protective
                if eff_spec is None and self._auth.execution_mode == "LIVE":
                    eff_spec = ProtectiveSpec(sl_order_type="SL-MKT", sl_pct=10.0)
                if eff_spec is not None and eff_spec.enabled:
                    is_opt = inst_type.upper() in ("CE", "PE") or (
                        req.exchange_segment in ("NFO", "BFO")
                        and ("CE" in req.symbol or "PE" in req.symbol)
                    )
                    await self._protective.register_entry_orders(
                        req=req,
                        entry_order_ids=placed_ids,
                        spec=eff_spec,
                        instrument_id=iid,
                        tick_size=tick_size,
                        freeze_quantity=freeze_qty,
                        is_option=is_opt,
                        strategy_id=strategy_id,
                        reference_ltp=ltp,
                    )
            return placed_ids

    async def _submit_live_with_recovery(self, req: OrderRequestDTO) -> list[str]:
        sent_at_ms = int(time.time() * 1000)
        try:
            order_ids = await self._broker.place_order(req)
            self._auth.clear_ip_error()
            return order_ids
        except BrokerIpNotAllowedError as exc:
            self._auth.record_ip_error(
                f"Static IP not registered for LIVE orders: {exc.message}"
            )
            raise
        except BrokerTimeoutError:
            self._bus.emit_log(
                "WARNING",
                "ORDER_RECOVERY",
                f"Timeout placing {req.symbol}; checking Sahi order book for match...",
            )
            await asyncio.sleep(1.0)
            orders = await self._broker.get_orders()
            matches = [
                o.order_id
                for o in orders
                if o.symbol == req.symbol
                and o.exchange_segment == req.exchange_segment
                and o.txn_type == req.txn_type
                and o.qty == req.qty
                and o.created_at >= sent_at_ms - 5000
            ]
            if matches:
                self._bus.emit_log(
                    "INFO",
                    "ORDER_RECOVERY",
                    f"Recovered timed-out order on Sahi book: {matches}",
                )
                return matches
            raise

    async def modify_order(self, order_id: str, req: ModifyOrderRequestDTO) -> str:
        if self._auth.execution_mode == "PAPER" or order_id.startswith("PAPER-"):
            order = self._paper.modify_order(order_id, req)
            return order.order_id
        try:
            return await self._broker.modify_order(order_id, req)
        except BrokerIpNotAllowedError as exc:
            self._auth.record_ip_error(f"Static IP required to modify orders: {exc.message}")
            raise

    async def cancel_order(self, order_id: str) -> None:
        if self._auth.execution_mode == "PAPER" or order_id.startswith("PAPER-"):
            self._paper.cancel_order(order_id)
            return
        try:
            await self._broker.cancel_order(order_id)
        except BrokerIpNotAllowedError as exc:
            self._auth.record_ip_error(f"Static IP required to cancel orders: {exc.message}")
            raise

    async def _persist_order(
        self,
        order: OrderDTO,
        *,
        signal_id: str | None,
        strategy_id: int | None,
        mode: str,
    ) -> None:
        factory = get_session_factory()
        async with factory() as session:
            rec = OrderRecord(
                order_id=order.order_id,
                exchange_order_id=order.exchange_order_id,
                signal_id=signal_id,
                strategy_id=strategy_id,
                execution_mode=mode,
                exchange_segment=order.exchange_segment,
                symbol=order.symbol,
                txn_type=order.txn_type,
                order_type=order.order_type,
                product=order.product,
                validity=order.validity,
                qty=order.qty,
                filled_qty=order.filled_qty,
                disclosed_qty=order.disclosed_qty,
                price=order.price,
                trigger_price=order.trigger_price,
                avg_price=order.avg_price,
                status=order.status,
                rejection_reason=order.rejection_reason,
                created_at_ms=order.created_at,
                placed_at_ms=order.placed_at,
                last_modified_at_ms=order.last_modified_at,
            )
            session.add(rec)
            await session.commit()

    async def _audit(self, level: str, category: str, message: str, details: dict) -> None:
        self._bus.emit_log(level, category, message, details)
        factory = get_session_factory()
        async with factory() as session:
            session.add(
                AuditLog(
                    level=level,
                    category=category,
                    execution_mode=self._auth.execution_mode,
                    message=message,
                    details_json=json.dumps(details),
                )
            )
            await session.commit()
