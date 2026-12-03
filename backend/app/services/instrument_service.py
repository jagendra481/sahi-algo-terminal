"""Daily scrip master downloader and searchable local instrument database."""

from __future__ import annotations

import csv
import io
import logging
from datetime import datetime, timezone
from typing import Any

import httpx
from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.database import get_session_factory
from app.models.tables import Instrument
from app.services.event_bus import EventBus

logger = logging.getLogger(__name__)


def _to_int(val: str | None, default: int = 0) -> int:
    if val is None or val == "":
        return default
    try:
        return int(float(val))
    except ValueError:
        return default


def _to_float(val: str | None, default: float = 0.0) -> float:
    if val is None or val == "":
        return default
    try:
        return float(val)
    except ValueError:
        return default


def parse_scrip_master_csv(csv_text: str) -> list[dict[str, Any]]:
    """Parse Sahi instruments.csv using header names (prices stay in rupees)."""
    reader = csv.DictReader(io.StringIO(csv_text))
    now = datetime.now(timezone.utc)
    rows: list[dict[str, Any]] = []
    for raw in reader:
        iid = _to_int(raw.get("id"))
        if iid <= 0:
            continue
        rows.append(
            {
                "id": iid,
                "isin": (raw.get("isin") or "").strip(),
                "symbol": (raw.get("symbol") or "").strip(),
                "company_name": (raw.get("company_name") or "").strip(),
                "series": (raw.get("series") or "").strip(),
                "underlying_symbol": (raw.get("underlying_symbol") or "").strip(),
                "exchange": (raw.get("exchange") or "").strip(),
                "segment": (raw.get("segment") or "").strip(),
                "token": _to_int(raw.get("token")),
                "instrument_type": (raw.get("instrument_type") or "").strip(),
                "option_type": (raw.get("option_type") or "").strip(),
                "expiry_date": (raw.get("expiry_date") or "").strip(),
                "strike_price": _to_float(raw.get("strike_price"), 0.0),
                "lot_size": _to_int(raw.get("lot_size"), 1),
                "tick_size": _to_float(raw.get("tick_size"), 0.05),
                "freeze_quantity": _to_int(raw.get("freeze_quantity"), 0),
                "price_precision": _to_int(raw.get("price_precision"), 2),
                "price_multiplier": _to_float(raw.get("price_multiplier"), 1.0),
                "updated_at": now,
            }
        )
    return rows


class InstrumentService:
    """Manages daily scrip master refresh and fast local lookups."""

    def __init__(self, scrip_master_url: str, bus: EventBus) -> None:
        self._url = scrip_master_url
        self._bus = bus
        self._last_refresh_at: datetime | None = None
        self._count: int = 0

    @property
    def status(self) -> dict[str, object]:
        return {
            "count": self._count,
            "last_refresh_at": self._last_refresh_at.isoformat() if self._last_refresh_at else None,
            "source_url": self._url,
        }

    async def initialize_count(self) -> int:
        factory = get_session_factory()
        async with factory() as session:
            res = await session.execute(select(func.count()).select_from(Instrument))
            self._count = int(res.scalar_one() or 0)
            return self._count

    async def refresh_scrip_master(self, *, force: bool = False) -> int:
        """Download instruments.csv and rebuild the local SQLite/PostgreSQL table."""
        if not force and self._count > 0 and self._last_refresh_at:
            if (datetime.now(timezone.utc) - self._last_refresh_at).total_seconds() < 3600:
                return self._count

        self._bus.emit_log("INFO", "SCRIP_MASTER", f"Downloading scrip master from {self._url}...")
        async with httpx.AsyncClient(timeout=45.0) as client:
            resp = await client.get(self._url)
            resp.raise_for_status()
            csv_text = resp.text

        rows = parse_scrip_master_csv(csv_text)
        if not rows:
            raise ValueError("Downloaded scrip master CSV contained 0 valid rows.")

        factory = get_session_factory()
        async with factory() as session:
            await session.execute(delete(Instrument))
            chunk_size = 2000
            for i in range(0, len(rows), chunk_size):
                await session.run_sync(
                    lambda sync_sess, chunk=rows[i : i + chunk_size]: sync_sess.bulk_insert_mappings(
                        Instrument, chunk
                    )
                )
            await session.commit()

        self._count = len(rows)
        self._last_refresh_at = datetime.now(timezone.utc)
        self._bus.emit_log("INFO", "SCRIP_MASTER", f"Loaded {self._count:,} instruments into local DB.")
        return self._count

    async def search(
        self,
        session: AsyncSession,
        *,
        query: str = "",
        segment: str | None = None,
        instrument_type: str | None = None,
        limit: int = 50,
    ) -> list[Instrument]:
        """Search instruments by symbol, company name, underlying, or ISIN."""
        stmt = select(Instrument)
        q = query.strip()
        if q:
            like = f"%{q}%"
            stmt = stmt.where(
                or_(
                    Instrument.symbol.ilike(like),
                    Instrument.company_name.ilike(like),
                    Instrument.underlying_symbol.ilike(like),
                    Instrument.isin.ilike(like),
                )
            )
        if segment:
            stmt = stmt.where(Instrument.segment == segment.upper())
        if instrument_type:
            stmt = stmt.where(Instrument.instrument_type == instrument_type.upper())

        stmt = stmt.order_by(Instrument.symbol.asc(), Instrument.company_name.asc()).limit(min(limit, 200))
        res = await session.execute(stmt)
        return list(res.scalars().all())

    async def get_by_id(self, session: AsyncSession, instrument_id: int) -> Instrument | None:
        res = await session.execute(select(Instrument).where(Instrument.id == instrument_id))
        return res.scalar_one_or_none()

    async def get_by_symbol(
        self, session: AsyncSession, symbol: str, segment: str | None = None
    ) -> Instrument | None:
        stmt = select(Instrument).where(Instrument.symbol == symbol)
        if segment:
            stmt = stmt.where(Instrument.segment == segment)
        res = await session.execute(stmt.limit(1))
        return res.scalar_one_or_none()

    async def get_by_isin(self, session: AsyncSession, isin: str) -> list[Instrument]:
        res = await session.execute(select(Instrument).where(Instrument.isin == isin))
        return list(res.scalars().all())
