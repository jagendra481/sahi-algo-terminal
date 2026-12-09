"""Settings, notification channels, and static IP diagnostics endpoints."""

from __future__ import annotations

from typing import Any
import httpx
from fastapi import APIRouter, Depends

from app.api.deps import AppContainer, get_container

router = APIRouter(prefix="/api/settings", tags=["settings"])


@router.get("")
async def get_settings_view(container: AppContainer = Depends(get_container)) -> dict[str, object]:
    return {
        "session": container.auth_service.get_status(),
        "risk": container.risk_engine.get_status(),
        "alerts": container.alert_service.get_public_config(),
        "reconciliation": container.reconciliation_service.get_status(),
        "ai_analyst": container.ai_analyst.get_config(),
        "default_product_type": container.settings.default_product_type,
        "feed_stale_seconds": container.settings.feed_stale_seconds,
    }


@router.get("/egress-ip")
async def detect_egress_ip() -> dict[str, object]:
    """Detect public outbound IPv4 address for Sahi static IP registration."""
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get("https://api.ipify.org?format=json")
            resp.raise_for_status()
            return {"ok": True, "ip": resp.json().get("ip")}
    except Exception as exc:
        return {"ok": False, "ip": None, "error": str(exc)}


@router.put("")
async def update_settings_view(
    body: dict[str, Any],
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    if "risk_limits" in body and isinstance(body["risk_limits"], dict):
        container.risk_engine.update_limits(body["risk_limits"])
    if "alerts" in body and isinstance(body["alerts"], dict):
        container.alert_service.update_channels(body["alerts"])
    if "ai_analyst" in body and isinstance(body["ai_analyst"], dict):
        container.ai_analyst.update_config(body["ai_analyst"])
    return await get_settings_view(container)


@router.post("/test-alert")
async def test_alert(container: AppContainer = Depends(get_container)) -> dict[str, object]:
    res = await container.alert_service.send_alert(
        "TEST", "Test notification from SahiQuant Algorithmic Terminal."
    )
    return {"ok": True, "dispatched": res}
