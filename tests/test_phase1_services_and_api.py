"""Phase 1 service and API tests: scrip master, auth mode safety, Stream+Snapshot, and routes."""

from __future__ import annotations

from datetime import datetime
from unittest.mock import AsyncMock, MagicMock
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.broker.base import AuthTokenInfo, OrderDTO, PositionDTO
from app.broker.paper_broker import PaperBroker
from app.config import Settings
from app.main import create_app
from app.models.database import create_all_tables, dispose_db, get_session_factory, init_db_engine
from app.services.auth_service import AuthService, get_market_phase
from app.services.event_bus import EventBus
from app.services.instrument_service import InstrumentService, parse_scrip_master_csv
from app.services.marketdata_service import MarketDataService
from app.services.portfolio_service import PortfolioService

IST = ZoneInfo("Asia/Kolkata")

SAMPLE_CSV = """id,isin,symbol,company_name,series,underlying_symbol,exchange,segment,token,instrument_type,option_type,expiry_date,strike_price,lot_size,tick_size,freeze_quantity,price_precision,price_multiplier
10854,,,Nifty 50,,,NSE,NSE,26000,IDX,,,0.00,0,0.00,0,0,0
12027,INE002A01018,RELIANCE,Reliance Industries,EQ,,NSE,NSE,2885,STK,,,0.00,1,0.10,0,2,1
1914891,,NIFTY27OCT26C25000,,,NIFTY,NSE,NFO,51440,OPTIDX,CE,27-10-2026,25000.00,65,0.05,3510,2,1
1963491,,RELIANCE23NOV26F,,,RELIANCE,NSE,NFO,61697,FUTSTK,,23-11-2026,-0.01,500,0.10,20000,2,1
"""


def test_parse_scrip_master_csv() -> None:
    rows = parse_scrip_master_csv(SAMPLE_CSV)
    assert len(rows) == 4
    idx = rows[0]
    assert idx["id"] == 10854
    assert idx["company_name"] == "Nifty 50"
    assert idx["symbol"] == ""

    opt = rows[2]
    assert opt["segment"] == "NFO"
    assert opt["strike_price"] == 25000.0
    assert opt["lot_size"] == 65
    assert opt["freeze_quantity"] == 3510


def test_market_phase_windows() -> None:
    maint = datetime(2026, 12, 3, 5, 30, tzinfo=IST)
    assert get_market_phase(maint)["in_maintenance"] is True
    assert get_market_phase(maint)["phase"] == "MAINTENANCE"

    open_dt = datetime(2026, 12, 3, 10, 15, tzinfo=IST)  # Thursday
    assert get_market_phase(open_dt)["is_open"] is True
    assert get_market_phase(open_dt)["phase"] == "OPEN"

    closed_dt = datetime(2026, 12, 3, 16, 0, tzinfo=IST)
    assert get_market_phase(closed_dt)["is_open"] is False
    assert get_market_phase(closed_dt)["phase"] == "CLOSED"


def test_auth_service_defaults_to_paper_and_guards_live() -> None:
    broker = MagicMock()
    broker.is_authenticated = False
    broker.token_expires_at = None
    broker.token_scopes = []
    settings = Settings()
    bus = EventBus()
    auth = AuthService(broker, settings, bus)

    assert auth.execution_mode == "PAPER"
    with pytest.raises(ValueError, match="explicit confirmation"):
        auth.set_execution_mode("LIVE", confirm_live=False)

    broker.is_authenticated = True
    with pytest.raises(ValueError, match="explicit confirmation"):
        auth.set_execution_mode("LIVE", confirm_live=False)

    assert auth.set_execution_mode("LIVE", confirm_live=True) == "LIVE"
    assert auth.set_execution_mode("PAPER") == "PAPER"


@pytest.mark.asyncio
async def test_stream_plus_snapshot_reconciliation_and_instrument_search(tmp_path) -> None:
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'test.db').as_posix()}"
    init_db_engine(db_url)
    await create_all_tables()
    try:
        bus = EventBus()
        inst_svc = InstrumentService("https://example.com/instruments.csv", bus)
        rows = parse_scrip_master_csv(SAMPLE_CSV)
        factory = get_session_factory()
        async with factory() as session:
            from app.models.tables import Instrument

            await session.run_sync(lambda s: s.bulk_insert_mappings(Instrument, rows))
            await session.commit()
            found = await inst_svc.search(session, query="RELIANCE", segment="NSE")
            assert len(found) == 1
            assert found[0].id == 12027

        broker = MagicMock()
        broker.is_authenticated = True
        broker.token_expires_at = None
        broker.token_scopes = ["orders.read"]
        broker.get_orders = AsyncMock(
            return_value=[
                OrderDTO(
                    order_id="1001",
                    exchange_segment="NSE",
                    symbol="RELIANCE",
                    txn_type="B",
                    order_type="LMT",
                    product="I",
                    validity="DAY",
                    qty=10,
                    filled_qty=4,
                    price=2500.0,
                    status="OpenPartial",
                    created_at=1000,
                    last_modified_at=2000,
                )
            ]
        )
        auth = AuthService(broker, Settings(), bus)
        auth._session_info = AuthTokenInfo(key_id="pk_1", user_id="U1", user_name="Trader")
        auth._execution_mode = "LIVE"
        md = MarketDataService(broker, auth, bus)
        pf = PortfolioService(broker, PaperBroker(bus), auth, md, inst_svc, bus)

        # Newer stream event arrives first
        pf._merge_order(
            OrderDTO(
                order_id="1001",
                exchange_segment="NSE",
                symbol="RELIANCE",
                txn_type="B",
                order_type="LMT",
                product="I",
                validity="DAY",
                qty=10,
                filled_qty=10,
                price=2500.0,
                avg_price=2499.5,
                status="Completed",
                created_at=1000,
                last_modified_at=3000,
            )
        )
        # Older REST snapshot arrives later -> must NOT overwrite Completed status!
        orders = await pf.sync_orders()
        assert len(orders) == 1
        assert orders[0].status == "Completed"
        assert orders[0].filled_qty == 10
    finally:
        await dispose_db()


def test_fastapi_phase1_routes(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{(tmp_path / 'api.db').as_posix()}")
    monkeypatch.setenv("SAHI_KEY_ID", "")
    monkeypatch.setenv("SAHI_SECRET", "")
    # Reset cached settings for test isolation
    from app import config

    config.get_settings.cache_clear()
    app = create_app()
    with TestClient(app) as client:
        r = client.get("/api/health")
        assert r.status_code == 200
        assert r.json()["status"] == "ok"

        status = client.get("/api/auth/status")
        assert status.status_code == 200
        assert status.json()["session"]["execution_mode"] == "PAPER"

        # LIVE mode must reject without confirm_live=true
        mode_res = client.post("/api/auth/mode", json={"mode": "LIVE", "confirm_live": False})
        assert mode_res.status_code == 400

        # Square-off ALL must reject without confirm=true
        sq_res = client.post("/api/portfolio/square-off-all", json={"confirm": False})
        assert sq_res.status_code == 400
    config.get_settings.cache_clear()
