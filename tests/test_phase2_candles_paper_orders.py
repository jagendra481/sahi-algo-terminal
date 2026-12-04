"""Phase 2 tests: multi-timeframe candle builder, PaperBroker, OrderManager, and API routes."""

from __future__ import annotations

from datetime import datetime
from unittest.mock import AsyncMock, MagicMock
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.broker.base import (
    AuthTokenInfo,
    BrokerIpNotAllowedError,
    BrokerTimeoutError,
    BrokerValidationError,
    CandleDTO,
    ModifyOrderRequestDTO,
    OrderDTO,
    OrderRequestDTO,
    TickDTO,
)
from app.broker.paper_broker import PaperBroker
from app.config import Settings
from app.main import create_app
from app.models.database import create_all_tables, dispose_db, get_session_factory, init_db_engine
from app.models.tables import Instrument
from app.services.auth_service import AuthService
from app.services.candle_service import CandleService, align_bucket_ms
from app.services.event_bus import EventBus
from app.services.instrument_service import InstrumentService
from app.services.marketdata_service import MarketDataService
from app.services.order_manager import OrderManager, slice_quantity

IST = ZoneInfo("Asia/Kolkata")


def test_candle_ist_alignment_and_tick_aggregation() -> None:
    # 09:17:20 IST on 2026-12-03 -> 5m bucket should start at 09:15:00 IST
    dt = datetime(2026, 12, 3, 9, 17, 20, tzinfo=IST)
    ts_ms = int(dt.timestamp() * 1000)
    bucket_5m = align_bucket_ms(ts_ms, "5m")
    bucket_dt = datetime.fromtimestamp(bucket_5m / 1000.0, tz=IST)
    assert bucket_dt.hour == 9 and bucket_dt.minute == 15 and bucket_dt.second == 0

    bus = EventBus()
    broker = MagicMock()
    auth = MagicMock()
    auth.is_authenticated = False
    cs = CandleService(broker, auth, bus)

    cs.on_tick(TickDTO(instrument_id=12027, last_trade_price=2500.0, last_trade_time=ts_ms, volume_today=100, last_trade_qty=100))
    cs.on_tick(TickDTO(instrument_id=12027, last_trade_price=2510.0, last_trade_time=ts_ms + 500, volume_today=150, last_trade_qty=50))
    cs.on_tick(TickDTO(instrument_id=12027, last_trade_price=2495.0, last_trade_time=ts_ms + 1200, volume_today=200, last_trade_qty=50))

    bars_5m = cs.get_cached_candles(12027, "5m")
    assert len(bars_5m) == 1
    assert bars_5m[0].open == 2500.0
    assert bars_5m[0].high == 2510.0
    assert bars_5m[0].low == 2495.0
    assert bars_5m[0].close == 2495.0
    assert bars_5m[0].volume == 200

    bars_1s = cs.get_cached_candles(12027, "1s")
    assert len(bars_1s) == 2


def test_paper_broker_mkt_lmt_sl_and_pnl() -> None:
    bus = EventBus()
    pb = PaperBroker(bus, initial_capital=500_000.0, slippage_bps=0.0)

    # Buy 10 RELIANCE @ MKT 2500
    buy_ord = pb.place_order(
        OrderRequestDTO(
            exchange_segment="NSE",
            symbol="RELIANCE",
            txn_type="B",
            qty=10,
            order_type="MKT",
            product="I",
            validity="DAY",
            price=0.0,
        ),
        instrument_id=12027,
        ltp=2500.0,
    )
    assert buy_ord.status == "Completed"
    assert buy_ord.avg_price == 2500.0

    # Place resting limit sell @ 2520
    sell_lmt = pb.place_order(
        OrderRequestDTO(
            exchange_segment="NSE",
            symbol="RELIANCE",
            txn_type="S",
            qty=10,
            order_type="LMT",
            product="I",
            validity="DAY",
            price=2520.0,
        ),
        instrument_id=12027,
        ltp=2500.0,
    )
    assert sell_lmt.status == "Open"

    # Tick at 2510 shouldn't fill limit sell at 2520
    pb.on_tick(TickDTO(instrument_id=12027, last_trade_price=2510.0))
    assert pb.get_orders()[0].status == "Open"
    positions = pb.get_positions()
    assert positions[0].net_qty == 10
    assert positions[0].unrealised_pnl == 100.0

    # Tick at 2520 fills limit sell and realizes +200 gross P&L
    pb.on_tick(TickDTO(instrument_id=12027, last_trade_price=2520.0))
    positions = pb.get_positions()
    assert positions[0].net_qty == 0
    assert positions[0].realised_pnl == 200.0


def test_freeze_quantity_slicing() -> None:
    assert slice_quantity(5000, 1800) == [1800, 1800, 1400]
    assert slice_quantity(1800, 1800) == [1800]
    assert slice_quantity(500, 0) == [500]


@pytest.mark.asyncio
async def test_order_manager_idempotency_slicing_and_timeout_recovery(tmp_path) -> None:
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'om.db').as_posix()}"
    init_db_engine(db_url)
    await create_all_tables()
    try:
        factory = get_session_factory()
        async with factory() as session:
            session.add(
                Instrument(
                    id=1914891,
                    symbol="NIFTY27OCT26C25000",
                    segment="NFO",
                    exchange="NSE",
                    instrument_type="OPTIDX",
                    lot_size=65,
                    tick_size=0.05,
                    freeze_quantity=1950,
                )
            )
            await session.commit()

        bus = EventBus()
        broker = MagicMock()
        broker.is_authenticated = True
        broker.token_expires_at = None
        broker.token_scopes = ["orders.write", "orders.read"]

        auth = AuthService(broker, Settings(), bus)
        auth._session_info = AuthTokenInfo(key_id="pk_1", user_id="U1", user_name="T")
        inst_svc = InstrumentService("https://example.com/inst.csv", bus)
        md = MarketDataService(broker, auth, bus)
        pb = PaperBroker(bus)
        om = OrderManager(broker, pb, auth, inst_svc, md, bus)

        # Lot-size validation check in PAPER mode
        with pytest.raises(BrokerValidationError, match="multiple of lot_size"):
            await om.place_order(
                OrderRequestDTO(
                    exchange_segment="NFO",
                    symbol="NIFTY27OCT26C25000",
                    txn_type="B",
                    qty=50,
                    order_type="MKT",
                    product="M",
                    validity="DAY",
                    price=0.0,
                ),
                reference_ltp=150.0,
            )

        # Freeze-qty slicing: 2600 > 1950 -> 2 orders [1950, 650]
        ids = await om.place_order(
            OrderRequestDTO(
                exchange_segment="NFO",
                symbol="NIFTY27OCT26C25000",
                txn_type="B",
                qty=2600,
                order_type="MKT",
                product="M",
                validity="DAY",
                price=0.0,
            ),
            signal_id="SIG-100",
            reference_ltp=150.0,
        )
        assert len(ids) == 2

        # Duplicate signal_id rejected
        with pytest.raises(BrokerValidationError, match="Duplicate signal_id"):
            await om.place_order(
                OrderRequestDTO(
                    exchange_segment="NFO",
                    symbol="NIFTY27OCT26C25000",
                    txn_type="B",
                    qty=65,
                    order_type="MKT",
                    product="M",
                    validity="DAY",
                    price=0.0,
                ),
                signal_id="SIG-100",
                reference_ltp=150.0,
            )

        # LIVE mode timeout recovery via GET /v1/orders
        auth.set_execution_mode("LIVE", confirm_live=True)
        broker.place_order = AsyncMock(side_effect=BrokerTimeoutError("timed out"))
        broker.get_orders = AsyncMock(
            return_value=[
                OrderDTO(
                    order_id="SAHI-RECOVERED-1",
                    exchange_segment="NFO",
                    symbol="NIFTY27OCT26C25000",
                    txn_type="B",
                    order_type="LMT",
                    product="M",
                    validity="DAY",
                    qty=65,
                    price=145.0,
                    status="Open",
                    created_at=9_999_999_999_999,
                    last_modified_at=9_999_999_999_999,
                )
            ]
        )
        recovered = await om.place_order(
            OrderRequestDTO(
                exchange_segment="NFO",
                symbol="NIFTY27OCT26C25000",
                txn_type="B",
                qty=65,
                order_type="LMT",
                product="M",
                validity="DAY",
                price=145.0,
            ),
            signal_id="SIG-TIMEOUT",
        )
        assert recovered == ["SAHI-RECOVERED-1"]

        # Static IP error recorded cleanly
        broker.place_order = AsyncMock(side_effect=BrokerIpNotAllowedError("IP blocked", status=403, code="IP_NOT_ALLOWED"))
        with pytest.raises(BrokerIpNotAllowedError):
            await om.place_order(
                OrderRequestDTO(
                    exchange_segment="NFO",
                    symbol="NIFTY27OCT26C25000",
                    txn_type="B",
                    qty=65,
                    order_type="LMT",
                    product="M",
                    validity="DAY",
                    price=145.0,
                ),
                signal_id="SIG-IP",
            )
        assert auth.last_ip_error is not None
    finally:
        await dispose_db()


def test_phase2_fastapi_routes(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{(tmp_path / 'p2.db').as_posix()}")
    monkeypatch.setenv("SAHI_KEY_ID", "")
    monkeypatch.setenv("SAHI_SECRET", "")
    from app import config

    config.get_settings.cache_clear()
    app = create_app()
    with TestClient(app) as client:
        # Watchlist add / get / delete
        add_res = client.post(
            "/api/marketdata/watchlist",
            json={"instrument_id": 12027, "symbol": "RELIANCE", "exchange_segment": "NSE"},
        )
        assert add_res.status_code == 200
        wl = client.get("/api/marketdata/watchlist").json()["items"]
        assert len(wl) == 1
        assert wl[0]["symbol"] == "RELIANCE"

        # Margin check in PAPER mode
        m_res = client.post(
            "/api/orders/margin",
            json={
                "exchange_segment": "NSE",
                "symbol": "RELIANCE",
                "txn_type": "B",
                "qty": 5,
                "order_type": "LMT",
                "product": "I",
                "validity": "DAY",
                "price": 2500.0,
            },
        )
        assert m_res.status_code == 200
        assert m_res.json()["required_margin"] == 2500.0

        # Disable stale-feed block for offline paper route testing during market hours
        client.put("/api/risk/limits", json={"block_on_stale_feed": False})

        # Place resting paper limit order, modify, and cancel
        p_res = client.post(
            "/api/orders",
            json={
                "exchange_segment": "NSE",
                "symbol": "RELIANCE",
                "txn_type": "B",
                "qty": 5,
                "order_type": "LMT",
                "product": "I",
                "validity": "DAY",
                "price": 2400.0,
                "reference_ltp": 2500.0,
            },
        )
        assert p_res.status_code == 200
        oid = p_res.json()["order_ids"][0]
        assert oid.startswith("PAPER-")

        mod_res = client.put(f"/api/orders/{oid}", json={"price": 2410.0, "qty": 6})
        assert mod_res.status_code == 200

        del_res = client.delete(f"/api/orders/{oid}")
        assert del_res.status_code == 200

        orders = client.get("/api/orders").json()["orders"]
        assert orders[0]["status"] == "Cancelled"

        # Candles endpoint
        c_res = client.get("/api/marketdata/candles?instrument_id=12027&timeframe=5m")
        assert c_res.status_code == 200
        assert c_res.json()["timeframe"] == "5m"
    config.get_settings.cache_clear()
