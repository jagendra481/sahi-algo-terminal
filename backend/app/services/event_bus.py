"""In-process async event bus with 8Hz coalesced WebSocket market-data batching."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any


class EventBus:
    """Broadcasts real-time events cleanly to all connected browser WebSocket queues."""

    def __init__(self, max_log_history: int = 250) -> None:
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._listeners: dict[str, list[Callable[[dict[str, Any]], None]]] = {}
        self._log_history: deque[dict[str, Any]] = deque(maxlen=max_log_history)
        self._error_history: deque[dict[str, Any]] = deque(maxlen=100)

        # Coalesced market-data batch buffer (flushed ~8x/sec in production loop)
        self._dirty_ticks: dict[int, dict[str, Any]] = {}
        self._dirty_candles: dict[tuple[int, str], dict[str, Any]] = {}
        self._pump_task: asyncio.Task[None] | None = None
        self._pump_interval_s: float = 0.125

        # Pipeline telemetry counters
        self.ws_batches_sent: int = 0
        self.ws_ticks_sent: int = 0
        self.ws_candles_sent: int = 0
        self.ws_dropped_frames: int = 0
        self.ws_max_queue_size: int = 0

    @property
    def connected_clients(self) -> int:
        return len(self._subscribers)

    @property
    def batch_pump_running(self) -> bool:
        return self._pump_task is not None and not self._pump_task.done()

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=500)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[dict[str, Any]]) -> None:
        self._subscribers.discard(q)

    def register_listener(self, event_type: str, callback: Callable[[dict[str, Any]], None]) -> None:
        """Subscribe an internal backend callback for synchronous in-process event notifications."""
        lst = self._listeners.setdefault(event_type, [])
        if callback not in lst:
            lst.append(callback)

    def start_batch_pump(self, interval_s: float = 0.125) -> None:
        self._pump_interval_s = max(0.05, interval_s)
        if self._pump_task is not None and not self._pump_task.done():
            return
        try:
            self._pump_task = asyncio.create_task(self._batch_pump_loop())
        except RuntimeError:
            pass

    async def stop_batch_pump(self) -> None:
        if self._pump_task is not None and not self._pump_task.done():
            self._pump_task.cancel()
        self._pump_task = None
        self.flush_market_batch()

    async def _batch_pump_loop(self) -> None:
        while True:
            await asyncio.sleep(self._pump_interval_s)
            self.flush_market_batch()

    def enqueue_tick(self, instrument_id: int, tick_payload: dict[str, Any]) -> None:
        """Buffer latest tick per instrument, or publish immediately when pump is inactive."""
        if self.batch_pump_running:
            self._dirty_ticks[instrument_id] = tick_payload
        else:
            self.ws_ticks_sent += 1
            self.publish("tick", tick_payload)

    def enqueue_candle(
        self, instrument_id: int, timeframe: str, candle_payload: dict[str, Any]
    ) -> None:
        """Buffer latest candle per (instrument, timeframe) for throttled browser delivery."""
        entry = {
            "instrument_id": instrument_id,
            "timeframe": timeframe,
            "candle": candle_payload,
        }
        if self.batch_pump_running:
            self._dirty_candles[(instrument_id, timeframe)] = entry
        else:
            self.ws_candles_sent += 1
            self.publish("candle_update", entry)

    def flush_market_batch(self) -> int:
        """Send coalesced changed ticks + candles as 1 compact frame to all connected browsers."""
        if not self._dirty_ticks and not self._dirty_candles:
            return 0
        ticks_list = list(self._dirty_ticks.values())
        candles_list = list(self._dirty_candles.values())
        self._dirty_ticks.clear()
        self._dirty_candles.clear()

        self.ws_batches_sent += 1
        self.ws_ticks_sent += len(ticks_list)
        self.ws_candles_sent += len(candles_list)
        self.publish(
            "market_batch",
            {"ticks": ticks_list, "candles": candles_list},
        )
        return len(ticks_list) + len(candles_list)

    def publish(self, event_type: str, payload: dict[str, Any]) -> None:
        """Non-blocking publish to all active WebSocket consumers."""
        msg = {
            "type": event_type,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "data": payload,
        }
        if event_type == "log_event":
            self._log_history.append(msg)
            lvl = str(payload.get("level", "")).upper()
            if lvl in ("ERROR", "CRITICAL"):
                self._error_history.append(msg)

        stale: list[asyncio.Queue[dict[str, Any]]] = []
        for q in self._subscribers:
            q_sz = q.qsize()
            if q_sz > self.ws_max_queue_size:
                self.ws_max_queue_size = q_sz
            if q.full():
                try:
                    q.get_nowait()  # drop oldest frame on slow consumer
                    self.ws_dropped_frames += 1
                except asyncio.QueueEmpty:
                    pass
            try:
                q.put_nowait(msg)
            except Exception:
                stale.append(q)
        for q in stale:
            self._subscribers.discard(q)

        for cb in self._listeners.get(event_type, ()):
            try:
                cb(payload)
            except Exception:
                pass

    def get_metrics(self) -> dict[str, int]:
        max_cur = max((q.qsize() for q in self._subscribers), default=0)
        return {
            "ws_connected_clients": len(self._subscribers),
            "ws_batches_sent": self.ws_batches_sent,
            "ws_ticks_sent": self.ws_ticks_sent,
            "ws_candles_sent": self.ws_candles_sent,
            "ws_dropped_frames": self.ws_dropped_frames,
            "ws_max_queue_size": max(self.ws_max_queue_size, max_cur),
            "ws_current_queue_size": max_cur,
            "dirty_ticks_pending": len(self._dirty_ticks),
            "dirty_candles_pending": len(self._dirty_candles),
        }

    def emit_log(
        self,
        level: str,
        category: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Convenience helper to publish a UI console log event."""
        self.publish(
            "log_event",
            {
                "level": level.upper(),
                "category": category.upper(),
                "message": message,
                "details": details or {},
            },
        )

    def get_recent_logs(self) -> list[dict[str, Any]]:
        return list(self._log_history)

    def get_recent_errors(self, limit: int = 20) -> list[dict[str, Any]]:
        items = list(self._error_history)
        if limit > 0:
            items = items[-limit:]
        return list(reversed(items))
