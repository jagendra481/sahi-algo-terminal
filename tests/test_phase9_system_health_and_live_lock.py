"""Tests for System Health telemetry, rolling tick rate, recent errors, and LIVE lock gate."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

from fastapi.testclient import TestClient

from app.broker.base import AuthTokenInfo, TickDTO
from app.main import create_app


def test_system_health_and_live_mode_lock_gate(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv(
        "DATABASE_URL", f"sqlite+aiosqlite:///{(tmp_path / 'p9_health.db').as_posix()}"
    )
    monkeypatch.setenv("SAHI_KEY_ID", "")
    monkeypatch.setenv("SAHI_SECRET", "")
    from app import config

    config.get_settings.cache_clear()
    app = create_app()

    with TestClient(app) as client:
        container = app.state.container

        # Record sample errors (>20 to test 20-item limit) and ticks for tick_rate
        for i in range(25):
            container.event_bus.emit_log("ERROR", "TEST_ERR", f"Synthetic error #{i}")
        container.marketdata_service._record_tick(
            TickDTO(instrument_id=12027, last_trade_price=2500.0), from_rest=True
        )
        container.marketdata_service._record_tick(
            TickDTO(instrument_id=12027, last_trade_price=2501.0), from_rest=True
        )

        # 1. System Health returns complete diagnostics, tick rate, last 20 errors, and LIVE locked
        h_res = client.get("/api/system/health")
        assert h_res.status_code == 200
        h = h_res.json()
        assert h["mode"]["execution_mode"] == "PAPER"
        assert h["mode"]["live_unlocked"] is False
        assert h["market_feed"]["subscription_limit"] == 1000
        assert h["market_feed"]["tick_rate_per_sec"] > 0
        assert h["market_feed"]["last_tick_at"] is not None
        assert len(h["recent_errors"]) == 20
        assert h["recent_errors"][0]["data"]["message"] == "Synthetic error #24"
        assert len(h["go_live_checklist"]["one_lot_test_plan"]) == 6
        assert h["go_live_checklist"]["all_passed"] is False

        # 2. LIVE mode switch must be BLOCKED while locked
        live_try = client.post("/api/auth/mode", json={"mode": "LIVE", "confirm_live": True})
        assert live_try.status_code == 400
        assert live_try.json()["detail"]["code"] == "LIVE_MODE_LOCKED"

        # 3. LIVE unlock must be BLOCKED while Go-Live checklist items fail
        unlock_fail = client.post("/api/auth/live-unlock", json={"ack_phrase": "UNLOCK LIVE"})
        assert unlock_fail.status_code == 400
        assert unlock_fail.json()["detail"]["code"] == "LIVE_UNLOCK_BLOCKED"

        # 4. Run safe verification actions (kill_switch, reconciliation, one_lot_plan)
        assert client.post("/api/system/verify-checklist", json={"action": "kill_switch"}).status_code == 200
        assert client.post("/api/system/verify-checklist", json={"action": "reconciliation"}).status_code == 200
        assert client.post("/api/system/verify-checklist", json={"action": "one_lot_plan"}).status_code == 200
        assert container.risk_engine.kill_switch_active is False

        # Mock authenticated session + static IP verified + broker SL implemented to test full unlock path
        mock_broker = MagicMock()
        mock_broker.is_authenticated = True
        mock_broker.token_expires_at = None
        mock_broker.token_scopes = ["marketdata.read", "funds.read", "orders.read", "orders.write"]
        mock_broker.get_positions = AsyncMock(return_value=[])
        mock_broker.get_orders = AsyncMock(return_value=[])
        container.broker = mock_broker
        container.auth_service._broker = mock_broker
        container.auth_service._session_info = AuthTokenInfo(
            key_id="pk_live_test",
            user_id="U_TEST",
            user_name="Tester",
            scopes=mock_broker.token_scopes,
        )
        container.auth_service._static_ip_verified = True
        container.auth_service._egress_ip = "20.244.34.90"
        container.strategy_runner.auto_place_broker_sl = True

        # Wrong phrase still rejected even when checklist passes
        bad_phrase = client.post("/api/auth/live-unlock", json={"ack_phrase": "unlock"})
        assert bad_phrase.status_code == 400

        # Exact phrase UNLOCK LIVE unlocks the gate cleanly
        ok_unlock = client.post("/api/auth/live-unlock", json={"ack_phrase": "UNLOCK LIVE"})
        assert ok_unlock.status_code == 200
        assert ok_unlock.json()["live_unlocked"] is True

        # Switching to LIVE now succeeds when confirmed, and locking reverts to PAPER
        go_live = client.post("/api/auth/mode", json={"mode": "LIVE", "confirm_live": True})
        assert go_live.status_code == 200
        assert go_live.json()["execution_mode"] == "LIVE"

        re_lock = client.post("/api/auth/live-lock")
        assert re_lock.status_code == 200
        assert re_lock.json()["live_unlocked"] is False
        assert re_lock.json()["session"]["execution_mode"] == "PAPER"

    config.get_settings.cache_clear()
