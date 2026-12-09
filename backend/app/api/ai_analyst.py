"""Backend-only AI Analyst REST endpoints (suggestions, approvals, performance & audit)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.api.deps import AppContainer, get_container
from app.broker.base import BrokerError

router = APIRouter(prefix="/api/ai", tags=["ai-analyst"])


class AnalyzeRequestBody(BaseModel):
    instrument_id: int = 0
    symbol: str
    exchange_segment: str = "NSE"
    timeframe: str = "5m"
    include_chart_image: bool = False
    chart_image_base64: str | None = None
    force_refresh: bool = True


class SendToApprovalBody(BaseModel):
    lots: int = Field(default=1, ge=1, le=100)


class TestConnectionBody(BaseModel):
    provider: str | None = None
    model: str | None = None


@router.get("/config")
async def get_ai_config(container: AppContainer = Depends(get_container)) -> dict[str, object]:
    """Return AI Analyst model, rate/cost limits, usage, and second-opinion settings (never exposes API key)."""
    return container.ai_analyst.get_config()


@router.post("/test-connection")
async def test_ai_connection(
    body: TestConnectionBody | None = None,
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    """Send a tiny 'reply with the word OK' probe and return sanitized HTTP diagnostics."""
    return await container.ai_analyst.test_connection(
        provider_override=body.provider if body else None,
        model_override=body.model if body else None,
    )


@router.put("/config")
async def update_ai_config(
    body: dict[str, Any],
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    """Update AI Analyst model, sanity thresholds, limits, and second-opinion policy."""
    return {"ok": True, **container.ai_analyst.update_config(body)}


@router.post("/analyze")
async def analyze_instrument(
    body: AnalyzeRequestBody,
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    """Run on-demand AI Analyst structured market evaluation (never places orders)."""
    iid = body.instrument_id
    if iid <= 0:
        iid, _, _, _ = await container.order_manager._resolve_instrument_detail(
            body.exchange_segment, body.symbol
        )
    res = await container.ai_analyst.analyze(
        instrument_id=iid,
        symbol=body.symbol,
        exchange_segment=body.exchange_segment,
        timeframe=body.timeframe,
        trigger_type="MANUAL",
        include_chart_image=body.include_chart_image,
        chart_image_base64=body.chart_image_base64,
        force_refresh=body.force_refresh,
    )
    return res


@router.get("/latest")
async def get_latest_ai_suggestion(
    symbol: str = Query(...),
    exchange_segment: str = Query(default="NSE"),
    timeframe: str = Query(default="5m"),
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    """Return the most recent AI suggestion for symbol/timeframe if any."""
    key = f"{exchange_segment}:{symbol}:{timeframe}"
    item = container.ai_analyst._latest_by_symbol.get(key) or container.ai_analyst._latest_by_symbol.get(symbol)
    return {"suggestion": item}


@router.post("/suggestions/{suggestion_id}/send-to-approval")
async def send_ai_to_approval(
    suggestion_id: str,
    body: SendToApprovalBody,
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    """Send an AI suggestion into the normal Approve-Each-Trade & Risk Engine pipeline."""
    try:
        return await container.ai_analyst.send_suggestion_to_approval(suggestion_id, lots=body.lots)
    except BrokerError as exc:
        raise HTTPException(
            status_code=exc.status or 400,
            detail={"code": exc.code or "AI_SEND_ERROR", "message": exc.message},
        ) from exc


@router.post("/suggestions/{suggestion_id}/dismiss")
async def dismiss_ai_suggestion(
    suggestion_id: str,
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    """Dismiss an AI suggestion without placing or queuing any order."""
    try:
        return await container.ai_analyst.dismiss_suggestion(suggestion_id)
    except BrokerError as exc:
        raise HTTPException(
            status_code=exc.status or 404,
            detail={"code": exc.code or "AI_DISMISS_ERROR", "message": exc.message},
        ) from exc


@router.get("/performance")
async def get_ai_performance(
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    """Return Win Rate, Average R, and Strategy vs AI-filtered comparison."""
    return await container.ai_analyst.get_performance_report()


@router.get("/audit")
async def get_ai_audit_logs(
    limit: int = Query(default=50, ge=1, le=200),
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    """Return recent AI prompt/response/token/cost/latency audit logs."""
    return {"logs": await container.ai_analyst.get_audit_logs(limit=limit)}
