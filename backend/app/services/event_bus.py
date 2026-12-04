"""In-process async event bus bridging backend services to WebSocket clients."""

from __future__ import annotations

import asyncio
from collections import deque
from datetime import datetime, timezone
from typing import Any


class EventBus:
    """Broadcasts real-time events to subscribed async WebSocket queues."""

    def __init__(self, max_log_history: int = 250) -> None:
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._log_history: deque[dict[str, Any]] = deque(maxlen=max_log_history)
        self._error_history: deque[dict[str, Any]] = deque(maxlen=100)

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=500)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[dict[str, Any]]) -> None:
        self._subscribers.discard(q)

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
            if q.full():
                try:
                    q.get_nowait()  # drop oldest frame on slow consumer
                except asyncio.QueueEmpty:
                    pass
            try:
                q.put_nowait(msg)
            except Exception:
                stale.append(q)
        for q in stale:
            self._subscribers.discard(q)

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
