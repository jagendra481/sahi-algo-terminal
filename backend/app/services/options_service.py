"""Options Chain, Live Subscription Window, Market Structure, Payoff & Basket Service."""

from __future__ import annotations

import logging
from collections import defaultdict, deque
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.broker.base import (
    BrokerAdapter,
    BrokerError,
    OrderRequestDTO,
    TickDTO,
)
from app.models.database import get_session_factory
from app.models.tables import Instrument
from app.options.pricing import (
    bs_greeks,
    classify_oi_buildup,
    compute_max_pain,
    compute_payoff,
    compute_pcr,
    implied_volatility,
    time_to_expiry_years,
)
from app.services.auth_service import AuthService, get_market_phase
from app.services.event_bus import EventBus
from app.services.marketdata_service import MarketDataService
from app.services.order_manager import OrderManager

logger = logging.getLogger(__name__)
IST = ZoneInfo("Asia/Kolkata")
SAHI_WS_MAX_INSTRUMENTS = 1000


PRESET_UNDERLYINGS: list[dict[str, Any]] = [
    {
        "underlying_symbol": "NIFTY",
        "label": "NIFTY",
        "segment": "NSE",
        "opt_segment": "NFO",
        "company_aliases": ["Nifty 50", "NIFTY 50", "NIFTY"],
        "fallback_id": 10854,
        "step": 50,
    },
    {
        "underlying_symbol": "BANKNIFTY",
        "label": "BANKNIFTY",
        "segment": "NSE",
        "opt_segment": "NFO",
        "company_aliases": ["Nifty Bank", "NIFTY BANK", "BANKNIFTY"],
        "fallback_id": 10855,
        "step": 100,
    },
    {
        "underlying_symbol": "FINNIFTY",
        "label": "FINNIFTY",
        "segment": "NSE",
        "opt_segment": "NFO",
        "company_aliases": ["Nifty Fin Service", "NIFTY FIN SERVICE", "FINNIFTY"],
        "fallback_id": 10856,
        "step": 50,
    },
    {
        "underlying_symbol": "MIDCPNIFTY",
        "label": "MIDCPNIFTY",
        "segment": "NSE",
        "opt_segment": "NFO",
        "company_aliases": ["NIFTY MID SELECT", "Nifty Midcap Select", "MIDCPNIFTY"],
        "fallback_id": 0,
        "step": 25,
    },
    {
        "underlying_symbol": "SENSEX",
        "label": "SENSEX",
        "segment": "BSE",
        "opt_segment": "BFO",
        "company_aliases": ["SENSEX", "BSE SENSEX", "S&P BSE SENSEX"],
        "fallback_id": 0,
        "step": 100,
    },
]


def _normalize_expiry_iso(raw: str | None) -> str:
    """Convert YYYY-MM-DD or DD-MM-YYYY to canonical YYYY-MM-DD."""
    if not raw:
        return ""
    s = raw.strip()[:10]
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return s


def _iso_to_dmy(iso_str: str) -> str:
    try:
        return datetime.strptime(iso_str[:10], "%Y-%m-%d").strftime("%d-%m-%Y")
    except ValueError:
        return iso_str


def _dte(iso_expiry: str, today: date | None = None) -> int:
    ref = today or datetime.now(IST).date()
    try:
        exp = datetime.strptime(iso_expiry[:10], "%Y-%m-%d").date()
        return (exp - ref).days
    except ValueError:
        return 0


class OptionsService:
    """Unified Option Chain, Greeks, Structure Analytics, Payoff & Basket Execution service."""

    def __init__(
        self,
        broker: BrokerAdapter,
        auth_service: AuthService,
        marketdata_service: MarketDataService,
        order_manager: OrderManager,
        bus: EventBus,
    ) -> None:
        self._broker = broker
        self._auth = auth_service
        self._md = marketdata_service
        self._om = order_manager
        self._bus = bus

        self._risk_free_rate: float = 0.0675  # 6.75% India MIBOR/T-Bill proxy
        self._dividend_yield: float = 0.0

        # Track instruments currently subscribed strictly by the Options module
        self._active_option_ids: set[int] = set()

        # Intraday snapshots: (underlying_symbol, expiry) -> deque of snapshots
        self._intraday_series: dict[tuple[str, str], deque[dict[str, Any]]] = defaultdict(
            lambda: deque(maxlen=400)
        )
        # Last known chain cache per (underlying_symbol, expiry) for Market Closed resilience
        self._last_chain_cache: dict[tuple[str, str], dict[str, Any]] = {}

    def get_config(self) -> dict[str, float]:
        return {
            "risk_free_rate": self._risk_free_rate,
            "dividend_yield": self._dividend_yield,
        }

    def update_config(
        self, *, risk_free_rate: float | None = None, dividend_yield: float | None = None
    ) -> dict[str, float]:
        if risk_free_rate is not None:
            self._risk_free_rate = max(0.0, min(0.25, float(risk_free_rate)))
        if dividend_yield is not None:
            self._dividend_yield = max(0.0, min(0.20, float(dividend_yield)))
        return self.get_config()

    async def list_underlyings(
        self, session: AsyncSession, *, query: str = "", limit: int = 40
    ) -> dict[str, Any]:
        """Resolve preset index underlyings + searchable F&O stock underlyings from scrip master."""
        resolved_presets: list[dict[str, Any]] = []
        for preset in PRESET_UNDERLYINGS:
            iid = int(preset["fallback_id"])
            stmt = select(Instrument).where(
                Instrument.segment == preset["segment"],
                or_(
                    Instrument.instrument_type.in_(["IDX", "INDEX"]),
                    Instrument.symbol == preset["underlying_symbol"],
                ),
            )
            res = await session.execute(stmt)
            idx_rows = list(res.scalars().all())
            aliases_lower = {a.lower() for a in preset["company_aliases"]}
            matched = next(
                (
                    r
                    for r in idx_rows
                    if r.company_name.strip().lower() in aliases_lower
                    or r.symbol.strip().lower() in aliases_lower
                ),
                None,
            )
            if matched is not None:
                iid = matched.id
            else:
                # Fallback fuzzy search by company_name if exact didn't match
                like_matches = [
                    r
                    for r in idx_rows
                    if any(a.lower() in r.company_name.lower() for a in preset["company_aliases"])
                ]
                if like_matches:
                    iid = like_matches[0].id

            # Determine lot size from option rows
            lot_res = await session.execute(
                select(Instrument.lot_size)
                .where(
                    Instrument.underlying_symbol == preset["underlying_symbol"],
                    Instrument.option_type.in_(["CE", "PE"]),
                )
                .limit(1)
            )
            lot_val = lot_res.scalar_one_or_none() or 1
            resolved_presets.append(
                {
                    "underlying_symbol": preset["underlying_symbol"],
                    "label": preset["label"],
                    "instrument_id": iid,
                    "segment": preset["segment"],
                    "opt_segment": preset["opt_segment"],
                    "lot_size": int(lot_val),
                    "is_index": True,
                }
            )

        # Searchable F&O stocks / custom underlyings
        stock_stmt = (
            select(Instrument.underlying_symbol)
            .distinct()
            .where(Instrument.option_type.in_(["CE", "PE"]), Instrument.underlying_symbol != "")
            .order_by(Instrument.underlying_symbol.asc())
            .limit(min(limit, 100))
        )
        if query.strip():
            stock_stmt = stock_stmt.where(Instrument.underlying_symbol.ilike(f"%{query.strip()}%"))
        sym_res = await session.execute(stock_stmt)
        fn_syms = [s for s in sym_res.scalars().all() if s]

        preset_syms = {p["underlying_symbol"] for p in resolved_presets}
        stocks: list[dict[str, Any]] = []
        for sym in fn_syms:
            if sym in preset_syms:
                continue
            spot_row = (
                await session.execute(
                    select(Instrument)
                    .where(Instrument.symbol == sym, Instrument.segment.in_(["NSE", "BSE"]))
                    .limit(1)
                )
            ).scalar_one_or_none()
            opt_row = (
                await session.execute(
                    select(Instrument)
                    .where(
                        Instrument.underlying_symbol == sym,
                        Instrument.option_type.in_(["CE", "PE"]),
                    )
                    .limit(1)
                )
            ).scalar_one_or_none()
            stocks.append(
                {
                    "underlying_symbol": sym,
                    "label": sym,
                    "instrument_id": spot_row.id if spot_row else 0,
                    "segment": spot_row.segment if spot_row else "NSE",
                    "opt_segment": opt_row.segment if opt_row else "NFO",
                    "lot_size": int(opt_row.lot_size) if opt_row else 1,
                    "is_index": False,
                }
            )

        return {"presets": resolved_presets, "stocks": stocks}

    async def resolve_futures_instrument(
        self, session: AsyncSession, underlying_symbol: str, target_expiry_iso: str = ""
    ) -> dict[str, Any] | None:
        """Find the nearest active futures contract for an underlying."""
        res = await session.execute(
            select(Instrument).where(
                Instrument.underlying_symbol == underlying_symbol,
                Instrument.instrument_type.in_(["INDEX_FUT", "STOCK_FUT", "FUTIDX", "FUTSTK"]),
            )
        )
        rows = list(res.scalars().all())
        if not rows:
            return None
        today = datetime.now(IST).date()
        enriched: list[tuple[int, Instrument, str]] = []
        for r in rows:
            iso = _normalize_expiry_iso(r.expiry_date)
            d = _dte(iso, today=today)
            if d >= 0:
                enriched.append((d, r, iso))
        if not enriched:
            r = rows[0]
            return {"instrument_id": r.id, "symbol": r.symbol, "segment": r.segment, "expiry": _normalize_expiry_iso(r.expiry_date)}
        enriched.sort(key=lambda x: x[0])
        # Pick closest futures expiry >= target expiry if possible, else nearest
        chosen = enriched[0]
        if target_expiry_iso:
            for item in enriched:
                if item[2] >= target_expiry_iso:
                    chosen = item
                    break
        tick = self._md.get_latest_tick(chosen[1].id)
        return {
            "instrument_id": chosen[1].id,
            "symbol": chosen[1].symbol,
            "segment": chosen[1].segment,
            "expiry": chosen[2],
            "last_price": tick.last_trade_price if tick else None,
        }

    async def get_expiries(
        self,
        session: AsyncSession,
        *,
        underlying_id: int = 0,
        underlying_symbol: str = "",
    ) -> dict[str, Any]:
        """Return sorted unexpired YYYY-MM-DD expiries from Sahi API with scrip-master fallback."""
        expiries_set: set[str] = set()
        source = "scrip_master"

        if self._auth.is_authenticated and underlying_id > 0:
            try:
                api_exp = await self._broker.get_option_expiries(underlying_id)
                for e in api_exp:
                    norm = _normalize_expiry_iso(e)
                    if norm:
                        expiries_set.add(norm)
                if expiries_set:
                    source = "sahi"
            except BrokerError as exc:
                logger.warning("Sahi get_option_expiries failed, using scrip master: %s", exc.message)

        if not expiries_set and underlying_symbol:
            stmt = select(Instrument.expiry_date).distinct().where(
                Instrument.underlying_symbol == underlying_symbol.upper(),
                Instrument.option_type.in_(["CE", "PE"]),
                Instrument.expiry_date != "",
            )
            res = await session.execute(stmt)
            for raw in res.scalars().all():
                norm = _normalize_expiry_iso(raw)
                if norm:
                    expiries_set.add(norm)

        today = datetime.now(IST).date()
        sorted_expiries = sorted(e for e in expiries_set if _dte(e, today=today) >= 0)

        # Mark monthly expiry = last listed expiry within each (year, month)
        last_in_month: dict[str, str] = {}
        for e in sorted_expiries:
            last_in_month[e[:7]] = e

        items = [
            {
                "expiry": e,
                "dte": _dte(e, today=today),
                "is_monthly": last_in_month.get(e[:7]) == e,
                "kind": "MONTHLY" if last_in_month.get(e[:7]) == e else "WEEKLY",
            }
            for e in sorted_expiries
        ]
        return {
            "expiries": sorted_expiries,
            "items": items,
            "source": source,
        }

    async def _load_scrip_contracts(
        self, session: AsyncSession, underlying_symbol: str, expiry_iso: str
    ) -> list[Instrument]:
        dmy = _iso_to_dmy(expiry_iso)
        stmt = select(Instrument).where(
            Instrument.underlying_symbol == underlying_symbol.upper(),
            Instrument.option_type.in_(["CE", "PE"]),
            Instrument.expiry_date.in_([expiry_iso, dmy]),
        )
        res = await session.execute(stmt)
        return list(res.scalars().all())

    async def get_option_chain(
        self,
        session: AsyncSession,
        *,
        underlying_id: int = 0,
        underlying_symbol: str = "NIFTY",
        expiry: str | None = None,
    ) -> dict[str, Any]:
        """Build enriched option chain combining Sahi optionchain API, scrip master, WS ticks & BS Greeks."""
        sym_upper = underlying_symbol.strip().upper() or "NIFTY"
        exp_info = await self.get_expiries(
            session, underlying_id=underlying_id, underlying_symbol=sym_upper
        )
        target_expiry = _normalize_expiry_iso(expiry) if expiry else (
            exp_info["expiries"][0] if exp_info["expiries"] else ""
        )

        # Load scrip master contracts for metadata + fallback construction
        contracts: list[Instrument] = []
        if target_expiry:
            contracts = await self._load_scrip_contracts(session, sym_upper, target_expiry)

        contracts_by_id: dict[int, Instrument] = {c.id: c for c in contracts}
        contracts_by_strike: dict[float, dict[str, Instrument]] = defaultdict(dict)
        for c in contracts:
            contracts_by_strike[float(c.strike_price)][c.option_type.upper()] = c

        # 1) Try Sahi native optionchain endpoint when authenticated and underlying_id > 0
        sahi_chain = None
        source_mode = "scrip_master"
        api_error: str | None = None
        if self._auth.is_authenticated and underlying_id > 0:
            try:
                sahi_chain = await self._broker.get_option_chain(
                    underlying_id, expiry=target_expiry or None
                )
                target_expiry = _normalize_expiry_iso(sahi_chain.expiry) or target_expiry
                source_mode = "sahi"
                if not contracts and target_expiry:
                    contracts = await self._load_scrip_contracts(session, sym_upper, target_expiry)
                    contracts_by_id = {c.id: c for c in contracts}
                    contracts_by_strike = defaultdict(dict)
                    for c in contracts:
                        contracts_by_strike[float(c.strike_price)][c.option_type.upper()] = c
            except BrokerError as exc:
                api_error = exc.message
                logger.warning("Sahi get_option_chain failed (%s); falling back to scrip master.", exc.message)

        # Determine underlying spot price
        spot: float | None = sahi_chain.last_price if sahi_chain and sahi_chain.last_price else None
        if (spot is None or spot <= 0) and underlying_id > 0:
            spot_tick = self._md.get_latest_tick(underlying_id)
            if spot_tick and spot_tick.last_trade_price > 0:
                spot = spot_tick.last_trade_price
            elif self._auth.is_authenticated:
                try:
                    ltps = await self._broker.get_ltp([underlying_id])
                    if ltps.get(underlying_id, 0.0) > 0:
                        spot = ltps[underlying_id]
                except BrokerError:
                    pass

        futures_info = await self.resolve_futures_instrument(session, sym_upper, target_expiry)
        futures_price = futures_info.get("last_price") if futures_info else None
        if (spot is None or spot <= 0) and futures_price:
            spot = float(futures_price)

        # Assemble strike -> {ce, pe} raw map from Sahi chain OR scrip master + WS ticks
        strike_map: dict[float, dict[str, dict[str, Any] | None]] = {}

        if sahi_chain and sahi_chain.strikes:
            for row in sahi_chain.strikes:
                k = float(row.strike)
                ce_dict = row.ce.model_dump() if row.ce else None
                pe_dict = row.pe.model_dump() if row.pe else None
                strike_map[k] = {"ce": ce_dict, "pe": pe_dict}

        # Merge/build missing rows from scrip master & cached WS ticks
        for k, pair in contracts_by_strike.items():
            entry = strike_map.setdefault(k, {"ce": None, "pe": None})
            for side_key in ("CE", "PE"):
                field_key = side_key.lower()
                inst = pair.get(side_key)
                if inst is None:
                    continue
                if entry[field_key] is None:
                    tick = self._md.get_latest_tick(inst.id)
                    entry[field_key] = self._tick_or_empty_leg(inst, tick)

        now_ist = datetime.now(IST)
        t_years = time_to_expiry_years(target_expiry, now_ist=now_ist)
        r = self._risk_free_rate
        q = self._dividend_yield
        ref_spot = spot if (spot and spot > 0) else self._estimate_mid_strike(strike_map.keys())

        # Overlay latest cached WS tick (if fresher/present) and compute BS IV / Greeks / Changes
        strikes_oi_pairs: list[tuple[float, int, int]] = []
        strikes_oi_chg_pairs: list[tuple[float, int, int]] = []
        enriched_rows: list[dict[str, Any]] = []
        latest_tick_ts_ms = 0

        for k in sorted(strike_map.keys()):
            pair = strike_map[k]
            ce_leg = self._enrich_leg(
                pair["ce"],
                contracts_by_id=contracts_by_id,
                fallback_inst=contracts_by_strike.get(k, {}).get("CE"),
                option_type="CE",
                strike=k,
                spot=ref_spot,
                t_years=t_years,
                r=r,
                q=q,
                underlying_symbol=sym_upper,
            )
            pe_leg = self._enrich_leg(
                pair["pe"],
                contracts_by_id=contracts_by_id,
                fallback_inst=contracts_by_strike.get(k, {}).get("PE"),
                option_type="PE",
                strike=k,
                spot=ref_spot,
                t_years=t_years,
                r=r,
                q=q,
                underlying_symbol=sym_upper,
            )
            for leg in (ce_leg, pe_leg):
                if leg and leg.get("last_trade_time"):
                    latest_tick_ts_ms = max(latest_tick_ts_ms, int(leg["last_trade_time"]))

            ce_oi = int((ce_leg or {}).get("open_interest") or 0)
            pe_oi = int((pe_leg or {}).get("open_interest") or 0)
            ce_oi_chg = int((ce_leg or {}).get("oi_change") or 0)
            pe_oi_chg = int((pe_leg or {}).get("oi_change") or 0)
            strikes_oi_pairs.append((k, ce_oi, pe_oi))
            strikes_oi_chg_pairs.append((k, ce_oi_chg, pe_oi_chg))

            enriched_rows.append(
                {
                    "strike": k,
                    "ce": ce_leg,
                    "pe": pe_leg,
                }
            )

        # Compute summary metrics
        atm_strike = (
            min((r_item["strike"] for r_item in enriched_rows), key=lambda x: abs(x - ref_spot))
            if enriched_rows and ref_spot > 0
            else None
        )
        pcr_stats = compute_pcr(strikes_oi_pairs)
        total_ce_oi_chg = sum(x[1] for x in strikes_oi_chg_pairs)
        total_pe_oi_chg = sum(x[2] for x in strikes_oi_chg_pairs)
        pcr_oi_chg = round(total_pe_oi_chg / total_ce_oi_chg, 3) if total_ce_oi_chg > 0 else 0.0
        max_pain = compute_max_pain(strikes_oi_pairs)

        atm_iv: float | None = None
        if atm_strike is not None:
            atm_row = next((r_item for r_item in enriched_rows if r_item["strike"] == atm_strike), None)
            if atm_row:
                ivs = [
                    leg["implied_volatility"]
                    for leg in (atm_row.get("ce"), atm_row.get("pe"))
                    if leg and leg.get("implied_volatility") is not None
                ]
                if ivs:
                    atm_iv = round(sum(ivs) / len(ivs), 2)

        market = get_market_phase(now_ist)
        feed_health = self._md.get_health()
        last_known_iso = (
            datetime.fromtimestamp(latest_tick_ts_ms / 1000.0, tz=IST).isoformat()
            if latest_tick_ts_ms > 0
            else now_ist.isoformat()
        )

        # Fallback to last cached chain if current call got 0 strikes while offline
        cache_key = (sym_upper, target_expiry)
        if not enriched_rows and cache_key in self._last_chain_cache:
            cached = dict(self._last_chain_cache[cache_key])
            cached["source"] = "cached"
            cached["market"] = market
            return cached

        payload: dict[str, Any] = {
            "underlying_id": underlying_id,
            "underlying_symbol": sym_upper,
            "expiry": target_expiry,
            "dte": _dte(target_expiry, today=now_ist.date()) if target_expiry else 0,
            "last_price": spot,
            "futures": futures_info,
            "atm_strike": atm_strike,
            "pcr_oi": pcr_stats["pcr_oi"],
            "pcr_oi_change": pcr_oi_chg,
            "total_ce_oi": pcr_stats["total_ce_oi"],
            "total_pe_oi": pcr_stats["total_pe_oi"],
            "total_ce_oi_change": total_ce_oi_chg,
            "total_pe_oi_change": total_pe_oi_chg,
            "max_pain": max_pain,
            "atm_iv": atm_iv,
            "strikes": enriched_rows,
            "market": market,
            "feed": feed_health,
            "source": f"{source_mode}+ws" if feed_health.get("market_feed_connected") else source_mode,
            "api_warning": api_error,
            "ws_subscribed_count": len(self._md._subscribed_ids),
            "ws_limit": SAHI_WS_MAX_INSTRUMENTS,
            "options_subscribed_count": len(self._active_option_ids),
            "last_updated_at": now_ist.isoformat(),
            "last_known_data_at": last_known_iso,
            "risk_free_rate": r,
            "dividend_yield": q,
        }

        if enriched_rows and target_expiry:
            self._last_chain_cache[cache_key] = payload
            if (pcr_stats["total_ce_oi"] + pcr_stats["total_pe_oi"]) > 0 or atm_iv is not None:
                series = self._intraday_series[cache_key]
                snap = {
                    "timestamp": int(now_ist.timestamp() * 1000),
                    "time_label": now_ist.strftime("%H:%M:%S"),
                    "spot": spot or ref_spot,
                    "pcr_oi": pcr_stats["pcr_oi"],
                    "total_ce_oi": pcr_stats["total_ce_oi"],
                    "total_pe_oi": pcr_stats["total_pe_oi"],
                    "atm_iv": atm_iv,
                }
                # Avoid duplicate snapshots within 5 seconds
                if not series or abs(snap["timestamp"] - series[-1]["timestamp"]) >= 5000:
                    series.append(snap)

        return payload

    @staticmethod
    def _estimate_mid_strike(strikes: Any) -> float:
        vals = sorted(float(s) for s in strikes)
        return vals[len(vals) // 2] if vals else 0.0

    @staticmethod
    def _tick_or_empty_leg(inst: Instrument, tick: TickDTO | None) -> dict[str, Any]:
        top_bid_p = tick.best_buys[0].price if tick and tick.best_buys else None
        top_bid_q = tick.best_buys[0].qty if tick and tick.best_buys else None
        top_ask_p = tick.best_sells[0].price if tick and tick.best_sells else None
        top_ask_q = tick.best_sells[0].qty if tick and tick.best_sells else None
        return {
            "instrument_id": inst.id,
            "symbol": inst.symbol,
            "exchange_segment": inst.segment,
            "lot_size": inst.lot_size,
            "last_trade_price": tick.last_trade_price if tick else 0.0,
            "last_trade_time": tick.last_trade_time if tick else None,
            "average_price": tick.average_price if tick else 0.0,
            "volume_today": tick.volume_today if tick else 0,
            "open_interest": tick.open_interest if tick else None,
            "prev_open_interest": tick.prev_open_interest if tick else None,
            "prev_close_price": tick.prev_close_price if tick else 0.0,
            "top_bid_price": top_bid_p,
            "top_bid_qty": top_bid_q,
            "top_ask_price": top_ask_p,
            "top_ask_qty": top_ask_q,
            "implied_volatility": None,
            "greeks": None,
        }

    def _enrich_leg(
        self,
        leg: dict[str, Any] | None,
        *,
        contracts_by_id: dict[int, Instrument],
        fallback_inst: Instrument | None,
        option_type: str,
        strike: float,
        spot: float,
        t_years: float,
        r: float,
        q: float,
        underlying_symbol: str,
    ) -> dict[str, Any] | None:
        if leg is None:
            return None

        iid = int(leg.get("instrument_id") or 0)
        inst = contracts_by_id.get(iid) or fallback_inst
        out = dict(leg)
        if inst is not None:
            out.setdefault("symbol", inst.symbol)
            out.setdefault("exchange_segment", inst.segment)
            out.setdefault("lot_size", inst.lot_size)
        else:
            seg = "BFO" if underlying_symbol == "SENSEX" else "NFO"
            out.setdefault("symbol", f"{underlying_symbol}_{int(strike)}_{option_type}")
            out.setdefault("exchange_segment", seg)
            out.setdefault("lot_size", 1)

        # Merge fresher live WS tick when available
        live = self._md.get_latest_tick(iid) if iid > 0 else None
        if live is not None:
            if live.last_trade_price > 0:
                out["last_trade_price"] = live.last_trade_price
            if live.last_trade_time:
                out["last_trade_time"] = live.last_trade_time
            if live.volume_today > 0:
                out["volume_today"] = live.volume_today
            if live.open_interest is not None:
                out["open_interest"] = live.open_interest
            if live.prev_open_interest is not None:
                out["prev_open_interest"] = live.prev_open_interest
            if live.prev_close_price > 0:
                out["prev_close_price"] = live.prev_close_price
            if live.best_buys:
                out["top_bid_price"] = live.best_buys[0].price
                out["top_bid_qty"] = live.best_buys[0].qty
            if live.best_sells:
                out["top_ask_price"] = live.best_sells[0].price
                out["top_ask_qty"] = live.best_sells[0].qty

        ltp = float(out.get("last_trade_price") or 0.0)
        prev_close = float(out.get("prev_close_price") or 0.0)
        price_change = round(ltp - prev_close, 2) if (ltp > 0 and prev_close > 0) else 0.0
        price_change_pct = round((price_change / prev_close) * 100.0, 2) if prev_close > 0 else 0.0

        oi = int(out["open_interest"]) if out.get("open_interest") is not None else 0
        prev_oi = int(out["prev_open_interest"]) if out.get("prev_open_interest") is not None else 0
        oi_change = oi - prev_oi if out.get("open_interest") is not None and out.get("prev_open_interest") is not None else 0
        oi_change_pct = round((oi_change / prev_oi) * 100.0, 2) if prev_oi > 0 else 0.0

        out["price_change"] = price_change
        out["price_change_pct"] = price_change_pct
        out["oi_change"] = oi_change
        out["oi_change_pct"] = oi_change_pct
        out["buildup"] = classify_oi_buildup(price_change, oi_change)

        # Greeks & IV: Prefer Sahi source if populated and no fresher BS override needed, else Black-Scholes
        sahi_iv = out.get("implied_volatility")
        sahi_greeks = out.get("greeks")
        if sahi_iv is not None and sahi_greeks is not None:
            out["greeks_source"] = "sahi"
        else:
            solved_iv: float | None = sahi_iv if sahi_iv is not None else None
            if solved_iv is None and ltp > 0 and spot > 0:
                solved_iv = implied_volatility(
                    ltp, spot, strike, t_years, r, option_type, q  # type: ignore[arg-type]
                )
            out["implied_volatility"] = solved_iv
            if solved_iv is not None and spot > 0:
                out["greeks"] = bs_greeks(
                    spot, strike, t_years, r, max(0.01, solved_iv / 100.0), option_type, q  # type: ignore[arg-type]
                )
                out["greeks_source"] = "black_scholes"
            else:
                out["greeks"] = None
                out["greeks_source"] = "unavailable"

        return out

    async def subscribe_window(self, instrument_ids: list[int], *, mode: str = "DEPTH") -> dict[str, Any]:
        """Subscribe only visible strikes (auto-unsubscribing previous option window), enforcing 1000 WS limit."""
        desired = {int(i) for i in instrument_ids if int(i) > 0}
        to_unsub = sorted(self._active_option_ids - desired)
        to_sub = sorted(desired - self._active_option_ids)

        if to_unsub:
            try:
                await self._md.unsubscribe(to_unsub)
            except BrokerError as exc:
                logger.warning("Options WS unsubscribe error: %s", exc.message)
            self._active_option_ids.difference_update(to_unsub)

        current_total = len(self._md._subscribed_ids)
        # Safety margin of 50 under Sahi's 1000 max per connection
        remaining_budget = max(0, (SAHI_WS_MAX_INSTRUMENTS - 50) - current_total)
        limit_reached = False
        if len(to_sub) > remaining_budget:
            limit_reached = True
            to_sub = to_sub[:remaining_budget]

        if to_sub:
            try:
                await self._md.subscribe(to_sub, mode=mode)  # type: ignore[arg-type]
                self._active_option_ids.update(to_sub)
            except BrokerError as exc:
                return {
                    "ok": False,
                    "subscribed": len(self._active_option_ids),
                    "total_subscribed": len(self._md._subscribed_ids),
                    "ws_limit": SAHI_WS_MAX_INSTRUMENTS,
                    "limit_reached": "TOO_MANY" in (exc.code or "") or limit_reached,
                    "error": exc.message,
                }

        return {
            "ok": True,
            "subscribed": len(self._active_option_ids),
            "unsubscribed_count": len(to_unsub),
            "total_subscribed": len(self._md._subscribed_ids),
            "ws_limit": SAHI_WS_MAX_INSTRUMENTS,
            "limit_reached": limit_reached,
        }

    async def unsubscribe_all(self) -> dict[str, Any]:
        """Unsubscribe all option-module instruments when leaving Options tab."""
        ids = sorted(self._active_option_ids)
        self._active_option_ids.clear()
        if ids:
            try:
                await self._md.unsubscribe(ids)
            except BrokerError as exc:
                logger.warning("Options unsubscribe_all warning: %s", exc.message)
        return {
            "ok": True,
            "unsubscribed": len(ids),
            "total_subscribed": len(self._md._subscribed_ids),
        }

    async def get_structure_analytics(
        self,
        session: AsyncSession,
        *,
        underlying_id: int = 0,
        underlying_symbol: str = "NIFTY",
        expiry: str | None = None,
    ) -> dict[str, Any]:
        """Return OI distribution, Change-in-OI, IV skew/smile, buildup counts, and intraday PCR/IV curves."""
        chain = await self.get_option_chain(
            session, underlying_id=underlying_id, underlying_symbol=underlying_symbol, expiry=expiry
        )
        strikes_rows = chain.get("strikes", [])
        atm = chain.get("atm_strike") or 0.0

        # Window around ATM for crisp OI/skew charts (±20 strikes if huge)
        if len(strikes_rows) > 41 and atm > 0:
            atm_idx = min(
                range(len(strikes_rows)),
                key=lambda i: abs(strikes_rows[i]["strike"] - atm),
            )
            lo = max(0, atm_idx - 20)
            hi = min(len(strikes_rows), atm_idx + 21)
            chart_rows = strikes_rows[lo:hi]
        else:
            chart_rows = strikes_rows

        buildup_counts: dict[str, int] = defaultdict(int)
        by_strike: list[dict[str, Any]] = []
        for r in chart_rows:
            ce = r.get("ce") or {}
            pe = r.get("pe") or {}
            ce_b = ce.get("buildup", "Neutral")
            pe_b = pe.get("buildup", "Neutral")
            if ce:
                buildup_counts[ce_b] += 1
            if pe:
                buildup_counts[pe_b] += 1
            by_strike.append(
                {
                    "strike": r["strike"],
                    "ce_oi": int(ce.get("open_interest") or 0),
                    "pe_oi": int(pe.get("open_interest") or 0),
                    "ce_oi_change": int(ce.get("oi_change") or 0),
                    "pe_oi_change": int(pe.get("oi_change") or 0),
                    "ce_iv": ce.get("implied_volatility"),
                    "pe_iv": pe.get("implied_volatility"),
                    "ce_ltp": float(ce.get("last_trade_price") or 0.0),
                    "pe_ltp": float(pe.get("last_trade_price") or 0.0),
                    "ce_buildup": ce_b,
                    "pe_buildup": pe_b,
                }
            )

        key = (chain["underlying_symbol"], chain["expiry"])
        return {
            "underlying_symbol": chain["underlying_symbol"],
            "expiry": chain["expiry"],
            "spot": chain.get("last_price"),
            "atm_strike": atm,
            "max_pain": chain.get("max_pain"),
            "pcr_oi": chain.get("pcr_oi"),
            "by_strike": by_strike,
            "buildup_counts": dict(buildup_counts),
            "intraday_series": list(self._intraday_series.get(key, [])),
        }

    def calculate_payoff(
        self,
        *,
        legs: list[dict[str, Any]],
        spot: float,
        days_offset: float = 0.0,
        spot_range_pct: float = 0.10,
    ) -> dict[str, Any]:
        return compute_payoff(
            legs=legs,
            spot=spot,
            r=self._risk_free_rate,
            q=self._dividend_yield,
            days_offset=days_offset,
            spot_range_pct=spot_range_pct,
        )

    async def quote_basket_margin(self, legs: list[dict[str, Any]]) -> dict[str, Any]:
        """Quote combined margin via Sahi basket margin API (or estimate if PAPER/unauthenticated)."""
        if not legs:
            return {"required_margin": 0.0, "available_margin": 0.0, "affordable": True, "source": "estimated"}

        order_reqs = [
            OrderRequestDTO(
                exchange_segment=leg["exchange_segment"],
                symbol=leg["symbol"],
                txn_type=leg["txn_type"],
                qty=int(leg["qty"]),
                order_type=leg.get("order_type", "MKT"),
                product=leg.get("product", "M"),
                validity="DAY",
                price=float(leg.get("price") or 0.0),
            )
            for leg in legs[:10]
        ]

        if self._auth.execution_mode == "LIVE" and self._auth.is_authenticated:
            try:
                quote = await self._broker.get_basket_margin(order_reqs)
                return {
                    "required_margin": quote.required_margin,
                    "available_margin": quote.available_margin,
                    "affordable": quote.affordable,
                    "source": "sahi_basket_margin",
                    "account_mode": "LIVE",
                    "is_estimated": False,
                }
            except BrokerError as exc:
                logger.info("Sahi basket margin unavailable (%s); returning estimated margin.", exc.message)

        # Paper / fallback estimate: use ONLY PaperBroker virtual balance (never live Sahi funds)
        est_req = 0.0
        has_buy_hedge = any(l.txn_type == "B" for l in order_reqs)
        for leg in legs:
            px = float(leg.get("price") or 0.0)
            strike = float(leg.get("strike") or 0.0)
            qty = int(leg.get("qty") or 1)
            if leg["txn_type"] == "B":
                est_req += px * qty
            else:
                base_notional = max(strike * qty, px * qty)
                factor = 0.08 if has_buy_hedge else 0.18
                est_req += base_notional * factor
        avail = self._om._paper.get_funds().intraday_and_fno_selling
        return {
            "required_margin": round(est_req, 2),
            "available_margin": avail,
            "affordable": avail >= est_req,
            "source": "estimated",
            "account_mode": self._auth.execution_mode,
            "is_estimated": True,
        }

    async def place_basket_orders(
        self,
        *,
        legs: list[dict[str, Any]],
        confirm_live: bool = False,
    ) -> dict[str, Any]:
        """Place multi-leg option basket, ordering BUY legs before SELL legs for margin benefit."""
        if self._auth.execution_mode == "LIVE" and not confirm_live:
            raise BrokerError(
                "LIVE basket execution requires explicit confirmation.",
                status=400,
                code="LIVE_CONFIRM_REQUIRED",
            )

        # Sort BUY legs first so hedged margin benefit applies on Sahi & exchanges
        ordered = sorted(legs, key=lambda l: 0 if str(l.get("txn_type", "B")).upper() == "B" else 1)
        results: list[dict[str, Any]] = []
        for idx, leg in enumerate(ordered):
            req = OrderRequestDTO(
                exchange_segment=leg["exchange_segment"],
                symbol=leg["symbol"],
                txn_type=leg["txn_type"],
                qty=int(leg["qty"]),
                order_type=leg.get("order_type", "MKT"),
                product=leg.get("product", "M"),
                validity="DAY",
                price=float(leg.get("price") or 0.0),
            )
            order_ids = await self._om.place_order(
                req,
                signal_id=f"OPT_BASKET_{idx}",
                reference_ltp=float(leg.get("reference_ltp") or leg.get("price") or 0.0),
            )
            results.append(
                {
                    "symbol": leg["symbol"],
                    "txn_type": leg["txn_type"],
                    "qty": int(leg["qty"]),
                    "order_ids": order_ids,
                }
            )
        return {
            "ok": True,
            "execution_mode": self._auth.execution_mode,
            "legs_placed": results,
        }
