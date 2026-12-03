"""Risk limits, Global Kill Switch, and risk rejection log endpoints."""

from __future__ import annotations

from typing import Any
from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.api.deps import AppContainer, get_container

router = APIRouter(prefix="/api/risk", tags=["risk"])


class KillSwitchBody(BaseModel):
    reason: str = "Manual Global Kill Switch"
    square_off_positions: bool = True


@router.get("/status")
async def get_risk_status(container: AppContainer = Depends(get_container)) -> dict[str, object]:
    return container.risk_engine.get_status()


@router.put("/limits")
async def update_risk_limits(
    updates: dict[str, Any],
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    container.risk_engine.update_limits(updates)
    return container.risk_engine.get_status()


@router.post("/kill-switch")
async def trigger_kill_switch(
    body: KillSwitchBody,
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    return await container.risk_engine.trigger_kill_switch(
        reason=body.reason,
        square_off_positions=body.square_off_positions,
    )


@router.post("/reset-kill-switch")
async def reset_kill_switch(container: AppContainer = Depends(get_container)) -> dict[str, object]:
    container.risk_engine.reset_kill_switch()
    return container.risk_engine.get_status()
