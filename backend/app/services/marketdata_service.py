"""Shared single-connection Market Data Engine using SahiFeed."""

from __future__ import annotations

import asyncio
from collections import deque
import logging
import time
from datetime import datetime, timezone
from typing import Any, Callable, Literal

from app.broker.base import BrokerAdapter, BrokerError, FeedMode, OrderDTO, TickDTO
from app.services.auth_service import AuthService, get_market_phase
from app.services.event_bus import EventBus

logger = logging.getLogger(__name__)

SAHI_WS_MAX_SUBSCRIPTIONS = 1000
FeedState = Literal["CONNECTED", "DEGRADED", "RECONNECTING", "DISCONNECTED"]
_RECONNECT_BACKOFF_SECONDS = (2, 5, 10, 20, 30)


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
        self._last_tick_at_by_id: dict[int, datetime] = {}
        self._tick_timestamps: deque[float] = deque(maxlen=5000)
        self._subscribed_ids: dict[int, FeedMode] = {}
        self.sahi_ticks_in: int = 0
        self.md_cache_updates: int = 0
        self.event_loop_lag_ms: float = 0.0
        self._market_feed_connected: bool = False
        self._order_feed_connected: bool = False
        self._last_tick_at: datetime | None = None
        self._connected_at: datetime | None = None
        self._rest_latency_ms: float | None = None

        self._state: FeedState = "DISCONNECTED"
        self._status_reason: str = "Sahi feed not started"
        self._last_ws_error: str | None = None
        self._last_close_code: int | None = None
        self._reconnect_attempts: int = 0
        self._next_reconnect_at: datetime | None = None
        self._rest_fallback_active: bool = False

        self._stopping: bool = False
        self._reconnect_task: asyncio.Task[None] | None = None
        self._fallback_task: asyncio.Task[None] | None = None
        self._on_tick_ref: Callable[[TickDTO], None] | None = None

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

    def _compute_state_and_reason(
        self, instrument_id: int | None = None
    ) -> tuple[FeedState, str, bool]:
        """Compute current feed state, human-readable reason, and staleness flag."""
        phase = get_market_phase()
        now = datetime.now(timezone.utc)

        if not self._auth.is_authenticated:
            reason = self._last_ws_error or "Sahi session not authenticated"
            return "DISCONNECTED", reason, bool(phase["is_open"])

        if not phase["is_open"]:
            if self._market_feed_connected:
                return "CONNECTED", f"Standby ({phase['phase']})", False
            if self._reconnect_task and not self._reconnect_task.done():
                return "RECONNECTING", self._status_reason, False
            return "DISCONNECTED", f"Standby ({phase['phase']})", False

        # Market is OPEN
        # 1. Per-instrument judgment when inspecting a specific order symbol
        if instrument_id is not None and instrument_id > 0:
            inst_ts = self._last_tick_at_by_id.get(instrument_id)
            if inst_ts is not None:
                age = (now - inst_ts).total_seconds()
                if age <= self._stale_seconds:
                    state: FeedState = (
                        "DEGRADED"
                        if (not self._market_feed_connected or self._last_ws_error)
                        else "CONNECTED"
                    )
                    via = "REST fallback" if not self._market_feed_connected else "WS stream"
                    return state, f"Instrument {instrument_id} fresh via {via} ({age:.1f}s ago)", False
                # Instrument had an older tick
                if not self._market_feed_connected:
                    return (
                        "RECONNECTING" if (self._reconnect_task and not self._reconnect_task.done()) else "DISCONNECTED",
                        f"Instrument {instrument_id} last tick {age:.0f}s ago ({inst_ts.isoformat()}); {self._status_reason}",
                        True,
                    )
                return (
                    "DEGRADED",
                    f"Instrument {instrument_id} last tick {age:.0f}s ago (> {self._stale_seconds}s limit)",
                    True,
                )
            # No tick recorded yet for this instrument
            if not self._market_feed_connected:
                return (
                    "RECONNECTING" if (self._reconnect_task and not self._reconnect_task.done()) else "DISCONNECTED",
                    f"No tick for instrument {instrument_id} and WebSocket disconnected ({self._status_reason})",
                    True,
                )
            return (
                "DEGRADED",
                f"No tick received yet for instrument {instrument_id} (subscribed={len(self._subscribed_ids)})",
                True,
            )

        # 2. Global feed health judgment
        if self._reconnect_task and not self._reconnect_task.done():
            return "RECONNECTING", self._status_reason, True

        if not self._market_feed_connected:
            return "DISCONNECTED", self._last_ws_error or self._status_reason, True

        if len(self._subscribed_ids) == 0:
            if self._last_ws_error:
                return "DEGRADED", self._last_ws_error, False
            return "CONNECTED", "WebSocket connected (0 active symbol subscriptions)", False

        if self._last_tick_at is None:
            if self._connected_at is not None and (now - self._connected_at).total_seconds() <= self._stale_seconds:
                return "CONNECTED", "WebSocket connected; awaiting initial ticks", False
            return (
                "DEGRADED",
                f"Connected with {len(self._subscribed_ids)} subscriptions, but 0 ticks received yet",
                True,
            )

        age = (now - self._last_tick_at).total_seconds()
        if age > self._stale_seconds:
            return (
                "DEGRADED",
                f"No tick on {len(self._subscribed_ids)} subscribed symbols for {age:.0f}s (limit {self._stale_seconds}s)",
                True,
            )

        if self._last_ws_error and self._state == "DEGRADED":
            return "DEGRADED", self._last_ws_error, False

        return "CONNECTED", f"Live stream active ({age:.1f}s since last tick)", False

    def is_feed_stale(self, instrument_id: int | None = None) -> bool:
        """True if market is open and overall feed or target instrument has no fresh quote."""
        _, _, stale = self._compute_state_and_reason(instrument_id)
        return stale

    def describe_staleness(self, instrument_id: int | None = None) -> str:
        """Human-readable diagnosis for logs, UI tooltips, and risk rejections."""
        state, reason, _ = self._compute_state_and_reason(instrument_id)
        last_global = self._last_tick_at.isoformat() if self._last_tick_at else "never"
        last_inst = (
            self._last_tick_at_by_id[instrument_id].isoformat()
            if instrument_id and instrument_id in self._last_tick_at_by_id
            else "never"
        )
        parts = [f"state={state}", f"reason={reason}"]
        if instrument_id:
            parts.append(f"instrument_last_tick={last_inst}")
        parts.append(f"overall_last_tick={last_global}")
        parts.append(f"subs={len(self._subscribed_ids)}/{SAHI_WS_MAX_SUBSCRIPTIONS}")
        if self._last_close_code is not None:
            parts.append(f"close_code={self._last_close_code}")
        if self._last_ws_error:
            parts.append(f"last_ws_error={self._last_ws_error}")
        return " | ".join(parts)

    def get_tick_rate_per_sec(self, window_seconds: float = 5.0) -> float:
        """Compute rolling tick rate (ticks/sec) over the recent window."""
        if not self._tick_timestamps or window_seconds <= 0:
            return 0.0
        cutoff = time.monotonic() - window_seconds
        recent = 0
        for ts in reversed(self._tick_timestamps):
            if ts >= cutoff:
                recent += 1
            else:
                break
        return round(recent / window_seconds, 2)

    def get_health(self) -> dict[str, object]:
        state, reason, stale = self._compute_state_and_reason()
        self._state = state
        self._status_reason = reason
        return {
            "rest_ok": self._auth.is_authenticated,
            "market_feed_connected": self._market_feed_connected,
            "order_feed_connected": self._order_feed_connected,
            "feed_stale": stale,
            "state": state,
            "status_reason": reason,
            "subscribed_count": len(self._subscribed_ids),
            "subscription_limit": SAHI_WS_MAX_SUBSCRIPTIONS,
            "last_tick_at": self._last_tick_at.isoformat() if self._last_tick_at else None,
            "tick_rate_per_sec": self.get_tick_rate_per_sec(),
            "rest_latency_ms": self._rest_latency_ms,
            "sahi_ticks_in": self.sahi_ticks_in,
            "md_cache_updates": self.md_cache_updates,
            "event_loop_lag_ms": self.event_loop_lag_ms,
            "last_ws_error": self._last_ws_error,
            "last_close_code": self._last_close_code,
            "reconnect_attempts": self._reconnect_attempts,
            "next_reconnect_at": (
                self._next_reconnect_at.isoformat() if self._next_reconnect_at else None
            ),
            "rest_fallback_active": self._rest_fallback_active,
        }

    def get_diagnostics(self) -> dict[str, object]:
        """Full per-instrument and overall WebSocket diagnostics payload."""
        health = self.get_health()
        per_inst = {
            str(iid): {
                "mode": self._subscribed_ids.get(iid, "NONE"),
                "last_tick_at": ts.isoformat(),
                "source": (
                    self._latest_ticks[iid].source
                    if iid in self._latest_ticks
                    else "unknown"
                ),
                "ltp": (
                    self._latest_ticks[iid].last_trade_price
                    if iid in self._latest_ticks
                    else None
                ),
            }
            for iid, ts in sorted(self._last_tick_at_by_id.items())
        }
        health["per_instrument"] = per_inst
        health["subscribed_ids"] = list(self._subscribed_ids.keys())
        return health

    def get_latest_tick(self, instrument_id: int) -> TickDTO | None:
        return self._latest_ticks.get(instrument_id)

    def get_all_ticks(self) -> dict[int, TickDTO]:
        return dict(self._latest_ticks)

    def _record_tick(self, tick: TickDTO, *, from_rest: bool = False) -> None:
        now = datetime.now(timezone.utc)
        now_ms = int(now.timestamp() * 1000)
        tick.source = "sahi_rest" if from_rest else "sahi_ws"
        tick.received_at_ms = now_ms
        self._tick_timestamps.append(time.monotonic())
        self.sahi_ticks_in += 1
        if not from_rest:
            self._market_feed_connected = True
            self._state = "CONNECTED"
            self._last_ws_error = None
            self._reconnect_attempts = 0
            self._next_reconnect_at = None
        self._last_tick_at = now
        self._last_tick_at_by_id[tick.instrument_id] = now
        self._latest_ticks[tick.instrument_id] = tick
        self.md_cache_updates += 1
        self._bus.enqueue_tick(tick.instrument_id, tick.model_dump())
        for cb in self._on_tick_callbacks:
            try:
                cb(tick)
            except Exception as exc:
                logger.exception("Tick listener failed: %s", exc)

    async def ensure_fresh_quote(self, instrument_id: int) -> tuple[bool, TickDTO | None, str]:
        """Check instrument freshness, attempting REST quote fallback before rejecting an order."""
        phase = get_market_phase()
        existing = self._latest_ticks.get(instrument_id)
        if not phase["is_open"]:
            return True, existing, f"Market phase is {phase['phase']}"

        now = datetime.now(timezone.utc)
        inst_ts = self._last_tick_at_by_id.get(instrument_id)
        if inst_ts is not None and (now - inst_ts).total_seconds() <= self._stale_seconds:
            return True, existing, f"Fresh tick { (now - inst_ts).total_seconds():.1f}s ago"

        # Fetch REST quote fallback if authenticated & we know the instrument_id
        if instrument_id > 0 and self._auth.is_authenticated:
            try:
                t0 = time.perf_counter()
                quotes = await self._broker.get_quotes([instrument_id])
                self.record_rest_latency((time.perf_counter() - t0) * 1000.0)
                q = quotes.get(instrument_id)
                if q is not None and q.last_trade_price > 0:
                    self._record_tick(q, from_rest=True)
                    return True, q, "Fresh quote fetched via REST fallback"
            except BrokerError as exc:
                self._last_ws_error = self._last_ws_error or f"REST fallback error: {exc.message}"
                logger.warning("REST quote fallback failed for %s: %s", instrument_id, exc.message)

        return False, existing, self.describe_staleness(instrument_id)

    async def start(self, *, resubscribe: bool = False) -> None:
        if not self._auth.is_authenticated:
            self._state = "DISCONNECTED"
            self._status_reason = "Sahi session not authenticated"
            return

        self._stopping = False

        def _on_tick(tick: TickDTO) -> None:
            self._record_tick(tick, from_rest=False)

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
            self._last_ws_error = message
            self._last_close_code = close_code
            if close_code == 4401:
                self._market_feed_connected = False
                self._order_feed_connected = False
                self._state = "DISCONNECTED"
                self._status_reason = f"Token expired (4401): {message}"
                self._auth.mark_expired("WebSocket closed with 4401 (token expired).")
                return

            # Non-fatal batch subscribe rejection (server keeps WS open for other IDs)
            if close_code is None and message.startswith("Stream error:"):
                self._state = "DEGRADED"
                self._status_reason = message
                self._bus.emit_log("WARNING", "STREAM", f"Subscription batch warning: {message}")
                self._publish_heartbeat()
                return

            self._market_feed_connected = False
            self._order_feed_connected = False
            self._state = "RECONNECTING"
            self._status_reason = f"Stream closed (code={close_code}): {message}"
            self._bus.emit_log(
                "ERROR",
                "STREAM",
                f"WebSocket stream closed (code={close_code}): {message}",
            )
            self._publish_heartbeat()
            if not self._stopping:
                self._schedule_reconnect()

        try:
            await self._broker.start_streams(
                on_tick=_on_tick,
                on_order_update=_on_order_update,
                on_order_stream_connect=_on_order_connect,
                on_stream_error=_on_stream_error,
            )
            self._market_feed_connected = True
            self._connected_at = datetime.now(timezone.utc)
            self._state = "CONNECTED"
            self._status_reason = "Connected to Sahi live streams"
            self._last_ws_error = None
            self._last_close_code = None
            self._reconnect_attempts = 0
            self._next_reconnect_at = None
            self._bus.emit_log("INFO", "STREAM", "Started Sahi live market & order streams.")

            # Start REST fallback watchdog loop if running inside event loop
            if self._fallback_task is None or self._fallback_task.done():
                try:
                    self._fallback_task = asyncio.create_task(self._fallback_loop())
                except RuntimeError:
                    pass

            if resubscribe and self._subscribed_ids:
                await self._resubscribe_all_and_warm()

            self._publish_heartbeat()
        except BrokerError as exc:
            self._market_feed_connected = False
            self._state = "RECONNECTING"
            self._status_reason = f"Failed to start streams: {exc.message}"
            self._last_ws_error = exc.message
            self._bus.emit_log("ERROR", "STREAM", self._status_reason)
            if not self._stopping:
                self._schedule_reconnect()

    def _publish_heartbeat(self) -> None:
        self._bus.publish(
            "heartbeat",
            {
                "session": self._auth.get_status(),
                "feed": self.get_health(),
            },
        )

    def _schedule_reconnect(self) -> None:
        if self._stopping or not self._auth.is_authenticated:
            return
        if self._reconnect_task is not None and not self._reconnect_task.done():
            return
        try:
            self._reconnect_task = asyncio.create_task(self._reconnect_loop())
        except RuntimeError:
            pass

    async def _reconnect_loop(self) -> None:
        while not self._stopping and self._auth.is_authenticated:
            idx = min(self._reconnect_attempts, len(_RECONNECT_BACKOFF_SECONDS) - 1)
            delay = _RECONNECT_BACKOFF_SECONDS[idx]
            self._reconnect_attempts += 1
            self._state = "RECONNECTING"
            self._next_reconnect_at = datetime.fromtimestamp(
                time.time() + delay, tz=timezone.utc
            )
            self._status_reason = (
                f"Reconnecting attempt #{self._reconnect_attempts} in {delay}s"
            )
            self._publish_heartbeat()
            await asyncio.sleep(delay)
            if self._stopping or not self._auth.is_authenticated:
                return
            try:
                await self._broker.stop_streams()
            except Exception:
                pass
            await self.start(resubscribe=True)
            if self._market_feed_connected:
                self._bus.emit_log(
                    "INFO",
                    "STREAM",
                    f"Feed reconnected after {self._reconnect_attempts} attempt(s); re-subscribed {len(self._subscribed_ids)} symbol(s).",
                )
                return

    async def _fallback_loop(self) -> None:
        """Poll REST quotes while WS is degraded/disconnected during live market hours."""
        while not self._stopping:
            await asyncio.sleep(15)
            if self._stopping or not self._auth.is_authenticated or not self._subscribed_ids:
                self._rest_fallback_active = False
                continue
            phase = get_market_phase()
            if not phase["is_open"]:
                self._rest_fallback_active = False
                continue
            if not self._market_feed_connected or self.is_feed_stale():
                self._rest_fallback_active = True
                await self._warm_quotes(list(self._subscribed_ids.keys())[:100])
                self._publish_heartbeat()
            else:
                self._rest_fallback_active = False

    async def _resubscribe_all_and_warm(self) -> None:
        by_mode: dict[FeedMode, list[int]] = {"LTP": [], "QUOTE": [], "DEPTH": []}
        for iid, mode in self._subscribed_ids.items():
            by_mode[mode].append(iid)
        for mode, ids in by_mode.items():
            if ids:
                try:
                    await self._broker.subscribe_instruments(ids, mode=mode)
                except BrokerError as exc:
                    logger.warning("Reconnect resubscribe warning (%s): %s", mode, exc.message)
        await self._warm_quotes(list(self._subscribed_ids.keys())[:100])

    async def _warm_quotes(self, ids: list[int]) -> None:
        if not ids or not self._auth.is_authenticated:
            return
        try:
            t0 = time.perf_counter()
            quotes = await self._broker.get_quotes(ids[:100])
            self.record_rest_latency((time.perf_counter() - t0) * 1000.0)
            for q in quotes.values():
                self._record_tick(q, from_rest=True)
        except BrokerError as exc:
            logger.debug("Quote warmup failed: %s", exc.message)

    async def reconnect(self) -> dict[str, object]:
        """Manually restart streams, clear stale errors, resubscribe, and warm quotes."""
        if self._reconnect_task and not self._reconnect_task.done():
            self._reconnect_task.cancel()
            self._reconnect_task = None
        self._reconnect_attempts = 0
        self._next_reconnect_at = None
        self._last_ws_error = None
        self._last_close_code = None
        try:
            await self._broker.stop_streams()
        except Exception:
            pass
        self._market_feed_connected = False
        self._order_feed_connected = False
        await self.start(resubscribe=True)
        return self.get_health()

    async def stop(self) -> None:
        self._stopping = True
        for task in (self._reconnect_task, self._fallback_task):
            if task is not None and not task.done():
                task.cancel()
        self._reconnect_task = None
        self._fallback_task = None
        self._market_feed_connected = False
        self._order_feed_connected = False
        self._state = "DISCONNECTED"
        self._status_reason = "Feed stopped"
        await self._broker.stop_streams()

    async def subscribe(self, instrument_ids: list[int], mode: FeedMode = "QUOTE") -> None:
        # Deduplicate while preserving order and ignoring invalid/non-positive IDs
        deduped = list(dict.fromkeys(int(i) for i in instrument_ids if int(i) > 0))
        if not deduped:
            return

        new_or_changed = [
            iid for iid in deduped if self._subscribed_ids.get(iid) != mode
        ]
        if not new_or_changed:
            # Already subscribed at exact mode; only ensure cached ticks exist
            missing_ticks = [iid for iid in deduped if iid not in self._latest_ticks]
            if missing_ticks and self._auth.is_authenticated:
                await self._warm_quotes(missing_ticks)
            return

        # Enforce Sahi single-connection 1000-instrument cap across all pages
        to_send: list[int] = []
        for iid in new_or_changed:
            if iid in self._subscribed_ids or len(self._subscribed_ids) < SAHI_WS_MAX_SUBSCRIPTIONS:
                self._subscribed_ids[iid] = mode
                to_send.append(iid)
            else:
                self._last_ws_error = (
                    f"Subscription cap ({SAHI_WS_MAX_SUBSCRIPTIONS}) reached; skipped {iid}"
                )
                self._bus.emit_log("WARNING", "STREAM", self._last_ws_error)
                break

        if self._auth.is_authenticated and to_send:
            await self._broker.subscribe_instruments(to_send, mode=mode)
            await self._warm_quotes(to_send)

    async def unsubscribe(self, instrument_ids: list[int]) -> None:
        clean_ids = list(
            dict.fromkeys(
                int(i) for i in instrument_ids if int(i) > 0 and int(i) in self._subscribed_ids
            )
        )
        for iid in clean_ids:
            self._subscribed_ids.pop(iid, None)
        if self._auth.is_authenticated and clean_ids:
            await self._broker.unsubscribe_instruments(clean_ids)
