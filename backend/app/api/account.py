"""Account profile, funds, and PAPER virtual balance management endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.deps import AppContainer, get_container
from app.broker.base import BrokerError

router = APIRouter(prefix="/api/account", tags=["account"])


class PaperResetRequest(BaseModel):
    initial_capital: float = Field(default=1_000_000.0, gt=0.0, le=1_000_000_000.0)


@router.get("/profile")
async def get_profile(container: AppContainer = Depends(get_container)) -> dict[str, object]:
    if not container.auth_service.is_authenticated:
        return {"user_id": "PAPER-DEMO", "name": "Paper Mode Session", "authenticated": False}
    try:
        profile = await container.broker.get_profile()
        return {"user_id": profile.user_id, "name": profile.name, "authenticated": True}
    except BrokerError as exc:
        raise HTTPException(
            status_code=exc.status or 400,
            detail={"code": exc.code or "PROFILE_ERROR", "message": exc.message},
        ) from exc


@router.get("/funds")
async def get_funds(container: AppContainer = Depends(get_container)) -> dict[str, object]:
    try:
        funds = await container.portfolio_service.get_funds()
        summary = await container.portfolio_service.get_dashboard_summary(
            active_strategies_count=container.strategy_runner.active_count
        )
        return {
            "account_mode": container.auth_service.execution_mode,
            "funds": funds.model_dump(),
            "summary": summary,
        }
    except BrokerError as exc:
        raise HTTPException(
            status_code=exc.status or 400,
            detail={"code": exc.code or "FUNDS_ERROR", "message": exc.message},
        ) from exc


@router.post("/paper/reset")
async def reset_paper_account(
    body: PaperResetRequest = PaperResetRequest(),
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    """Reset PaperBroker virtual funds, simulated orders, trades, and positions."""
    container.paper_broker.reset(initial_capital=body.initial_capital)
    container.event_bus.emit_log(
        "INFO",
        "PAPER",
        f"Reset PAPER virtual account balance to ₹{body.initial_capital:,.2f}.",
    )
    funds = container.paper_broker.get_funds()
    summary = await container.portfolio_service.get_dashboard_summary(
        active_strategies_count=container.strategy_runner.active_count
    )
    return {
        "ok": True,
        "account_mode": "PAPER",
        "initial_capital": body.initial_capital,
        "funds": funds.model_dump(),
        "summary": summary,
    }
