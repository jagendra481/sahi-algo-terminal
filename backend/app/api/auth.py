"""Authentication, session status, and execution mode (PAPER/LIVE) endpoints."""

from __future__ import annotations

from typing import Literal
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.deps import AppContainer, get_container
from app.broker.base import BrokerError, KeyType

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginRequest(BaseModel):
    key_id: str = Field(min_length=3)
    secret: str = Field(min_length=5)
    key_type: KeyType = "REGULAR"
    totp_code: str | None = None
    totp_secret: str | None = None
    scopes: list[str] | None = None


class ModeSwitchRequest(BaseModel):
    mode: Literal["PAPER", "LIVE"]
    confirm_live: bool = False


@router.post("/login")
async def login(
    body: LoginRequest,
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    """Authenticate with Sahi API key (Regular or TOTP) and start live streams."""
    try:
        info = await container.auth_service.login(
            key_id=body.key_id,
            secret=body.secret,
            key_type=body.key_type,
            totp_code=body.totp_code,
            totp_secret=body.totp_secret,
            scopes=body.scopes,
        )
        await container.marketdata_service.start()
        await container.portfolio_service.sync_orders()
        return {
            "ok": True,
            "session": container.auth_service.get_status(),
            "user": {"user_id": info.user_id, "name": info.user_name},
        }
    except BrokerError as exc:
        raise HTTPException(
            status_code=exc.status or 400,
            detail={"code": exc.code or "AUTH_ERROR", "message": exc.message, "hint": exc.hint},
        ) from exc


@router.post("/logout")
async def logout(container: AppContainer = Depends(get_container)) -> dict[str, object]:
    """Logout, clear cached token, stop live streams, and revert to PAPER mode."""
    await container.marketdata_service.stop()
    await container.auth_service.logout()
    return {"ok": True, "session": container.auth_service.get_status()}


@router.get("/status")
async def auth_status(container: AppContainer = Depends(get_container)) -> dict[str, object]:
    """Return session, token expiry, market hours, and feed health."""
    return {
        "session": container.auth_service.get_status(),
        "feed": container.marketdata_service.get_health(),
        "instruments": container.instrument_service.status,
        "rate_limits": container.rate_limiter.get_usage_snapshot(),
    }


@router.post("/mode")
async def switch_mode(
    body: ModeSwitchRequest,
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    """Switch between PAPER (default) and LIVE trading modes."""
    try:
        mode = container.auth_service.set_execution_mode(
            body.mode, confirm_live=body.confirm_live
        )
        return {"ok": True, "execution_mode": mode, "session": container.auth_service.get_status()}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"code": "CONFIRMATION_REQUIRED", "message": str(exc)}) from exc
