"""Multi-Chart Layouts, Presets, Drawings, Price Alerts & Deduplicated Subscriptions."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import delete, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.broker.base import BrokerError, TickDTO
from app.models.database import get_session_factory
from app.models.tables import ChartAlert, ChartDrawing, ChartLayout, Instrument
from app.services.alert_service import AlertService
from app.services.event_bus import EventBus
from app.services.marketdata_service import MarketDataService

logger = logging.getLogger(__name__)
SAHI_WS_MAX_INSTRUMENTS = 1000


DEFAULT_PANELS = [
    {
        "id": "p1",
        "instrument_id": 10854,
        "symbol": "NIFTY 50",
        "exchange_segment": "NSE",
        "timeframe": "5m",
        "chartType": "candles",
        "logScale": False,
        "linkGroup": "A",
        "isMaster": True,
        "compareSymbol": None,
        "compareInstrumentId": None,
        "indicators": [{"type": "ema", "period": 9, "color": "#38BDF8"}, {"type": "ema", "period": 21, "color": "#F59E0B"}],
    },
    {
        "id": "p2",
        "instrument_id": 10855,
        "symbol": "NIFTY BANK",
        "exchange_segment": "NSE",
        "timeframe": "5m",
        "chartType": "candles",
        "logScale": False,
        "linkGroup": "A",
        "isMaster": False,
        "compareSymbol": None,
        "compareInstrumentId": None,
        "indicators": [{"type": "vwap", "color": "#A855F7"}],
    },
    {
        "id": "p3",
        "instrument_id": 12027,
        "symbol": "RELIANCE",
        "exchange_segment": "NSE",
        "timeframe": "15m",
        "chartType": "candles",
        "logScale": False,
        "linkGroup": "B",
        "isMaster": False,
        "compareSymbol": None,
        "compareInstrumentId": None,
        "indicators": [{"type": "supertrend", "period": 10, "multiplier": 3.0, "color": "#EC4899"}],
    },
    {
        "id": "p4",
        "instrument_id": 10856,
        "symbol": "NIFTY FIN SERVICE",
        "exchange_segment": "NSE",
        "timeframe": "15m",
        "chartType": "candles",
        "logScale": False,
        "linkGroup": "B",
        "isMaster": False,
        "compareSymbol": None,
        "compareInstrumentId": None,
        "indicators": [{"type": "rsi", "period": 14, "color": "#22D3EE"}],
    },
]


BUILTIN_PRESETS: list[dict[str, Any]] = [
    {
        "id": "preset_nifty_mtf",
        "name": "NIFTY Multi-Timeframe (1m / 5m / 15m / 1D)",
        "layout_type": "2x2",
        "sync": {"crosshair": True, "timeScale": True, "symbol": True, "timeframe": False},
        "panels": [
            {**DEFAULT_PANELS[0], "id": "p1", "timeframe": "1m", "linkGroup": "A", "isMaster": True},
            {**DEFAULT_PANELS[0], "id": "p2", "timeframe": "5m", "linkGroup": "A", "isMaster": False},
            {**DEFAULT_PANELS[0], "id": "p3", "timeframe": "15m", "linkGroup": "A", "isMaster": False},
            {**DEFAULT_PANELS[0], "id": "p4", "timeframe": "1d", "linkGroup": "A", "isMaster": False},
        ],
    },
    {
        "id": "preset_index_options",
        "name": "Index + CE + PE + Straddle",
        "layout_type": "2x2",
        "sync": {"crosshair": True, "timeScale": True, "symbol": False, "timeframe": True},
        "specialMode": "options_4pack",
        "panels": DEFAULT_PANELS,
    },
    {
        "id": "preset_sector_view",
        "name": "Sector & Index View (NIFTY / BANKNIFTY / FINNIFTY / SENSEX)",
        "layout_type": "2x2",
        "sync": {"crosshair": True, "timeScale": False, "symbol": False, "timeframe": False},
        "panels": DEFAULT_PANELS,
    },
]


class MultiChartService:
    """Manages persistent multi-chart layouts, drawings, price alerts, and deduplicated WS subs."""

    def __init__(
        self,
        marketdata_service: MarketDataService,
        alert_service: AlertService,
        bus: EventBus,
    ) -> None:
        self._md = marketdata_service
        self._alerts = alert_service
        self._bus = bus
        self._active_chart_ids: set[int] = set()
        self._cached_alerts: list[dict[str, Any]] = []
        self._alert_lock = asyncio.Lock()

    async def refresh_alert_cache(self) -> None:
        factory = get_session_factory()
        async with factory() as db:
            res = await db.execute(select(ChartAlert).where(ChartAlert.is_active == True))  # noqa: E712
            rows = list(res.scalars().all())
            self._cached_alerts = [
                {
                    "id": r.id,
                    "instrument_id": r.instrument_id,
                    "symbol": r.symbol,
                    "target_price": r.target_price,
                    "condition": r.condition,
                    "note": r.note,
                }
                for r in rows
            ]

    def on_tick(self, tick: TickDTO) -> None:
        """Fast synchronous check for triggered price alerts; dispatches async DB update if hit."""
        if not self._cached_alerts or tick.last_trade_price <= 0:
            return
        px = tick.last_trade_price
        hit: list[dict[str, Any]] = []
        remaining: list[dict[str, Any]] = []
        for a in self._cached_alerts:
            if a["instrument_id"] != tick.instrument_id:
                remaining.append(a)
                continue
            cond = a["condition"]
            if (cond == "ABOVE" and px >= a["target_price"]) or (
                cond == "BELOW" and px <= a["target_price"]
            ):
                hit.append(a)
            else:
                remaining.append(a)
        if hit:
            self._cached_alerts = remaining
            try:
                loop = asyncio.get_running_loop()
                loop.create_task(self._handle_triggered_alerts(hit, px))
            except RuntimeError:
                pass

    async def _handle_triggered_alerts(self, hit: list[dict[str, Any]], ltp: float) -> None:
        factory = get_session_factory()
        now = datetime.now(timezone.utc)
        async with self._alert_lock:
            async with factory() as db:
                for a in hit:
                    await db.execute(
                        update(ChartAlert)
                        .where(ChartAlert.id == a["id"])
                        .values(is_active=False, triggered_at=now)
                    )
                    msg = (
                        f"Chart Price Alert: {a['symbol']} hit ₹{ltp:.2f} "
                        f"({a['condition']} ₹{a['target_price']:.2f}) {a['note']}"
                    )
                    self._bus.emit_log("WARNING", "ALERT", msg)
                    self._bus.publish("price_alert", {"symbol": a["symbol"], "ltp": ltp, **a})
                    try:
                        await self._alerts.send_alert("Chart Price Alert Triggered", msg)
                    except Exception:
                        pass
                await db.commit()

    async def resolve_market_bar_instruments(self, session: AsyncSession) -> list[dict[str, Any]]:
        """Resolve NIFTY, BANKNIFTY, SENSEX, INDIA VIX instrument IDs for the mini ticker strip."""
        targets = [
            {"key": "NIFTY", "segment": "NSE", "aliases": ["Nifty 50", "NIFTY 50"], "fallback": 10854},
            {"key": "BANKNIFTY", "segment": "NSE", "aliases": ["Nifty Bank", "NIFTY BANK"], "fallback": 10855},
            {"key": "SENSEX", "segment": "BSE", "aliases": ["SENSEX", "BSE SENSEX"], "fallback": 0},
            {"key": "INDIA VIX", "segment": "NSE", "aliases": ["India VIX", "INDIA VIX", "INDIAVIX"], "fallback": 0},
        ]
        res = await session.execute(
            select(Instrument).where(
                or_(
                    Instrument.instrument_type.in_(["IDX", "INDEX"]),
                    Instrument.symbol.in_(["NIFTY", "BANKNIFTY", "SENSEX", "INDIAVIX", "INDIA VIX"]),
                )
            )
        )
        rows = list(res.scalars().all())
        out: list[dict[str, Any]] = []
        for t in targets:
            aliases_l = {a.lower() for a in t["aliases"]}
            matched = next(
                (
                    r
                    for r in rows
                    if r.segment == t["segment"]
                    and (
                        r.company_name.strip().lower() in aliases_l
                        or r.symbol.strip().lower() in aliases_l
                        or any(a in r.company_name.lower() for a in aliases_l)
                    )
                ),
                None,
            )
            iid = matched.id if matched else t["fallback"]
            tick = self._md.get_latest_tick(iid) if iid > 0 else None
            out.append(
                {
                    "label": t["key"],
                    "instrument_id": iid,
                    "segment": t["segment"],
                    "tick": tick.model_dump() if tick else None,
                }
            )
        return out

    async def sync_subscriptions(self, instrument_ids: list[int]) -> dict[str, Any]:
        """Deduplicate subscriptions across all 4 chart panels + ticker bar & stay below 1000 WS limit."""
        desired = {int(i) for i in instrument_ids if int(i) > 0}
        to_unsub = sorted(self._active_chart_ids - desired)
        to_sub = sorted(desired - self._active_chart_ids)

        if to_unsub:
            try:
                await self._md.unsubscribe(to_unsub)
            except BrokerError as exc:
                logger.warning("MultiChart WS unsub error: %s", exc.message)
            self._active_chart_ids.difference_update(to_unsub)

        total_now = len(self._md._subscribed_ids)
        budget = max(0, (SAHI_WS_MAX_INSTRUMENTS - 50) - total_now)
        limit_reached = False
        if len(to_sub) > budget:
            limit_reached = True
            to_sub = to_sub[:budget]

        if to_sub:
            try:
                await self._md.subscribe(to_sub, mode="QUOTE")
                self._active_chart_ids.update(to_sub)
            except BrokerError as exc:
                return {
                    "ok": False,
                    "unique_chart_subscribed": len(self._active_chart_ids),
                    "total_subscribed": len(self._md._subscribed_ids),
                    "ws_limit": SAHI_WS_MAX_INSTRUMENTS,
                    "limit_reached": "TOO_MANY" in (exc.code or "") or limit_reached,
                    "error": exc.message,
                }

        return {
            "ok": True,
            "unique_chart_subscribed": len(self._active_chart_ids),
            "deduplicated_requested": len(desired),
            "unsubscribed": len(to_unsub),
            "total_subscribed": len(self._md._subscribed_ids),
            "ws_limit": SAHI_WS_MAX_INSTRUMENTS,
            "limit_reached": limit_reached,
        }

    async def unsubscribe_all(self) -> dict[str, Any]:
        ids = sorted(self._active_chart_ids)
        self._active_chart_ids.clear()
        if ids:
            try:
                await self._md.unsubscribe(ids)
            except BrokerError:
                pass
        return {"ok": True, "unsubscribed": len(ids), "total_subscribed": len(self._md._subscribed_ids)}

    async def list_layouts(self, session: AsyncSession) -> list[dict[str, Any]]:
        res = await session.execute(select(ChartLayout).order_by(ChartLayout.updated_at.desc()))
        return [
            {
                "id": r.id,
                "name": r.name,
                "layout_type": r.layout_type,
                "panels": json.loads(r.panels_json or "[]"),
                "sync": json.loads(r.sync_json or "{}"),
                "split_ratios": json.loads(r.split_ratios_json or "{}"),
                "is_active": r.is_active,
                "updated_at": r.updated_at.isoformat() if r.updated_at else None,
            }
            for r in res.scalars().all()
        ]

    async def save_layout(
        self,
        session: AsyncSession,
        *,
        name: str,
        layout_type: str,
        panels: list[dict[str, Any]],
        sync: dict[str, Any],
        split_ratios: dict[str, Any],
        set_active: bool = True,
    ) -> dict[str, Any]:
        clean_name = name.strip() or "Default"
        if set_active:
            await session.execute(update(ChartLayout).values(is_active=False))
        existing = (
            await session.execute(select(ChartLayout).where(ChartLayout.name == clean_name))
        ).scalar_one_or_none()
        if existing is None:
            existing = ChartLayout(
                name=clean_name,
                layout_type=layout_type,
                panels_json=json.dumps(panels),
                sync_json=json.dumps(sync),
                split_ratios_json=json.dumps(split_ratios),
                is_active=set_active,
            )
            session.add(existing)
        else:
            existing.layout_type = layout_type
            existing.panels_json = json.dumps(panels)
            existing.sync_json = json.dumps(sync)
            existing.split_ratios_json = json.dumps(split_ratios)
            existing.is_active = set_active
        await session.commit()
        await session.refresh(existing)
        return {
            "id": existing.id,
            "name": existing.name,
            "layout_type": existing.layout_type,
            "panels": panels,
            "sync": sync,
            "split_ratios": split_ratios,
            "is_active": existing.is_active,
        }

    async def delete_layout(self, session: AsyncSession, layout_id: int) -> None:
        await session.execute(delete(ChartLayout).where(ChartLayout.id == layout_id))
        await session.commit()

    async def get_drawings(self, session: AsyncSession, symbol: str) -> list[dict[str, Any]]:
        row = await session.get(ChartDrawing, symbol)
        if row is None:
            return []
        return json.loads(row.drawings_json or "[]")

    async def save_drawings(
        self, session: AsyncSession, *, symbol: str, instrument_id: int, drawings: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        row = await session.get(ChartDrawing, symbol)
        if row is None:
            row = ChartDrawing(
                symbol=symbol,
                instrument_id=instrument_id,
                drawings_json=json.dumps(drawings),
            )
            session.add(row)
        else:
            row.instrument_id = instrument_id or row.instrument_id
            row.drawings_json = json.dumps(drawings)
        await session.commit()
        return drawings

    async def list_alerts(self, session: AsyncSession, symbol: str | None = None) -> list[dict[str, Any]]:
        stmt = select(ChartAlert).order_by(ChartAlert.id.desc()).limit(100)
        if symbol:
            stmt = stmt.where(ChartAlert.symbol == symbol)
        res = await session.execute(stmt)
        return [
            {
                "id": r.id,
                "instrument_id": r.instrument_id,
                "symbol": r.symbol,
                "exchange_segment": r.exchange_segment,
                "target_price": r.target_price,
                "condition": r.condition,
                "note": r.note,
                "is_active": r.is_active,
                "triggered_at": r.triggered_at.isoformat() if r.triggered_at else None,
            }
            for r in res.scalars().all()
        ]

    async def create_alert(
        self,
        session: AsyncSession,
        *,
        instrument_id: int,
        symbol: str,
        exchange_segment: str,
        target_price: float,
        condition: str,
        note: str = "",
    ) -> dict[str, Any]:
        alert = ChartAlert(
            instrument_id=instrument_id,
            symbol=symbol,
            exchange_segment=exchange_segment,
            target_price=float(target_price),
            condition=condition.upper(),
            note=note,
            is_active=True,
        )
        session.add(alert)
        await session.commit()
        await session.refresh(alert)
        await self.refresh_alert_cache()
        return {
            "id": alert.id,
            "instrument_id": alert.instrument_id,
            "symbol": alert.symbol,
            "exchange_segment": alert.exchange_segment,
            "target_price": alert.target_price,
            "condition": alert.condition,
            "note": alert.note,
            "is_active": alert.is_active,
        }

    async def delete_alert(self, session: AsyncSession, alert_id: int) -> None:
        await session.execute(delete(ChartAlert).where(ChartAlert.id == alert_id))
        await session.commit()
        await self.refresh_alert_cache()
