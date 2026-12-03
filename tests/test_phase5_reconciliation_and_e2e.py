"""Phase 5 tests: broker reconciliation, LIVE mode confirmation, and settings endpoints."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

from app.broker.base import AuthTokenInfo, PositionDTO
from app.config import Settings
from app.main import create_app
from app.services.alert_service import AlertService
from app.services.auth_service import AuthService
from app.services.event_bus import EventBus
from app.services.reconciliation_service import ReconciliationService


@pytest.mark.asyncio
async def test_broker_reconciliation_detects_mismatch() -> None:
    bus = EventBus()
    broker = MagicMock()
    broker.is_authenticated = True
    broker.token_expires_at = None
    broker.token_scopes = ["orders.read", "positions.read"]

    auth = AuthService(broker, Settings(), bus)
    auth._session_info = AuthTokenInfo(key_id="pk_test", user_id="U1", user_name="Trader")
    auth.set_execution_mode("LIVE", confirm_live=True)

    portfolio = MagicMock()
    portfolio.sync_orders = AsyncMock(return_value=[])
    portfolio.get_positions = AsyncMock(
        return_value=[
            PositionDTO(
                exchange_segment="NSE",
                symbol="RELIANCE",
                instrument_id=12027,
                product="I",
                net_qty=10,
                net_avg_price=2500.0,
            )
        ]
    )

    runner = MagicMock()
    runner._active = {}  # strategy thinks 0 open qty -> mismatch of 10!
    alerts = AlertService(Settings(), bus)
    rec = ReconciliationService(auth, portfolio, runner, alerts, bus)

    res = await rec.reconcile_now()
    assert res["ran"] is True
    assert len(res["discrepancies"]) == 1
    assert res["discrepancies"][0] == {"symbol": "RELIANCE", "broker_qty": 10, "strategy_qty": 0}


def test_phase5_settings_and_reconcile_routes(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{(tmp_path / 'p5.db').as_posix()}")
    monkeypatch.setenv("SAHI_KEY_ID", "")
    monkeypatch.setenv("SAHI_SECRET", "")
    from app import config

    config.get_settings.cache_clear()
    app = create_app()
    with TestClient(app) as client:
        s_res = client.get("/api/settings")
        assert s_res.status_code == 200
        assert "reconciliation" in s_res.json()

        r_res = client.post("/api/portfolio/reconcile")
        assert r_res.status_code == 200
        assert r_res.json()["ran"] is False  # PAPER mode / unauthenticated
    config.get_settings.cache_clear()
