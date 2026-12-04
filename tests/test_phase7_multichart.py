"""Phase 7 tests: Multi-Chart layout persistence, drawings, price alerts & WS deduplication."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from app.broker.base import TickDTO
from app.config import Settings
from app.models.database import create_all_tables, dispose_db, get_session_factory, init_db_engine
from app.services.alert_service import AlertService
from app.services.auth_service import AuthService
from app.services.event_bus import EventBus
from app.services.marketdata_service import MarketDataService
from app.services.multichart_service import MultiChartService


@pytest.mark.asyncio
async def test_multichart_layouts_drawings_alerts_and_dedup(tmp_path) -> None:
    db_path = (tmp_path / "mc_test.db").as_posix()
    init_db_engine(f"sqlite+aiosqlite:///{db_path}")
    await create_all_tables()

    try:
        bus = EventBus()
        broker = MagicMock()
        broker.is_authenticated = True
        broker.token_expires_at = None
        broker.token_scopes = []
        broker.subscribe_instruments = AsyncMock()
        broker.unsubscribe_instruments = AsyncMock()
        broker.get_quotes = AsyncMock(return_value={})

        auth = AuthService(broker, Settings(), bus)
        md = MarketDataService(broker, auth, bus)
        alerts = AlertService(Settings(), bus)
        mc = MultiChartService(md, alerts, bus)

        # 1) Subscription deduplication across 4 panels sharing symbols
        res1 = await mc.sync_subscriptions([10854, 10854, 10855, 10855])
        assert res1["ok"] is True
        assert res1["unique_chart_subscribed"] == 2
        broker.subscribe_instruments.assert_awaited_once()
        called_ids = sorted(broker.subscribe_instruments.await_args.args[0])
        assert called_ids == [10854, 10855]

        # Switch 1 panel -> unsubscribes 10855, keeps 10854, subscribes 12027 once
        res2 = await mc.sync_subscriptions([10854, 12027, 12027])
        assert res2["unique_chart_subscribed"] == 2
        broker.unsubscribe_instruments.assert_awaited_once_with([10855])

        # Unmount page -> unsubscribes remaining [10854, 12027]
        unsub = await mc.unsubscribe_all()
        assert unsub["unsubscribed"] == 2

        # 2) Layout save & load + active layout replacement
        factory = get_session_factory()
        async with factory() as db:
            l1 = await mc.save_layout(
                db,
                name="Morning Setup",
                layout_type="2x2",
                panels=[{"id": "p1", "symbol": "NIFTY 50", "timeframe": "5m"}],
                sync={"crosshair": True, "timeScale": True, "symbol": False, "timeframe": False},
                split_ratios={"x": 55, "y": 50},
                set_active=True,
            )
            assert l1["is_active"] is True
            layouts = await mc.list_layouts(db)
            assert len(layouts) == 1
            assert layouts[0]["name"] == "Morning Setup"
            assert layouts[0]["split_ratios"]["x"] == 55

            # 3) Persisted drawings per symbol
            drawings = [{"id": "d1", "tool": "trendline", "p1": {"time": 1700000000, "price": 24000}, "p2": {"time": 1700003600, "price": 24200}}]
            await mc.save_drawings(db, symbol="NIFTY 50", instrument_id=10854, drawings=drawings)
            loaded_d = await mc.get_drawings(db, "NIFTY 50")
            assert len(loaded_d) == 1
            assert loaded_d[0]["tool"] == "trendline"

            # 4) Chart price alerts trigger on tick
            created_alert = await mc.create_alert(
                db,
                instrument_id=10854,
                symbol="NIFTY 50",
                exchange_segment="NSE",
                target_price=24500.0,
                condition="ABOVE",
                note="Breakout",
            )
            assert created_alert["is_active"] is True

        # Tick below target does not fire
        mc.on_tick(TickDTO(instrument_id=10854, last_trade_price=24450.0))
        assert len(mc._cached_alerts) == 1

        # Tick >= target fires and clears cached active alert
        mc.on_tick(TickDTO(instrument_id=10854, last_trade_price=24510.0))
        assert len(mc._cached_alerts) == 0
    finally:
        await dispose_db()


def test_options_and_multichart_fastapi_routes(tmp_path, monkeypatch) -> None:
    from fastapi.testclient import TestClient

    from app import config
    from app.main import create_app

    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{(tmp_path / 'p67.db').as_posix()}")
    monkeypatch.setenv("SAHI_KEY_ID", "")
    monkeypatch.setenv("SAHI_SECRET", "")
    config.get_settings.cache_clear()
    app = create_app()
    with TestClient(app) as client:
        # Options routes
        assert client.get("/api/options/underlyings").status_code == 200
        assert client.get("/api/options/config").status_code == 200
        cfg = client.put("/api/options/config", json={"risk_free_rate": 0.07, "dividend_yield": 0.01})
        assert cfg.status_code == 200
        assert cfg.json()["risk_free_rate"] == 0.07

        payoff_res = client.post(
            "/api/options/payoff",
            json={
                "spot": 24000,
                "legs": [
                    {"txn_type": "S", "option_type": "CE", "strike": 24000, "premium": 150, "qty": 75},
                    {"txn_type": "S", "option_type": "PE", "strike": 24000, "premium": 140, "qty": 75},
                ],
            },
        )
        assert payoff_res.status_code == 200
        assert payoff_res.json()["net_premium"] == 21750.0

        # Multi-Chart routes
        presets = client.get("/api/charts/presets")
        assert presets.status_code == 200
        assert len(presets.json()["presets"]) >= 3

        saved = client.post(
            "/api/charts/layouts",
            json={
                "name": "Test Grid",
                "layout_type": "2x2",
                "panels": [{"id": "p1", "symbol": "NIFTY 50", "instrument_id": 10854, "timeframe": "5m"}],
                "sync": {"crosshair": True},
                "split_ratios": {"x": 50, "y": 50},
            },
        )
        assert saved.status_code == 200
        listed = client.get("/api/charts/layouts").json()["layouts"]
        assert len(listed) == 1

        d_put = client.put(
            "/api/charts/drawings/NIFTY%2050",
            json={"instrument_id": 10854, "drawings": [{"id": "d1", "tool": "hline", "p1": {"time": 1, "price": 24100}}]},
        )
        assert d_put.status_code == 200
        assert len(client.get("/api/charts/drawings/NIFTY%2050").json()["drawings"]) == 1

        a_post = client.post(
            "/api/charts/alerts",
            json={"instrument_id": 10854, "symbol": "NIFTY 50", "target_price": 25000, "condition": "ABOVE"},
        )
        assert a_post.status_code == 200
        assert len(client.get("/api/charts/alerts").json()["alerts"]) == 1

