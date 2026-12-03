"""Portfolio, funds, order book (Stream + Snapshot), and square-off service."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from app.broker.base import (
    BrokerAdapter,
    BrokerError,
    BrokerIpNotAllowedError,
    FundsDTO,
    HoldingDTO,
    OrderDTO,
    OrderRequestDTO,
    PositionDTO,
)
from app.broker.paper_broker import PaperBroker
from app.models.database import get_session_factory
from app.services.auth_service import AuthService
from app.services.event_bus import EventBus
from app.services.instrument_service import InstrumentService
from app.services.marketdata_service import MarketDataService

logger = logging.getLogger(__name__)


class PortfolioService:
    """Maintains reconciled order book, positions, holdings, and account summary."""

    def __init__(
        self,
        broker: BrokerAdapter,
        paper_broker: PaperBroker,
        auth_service: AuthService,
        marketdata_service: MarketDataService,
        instrument_service: InstrumentService,
        bus: EventBus,
    ) -> None:
        self._broker = broker
        self._paper = paper_broker
        self._auth = auth_service
        self._md = marketdata_service
        self._instruments = instrument_service
        self._bus = bus

        # In-memory reconciled LIVE order book (order_id -> OrderDTO)
        self._orders: dict[str, OrderDTO] = {}

        # Hook into live order updates & reconnect snapshot sync
        self._md.register_order_listener(
            on_order=self._merge_order,
            on_connect=lambda: asyncio.create_task(self.sync_orders()),
        )

    def _merge_order(self, order: OrderDTO) -> None:
        """Stream + Snapshot merge: keep record with higher last_modified_at."""
        existing = self._orders.get(order.order_id)
        if existing is None or order.last_modified_at >= existing.last_modified_at:
            self._orders[order.order_id] = order

    async def sync_orders(self) -> list[OrderDTO]:
        """Fetch GET /v1/orders snapshot and merge with buffered stream updates."""
        if self._auth.execution_mode == "PAPER":
            return self._paper.get_orders()
        if not self._auth.is_authenticated:
            return []
        t0 = time.perf_counter()
        orders = await self._broker.get_orders()
        self._md.record_rest_latency((time.perf_counter() - t0) * 1000.0)
        for o in orders:
            self._merge_order(o)
        return self.get_cached_orders()

    def get_cached_orders(self) -> list[OrderDTO]:
        if self._auth.execution_mode == "PAPER":
            return self._paper.get_orders()
        return sorted(self._orders.values(), key=lambda o: o.created_at, reverse=True)

    async def get_positions(self) -> list[PositionDTO]:
        if self._auth.execution_mode == "PAPER":
            positions = self._paper.get_positions()
        elif not self._auth.is_authenticated:
            positions = []
        else:
            t0 = time.perf_counter()
            positions = await self._broker.get_positions()
            self._md.record_rest_latency((time.perf_counter() - t0) * 1000.0)

        missing_ltp_ids = [
            p.instrument_id
            for p in positions
            if p.instrument_id > 0 and p.net_qty != 0 and self._md.get_latest_tick(p.instrument_id) is None
        ]
        if missing_ltp_ids and self._auth.is_authenticated:
            try:
                ltps = await self._broker.get_ltp(missing_ltp_ids[:100])
                for pos in positions:
                    if pos.instrument_id in ltps:
                        pos.ltp = ltps[pos.instrument_id]
            except BrokerError:
                pass

        for pos in positions:
            if pos.instrument_id > 0:
                tick = self._md.get_latest_tick(pos.instrument_id)
                if tick is not None and tick.last_trade_price > 0:
                    pos.ltp = tick.last_trade_price
            if pos.net_qty != 0 and pos.ltp > 0:
                pos.unrealised_pnl = round(pos.net_qty * (pos.ltp - pos.net_avg_price), 2)
        return positions

    async def get_holdings(self) -> list[HoldingDTO]:
        if not self._auth.is_authenticated:
            return []
        t0 = time.perf_counter()
        holdings = await self._broker.get_holdings()
        self._md.record_rest_latency((time.perf_counter() - t0) * 1000.0)
        if not holdings:
            return []

        factory = get_session_factory()
        all_ids: list[int] = []
        async with factory() as session:
            for h in holdings:
                if h.instrument_ids:
                    all_ids.append(h.instrument_ids[0])
                rows = await self._instruments.get_by_isin(session, h.isin)
                if rows:
                    nse_row = next((r for r in rows if r.segment == "NSE"), rows[0])
                    h.symbol = nse_row.symbol
                    h.company_name = nse_row.company_name

        ltp_map: dict[int, float] = {}
        to_fetch = [iid for iid in all_ids if self._md.get_latest_tick(iid) is None]
        if to_fetch:
            try:
                ltp_map = await self._broker.get_ltp(to_fetch[:100])
            except BrokerError:
                pass

        for h in holdings:
            if not h.instrument_ids:
                continue
            iid = h.instrument_ids[0]
            tick = self._md.get_latest_tick(iid)
            ltp = tick.last_trade_price if tick else ltp_map.get(iid, 0.0)
            h.ltp = ltp
            if ltp > 0 and h.net_qty != 0:
                h.pnl = round(h.net_qty * (ltp - h.net_avg_price), 2)
        return holdings

    async def get_funds(self) -> FundsDTO:
        if self._auth.execution_mode == "PAPER":
            return self._paper.get_funds()
        if not self._auth.is_authenticated:
            return FundsDTO()
        t0 = time.perf_counter()
        funds = await self._broker.get_funds()
        self._md.record_rest_latency((time.perf_counter() - t0) * 1000.0)
        return funds

    async def get_dashboard_summary(self, active_strategies_count: int = 0) -> dict[str, Any]:
        positions = await self.get_positions()
        funds = await self.get_funds()

        realised = sum(p.realised_pnl for p in positions)
        unrealised = sum(p.unrealised_pnl for p in positions)
        open_count = sum(1 for p in positions if p.net_qty != 0)
        margin_used = (
            funds.span_margin
            + funds.exposure_margin
            + funds.delivery_margin
            + funds.intraday_margin
            + funds.delivery_buy
        )
        return {
            "available_funds": funds.intraday_and_fno_selling,
            "available_delivery": funds.stocks_delivery,
            "margin_used": round(margin_used, 2),
            "realised_pnl": round(realised, 2),
            "unrealised_pnl": round(unrealised, 2),
            "day_pnl": round(realised + unrealised, 2),
            "total_pnl": round(realised + unrealised, 2),
            "open_positions_count": open_count,
            "active_strategies_count": active_strategies_count,
        }

    async def square_off_position(
        self,
        *,
        exchange_segment: str,
        symbol: str,
        product: str,
        net_qty: int,
    ) -> list[str]:
        """Square off one open position in PAPER or LIVE mode."""
        if net_qty == 0:
            return []
        txn_type = "S" if net_qty > 0 else "B"
        qty = abs(net_qty)

        req = OrderRequestDTO(
            exchange_segment=exchange_segment,  # type: ignore[arg-type]
            symbol=symbol,
            txn_type=txn_type,  # type: ignore[arg-type]
            qty=qty,
            order_type="MKT",
            product=product,  # type: ignore[arg-type]
            validity="DAY",
            price=0.0,
            market_protection=-1,
        )

        if self._auth.execution_mode == "PAPER":
            order = self._paper.place_order(req)
            return [order.order_id]

        try:
            order_ids = await self._broker.place_order(req)
            self._bus.emit_log(
                "WARNING",
                "LIVE_ORDER",
                f"Square-off order sent for {symbol} ({txn_type} {qty}): {order_ids}",
            )
            return order_ids
        except BrokerIpNotAllowedError as exc:
            self._auth.record_ip_error(
                f"Static IP not registered for Sahi order writes: {exc.message}"
            )
            raise
