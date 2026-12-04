"""Periodic broker-truth position & order reconciliation service."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from app.broker.base import BrokerError
from app.services.alert_service import AlertService
from app.services.auth_service import AuthService
from app.services.event_bus import EventBus
from app.services.portfolio_service import PortfolioService
from app.strategy_engine.runner import StrategyRunner

logger = logging.getLogger(__name__)


class ReconciliationService:
    """Reconciles internal strategy state against broker positions & order book."""

    def __init__(
        self,
        auth_service: AuthService,
        portfolio_service: PortfolioService,
        strategy_runner: StrategyRunner,
        alert_service: AlertService,
        bus: EventBus,
    ) -> None:
        self._auth = auth_service
        self._portfolio = portfolio_service
        self._runner = strategy_runner
        self._alerts = alert_service
        self._bus = bus
        self._last_run_at: datetime | None = None
        self._last_discrepancies: list[dict[str, Any]] = []
        self._protective: Any = None

    def attach_protective_manager(self, protective: Any) -> None:
        self._protective = protective

    async def reconcile_now(self) -> dict[str, Any]:
        """Compare broker positions (source of truth) with active strategy legs."""
        if not self._auth.is_authenticated or self._auth.execution_mode != "LIVE":
            return {
                "ran": False,
                "reason": "Reconciliation runs when authenticated in LIVE mode.",
                "discrepancies": [],
            }

        try:
            await self._portfolio.sync_orders()
            broker_positions = await self._portfolio.get_positions()
        except BrokerError as exc:
            self._bus.emit_log("WARNING", "RECONCILE", f"Broker reconciliation skipped: {exc.message}")
            return {"ran": False, "reason": exc.message, "discrepancies": []}

        broker_net: dict[str, int] = {}
        for p in broker_positions:
            if p.net_qty != 0:
                broker_net[p.symbol] = broker_net.get(p.symbol, 0) + p.net_qty

        strategy_net: dict[str, int] = {}
        for st in self._runner._active.values():
            for sym, leg in st.open_legs.items():
                if leg.qty != 0:
                    strategy_net[sym] = strategy_net.get(sym, 0) + leg.qty

        discrepancies: list[dict[str, Any]] = []
        for sym in sorted(set(broker_net.keys()) | set(strategy_net.keys())):
            b_qty = broker_net.get(sym, 0)
            s_qty = strategy_net.get(sym, 0)
            if b_qty != s_qty:
                discrepancies.append(
                    {"symbol": sym, "broker_qty": b_qty, "strategy_qty": s_qty}
                )

        self._last_run_at = datetime.now(timezone.utc)
        self._last_discrepancies = discrepancies

        if discrepancies:
            msg = f"Broker position mismatch detected: {discrepancies}"
            self._bus.emit_log("WARNING", "RECONCILE", msg)
            await self._alerts.send_alert("RECONCILE_MISMATCH", msg)
        else:
            self._bus.emit_log("INFO", "RECONCILE", "Broker positions reconciled cleanly (0 mismatches).")

        sl_summary: dict[str, Any] = {}
        if self._protective is not None:
            sl_summary = await self._protective.reconcile_startup_brackets()

        return {
            "ran": True,
            "timestamp": self._last_run_at.isoformat(),
            "discrepancies": discrepancies,
            "protective_reconcile": sl_summary,
        }

    def get_status(self) -> dict[str, Any]:
        return {
            "last_run_at": self._last_run_at.isoformat() if self._last_run_at else None,
            "discrepancies": self._last_discrepancies,
        }
