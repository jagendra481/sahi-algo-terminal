"""Daily scrip master downloader, indexed in-memory search, and local instrument DB."""

from __future__ import annotations

import csv
import io
import logging
import re
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.database import get_session_factory
from app.models.tables import Instrument
from app.services.event_bus import EventBus

logger = logging.getLogger(__name__)
IST = ZoneInfo("Asia/Kolkata")

_MONTH_NAMES = {
    "01": ("jan", "january"),
    "02": ("feb", "february"),
    "03": ("mar", "march"),
    "04": ("apr", "april"),
    "05": ("may",),
    "06": ("jun", "june"),
    "07": ("jul", "july"),
    "08": ("aug", "august"),
    "09": ("sep", "sept", "september"),
    "10": ("oct", "october"),
    "11": ("nov", "november"),
    "12": ("dec", "december"),
}

_COMPACT_OPT_RE = re.compile(
    r"^([a-zA-Z]+?)(\d{2})([a-zA-Z]{3})(\d{2})?(c|p|ce|pe)?(\d+(?:\.\d+)?)?(ce|pe)?$"
)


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


def _parse_expiry_date(raw: str | None) -> date | None:
    if not raw or not raw.strip():
        return None
    s = raw.strip()[:10]
    for fmt in ("%d-%m-%Y", "%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def _format_strike_str(val: float) -> str:
    if val <= 0:
        return ""
    return str(int(val)) if float(val).is_integer() else f"{val:g}"


@dataclass(slots=True)
class _IndexedInstrument:
    row: Instrument
    symbol_l: str
    company_l: str
    underlying_l: str
    segment_u: str
    itype_u: str
    opt_type_u: str
    expiry_date_obj: date | None
    expiry_iso: str
    expiry_tokens: tuple[str, ...]
    strike_val: float
    strike_str: str
    isin_l: str
    alt_symbol_l: str  # normalized form e.g. nifty26dec26000ce


def parse_scrip_master_csv(
    csv_text: str,
    *,
    exclude_expired: bool = False,
    today_ist: date | None = None,
) -> list[dict[str, Any]]:
    """Parse Sahi instruments.csv (prices stay in rupees; excludes expired contracts)."""
    reader = csv.DictReader(io.StringIO(csv_text))
    now = datetime.now(timezone.utc)
    ref_day = today_ist or datetime.now(IST).date()
    rows: list[dict[str, Any]] = []
    for raw in reader:
        iid = _to_int(raw.get("id"))
        if iid <= 0:
            continue

        expiry_raw = (raw.get("expiry_date") or "").strip()
        if exclude_expired and expiry_raw:
            exp_dt = _parse_expiry_date(expiry_raw)
            if exp_dt is not None and exp_dt < ref_day:
                continue

        strike = _to_float(raw.get("strike_price"), 0.0)
        if strike < 0:
            strike = 0.0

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
                "expiry_date": expiry_raw,
                "strike_price": strike,
                "lot_size": _to_int(raw.get("lot_size"), 1),
                "tick_size": _to_float(raw.get("tick_size"), 0.05),
                "freeze_quantity": _to_int(raw.get("freeze_quantity"), 0),
                "price_precision": _to_int(raw.get("price_precision"), 2),
                "price_multiplier": _to_float(raw.get("price_multiplier"), 1.0),
                "updated_at": now,
            }
        )
    return rows


def _build_indexed_entry(inst: Instrument) -> _IndexedInstrument:
    sym_l = (inst.symbol or "").strip().lower()
    comp_l = (inst.company_name or "").strip().lower()
    und_l = (inst.underlying_symbol or "").strip().lower()
    seg_u = (inst.segment or "").strip().upper()
    itype_u = (inst.instrument_type or "").strip().upper()
    opt_u = (inst.option_type or "").strip().upper()

    exp_obj = _parse_expiry_date(inst.expiry_date)
    exp_iso = exp_obj.strftime("%Y-%m-%d") if exp_obj else ""
    exp_tokens: list[str] = []
    alt_sym = ""
    if exp_obj:
        dd = f"{exp_obj.day:02d}"
        mm = f"{exp_obj.month:02d}"
        yy = f"{exp_obj.year % 100:02d}"
        yyyy = f"{exp_obj.year}"
        m_aliases = _MONTH_NAMES.get(mm, ())
        exp_tokens.extend([exp_iso, inst.expiry_date.lower(), dd, yy, yyyy, *m_aliases])
        strike_str = _format_strike_str(inst.strike_price)
        if und_l and opt_u in ("CE", "PE") and strike_str and m_aliases:
            mon = m_aliases[0]
            # Normalize both Sahi style & standard style: nifty26dec26000ce and nifty29dec26c26000
            alt_sym = f"{und_l}{yy}{mon}{strike_str}{opt_u.lower()}|{und_l}{dd}{mon}{yy}{strike_str}{opt_u.lower()}"
    else:
        strike_str = _format_strike_str(inst.strike_price)

    return _IndexedInstrument(
        row=inst,
        symbol_l=sym_l,
        company_l=comp_l,
        underlying_l=und_l,
        segment_u=seg_u,
        itype_u=itype_u,
        opt_type_u=opt_u,
        expiry_date_obj=exp_obj,
        expiry_iso=exp_iso,
        expiry_tokens=tuple(exp_tokens),
        strike_val=float(inst.strike_price or 0.0),
        strike_str=strike_str,
        isin_l=(inst.isin or "").strip().lower(),
        alt_symbol_l=alt_sym,
    )


def _expand_query_tokens(raw_query: str) -> list[str]:
    """Split on whitespace and decompose compact option queries like 'NIFTY26DEC26000CE'."""
    parts = [p.strip().lower() for p in re.split(r"[\s,]+", raw_query.strip()) if p.strip()]
    if len(parts) == 1:
        tok = parts[0]
        # If compact alphanumeric query with >=10 chars doesn't directly contain '-', break letters/numbers smartly
        if len(tok) >= 8 and any(c.isdigit() for c in tok) and any(c.isalpha() for c in tok):
            m = _COMPACT_OPT_RE.match(tok)
            if m:
                u, d_or_y, mon, maybe_y, mid_opt, maybe_strike, end_opt = m.groups()
                # Re-split flexibly using alpha/digit chunks if it's unambiguous, keeping raw tok as fallback
                chunks = re.findall(r"[a-z]+|\d+(?:\.\d+)?", tok)
                if len(chunks) >= 3:
                    return chunks
    return parts


def _matches_category(entry: _IndexedInstrument, category: str | None) -> bool:
    if not category:
        return True
    cat = category.strip().upper()
    if cat in ("INDEX_OPTIONS", "OPTIDX"):
        return entry.itype_u in ("OPTIDX", "INDEX_OPT_CE", "INDEX_OPT_PE")
    if cat in ("STOCK_OPTIONS", "OPTSTK"):
        return entry.itype_u in ("OPTSTK", "STOCK_OPT_CE", "STOCK_OPT_PE")
    if cat in ("OPTIONS", "OPT"):
        return entry.opt_type_u in ("CE", "PE")
    if cat in ("FUTURES", "FUT"):
        return "FUT" in entry.itype_u
    if cat in ("EQUITY", "STK", "EQ"):
        return entry.itype_u in ("STK", "ETF", "IDX", "INDEX", "EQ")
    return entry.itype_u == cat


def _match_and_score_entry(
    entry: _IndexedInstrument,
    tokens: list[str],
    raw_lower: str,
) -> tuple[bool, int]:
    """Check AND match across all query tokens and compute relevance sort penalty (lower = better)."""
    if not tokens:
        return True, 100

    # Direct exact/normalized match shortcut for compact queries like NIFTY26DEC26000CE
    if " " not in raw_lower and raw_lower:
        if entry.symbol_l == raw_lower or raw_lower in entry.alt_symbol_l.split("|"):
            return True, 0
        if entry.underlying_l == raw_lower and entry.itype_u in ("STK", "IDX", "INDEX", "ETF"):
            return True, 1
        if entry.symbol_l.startswith(raw_lower) and len(tokens) == 1:
            return True, 5

    score = 50
    for tok in tokens:
        if tok in ("ce", "call"):
            if entry.opt_type_u != "CE":
                return False, 999
            score -= 8
            continue
        if tok in ("pe", "put"):
            if entry.opt_type_u != "PE":
                return False, 999
            score -= 8
            continue
        if tok in ("fut", "future", "futures"):
            if "FUT" not in entry.itype_u:
                return False, 999
            score -= 8
            continue
        if tok in ("opt", "option", "options"):
            if entry.opt_type_u not in ("CE", "PE"):
                return False, 999
            continue

        # Pure numeric token -> match strike price (exact first, then prefix) or expiry year/day or symbol
        if tok.isdigit() or re.match(r"^\d+\.\d+$", tok):
            if entry.strike_str == tok:
                score -= 15
                continue
            if entry.strike_str and entry.strike_str.startswith(tok) and len(tok) >= 3:
                score += 10
                continue
            if tok in entry.expiry_tokens or tok in entry.symbol_l:
                score += 15
                continue
            return False, 999

        # Month / expiry token check
        if tok in entry.expiry_tokens:
            score -= 4
            continue

        # Text token: must match underlying, symbol, alt_symbol, company_name, segment, or isin
        if entry.underlying_l == tok or entry.symbol_l == tok:
            score -= 12
        elif (
            tok in entry.underlying_l
            or tok in entry.symbol_l
            or tok in entry.company_l
            or tok in entry.alt_symbol_l
            or tok == entry.isin_l
        ):
            # Exact index/stock equality ranks above derivative underlying containment
            score -= 2
        else:
            return False, 999

    # Boost stocks/indices over hundreds of options when query is just the company name (e.g. "reliance")
    if len(tokens) == 1 and tokens[0].isalpha():
        if entry.itype_u in ("IDX", "INDEX"):
            score -= 30
        elif entry.itype_u in ("STK", "ETF") and (entry.symbol_l == tokens[0] or tokens[0] in entry.company_l):
            score -= 25
        elif "FUT" in entry.itype_u:
            score -= 5

    return True, score


class InstrumentService:
    """Manages daily scrip master refresh and fast in-memory + DB lookups."""

    def __init__(self, scrip_master_url: str, bus: EventBus) -> None:
        self._url = scrip_master_url
        self._bus = bus
        self._last_refresh_at: datetime | None = None
        self._count: int = 0
        self._index: list[_IndexedInstrument] = []
        self._index_signature: tuple[int, str] | None = None

    @property
    def status(self) -> dict[str, object]:
        age_hours: float | None = None
        is_stale = False
        if self._last_refresh_at is not None:
            dt = self._last_refresh_at
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            age_hours = round((datetime.now(timezone.utc) - dt).total_seconds() / 3600.0, 2)
            is_stale = age_hours > 24.0
        elif self._count > 0:
            is_stale = True
        return {
            "count": self._count,
            "last_refresh_at": self._last_refresh_at.isoformat() if self._last_refresh_at else None,
            "age_hours": age_hours,
            "is_stale": is_stale,
            "source_url": self._url,
        }

    async def initialize_count(self) -> int:
        factory = get_session_factory()
        async with factory() as session:
            res = await session.execute(select(func.count(), func.max(Instrument.updated_at)).select_from(Instrument))
            row = res.first()
            self._count = int((row[0] if row else 0) or 0)
            if row and row[1] is not None:
                self._last_refresh_at = row[1]
            if self._count > 0:
                await self._ensure_index(session)
            return self._count

    async def _ensure_index(self, session: AsyncSession) -> list[_IndexedInstrument]:
        bind_url = str(session.bind.url) if session.bind is not None else ""
        cnt_res = await session.execute(select(func.count()).select_from(Instrument))
        db_count = int(cnt_res.scalar_one() or 0)
        sig = (db_count, bind_url)
        if self._index and self._index_signature == sig:
            return self._index

        rows_res = await session.execute(select(Instrument))
        all_rows = list(rows_res.scalars().all())
        self._index = [_build_indexed_entry(r) for r in all_rows]
        self._index_signature = sig
        self._count = db_count
        return self._index

    async def refresh_scrip_master(self, *, force: bool = False) -> int:
        """Download instruments.csv and rebuild local DB + fast search index (excluding expired)."""
        if not force and self._count > 0 and self._last_refresh_at:
            if (datetime.now(timezone.utc) - self._last_refresh_at).total_seconds() < 3600:
                return self._count

        self._bus.emit_log("INFO", "SCRIP_MASTER", f"Downloading scrip master from {self._url}...")
        async with httpx.AsyncClient(timeout=45.0) as client:
            resp = await client.get(self._url)
            resp.raise_for_status()
            csv_text = resp.text

        rows = parse_scrip_master_csv(csv_text, exclude_expired=True)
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
            self._index = []
            self._index_signature = None
            await self._ensure_index(session)

        self._count = len(rows)
        self._last_refresh_at = datetime.now(timezone.utc)
        self._bus.emit_log("INFO", "SCRIP_MASTER", f"Loaded {self._count:,} instruments into local DB.")
        return self._count

    async def search_with_meta(
        self,
        session: AsyncSession,
        *,
        query: str = "",
        segment: str | None = None,
        instrument_type: str | None = None,
        category: str | None = None,
        expiry: str | None = None,
        option_type: str | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        """Smart token-based search with AND logic, normalized symbols, expiry exclusion & sorting."""
        entries = await self._ensure_index(session)
        today_ist = datetime.now(IST).date()

        seg_u = segment.strip().upper() if segment else None
        itype_u = instrument_type.strip().upper() if instrument_type else None
        opt_u = option_type.strip().upper() if option_type else None
        exp_filter_dt = _parse_expiry_date(expiry) if expiry else None
        exp_filter_iso = exp_filter_dt.strftime("%Y-%m-%d") if exp_filter_dt else None

        raw_q = query.strip()
        raw_lower = raw_q.lower()
        tokens = _expand_query_tokens(raw_q) if raw_q else []

        # Also recognize normalized compact query like NIFTY26DEC26000CE if split into tokens
        matched: list[tuple[int, str, float, int, str, Instrument]] = []
        expiries_found: set[str] = set()

        for entry in entries:
            # Exclude expired derivative contracts dynamically
            if entry.expiry_date_obj is not None and entry.expiry_date_obj < today_ist:
                continue
            if seg_u and entry.segment_u != seg_u:
                continue
            if itype_u and entry.itype_u != itype_u:
                continue
            if opt_u and entry.opt_type_u != opt_u:
                continue
            if not _matches_category(entry, category):
                continue

            ok, score = _match_and_score_entry(entry, tokens, raw_lower)
            if not ok:
                continue

            if entry.expiry_iso:
                expiries_found.add(entry.expiry_iso)

            if exp_filter_iso and entry.expiry_iso != exp_filter_iso:
                continue

            # Sort key: relevance score -> nearest expiry first -> strike ascending -> CE before PE -> symbol
            exp_sort = entry.expiry_iso if entry.expiry_iso else "9999-99-99"
            opt_sort = 0 if entry.opt_type_u == "CE" else 1 if entry.opt_type_u == "PE" else 2
            matched.append((score, exp_sort, entry.strike_val, opt_sort, entry.symbol_l, entry.row))

        matched.sort(key=lambda item: (item[0], item[1], item[2], item[3], item[4]))
        cap = min(max(1, limit), 200)
        return {
            "instruments": [m[5] for m in matched[:cap]],
            "total_matches": len(matched),
            "expiries": sorted(expiries_found),
        }

    async def search(
        self,
        session: AsyncSession,
        *,
        query: str = "",
        segment: str | None = None,
        instrument_type: str | None = None,
        category: str | None = None,
        expiry: str | None = None,
        option_type: str | None = None,
        limit: int = 50,
    ) -> list[Instrument]:
        res = await self.search_with_meta(
            session,
            query=query,
            segment=segment,
            instrument_type=instrument_type,
            category=category,
            expiry=expiry,
            option_type=option_type,
            limit=limit,
        )
        return res["instruments"]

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
