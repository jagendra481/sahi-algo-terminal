"""Realistic live-tick Paper Trading simulator (all prices in rupees)."""

from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass
from typing import Dict

from app.broker.base import (
    BrokerInvalidOrderStateError,
    BrokerOrderNotFoundError,
    BrokerValidationError,
    FundsDTO,
    MarginQuoteDTO,
    ModifyOrderRequestDTO,
    OrderDTO,
    OrderRequestDTO,
    PositionDTO,
    TickDTO,
    TradeDTO,
)
from app.services.event_bus import EventBus

logger = logging.getLogger(__name__)


def estimate_indian_charges(
    *,
    turnover: float,
    txn_type: str,
    segment: str,
    product: str,
) -> float:
    """Estimate realistic NSE/BSE brokerage + STT + exchange + SEBI + GST + stamp."""
    if turnover <= 0:
        return 0.0
    is_fno = segment in ("NFO", "BFO")
    is_delivery = product == "C"
    brokerage = min(20.0, turnover * 0.0003) if not is_fno else 20.0
    if is_delivery and not is_fno:
        stt = turnover * 0.001
        stamp = turnover * 0.00015 if txn_type == "B" else 0.0
    elif is_fno:
        stt = turnover * 0.000625 if txn_type == "S" else 0.0
        stamp = turnover * 0.00003 if txn_type == "B" else 0.0
    else:
        stt = turnover * 0.00025 if txn_type == "S" else 0.0
        stamp = turnover * 0.00003 if txn_type == "B" else 0.0
    exch = turnover * (0.00035 if is_fno else 0.0000325)
    sebi = turnover * 0.000001
    gst = 0.18 * (brokerage + exch + sebi)
    return round(brokerage + stt + stamp + exch + sebi + gst, 2)


@dataclass
class _PaperPositionState:
    exchange_segment: str
    symbol: str
    instrument_id: int
    product: str
    day_buy_qty: int = 0
    day_buy_amt: float = 0.0
    day_sell_qty: int = 0
    day_sell_amt: float = 0.0
    net_qty: int = 0
    net_avg_price: float = 0.0
    realised_pnl: float = 0.0
    last_ltp: float = 0.0
    last_modified_at: int = 0


class PaperBroker:
    """Simulates live order matching, resting limit/SL orders, margin, and P&L."""

    def __init__(
        self,
        bus: EventBus,
        *,
        initial_capital: float = 1_000_000.0,
        slippage_bps: float = 2.0,
    ) -> None:
        self._bus = bus
        self._initial_capital = initial_capital
        self._cash = initial_capital
        self._slippage_bps = slippage_bps
        self._total_charges = 0.0

        self._orders: Dict[str, OrderDTO] = {}
        self._open_order_ids: set[str] = set()
        self._trades: Dict[str, list[TradeDTO]] = {}
        self._positions: Dict[tuple[str, str, str], _PaperPositionState] = {}
        self._instrument_ids: Dict[tuple[str, str], int] = {}
        self._last_ms: int = 0

    def _next_ms(self) -> int:
        now = int(time.time() * 1000)
        self._last_ms = max(now, self._last_ms + 1)
        return self._last_ms

    def reset(self, initial_capital: float | None = None) -> None:
        if initial_capital is not None:
            self._initial_capital = initial_capital
        self._cash = self._initial_capital
        self._total_charges = 0.0
        self._orders.clear()
        self._open_order_ids.clear()
        self._trades.clear()
        self._positions.clear()

    def register_instrument_id(self, exchange_segment: str, symbol: str, instrument_id: int) -> None:
        self._instrument_ids[(exchange_segment, symbol)] = instrument_id

    def quote_margin(
        self,
        req: OrderRequestDTO,
        ref_price: float,
        *,
        instrument_type: str = "",
        spot_hint: float = 0.0,
    ) -> MarginQuoteDTO:
        price = round(req.price if req.price > 0 else max(0.0, ref_price), 2)
        notional = price * req.qty
        charges = (
            estimate_indian_charges(
                turnover=notional,
                txn_type=req.txn_type,
                segment=req.exchange_segment,
                product=req.product,
            )
            if price > 0
            else 0.0
        )

        is_estimated = False
        margin_note = ""
        if req.exchange_segment in ("NFO", "BFO"):
            is_estimated = True
            itype = instrument_type.upper()
            is_fut = itype.startswith("FUT")
            if req.txn_type == "S" or is_fut:
                est_base = max(notional, spot_hint * req.qty) if spot_hint > 0 else notional
                base_margin = round(est_base * 0.20, 2)
                margin_note = "Estimated F&O SPAN+Exposure + charges (PAPER)"
            else:
                base_margin = round(notional, 2)
                margin_note = "Estimated Option Buy premium + charges (PAPER)"
            required = round(base_margin + charges, 2)
            total_required = required
        elif req.product == "I":
            required = round(notional * 0.20, 2)
            total_required = round(required + charges, 2)
            margin_note = "Intraday Equity 5x margin (PAPER)"
        elif req.product == "F":
            required = round(notional * 0.25, 2)
            total_required = round(required + charges, 2)
            margin_note = "MTF 4x margin (PAPER)"
        else:
            if req.txn_type == "S":
                required = round(charges, 2)
                margin_note = "Delivery Equity Sell (est. charges only, PAPER)"
            else:
                required = round(notional + charges, 2)
                margin_note = "Delivery Equity (qty × price + est. charges, PAPER)"
            total_required = required

        funds = self.get_funds()
        avail = funds.stocks_delivery if req.product == "C" else funds.intraday_and_fno_selling
        return MarginQuoteDTO(
            required_margin=required,
            available_margin=avail,
            affordable=avail >= total_required,
            price_used=price,
            qty=req.qty,
            charges=charges,
            total_required=total_required,
            account_mode="PAPER",
            is_estimated=is_estimated,
            margin_note=margin_note,
        )

    def place_order(
        self,
        req: OrderRequestDTO,
        *,
        instrument_id: int = 0,
        ltp: float = 0.0,
    ) -> OrderDTO:
        if instrument_id > 0:
            self._instrument_ids[(req.exchange_segment, req.symbol)] = instrument_id
        iid = instrument_id or self._instrument_ids.get((req.exchange_segment, req.symbol), 0)

        if req.order_type in ("SL-LMT", "SL-MKT") and not req.trigger_price:
            raise BrokerValidationError("trigger_price is required for SL-LMT / SL-MKT orders.")
        if req.order_type in ("LMT", "SL-LMT") and req.price <= 0:
            raise BrokerValidationError("price must be > 0 for LMT / SL-LMT orders.")

        now_ms = self._next_ms()
        oid = f"PAPER-{now_ms}-{uuid.uuid4().hex[:6].upper()}"
        order = OrderDTO(
            order_id=oid,
            exchange_order_id=f"SIM-{uuid.uuid4().hex[:10].upper()}",
            exchange_segment=req.exchange_segment,
            symbol=req.symbol,
            txn_type=req.txn_type,
            order_type=req.order_type,
            product=req.product,
            validity=req.validity,
            qty=req.qty,
            disclosed_qty=req.disclosed_qty or 0,
            filled_qty=0,
            price=req.price,
            trigger_price=req.trigger_price or 0.0,
            avg_price=0.0,
            status="Open",
            created_at=now_ms,
            placed_at=now_ms if req.variant == "REGULAR" else None,
            last_modified_at=now_ms,
        )
        self._orders[oid] = order
        self._open_order_ids.add(oid)
        self._trades[oid] = []

        # Attempt immediate match if REGULAR and reference LTP is known
        ref_ltp = ltp if ltp > 0 else req.price
        if req.variant == "REGULAR" and ref_ltp > 0:
            self._try_fill_order(order, ref_ltp, iid)
            if order.validity == "IOC" and order.status == "Open":
                order.status = "Cancelled"
                order.cancelled_at = int(time.time() * 1000)
                order.last_modified_at = order.cancelled_at
        if order.status not in ("Open", "OpenPartial"):
            self._open_order_ids.discard(oid)

        self._bus.publish("order_update", order.model_dump())
        return order

    def modify_order(self, order_id: str, req: ModifyOrderRequestDTO) -> OrderDTO:
        order = self._orders.get(order_id)
        if not order:
            raise BrokerOrderNotFoundError(f"Paper order {order_id} not found.")
        if order.status not in ("Open", "OpenPartial"):
            raise BrokerInvalidOrderStateError(f"Cannot modify order in status {order.status}.")
        if req.qty is not None:
            if req.qty < order.filled_qty:
                raise BrokerValidationError(
                    f"Modified qty ({req.qty}) cannot be less than already filled_qty ({order.filled_qty})."
                )
            order.qty = req.qty
        if req.price is not None:
            order.price = req.price
        if req.order_type is not None:
            order.order_type = req.order_type
        if req.validity is not None:
            order.validity = req.validity
        if req.trigger_price is not None:
            order.trigger_price = req.trigger_price
        order.last_modified_at = self._next_ms()
        self._bus.publish("order_update", order.model_dump())
        return order

    def simulate_partial_fill(
        self,
        order_id: str,
        fill_qty: int,
        fill_price: float | None = None,
    ) -> OrderDTO:
        """Simulate a broker partial (or final) fill for an open PAPER order."""
        order = self._orders.get(order_id)
        if not order:
            raise BrokerOrderNotFoundError(f"Paper order {order_id} not found.")
        if order.status not in ("Open", "OpenPartial"):
            raise BrokerInvalidOrderStateError(f"Cannot partial-fill order in status {order.status}.")
        remaining = order.qty - order.filled_qty
        if fill_qty <= 0 or fill_qty > remaining:
            raise BrokerValidationError(f"fill_qty {fill_qty} must be between 1 and {remaining}.")
        px = fill_price if fill_price and fill_price > 0 else (order.price or order.trigger_price or 100.0)
        iid = self._instrument_ids.get((order.exchange_segment, order.symbol), 0)
        self._apply_incremental_fill(order, fill_qty, px, iid)
        if order.status not in ("Open", "OpenPartial"):
            self._open_order_ids.discard(order_id)
        self._bus.publish("order_update", order.model_dump())
        return order

    def simulate_reject_order(self, order_id: str, reason: str = "Simulated exchange rejection") -> OrderDTO:
        """Simulate an exchange/RMS rejection for an open PAPER order."""
        order = self._orders.get(order_id)
        if not order:
            raise BrokerOrderNotFoundError(f"Paper order {order_id} not found.")
        now_ms = self._next_ms()
        order.status = "Rejected"
        order.rejection_reason = reason
        order.rejected_at = now_ms
        order.last_modified_at = now_ms
        self._open_order_ids.discard(order_id)
        self._bus.publish("order_update", order.model_dump())
        return order

    def cancel_order(self, order_id: str) -> OrderDTO:
        order = self._orders.get(order_id)
        if not order:
            raise BrokerOrderNotFoundError(f"Paper order {order_id} not found.")
        if order.status not in ("Open", "OpenPartial"):
            raise BrokerInvalidOrderStateError(f"Cannot cancel order in status {order.status}.")
        now_ms = int(time.time() * 1000)
        order.status = "Cancelled"
        order.cancelled_at = now_ms
        order.last_modified_at = now_ms
        self._open_order_ids.discard(order_id)
        self._bus.publish("order_update", order.model_dump())
        return order

    def on_tick(self, tick: TickDTO) -> None:
        """Match resting Open limit / stop-loss paper orders against incoming live ticks."""
        if tick.last_trade_price <= 0:
            return
        for pos in self._positions.values():
            if pos.instrument_id == tick.instrument_id:
                pos.last_ltp = tick.last_trade_price

        if not self._open_order_ids:
            return
        for oid in list(self._open_order_ids):
            order = self._orders.get(oid)
            if order is None or order.status not in ("Open", "OpenPartial"):
                self._open_order_ids.discard(oid)
                continue
            iid = self._instrument_ids.get((order.exchange_segment, order.symbol), 0)
            if iid == tick.instrument_id:
                before = order.status
                self._try_fill_order(order, tick.last_trade_price, iid)
                if order.status not in ("Open", "OpenPartial"):
                    self._open_order_ids.discard(oid)
                if order.status != before:
                    self._bus.publish("order_update", order.model_dump())

    def _try_fill_order(self, order: OrderDTO, ltp: float, instrument_id: int) -> None:
        slip = ltp * (self._slippage_bps / 10_000.0)
        fill_price: float | None = None

        if order.order_type == "MKT":
            fill_price = round(ltp + slip if order.txn_type == "B" else max(0.05, ltp - slip), 2)
        elif order.order_type == "LMT":
            if (order.txn_type == "B" and ltp <= order.price) or (
                order.txn_type == "S" and ltp >= order.price
            ):
                fill_price = order.price
        elif order.order_type == "SL-MKT":
            triggered = (
                (order.txn_type == "B" and ltp >= order.trigger_price)
                or (order.txn_type == "S" and ltp <= order.trigger_price)
            )
            if triggered:
                fill_price = round(ltp + slip if order.txn_type == "B" else max(0.05, ltp - slip), 2)
        elif order.order_type == "SL-LMT":
            triggered = (
                (order.txn_type == "B" and ltp >= order.trigger_price)
                or (order.txn_type == "S" and ltp <= order.trigger_price)
            )
            if triggered and (
                (order.txn_type == "B" and ltp <= order.price)
                or (order.txn_type == "S" and ltp >= order.price)
            ):
                fill_price = order.price

        if fill_price is None:
            return

        fill_qty = order.qty - order.filled_qty
        if fill_qty > 0:
            self._apply_incremental_fill(order, fill_qty, fill_price, instrument_id)

    def _apply_incremental_fill(
        self,
        order: OrderDTO,
        fill_qty: int,
        fill_price: float,
        instrument_id: int,
    ) -> None:
        now_ms = self._next_ms()
        turnover = fill_price * fill_qty
        charges = estimate_indian_charges(
            turnover=turnover,
            txn_type=order.txn_type,
            segment=order.exchange_segment,
            product=order.product,
        )
        self._total_charges = round(self._total_charges + charges, 2)
        self._cash = round(self._cash - charges, 2)

        prev_qty = order.filled_qty
        new_filled = prev_qty + fill_qty
        order.avg_price = round(
            ((prev_qty * order.avg_price) + (fill_qty * fill_price)) / new_filled,
            4,
        )
        order.filled_qty = new_filled
        if new_filled >= order.qty:
            order.status = "Completed"
            order.completed_at = now_ms
        else:
            order.status = "OpenPartial"
        order.last_modified_at = now_ms

        trade = TradeDTO(
            exchange_trade_id=f"SIMTRD-{uuid.uuid4().hex[:8].upper()}",
            order_id=order.order_id,
            exchange_order_id=order.exchange_order_id,
            exchange_segment=order.exchange_segment,
            symbol=order.symbol,
            txn_type=order.txn_type,
            product=order.product,
            qty=fill_qty,
            price=fill_price,
            traded_at=now_ms,
        )
        self._trades.setdefault(order.order_id, []).append(trade)
        self._apply_fill_to_position(order, fill_qty, fill_price, instrument_id, now_ms)
        self._bus.emit_log(
            "INFO",
            "PAPER_FILL",
            f"Paper {order.txn_type} {fill_qty} {order.symbol} @ ₹{fill_price:.2f} (filled {order.filled_qty}/{order.qty}, charges ₹{charges:.2f})",
        )

    def _apply_fill_to_position(
        self,
        order: OrderDTO,
        fill_qty: int,
        fill_price: float,
        instrument_id: int,
        now_ms: int,
    ) -> None:
        key = (order.exchange_segment, order.symbol, order.product)
        pos = self._positions.get(key)
        if pos is None:
            pos = _PaperPositionState(
                exchange_segment=order.exchange_segment,
                symbol=order.symbol,
                instrument_id=instrument_id,
                product=order.product,
                last_ltp=fill_price,
                last_modified_at=now_ms,
            )
            self._positions[key] = pos

        signed_qty = fill_qty if order.txn_type == "B" else -fill_qty
        if order.txn_type == "B":
            pos.day_buy_qty += fill_qty
            pos.day_buy_amt += fill_qty * fill_price
        else:
            pos.day_sell_qty += fill_qty
            pos.day_sell_amt += fill_qty * fill_price

        old_qty = pos.net_qty
        new_qty = old_qty + signed_qty

        if old_qty == 0 or (old_qty > 0 and signed_qty > 0) or (old_qty < 0 and signed_qty < 0):
            total_abs = abs(old_qty) + abs(signed_qty)
            pos.net_avg_price = round(
                ((abs(old_qty) * pos.net_avg_price) + (abs(signed_qty) * fill_price)) / total_abs,
                4,
            )
        else:
            closed_qty = min(abs(old_qty), abs(signed_qty))
            direction = 1 if old_qty > 0 else -1
            pnl = closed_qty * (fill_price - pos.net_avg_price) * direction
            pos.realised_pnl = round(pos.realised_pnl + pnl, 2)
            self._cash = round(self._cash + pnl, 2)
            if new_qty == 0:
                pos.net_avg_price = 0.0
            elif (old_qty > 0 > new_qty) or (old_qty < 0 < new_qty):
                pos.net_avg_price = fill_price

        pos.net_qty = new_qty
        pos.last_ltp = fill_price
        pos.last_modified_at = now_ms

    def get_orders(self) -> list[OrderDTO]:
        return sorted(self._orders.values(), key=lambda o: o.created_at, reverse=True)

    def get_trades_for_order(self, order_id: str) -> list[TradeDTO]:
        return list(self._trades.get(order_id, []))

    def get_positions(self) -> list[PositionDTO]:
        out: list[PositionDTO] = []
        for pos in self._positions.values():
            ltp = pos.last_ltp or pos.net_avg_price
            unrealised = (
                round(pos.net_qty * (ltp - pos.net_avg_price), 2) if pos.net_qty != 0 else 0.0
            )
            out.append(
                PositionDTO(
                    exchange_segment=pos.exchange_segment,  # type: ignore[arg-type]
                    symbol=pos.symbol,
                    instrument_id=pos.instrument_id,
                    product=pos.product,  # type: ignore[arg-type]
                    day_buy_qty=pos.day_buy_qty,
                    day_buy_avg_price=round(pos.day_buy_amt / pos.day_buy_qty, 2) if pos.day_buy_qty else 0.0,
                    day_sell_qty=pos.day_sell_qty,
                    day_sell_avg_price=round(pos.day_sell_amt / pos.day_sell_qty, 2) if pos.day_sell_qty else 0.0,
                    net_qty=pos.net_qty,
                    net_avg_price=round(pos.net_avg_price, 2),
                    realised_pnl=pos.realised_pnl,
                    unrealised_pnl=unrealised,
                    ltp=ltp,
                    last_modified_at=pos.last_modified_at,
                )
            )
        return out

    def get_funds(self) -> FundsDTO:
        blocked = 0.0
        mtm_loss = 0.0
        for pos in self._positions.values():
            if pos.net_qty != 0:
                factor = 0.20 if pos.product == "I" else 1.0
                blocked += abs(pos.net_qty) * pos.net_avg_price * factor
                unreal = pos.net_qty * ((pos.last_ltp or pos.net_avg_price) - pos.net_avg_price)
                if unreal < 0:
                    mtm_loss += abs(unreal)
        avail = round(self._cash - blocked - mtm_loss, 2)
        return FundsDTO(
            stocks_delivery=avail,
            intraday_and_fno_selling=avail,
            options_buying_equity_fno=avail,
            opening_balance=self._initial_capital,
            intraday_margin=round(blocked, 2),
            charges=self._total_charges,
            mtm_loss=round(mtm_loss, 2),
        )
