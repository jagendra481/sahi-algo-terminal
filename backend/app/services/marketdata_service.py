"""Shared single-connection Market Data Engine using SahiFeed."""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Callable

from app.broker.base import BrokerAdapter, BrokerError, FeedMode, OrderDTO, TickDTO
from app.services.auth_service import AuthService, get_market_phase
from app.services.event_bus import EventBus

logger = logging.getLogger(__name__)


class MarketDataService:
    """Single shared live market-data & order-stream coordinator."""

    def __init__(
        self,
        broker: BrokerAdapter,
        auth_service: AuthService,
        bus: EventBus,
        *,
        stale_seconds: int = 15,
    ) -> None:
        self._broker = broker
        self._auth = auth_service
        self._bus = bus
        self._stale_seconds = stale_seconds

        self._latest_ticks: dict[int, TickDTO] = {}
        self._subscribed_ids: dict[int, FeedMode] = {}
        self._market_feed_connected: bool = False
        self._order_feed_connected: bool = False
        self._last_tick_at: datetime | None = None
        self._rest_latency_ms: float | None = None

        self._on_order_callbacks: list[Callable[[OrderDTO], None]] = []
        self._on_order_connect_callbacks: list[Callable[[], None]] = []
        self._on_tick_callbacks: list[Callable[[TickDTO], None]] = []

    def register_order_listener(
        self,
        on_order: Callable[[OrderDTO], None],
        on_connect: Callable[[], None] | None = None,
    ) -> None:
        self._on_order_callbacks.append(on_order)
        if on_connect:
            self._on_order_connect_callbacks.append(on_connect)

    def register_tick_listener(self, on_tick: Callable[[TickDTO], None]) -> None:
        self._on_tick_callbacks.append(on_tick)

    def record_rest_latency(self, elapsed_ms: float) -> None:
        self._rest_latency_ms = round(elapsed_ms, 1)

    def is_feed_stale(self) -> bool:
        """True if market is open and no tick arrived within stale_seconds."""
        phase = get_market_phase()
        if not phase["is_open"]:
            return False
        if not self._market_feed_connected or self._last_tick_at is None:
            return True
        return (datetime.now(timezone.utc) - self._last_tick_at).total_seconds() > self._stale_seconds

    def get_health(self) -> dict[str, object]:
        return {
            "rest_ok": self._auth.is_authenticated,
            "market_feed_connected": self._market_feed_connected,
            "order_feed_connected": self._order_feed_connected,
            "feed_stale": self.is_feed_stale(),
            "subscribed_count": len(self._subscribed_ids),
            "last_tick_at": self._last_tick_at.isoformat() if self._last_tick_at else None,
            "rest_latency_ms": self._rest_latency_ms,
        }

    def get_latest_tick(self, instrument_id: int) -> TickDTO | None:
        return self._latest_ticks.get(instrument_id)

    def get_all_ticks(self) -> dict[int, TickDTO]:
        return dict(self._latest_ticks)

    async def start(self) -> None:
        if not self._auth.is_authenticated:
            return

        def _on_tick(tick: TickDTO) -> None:
            self._market_feed_connected = True
            self._last_tick_at = datetime.now(timezone.utc)
            self._latest_ticks[tick.instrument_id] = tick
            self._bus.publish("tick", tick.model_dump())
            for cb in self._on_tick_callbacks:
                try:
                    cb(tick)
                except Exception as exc:
                    logger.exception("Tick listener failed: %s", exc)

        def _on_order_update(order: OrderDTO) -> None:
            self._order_feed_connected = True
            self._bus.publish("order_update", order.model_dump())
            for cb in self._on_order_callbacks:
                try:
                    cb(order)
                except Exception as exc:
                    logger.exception("Order listener failed: %s", exc)

        def _on_order_connect() -> None:
            self._order_feed_connected = True
            self._bus.emit_log("INFO", "STREAM", "Order-update WebSocket connected (running snapshot sync).")
            for cb in self._on_order_connect_callbacks:
                try:
                    cb()
                except Exception as exc:
                    logger.exception("Order connect listener failed: %s", exc)

        def _on_stream_error(message: str, close_code: int | None) -> None:
            self._market_feed_connected = False
            self._order_feed_connected = False
            self._bus.emit_log(
                "ERROR",
                "STREAM",
                f"WebSocket stream closed (code={close_code}): {message}",
            )
            if close_code == 4401:
                self._auth.mark_expired("WebSocket closed with 4401 (token expired).")

        try:
            await self._broker.start_streams(
                on_tick=_on_tick,
                on_order_update=_on_order_update,
                on_order_stream_connect=_on_order_connect,
                on_stream_error=_on_stream_error,
            )
            self._market_feed_connected = True
            self._bus.emit_log("INFO", "STREAM", "Started Sahi live market & order streams.")
        except BrokerError as exc:
            self._bus.emit_log("ERROR", "STREAM", f"Failed to start streams: {exc.message}")

    async def stop(self) -> None:
        self._market_feed_connected = False
        self._order_feed_connected = False
        await self._broker.stop_streams()

    async def subscribe(self, instrument_ids: list[int], mode: FeedMode = "QUOTE") -> None:
        clean_ids = [int(i) for i in instrument_ids if int(i) > 0]
        if not clean_ids:
            return
        for iid in clean_ids:
            self._subscribed_ids[iid] = mode

        if self._auth.is_authenticated:
            await self._broker.subscribe_instruments(clean_ids, mode=mode)
            # Warm initial snapshot via REST quotes so UI has immediate values even outside market hours
            try:
                t0 = time.perf_counter()
                quotes = await self._broker.get_quotes(clean_ids[:100])
                self.record_rest_latency((time.perf_counter() - t0) * 1000.0)
                for iid, tick in quotes.items():
                    self._latest_ticks[iid] = tick
                    self._bus.publish("tick", tick.model_dump())
            except BrokerError as exc:
                logger.debug("Initial quote warmup failed: %s", exc.message)

    async def unsubscribe(self, instrument_ids: list[int]) -> None:
        clean_ids = [int(i) for i in instrument_ids if int(i) > 0]
        for iid in clean_ids:
            self._subscribed_ids.pop(iid, None)
        if self._auth.is_authenticated and clean_ids:
            await self._broker.unsubscribe_instruments(clean_ids)
