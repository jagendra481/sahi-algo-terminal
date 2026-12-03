"""Reports, equity curve, Trade Journal, and CSV/Excel/PDF export endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import AppContainer, get_container
from app.models.database import get_db

router = APIRouter(prefix="/api/reports", tags=["reports"])


class JournalCreateBody(BaseModel):
    symbol: str
    trade_date: str
    pnl: float = 0.0
    tags: str = ""
    notes: str = ""


@router.get("/pnl")
async def get_pnl_report(
    db: AsyncSession = Depends(get_db),
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    return await container.report_service.get_pnl_report(db)


@router.get("/journal")
async def list_journal(
    db: AsyncSession = Depends(get_db),
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    return {"entries": await container.report_service.list_journal(db)}


@router.post("/journal")
async def add_journal(
    body: JournalCreateBody,
    db: AsyncSession = Depends(get_db),
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    entry = await container.report_service.add_journal(db, body.model_dump())
    return {"entry": entry}


@router.get("/export")
async def export_orders(
    format: str = Query(default="csv", pattern="^(csv|xlsx|pdf)$"),
    db: AsyncSession = Depends(get_db),
    container: AppContainer = Depends(get_container),
) -> Response:
    content, media_type, filename = await container.report_service.export_orders_bytes(db, fmt=format)
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/audit-csv")
async def export_audit_csv(
    db: AsyncSession = Depends(get_db),
    container: AppContainer = Depends(get_container),
) -> Response:
    content = await container.report_service.export_audit_csv(db)
    return Response(
        content=content,
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="sahi_audit_trail.csv"'},
    )
