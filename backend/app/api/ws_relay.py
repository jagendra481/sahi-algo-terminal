"""Multiplexed WebSocket relay streaming ticks, orders, session status, and logs to the UI."""

from __future__ import annotations

import asyncio
from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.api.deps import AppContainer

router = APIRouter(tags=["websocket"])


@router.websocket("/ws")
async def websocket_relay(websocket: WebSocket) -> None:
    """Stream real-time backend events to the React terminal."""
    await websocket.accept()
    container: AppContainer = websocket.app.state.container
    queue = container.event_bus.subscribe()

    # Send initial state snapshot immediately on connect
    await websocket.send_json(
        {
            "type": "session_status",
            "data": container.auth_service.get_status(),
        }
    )
    for log_msg in container.event_bus.get_recent_logs()[-50:]:
        await websocket.send_json(log_msg)

    try:
        while True:
            try:
                msg = await asyncio.wait_for(queue.get(), timeout=15.0)
                await websocket.send_json(msg)
            except asyncio.TimeoutError:
                await websocket.send_json(
                    {
                        "type": "heartbeat",
                        "data": {
                            "session": container.auth_service.get_status(),
                            "feed": container.marketdata_service.get_health(),
                        },
                    }
                )
    except WebSocketDisconnect:
        pass
    finally:
        container.event_bus.unsubscribe(queue)
