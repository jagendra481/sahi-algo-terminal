"""P&L analytics, Trade Journal, Audit CSV, and Excel/PDF export service."""

from __future__ import annotations

import csv
import io
from collections import defaultdict
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import openpyxl
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tables import AuditLog, JournalEntry, OrderRecord, Strategy

IST = ZoneInfo("Asia/Kolkata")


class ReportService:
    """Computes P&L breakdowns, journal entries, and CSV/Excel/PDF exports."""

    async def get_pnl_report(self, db: AsyncSession) -> dict[str, Any]:
        ord_res = await db.execute(select(OrderRecord).order_by(OrderRecord.created_at_ms.asc()))
        orders = list(ord_res.scalars().all())
        strat_res = await db.execute(select(Strategy))
        strategies = list(strat_res.scalars().all())

        daily_pnl: dict[str, float] = defaultdict(float)
        weekly_pnl: dict[str, float] = defaultdict(float)
        monthly_pnl: dict[str, float] = defaultdict(float)

        # Pair filled buy/sell cashflows per symbol for realized P&L curve
        open_qty: dict[str, int] = defaultdict(int)
        avg_px: dict[str, float] = defaultdict(float)

        for o in orders:
            if o.status != "Completed" or o.filled_qty <= 0:
                continue
            px = o.avg_price or o.price
            q = o.filled_qty if o.txn_type == "B" else -o.filled_qty
            sym = o.symbol
            cur_q = open_qty[sym]
            realized = 0.0

            if cur_q == 0 or (cur_q > 0 and q > 0) or (cur_q < 0 and q < 0):
                tot = abs(cur_q) + abs(q)
                avg_px[sym] = ((abs(cur_q) * avg_px[sym]) + (abs(q) * px)) / tot
                open_qty[sym] = cur_q + q
            else:
                closed = min(abs(cur_q), abs(q))
                sign = 1 if cur_q > 0 else -1
                realized = closed * (px - avg_px[sym]) * sign
                open_qty[sym] = cur_q + q
                if open_qty[sym] == 0:
                    avg_px[sym] = 0.0
                elif (cur_q > 0 > open_qty[sym]) or (cur_q < 0 < open_qty[sym]):
                    avg_px[sym] = px

            if realized != 0.0 and o.created_at_ms > 0:
                dt = datetime.fromtimestamp(o.created_at_ms / 1000.0, tz=IST)
                daily_pnl[dt.strftime("%Y-%m-%d")] += realized
                weekly_pnl[dt.strftime("%Y-W%W")] += realized
                monthly_pnl[dt.strftime("%Y-%m")] += realized

        cum = 0.0
        equity_curve = []
        for d in sorted(daily_pnl.keys()):
            cum += daily_pnl[d]
            equity_curve.append({"date": d, "day_pnl": round(daily_pnl[d], 2), "cumulative_pnl": round(cum, 2)})

        return {
            "daily": [{"period": k, "pnl": round(v, 2)} for k, v in sorted(daily_pnl.items())],
            "weekly": [{"period": k, "pnl": round(v, 2)} for k, v in sorted(weekly_pnl.items())],
            "monthly": [{"period": k, "pnl": round(v, 2)} for k, v in sorted(monthly_pnl.items())],
            "equity_curve": equity_curve,
            "by_strategy": [
                {
                    "id": s.id,
                    "name": s.name,
                    "kind": s.kind,
                    "status": s.status,
                    "realised_pnl": round(s.realised_pnl, 2),
                }
                for s in strategies
            ],
        }

    async def export_orders_bytes(self, db: AsyncSession, fmt: str = "csv") -> tuple[bytes, str, str]:
        res = await db.execute(select(OrderRecord).order_by(OrderRecord.created_at_ms.desc()))
        orders = list(res.scalars().all())
        headers = ["order_id", "mode", "segment", "symbol", "side", "type", "product", "qty", "filled_qty", "avg_price", "status"]
        rows = [
            [
                o.order_id,
                o.execution_mode,
                o.exchange_segment,
                o.symbol,
                o.txn_type,
                o.order_type,
                o.product,
                o.qty,
                o.filled_qty,
                o.avg_price or o.price,
                o.status,
            ]
            for o in orders
        ]

        if fmt == "xlsx":
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = "Orders Report"
            ws.append(headers)
            for r in rows:
                ws.append(r)
            buf = io.BytesIO()
            wb.save(buf)
            return buf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "sahi_orders_report.xlsx"

        if fmt == "pdf":
            buf = io.BytesIO()
            c = canvas.Canvas(buf, pagesize=A4)
            y = 800
            c.setFont("Helvetica-Bold", 12)
            c.drawString(40, y, "SahiQuant Terminal — Order & Execution Report")
            y -= 24
            c.setFont("Helvetica", 8)
            c.drawString(40, y, " | ".join(headers[:8]))
            y -= 14
            for r in rows[:45]:
                c.drawString(40, y, " | ".join(str(x) for x in r[:8]))
                y -= 12
                if y < 40:
                    c.showPage()
                    y = 800
            c.save()
            return buf.getvalue(), "application/pdf", "sahi_orders_report.pdf"

        sbuf = io.StringIO()
        writer = csv.writer(sbuf)
        writer.writerow(headers)
        writer.writerows(rows)
        return sbuf.getvalue().encode("utf-8"), "text/csv", "sahi_orders_report.csv"

    async def export_audit_csv(self, db: AsyncSession) -> bytes:
        res = await db.execute(select(AuditLog).order_by(AuditLog.timestamp.desc()).limit(2000))
        logs = list(res.scalars().all())
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["id", "timestamp", "level", "category", "mode", "message", "details"])
        for l in logs:
            writer.writerow([l.id, l.timestamp.isoformat() if l.timestamp else "", l.level, l.category, l.execution_mode, l.message, l.details_json or ""])
        return buf.getvalue().encode("utf-8")

    async def list_journal(self, db: AsyncSession) -> list[dict[str, Any]]:
        res = await db.execute(select(JournalEntry).order_by(JournalEntry.created_at.desc()))
        entries = list(res.scalars().all())
        return [
            {
                "id": e.id,
                "symbol": e.symbol,
                "trade_date": e.trade_date,
                "pnl": e.pnl,
                "tags": e.tags,
                "notes": e.notes,
                "created_at": e.created_at.isoformat() if e.created_at else None,
            }
            for e in entries
        ]

    async def add_journal(self, db: AsyncSession, body: dict[str, Any]) -> dict[str, Any]:
        entry = JournalEntry(
            symbol=str(body.get("symbol", "")),
            trade_date=str(body.get("trade_date", "")),
            pnl=float(body.get("pnl", 0.0)),
            tags=str(body.get("tags", "")),
            notes=str(body.get("notes", "")),
        )
        db.add(entry)
        await db.commit()
        await db.refresh(entry)
        return {
            "id": entry.id,
            "symbol": entry.symbol,
            "trade_date": entry.trade_date,
            "pnl": entry.pnl,
            "tags": entry.tags,
            "notes": entry.notes,
        }
