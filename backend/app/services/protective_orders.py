"""Broker-side protective SL, Target, Virtual OCO, Trailing SL, and Restart Reconciliation."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP, ROUND_UP
from typing import Any

from sqlalchemy import select

from app.broker.base import (
    BrokerAdapter,
    BrokerError,
    BrokerInvalidOrderStateError,
    BrokerOrderNotFoundError,
    ExchangeSegment,
    ModifyOrderRequestDTO,
    OrderDTO,
    OrderRequestDTO,
    OrderType,
    ProductType,
    ProtectiveSpec,
    TickDTO,
)
from app.broker.paper_broker import PaperBroker
from app.models.database import get_session_factory
from app.models.tables import ProtectiveBracket
from app.services.alert_service import AlertService
from app.services.auth_service import AuthService
from app.services.event_bus import EventBus
from app.services.instrument_service import InstrumentService
from app.services.marketdata_service import MarketDataService

logger = logging.getLogger(__name__)


def snap_to_tick(price: float, tick_size: float = 0.05, *, direction: str = "nearest") -> float:
    """Snap a rupee price cleanly to an exact multiple of tick_size."""
    step = Decimal(str(tick_size if tick_size and tick_size > 0 else 0.05))
    val = Decimal(str(max(price, float(step))))
    ratio = val / step
    if direction == "down":
        units = ratio.to_integral_value(rounding=ROUND_DOWN)
    elif direction == "up":
        units = ratio.to_integral_value(rounding=ROUND_UP)
    else:
        units = ratio.to_integral_value(rounding=ROUND_HALF_UP)
    snapped = max(step, units * step)
    return float(snapped.quantize(Decimal("0.0001")).normalize())


def compute_sl_prices(
    *,
    entry_side: str,
    entry_price: float,
    current_ltp: float,
    tick_size: float,
    sl_order_type: str = "SL-MKT",
    sl_trigger_price: float = 0.0,
    sl_limit_price: float = 0.0,
    sl_pct: float = 0.0,
    sl_pts: float = 0.0,
    sl_limit_buffer_pct: float = 2.0,
    default_sl_pct: float = 10.0,
    attempt: int = 0,
) -> tuple[float, float]:
    """Compute exchange-valid (trigger_price, limit_price) obeying Sahi & SEBI rules."""
    tick = tick_size if tick_size and tick_size > 0 else 0.05
    ref_entry = entry_price if entry_price > 0 else (current_ltp if current_ltp > 0 else 100.0)
    ref_ltp = current_ltp if current_ltp > 0 else ref_entry
    is_long = entry_side == "B"

    if sl_trigger_price > 0:
        raw_trigger = sl_trigger_price
    elif sl_pts > 0:
        raw_trigger = ref_entry - sl_pts if is_long else ref_entry + sl_pts
    else:
        pct = sl_pct if sl_pct > 0 else default_sl_pct
        raw_trigger = ref_entry * (1.0 - pct / 100.0) if is_long else ref_entry * (1.0 + pct / 100.0)

    # On retry attempts widen buffer slightly in case market ticked close to trigger
    extra_ticks = attempt * 2
    if is_long:
        max_valid_trigger = max(tick, ref_ltp - (1 + extra_ticks) * tick)
        trigger = snap_to_tick(min(raw_trigger, max_valid_trigger), tick, direction="down")
    else:
        min_valid_trigger = ref_ltp + (1 + extra_ticks) * tick
        trigger = snap_to_tick(max(raw_trigger, min_valid_trigger), tick, direction="up")

    if sl_order_type == "SL-MKT":
        return trigger, 0.0

    # SL-LMT: protective limit price must be <= trigger (SELL) or >= trigger (BUY)
    eff_buf_pct = sl_limit_buffer_pct * (1.0 + 0.5 * attempt)
    buf = max(tick * (2 + attempt * 2), trigger * (eff_buf_pct / 100.0))
    if sl_limit_price > 0 and attempt == 0:
        if is_long:
            limit_px = snap_to_tick(min(sl_limit_price, trigger), tick, direction="down")
        else:
            limit_px = snap_to_tick(max(sl_limit_price, trigger), tick, direction="up")
    else:
        if is_long:
            limit_px = snap_to_tick(max(tick, trigger - buf), tick, direction="down")
        else:
            limit_px = snap_to_tick(trigger + buf, tick, direction="up")
    return trigger, limit_px


def compute_target_price(
    *,
    entry_side: str,
    entry_price: float,
    tick_size: float,
    target_price: float = 0.0,
    target_pct: float = 0.0,
    target_pts: float = 0.0,
) -> float:
    """Compute tick-snapped resting LMT target price, or 0.0 if no target configured."""
    tick = tick_size if tick_size and tick_size > 0 else 0.05
    if target_price > 0:
        return snap_to_tick(round(target_price, 4), tick, direction="nearest")
    if target_pts > 0:
        raw = entry_price + target_pts if entry_side == "B" else max(tick, entry_price - target_pts)
        return snap_to_tick(round(raw, 4), tick, direction="nearest")
    if target_pct > 0:
        raw = (
            entry_price * (1.0 + target_pct / 100.0)
            if entry_side == "B"
            else max(tick, entry_price * (1.0 - target_pct / 100.0))
        )
        return snap_to_tick(round(raw, 4), tick, direction="nearest")
    return 0.0


def slice_qty(qty: int, freeze_quantity: int) -> list[int]:
    if qty <= 0:
        return []
    if freeze_quantity <= 0 or qty <= freeze_quantity:
        return [qty]
    out: list[int] = []
    rem = qty
    while rem > 0:
        chunk = min(rem, freeze_quantity)
        out.append(chunk)
        rem -= chunk
    return out


@dataclass
class BracketState:
    bracket_id: str
    execution_mode: str
    symbol: str
    exchange_segment: ExchangeSegment
    instrument_id: int
    product: ProductType
    entry_side: str
    entry_order_ids: list[str]
    strategy_id: int | None
    tick_size: float
    freeze_quantity: int
    entry_target_qty: int
    entry_filled_qty: int
    entry_avg_price: float
    sl_order_type: OrderType
    sl_trigger_price: float
    sl_limit_price: float
    sl_pct: float
    sl_pts: float
    sl_limit_buffer_pct: float
    default_live_sl_pct: float
    target_price: float
    target_pct: float
    target_pts: float
    trailing_sl_pct: float
    trailing_sl_pts: float
    peak_price: float
    trough_price: float
    sl_order_ids: list[str] = field(default_factory=list)
    sl_protected_qty: int = 0
    active_sl_trigger: float = 0.0
    active_sl_limit: float = 0.0
    active_sl_type: OrderType = "SL-MKT"
    target_order_ids: list[str] = field(default_factory=list)
    target_protected_qty: int = 0
    squareoff_order_ids: list[str] = field(default_factory=list)
    status: str = "ENTRY_PENDING"
    last_error: str | None = None
    entry_fills_by_id: dict[str, tuple[int, float]] = field(default_factory=dict)
    is_option: bool = False


class ProtectiveOrderManager:
    """Orchestrates automatic broker-side SL, Target, Virtual OCO, Trailing SL & Restart Recovery."""

    def __init__(
        self,
        broker: BrokerAdapter,
        paper_broker: PaperBroker,
        auth_service: AuthService,
        instrument_service: InstrumentService,
        marketdata_service: MarketDataService,
        alert_service: AlertService,
        bus: EventBus,
    ) -> None:
        self._broker = broker
        self._paper = paper_broker
        self._auth = auth_service
        self._instruments = instrument_service
        self._md = marketdata_service
        self._alerts = alert_service
        self._bus = bus

        self._brackets: dict[str, BracketState] = {}
        self._order_to_bracket: dict[str, tuple[str, str]] = {}  # order_id -> (bracket_id, ENTRY|SL|TARGET|SQOFF)
        self._locks: dict[str, asyncio.Lock] = {}
        self._pending_tasks: set[asyncio.Task[Any]] = set()
        self._portfolio_provider: Any = None
        self._strategy_sync_cb: Any = None

        self._md.register_order_listener(on_order=self._on_order_event_sync)
        self._bus.register_listener("order_update", self._on_bus_order_dict)

    def attach_callbacks(self, *, portfolio_service: Any = None, strategy_sync_cb: Any = None) -> None:
        self._portfolio_provider = portfolio_service
        self._strategy_sync_cb = strategy_sync_cb

    def _get_lock(self, bracket_id: str) -> asyncio.Lock:
        lock = self._locks.get(bracket_id)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[bracket_id] = lock
        return lock

    def _on_bus_order_dict(self, payload: dict[str, Any]) -> None:
        try:
            dto = OrderDTO.model_validate(payload)
        except Exception:
            return
        self._on_order_event_sync(dto)

    def _on_order_event_sync(self, order: OrderDTO) -> None:
        if order.order_id not in self._order_to_bracket:
            return
        try:
            loop = asyncio.get_running_loop()
            task = loop.create_task(self.process_order_update(order))
            self._pending_tasks.add(task)
            task.add_done_callback(self._pending_tasks.discard)
        except RuntimeError:
            pass

    async def drain_pending_tasks(self) -> None:
        """Await any background order/tick protection tasks (handy for deterministic tests)."""
        while self._pending_tasks:
            batch = list(self._pending_tasks)
            await asyncio.gather(*batch, return_exceptions=True)

    async def register_entry_orders(
        self,
        *,
        req: OrderRequestDTO,
        entry_order_ids: list[str],
        spec: ProtectiveSpec,
        instrument_id: int,
        tick_size: float = 0.05,
        freeze_quantity: int = 0,
        is_option: bool = False,
        strategy_id: int | None = None,
        reference_ltp: float = 0.0,
    ) -> BracketState:
        """Register an entry order (possibly sliced) for automatic SL/Target/Trailing protection."""
        bracket_id = f"BRK-{uuid.uuid4().hex[:10].upper()}"
        mode = self._auth.execution_mode
        sl_type: OrderType = spec.sl_order_type
        if is_option and sl_type == "SL-LMT" and spec.sl_limit_buffer_pct < 2.0:
            eff_buf = 3.0
        else:
            eff_buf = spec.sl_limit_buffer_pct

        ref_px = reference_ltp or req.price
        st = BracketState(
            bracket_id=bracket_id,
            execution_mode=mode,
            symbol=req.symbol,
            exchange_segment=req.exchange_segment,
            instrument_id=instrument_id,
            product=req.product,
            entry_side=req.txn_type,
            entry_order_ids=list(entry_order_ids),
            strategy_id=strategy_id,
            tick_size=tick_size if tick_size > 0 else 0.05,
            freeze_quantity=max(0, int(freeze_quantity)),
            entry_target_qty=req.qty,
            entry_filled_qty=0,
            entry_avg_price=ref_px,
            sl_order_type=sl_type,
            sl_trigger_price=spec.sl_trigger_price,
            sl_limit_price=spec.sl_limit_price,
            sl_pct=spec.sl_pct,
            sl_pts=spec.sl_pts,
            sl_limit_buffer_pct=eff_buf,
            default_live_sl_pct=spec.default_live_sl_pct,
            target_price=spec.target_price,
            target_pct=spec.target_pct,
            target_pts=spec.target_pts,
            trailing_sl_pct=spec.trailing_sl_pct,
            trailing_sl_pts=spec.trailing_sl_pts,
            peak_price=ref_px,
            trough_price=ref_px,
            is_option=is_option,
        )
        self._brackets[bracket_id] = st
        for oid in entry_order_ids:
            self._order_to_bracket[oid] = (bracket_id, "ENTRY")

        await self._persist_bracket(st)

        # Immediately inspect entry orders (in PAPER MKT fills happen synchronously during place_order!)
        for oid in entry_order_ids:
            order = await self._fetch_order(oid, mode)
            if order is not None:
                await self.process_order_update(order)
        return st

    async def _fetch_order(self, order_id: str, mode: str) -> OrderDTO | None:
        if mode == "PAPER" or order_id.startswith("PAPER-"):
            for o in self._paper.get_orders():
                if o.order_id == order_id:
                    return o
            return None
        try:
            return await self._broker.get_order_detail(order_id)
        except BrokerError:
            if self._portfolio_provider is not None:
                for o in self._portfolio_provider.get_cached_orders():
                    if o.order_id == order_id:
                        return o
            return None

    async def process_order_update(self, order: OrderDTO) -> None:
        """Handle entry fill / partial fill, SL rejection retry, or OCO sibling fill."""
        mapping = self._order_to_bracket.get(order.order_id)
        if mapping is None:
            return
        bracket_id, role = mapping
        st = self._brackets.get(bracket_id)
        if st is None:
            return

        async with self._get_lock(bracket_id):
            if st.status in ("CLOSED_SL", "CLOSED_TARGET", "CLOSED_TIME", "SL_FAILED_SQUARED_OFF", "REJECTED", "CANCELLED"):
                return

            if role == "ENTRY":
                if order.filled_qty > 0:
                    px = order.avg_price if order.avg_price > 0 else (order.price or st.entry_avg_price)
                    st.entry_fills_by_id[order.order_id] = (order.filled_qty, px)
                    tot_qty = sum(q for q, _ in st.entry_fills_by_id.values())
                    tot_val = sum(q * p for q, p in st.entry_fills_by_id.values())
                    st.entry_filled_qty = tot_qty
                    if tot_qty > 0 and tot_val > 0:
                        st.entry_avg_price = round(tot_val / tot_qty, 4)
                        if st.peak_price <= 0:
                            st.peak_price = st.entry_avg_price
                        if st.trough_price <= 0:
                            st.trough_price = st.entry_avg_price

                if order.status in ("Rejected", "Cancelled") and st.entry_filled_qty == 0:
                    # Only close if all entry orders are terminal with 0 fill
                    all_zero = True
                    for eid in st.entry_order_ids:
                        eo = await self._fetch_order(eid, st.execution_mode)
                        if eo is not None and eo.status in ("Open", "OpenPartial", "PartialFilled") or (eo and eo.filled_qty > 0):
                            all_zero = False
                            break
                    if all_zero:
                        st.status = "REJECTED" if order.status == "Rejected" else "CANCELLED"
                        await self._persist_bracket(st)
                        return

                if st.entry_filled_qty > st.sl_protected_qty:
                    await self._ensure_sl_and_target(st)

            elif role == "SL":
                if order.status == "Rejected":
                    st.last_error = order.rejection_reason or "SL order rejected"
                    self._bus.emit_log(
                        "ERROR",
                        "PROTECTIVE_SL",
                        f"Broker rejected SL order {order.order_id} for {st.symbol}: {st.last_error}",
                    )
                    if order.order_id in st.sl_order_ids:
                        st.sl_order_ids.remove(order.order_id)
                    st.sl_protected_qty = max(0, st.sl_protected_qty - order.qty)
                    if st.entry_filled_qty > st.sl_protected_qty:
                        await self._ensure_sl_and_target(st)
                elif order.status == "Completed":
                    # OCO: SL filled -> cancel any open Target orders
                    await self._cancel_order_list(st.target_order_ids, st.execution_mode, reason="OCO SL filled")
                    st.status = "CLOSED_SL"
                    await self._persist_bracket(st)
                    self._notify_strategy_exit(st, "broker_sl_filled")
                    self._bus.emit_log(
                        "INFO",
                        "OCO",
                        f"SL {order.order_id} filled for {st.symbol} @ ₹{order.avg_price or st.active_sl_trigger:.2f}; target cancelled.",
                    )

            elif role == "TARGET":
                if order.status == "Completed":
                    # OCO: Target filled -> cancel any open SL orders
                    await self._cancel_order_list(st.sl_order_ids, st.execution_mode, reason="OCO Target filled")
                    st.status = "CLOSED_TARGET"
                    await self._persist_bracket(st)
                    self._notify_strategy_exit(st, "broker_target_filled")
                    self._bus.emit_log(
                        "INFO",
                        "OCO",
                        f"Target {order.order_id} filled for {st.symbol} @ ₹{order.avg_price or st.target_price:.2f}; SL cancelled.",
                    )

    def _notify_strategy_exit(self, st: BracketState, reason: str) -> None:
        if self._strategy_sync_cb is not None and st.strategy_id is not None:
            try:
                self._strategy_sync_cb(st.strategy_id, st.symbol, reason)
            except Exception:
                pass

    def _get_live_ltp(self, st: BracketState) -> float:
        if st.instrument_id > 0:
            tick = self._md.get_latest_tick(st.instrument_id)
            if tick and tick.last_trade_price > 0:
                return tick.last_trade_price
        return st.entry_avg_price or st.peak_price or 100.0

    async def _submit_exit_raw(self, req: OrderRequestDTO, st: BracketState) -> list[str]:
        if st.execution_mode == "PAPER":
            ltp = self._get_live_ltp(st)
            order = self._paper.place_order(req, instrument_id=st.instrument_id, ltp=ltp)
            if order.status == "Rejected":
                raise BrokerError(order.rejection_reason or "Paper order rejected")
            return [order.order_id]
        ids = await self._broker.place_order(req)
        # Verify Sahi didn't return an already-rejected order immediately
        for oid in ids:
            try:
                detail = await self._broker.get_order_detail(oid)
                if detail.status == "Rejected":
                    raise BrokerError(detail.rejection_reason or f"Order {oid} rejected by Sahi")
            except BrokerOrderNotFoundError:
                pass
        return ids

    async def _modify_order_raw(self, order_id: str, req: ModifyOrderRequestDTO, mode: str) -> str:
        if mode == "PAPER" or order_id.startswith("PAPER-"):
            self._paper.modify_order(order_id, req)
            return order_id
        return await self._broker.modify_order(order_id, req)

    async def _cancel_order_list(self, order_ids: list[str], mode: str, *, reason: str = "") -> None:
        for oid in list(order_ids):
            try:
                if mode == "PAPER" or oid.startswith("PAPER-"):
                    self._paper.cancel_order(oid)
                else:
                    await self._broker.cancel_order(oid)
                self._bus.emit_log("INFO", "OCO", f"Cancelled sibling order {oid} ({reason}).")
            except (BrokerInvalidOrderStateError, BrokerOrderNotFoundError):
                pass
            except BrokerError as exc:
                self._bus.emit_log("WARNING", "OCO", f"Failed cancelling sibling order {oid}: {exc.message}")

    async def _ensure_sl_and_target(self, st: BracketState) -> None:
        """Ensure exactly entry_filled_qty is covered by broker-side SL (and Target if configured)."""
        exit_side: str = "S" if st.entry_side == "B" else "B"
        needed_total = st.entry_filled_qty
        unprotected = needed_total - st.sl_protected_qty
        if unprotected <= 0:
            return

        current_ltp = self._get_live_ltp(st)

        # Case 1: Existing single resting SL order is still Open (0 filled) and non-sliced -> modify qty cleanly!
        if len(st.sl_order_ids) == 1 and (st.freeze_quantity <= 0 or needed_total <= st.freeze_quantity):
            existing_sl = await self._fetch_order(st.sl_order_ids[0], st.execution_mode)
            if existing_sl is not None and existing_sl.status == "Open" and existing_sl.filled_qty == 0:
                try:
                    await self._modify_order_raw(
                        existing_sl.order_id,
                        ModifyOrderRequestDTO(qty=needed_total),
                        st.execution_mode,
                    )
                    st.sl_protected_qty = needed_total
                    self._bus.emit_log(
                        "INFO",
                        "PROTECTIVE_SL",
                        f"Adjusted SL {existing_sl.order_id} qty -> {needed_total} for {st.symbol}.",
                    )
                    await self._sync_target_order(st)
                    await self._persist_bracket(st)
                    return
                except BrokerError as exc:
                    self._bus.emit_log(
                        "WARNING",
                        "PROTECTIVE_SL",
                        f"Could not modify SL {existing_sl.order_id} qty ({exc.message}); placing delta SL for {unprotected}.",
                    )

        # Case 2: Place new SL order(s) for `unprotected` qty with retry & emergency square-off safety!
        slices = slice_qty(unprotected, st.freeze_quantity)
        last_err = ""
        new_sl_ids: list[str] = []
        placed_ok = False

        for attempt in range(3):
            # Final fallback attempt uses SL-MKT with auto SEBI market protection (-1) for illiquid options
            eff_type: OrderType = st.sl_order_type if attempt < 2 else "SL-MKT"
            trig, lim = compute_sl_prices(
                entry_side=st.entry_side,
                entry_price=st.entry_avg_price,
                current_ltp=current_ltp,
                tick_size=st.tick_size,
                sl_order_type=eff_type,
                sl_trigger_price=st.sl_trigger_price,
                sl_limit_price=st.sl_limit_price,
                sl_pct=st.sl_pct,
                sl_pts=st.sl_pts,
                sl_limit_buffer_pct=st.sl_limit_buffer_pct,
                default_sl_pct=st.default_live_sl_pct,
                attempt=attempt,
            )
            try:
                attempt_ids: list[str] = []
                for sq in slices:
                    sl_req = OrderRequestDTO(
                        exchange_segment=st.exchange_segment,
                        symbol=st.symbol,
                        txn_type=exit_side,  # type: ignore[arg-type]
                        qty=sq,
                        order_type=eff_type,
                        product=st.product,
                        validity="DAY",
                        price=lim if eff_type == "SL-LMT" else 0.0,
                        trigger_price=trig,
                        market_protection=-1.0 if eff_type == "SL-MKT" else None,
                    )
                    attempt_ids.extend(await self._submit_exit_raw(sl_req, st))
                new_sl_ids = attempt_ids
                st.active_sl_trigger = trig
                st.active_sl_limit = lim
                st.active_sl_type = eff_type
                placed_ok = True
                break
            except Exception as exc:
                last_err = getattr(exc, "message", str(exc))
                self._bus.emit_log(
                    "WARNING",
                    "PROTECTIVE_SL",
                    f"SL placement attempt {attempt + 1}/3 failed for {st.symbol}: {last_err}",
                )

        if placed_ok:
            for sid in new_sl_ids:
                st.sl_order_ids.append(sid)
                self._order_to_bracket[sid] = (st.bracket_id, "SL")
            st.sl_protected_qty = needed_total
            st.status = "PROTECTED"
            st.last_error = None
            self._bus.emit_log(
                "INFO",
                "PROTECTIVE_SL",
                f"Placed broker {st.active_sl_type} SL {new_sl_ids} for {st.symbol} qty={unprotected} trigger=₹{st.active_sl_trigger:.2f}"
                + (f" limit=₹{st.active_sl_limit:.2f}" if st.active_sl_limit > 0 else " (auto SEBI protection)"),
            )
            await self._sync_target_order(st)
            await self._persist_bracket(st)
            return

        # CRITICAL SAFETY FALLBACK: All SL attempts failed -> MUST square off position at Market & alert urgently!
        await self._cancel_order_list(st.target_order_ids, st.execution_mode, reason="Emergency SL-failed square-off")
        sq_ids: list[str] = []
        sq_err = ""
        try:
            for sq in slice_qty(unprotected, st.freeze_quantity):
                sq_req = OrderRequestDTO(
                    exchange_segment=st.exchange_segment,
                    symbol=st.symbol,
                    txn_type=exit_side,  # type: ignore[arg-type]
                    qty=sq,
                    order_type="MKT",
                    product=st.product,
                    validity="DAY",
                    price=0.0,
                    market_protection=-1.0,
                )
                sq_ids.extend(await self._submit_exit_raw(sq_req, st))
        except Exception as exc:
            sq_err = getattr(exc, "message", str(exc))

        st.squareoff_order_ids.extend(sq_ids)
        st.status = "SL_FAILED_SQUARED_OFF"
        st.last_error = f"SL failed ({last_err}); emergency MKT square-off={sq_ids} {sq_err}".strip()
        await self._persist_bracket(st)

        alert_msg = (
            f"URGENT: Broker SL failed after 3 attempts for {st.symbol} ({unprotected} qty). "
            f"Emergency MKT square-off placed: {sq_ids or 'FAILED: ' + sq_err}. SL error: {last_err}"
        )
        self._bus.emit_log("ERROR", "URGENT_SL_FAILED_SQUAREOFF", alert_msg)
        await self._alerts.send_alert("URGENT_SL_FAILED_SQUAREOFF", alert_msg)

    async def _sync_target_order(self, st: BracketState) -> None:
        tgt_px = compute_target_price(
            entry_side=st.entry_side,
            entry_price=st.entry_avg_price,
            tick_size=st.tick_size,
            target_price=st.target_price,
            target_pct=st.target_pct,
            target_pts=st.target_pts,
        )
        if tgt_px <= 0:
            return
        needed = st.entry_filled_qty
        delta = needed - st.target_protected_qty
        if delta <= 0:
            return

        if len(st.target_order_ids) == 1 and (st.freeze_quantity <= 0 or needed <= st.freeze_quantity):
            existing_tgt = await self._fetch_order(st.target_order_ids[0], st.execution_mode)
            if existing_tgt is not None and existing_tgt.status == "Open" and existing_tgt.filled_qty == 0:
                try:
                    await self._modify_order_raw(
                        existing_tgt.order_id,
                        ModifyOrderRequestDTO(qty=needed),
                        st.execution_mode,
                    )
                    st.target_protected_qty = needed
                    return
                except BrokerError:
                    pass

        exit_side: str = "S" if st.entry_side == "B" else "B"
        try:
            new_tids: list[str] = []
            for sq in slice_qty(delta, st.freeze_quantity):
                t_req = OrderRequestDTO(
                    exchange_segment=st.exchange_segment,
                    symbol=st.symbol,
                    txn_type=exit_side,  # type: ignore[arg-type]
                    qty=sq,
                    order_type="LMT",
                    product=st.product,
                    validity="DAY",
                    price=tgt_px,
                )
                new_tids.extend(await self._submit_exit_raw(t_req, st))
            for tid in new_tids:
                st.target_order_ids.append(tid)
                self._order_to_bracket[tid] = (st.bracket_id, "TARGET")
            st.target_protected_qty = needed
            st.target_price = tgt_px
            self._bus.emit_log(
                "INFO",
                "PROTECTIVE_TARGET",
                f"Placed Target LMT {new_tids} for {st.symbol} qty={delta} @ ₹{tgt_px:.2f} (OCO paired with SL).",
            )
        except Exception as exc:
            self._bus.emit_log(
                "WARNING",
                "PROTECTIVE_TARGET",
                f"Target LMT placement failed for {st.symbol} (SL remains active): {getattr(exc, 'message', exc)}",
            )

    async def on_tick(self, tick: TickDTO) -> None:
        """Update broker-side trailing SL order via modify_order when price advances favorably."""
        if tick.last_trade_price <= 0:
            return
        ltp = tick.last_trade_price
        for st in list(self._brackets.values()):
            if st.status != "PROTECTED":
                continue
            if st.instrument_id != tick.instrument_id and st.symbol != str(tick.instrument_id):
                continue
            if st.trailing_sl_pct <= 0 and st.trailing_sl_pts <= 0:
                continue
            if not st.sl_order_ids:
                continue

            is_long = st.entry_side == "B"
            if is_long:
                if ltp <= st.peak_price:
                    continue
                st.peak_price = ltp
                trail_dist = st.trailing_sl_pts if st.trailing_sl_pts > 0 else ltp * (st.trailing_sl_pct / 100.0)
                raw_trig = st.peak_price - trail_dist
                new_trig = snap_to_tick(min(raw_trig, ltp - st.tick_size), st.tick_size, direction="down")
                if new_trig < st.active_sl_trigger + st.tick_size - 1e-6:
                    continue
            else:
                if st.trough_price > 0 and ltp >= st.trough_price:
                    continue
                st.trough_price = ltp
                trail_dist = st.trailing_sl_pts if st.trailing_sl_pts > 0 else ltp * (st.trailing_sl_pct / 100.0)
                raw_trig = st.trough_price + trail_dist
                new_trig = snap_to_tick(max(raw_trig, ltp + st.tick_size), st.tick_size, direction="up")
                if st.active_sl_trigger > 0 and new_trig > st.active_sl_trigger - st.tick_size + 1e-6:
                    continue

            new_lim = 0.0
            if st.active_sl_type == "SL-LMT":
                buf = max(st.tick_size * 2, new_trig * (st.sl_limit_buffer_pct / 100.0))
                new_lim = (
                    snap_to_tick(max(st.tick_size, new_trig - buf), st.tick_size, direction="down")
                    if is_long
                    else snap_to_tick(new_trig + buf, st.tick_size, direction="up")
                )

            async with self._get_lock(st.bracket_id):
                for oid in list(st.sl_order_ids):
                    mod = ModifyOrderRequestDTO(
                        order_type=st.active_sl_type,
                        trigger_price=new_trig,
                        price=new_lim if st.active_sl_type == "SL-LMT" else 0.0,
                        market_protection=-1.0 if st.active_sl_type == "SL-MKT" else None,
                    )
                    try:
                        await self._modify_order_raw(oid, mod, st.execution_mode)
                        st.active_sl_trigger = new_trig
                        st.active_sl_limit = new_lim
                    except (BrokerInvalidOrderStateError, BrokerOrderNotFoundError):
                        pass
                    except BrokerError as exc:
                        self._bus.emit_log("WARNING", "TRAILING_SL", f"Trailing SL modify failed for {oid}: {exc.message}")
                await self._persist_bracket(st)
                self._bus.emit_log(
                    "INFO",
                    "TRAILING_SL",
                    f"Modified broker SL {st.sl_order_ids} for {st.symbol} -> trigger=₹{new_trig:.2f}"
                    + (f" limit=₹{new_lim:.2f}" if new_lim > 0 else ""),
                )

    async def square_off_by_time(
        self,
        *,
        bracket_id: str | None = None,
        symbol: str | None = None,
        strategy_id: int | None = None,
        reason: str = "time_exit",
    ) -> list[str]:
        """Cancel resting SL/Target orders cleanly and submit MKT square-off."""
        sq_order_ids: list[str] = []
        for st in list(self._brackets.values()):
            if st.status not in ("PROTECTED", "ENTRY_PENDING"):
                continue
            if bracket_id and st.bracket_id != bracket_id:
                continue
            if symbol and st.symbol != symbol:
                continue
            if strategy_id is not None and st.strategy_id != strategy_id:
                continue

            async with self._get_lock(st.bracket_id):
                await self._cancel_order_list(st.sl_order_ids, st.execution_mode, reason=reason)
                await self._cancel_order_list(st.target_order_ids, st.execution_mode, reason=reason)
                if st.entry_filled_qty > 0:
                    exit_side: str = "S" if st.entry_side == "B" else "B"
                    for sq in slice_qty(st.entry_filled_qty, st.freeze_quantity):
                        req = OrderRequestDTO(
                            exchange_segment=st.exchange_segment,
                            symbol=st.symbol,
                            txn_type=exit_side,  # type: ignore[arg-type]
                            qty=sq,
                            order_type="MKT",
                            product=st.product,
                            validity="DAY",
                            price=0.0,
                            market_protection=-1.0,
                        )
                        sq_order_ids.extend(await self._submit_exit_raw(req, st))
                st.squareoff_order_ids.extend(sq_order_ids)
                st.status = "CLOSED_TIME"
                await self._persist_bracket(st)
                self._bus.emit_log(
                    "INFO",
                    "TIME_EXIT",
                    f"Time/EOD square-off ({reason}) for {st.symbol}: cancelled SL/Target, placed MKT {sq_order_ids}",
                )
        return sq_order_ids

    async def reconcile_startup_brackets(self) -> dict[str, Any]:
        """On startup or manual reconcile: restore open brackets and recover any unprotected open position."""
        mode = self._auth.execution_mode
        if mode == "LIVE" and not self._auth.is_authenticated:
            return {"ran": False, "reason": "LIVE unauthenticated", "reattached": 0, "unprotected_recovered": 0}

        if mode == "PAPER":
            orders = self._paper.get_orders()
            positions = self._paper.get_positions()
        else:
            orders = await self._broker.get_orders()
            positions = await self._broker.get_positions()

        order_by_id = {o.order_id: o for o in orders}

        # 1. Reload persisted active brackets from SQLite
        factory = get_session_factory()
        reattached = 0
        async with factory() as session:
            rows = (
                await session.execute(
                    select(ProtectiveBracket).where(
                        ProtectiveBracket.execution_mode == mode,
                        ProtectiveBracket.status.in_(["ENTRY_PENDING", "PROTECTED"]),
                    )
                )
            ).scalars().all()
            for r in rows:
                entry_ids = json.loads(r.entry_order_ids_json or "[]")
                sl_ids = json.loads(r.sl_order_ids_json or "[]")
                tgt_ids = json.loads(r.target_order_ids_json or "[]")

                # Prune SL/target orders no longer open on broker book
                open_sl_ids = [oid for oid in sl_ids if oid in order_by_id and order_by_id[oid].status in ("Open", "OpenPartial")]
                open_tgt_ids = [oid for oid in tgt_ids if oid in order_by_id and order_by_id[oid].status in ("Open", "OpenPartial")]
                sl_cov = sum(order_by_id[oid].qty - order_by_id[oid].filled_qty for oid in open_sl_ids)

                st = BracketState(
                    bracket_id=r.bracket_id,
                    execution_mode=r.execution_mode,
                    symbol=r.symbol,
                    exchange_segment=r.exchange_segment,  # type: ignore[arg-type]
                    instrument_id=r.instrument_id,
                    product=r.product,  # type: ignore[arg-type]
                    entry_side=r.entry_side,
                    entry_order_ids=entry_ids,
                    strategy_id=r.strategy_id,
                    tick_size=r.tick_size or 0.05,
                    freeze_quantity=r.freeze_quantity or 0,
                    entry_target_qty=r.entry_target_qty,
                    entry_filled_qty=r.entry_filled_qty,
                    entry_avg_price=r.entry_avg_price,
                    sl_order_type=r.sl_order_type,  # type: ignore[arg-type]
                    sl_trigger_price=r.sl_trigger_price,
                    sl_limit_price=r.sl_limit_price,
                    sl_pct=r.sl_pct,
                    sl_pts=r.sl_pts,
                    sl_limit_buffer_pct=r.sl_limit_buffer_pct,
                    default_live_sl_pct=10.0,
                    target_price=r.target_price,
                    target_pct=r.target_pct,
                    target_pts=r.target_pts,
                    trailing_sl_pct=r.trailing_sl_pct,
                    trailing_sl_pts=r.trailing_sl_pts,
                    peak_price=r.peak_price or r.entry_avg_price,
                    trough_price=r.trough_price or r.entry_avg_price,
                    sl_order_ids=open_sl_ids,
                    sl_protected_qty=sl_cov,
                    active_sl_trigger=r.sl_trigger_price,
                    active_sl_limit=r.sl_limit_price,
                    active_sl_type=r.sl_order_type,  # type: ignore[arg-type]
                    target_order_ids=open_tgt_ids,
                    target_protected_qty=sum(order_by_id[oid].qty for oid in open_tgt_ids),
                    status=r.status,
                )
                self._brackets[st.bracket_id] = st
                for oid in entry_ids:
                    self._order_to_bracket[oid] = (st.bracket_id, "ENTRY")
                for oid in open_sl_ids:
                    self._order_to_bracket[oid] = (st.bracket_id, "SL")
                for oid in open_tgt_ids:
                    self._order_to_bracket[oid] = (st.bracket_id, "TARGET")
                reattached += 1

                # Reconcile if SL filled/cancelled while offline
                for old_sl in sl_ids:
                    o = order_by_id.get(old_sl)
                    if o is not None and o.status == "Completed" and st.status == "PROTECTED":
                        await self._cancel_order_list(open_tgt_ids, mode, reason="Startup reconcile SL filled")
                        st.status = "CLOSED_SL"
                        await self._persist_bracket(st)
                for old_t in tgt_ids:
                    o = order_by_id.get(old_t)
                    if o is not None and o.status == "Completed" and st.status == "PROTECTED":
                        await self._cancel_order_list(open_sl_ids, mode, reason="Startup reconcile Target filled")
                        st.status = "CLOSED_TARGET"
                        await self._persist_bracket(st)

        # 2. Detect ANY open position on broker lacking full resting SL coverage!
        sl_covered_by_sym: dict[tuple[str, str], int] = {}
        for o in orders:
            if o.status in ("Open", "OpenPartial") and o.order_type in ("SL-MKT", "SL-LMT"):
                k = (o.exchange_segment, o.symbol)
                sl_covered_by_sym[k] = sl_covered_by_sym.get(k, 0) + max(0, o.qty - o.filled_qty)

        unprotected_found = 0
        recovered = 0
        squared_off = 0
        for pos in positions:
            if pos.net_qty == 0:
                continue
            k = (pos.exchange_segment, pos.symbol)
            req_qty = abs(pos.net_qty)
            covered = sl_covered_by_sym.get(k, 0)
            if covered >= req_qty:
                continue

            unprotected_found += 1
            missing_qty = req_qty - covered
            entry_side = "B" if pos.net_qty > 0 else "S"
            ref_px = pos.ltp if pos.ltp > 0 else (pos.net_avg_price if pos.net_avg_price > 0 else 100.0)
            tick_sz = await self._lookup_tick_size(pos.exchange_segment, pos.symbol)

            urgent_msg = (
                f"URGENT: Open {mode} position {pos.symbol} (net_qty={pos.net_qty}) has ONLY {covered}/{req_qty} "
                f"protected by a broker SL on startup reconcile! Placing emergency SL immediately."
            )
            self._bus.emit_log("ERROR", "URGENT_UNPROTECTED_POSITION", urgent_msg)
            await self._alerts.send_alert("URGENT_UNPROTECTED_POSITION", urgent_msg)

            rec_st = BracketState(
                bracket_id=f"REC-{uuid.uuid4().hex[:8].upper()}",
                execution_mode=mode,
                symbol=pos.symbol,
                exchange_segment=pos.exchange_segment,
                instrument_id=pos.instrument_id,
                product=pos.product,
                entry_side=entry_side,
                entry_order_ids=[],
                strategy_id=None,
                tick_size=tick_sz,
                freeze_quantity=0,
                entry_target_qty=missing_qty,
                entry_filled_qty=missing_qty,
                entry_avg_price=ref_px,
                sl_order_type="SL-MKT",
                sl_trigger_price=0.0,
                sl_limit_price=0.0,
                sl_pct=10.0,
                sl_pts=0.0,
                sl_limit_buffer_pct=2.0,
                default_live_sl_pct=10.0,
                target_price=0.0,
                target_pct=0.0,
                target_pts=0.0,
                trailing_sl_pct=0.0,
                trailing_sl_pts=0.0,
                peak_price=ref_px,
                trough_price=ref_px,
                is_option=pos.exchange_segment in ("NFO", "BFO") and ("CE" in pos.symbol or "PE" in pos.symbol),
            )
            self._brackets[rec_st.bracket_id] = rec_st
            await self._ensure_sl_and_target(rec_st)
            if rec_st.status == "PROTECTED":
                recovered += 1
            elif rec_st.status == "SL_FAILED_SQUARED_OFF":
                squared_off += 1

        return {
            "ran": True,
            "reattached": reattached,
            "unprotected_found": unprotected_found,
            "recovered": recovered,
            "squared_off": squared_off,
        }

    async def _lookup_tick_size(self, segment: str, symbol: str) -> float:
        factory = get_session_factory()
        async with factory() as session:
            inst = await self._instruments.get_by_symbol(session, symbol, segment=segment)
            if inst is not None and getattr(inst, "tick_size", 0.0) > 0:
                return float(inst.tick_size)
        return 0.05

    def list_brackets(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for st in self._brackets.values():
            out.append(
                {
                    "bracket_id": st.bracket_id,
                    "execution_mode": st.execution_mode,
                    "symbol": st.symbol,
                    "exchange_segment": st.exchange_segment,
                    "entry_side": st.entry_side,
                    "entry_target_qty": st.entry_target_qty,
                    "entry_filled_qty": st.entry_filled_qty,
                    "entry_avg_price": st.entry_avg_price,
                    "sl_order_ids": st.sl_order_ids,
                    "sl_order_type": st.active_sl_type,
                    "sl_trigger_price": st.active_sl_trigger,
                    "sl_limit_price": st.active_sl_limit,
                    "sl_protected_qty": st.sl_protected_qty,
                    "target_order_ids": st.target_order_ids,
                    "target_price": st.target_price,
                    "target_protected_qty": st.target_protected_qty,
                    "squareoff_order_ids": st.squareoff_order_ids,
                    "trailing_sl_pct": st.trailing_sl_pct,
                    "trailing_sl_pts": st.trailing_sl_pts,
                    "status": st.status,
                    "last_error": st.last_error,
                }
            )
        return out

    async def _persist_bracket(self, st: BracketState) -> None:
        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(ProtectiveBracket).where(ProtectiveBracket.bracket_id == st.bracket_id)
                )
            ).scalar_one_or_none()
            if row is None:
                row = ProtectiveBracket(
                    bracket_id=st.bracket_id,
                    execution_mode=st.execution_mode,
                    symbol=st.symbol,
                    exchange_segment=st.exchange_segment,
                    instrument_id=st.instrument_id,
                    product=st.product,
                    entry_side=st.entry_side,
                    entry_order_ids_json=json.dumps(st.entry_order_ids),
                    strategy_id=st.strategy_id,
                    tick_size=st.tick_size,
                    freeze_quantity=st.freeze_quantity,
                )
                session.add(row)
            row.entry_target_qty = st.entry_target_qty
            row.entry_filled_qty = st.entry_filled_qty
            row.entry_avg_price = st.entry_avg_price
            row.sl_order_type = st.active_sl_type
            row.sl_trigger_price = st.active_sl_trigger or st.sl_trigger_price
            row.sl_limit_price = st.active_sl_limit or st.sl_limit_price
            row.sl_pct = st.sl_pct
            row.sl_pts = st.sl_pts
            row.sl_limit_buffer_pct = st.sl_limit_buffer_pct
            row.target_price = st.target_price
            row.target_pct = st.target_pct
            row.target_pts = st.target_pts
            row.trailing_sl_pct = st.trailing_sl_pct
            row.trailing_sl_pts = st.trailing_sl_pts
            row.peak_price = st.peak_price
            row.trough_price = st.trough_price
            row.sl_order_ids_json = json.dumps(st.sl_order_ids)
            row.sl_protected_qty = st.sl_protected_qty
            row.target_order_ids_json = json.dumps(st.target_order_ids)
            row.target_protected_qty = st.target_protected_qty
            row.squareoff_order_ids_json = json.dumps(st.squareoff_order_ids)
            row.status = st.status
            row.last_error = st.last_error
            await session.commit()
