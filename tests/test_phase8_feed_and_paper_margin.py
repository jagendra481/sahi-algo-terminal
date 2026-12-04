"""Tests for self-healing MarketData feed diagnostics, targeted stale risk check, and strict PAPER margin isolation."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

from app.broker.base import (
    AuthTokenInfo,
    BrokerValidationError,
    FundsDTO,
    MarginQuoteDTO,
    OrderRequestDTO,
    TickDTO,
)
from app.broker.paper_broker import PaperBroker, estimate_indian_charges
from app.config import Settings
from app.main import create_app
from app.models.database import create_all_tables, dispose_db, get_session_factory, init_db_engine
from app.models.tables import Instrument
from app.risk.engine import RiskEngine, RiskRejectedError
from app.services.auth_service import AuthService
from app.services.event_bus import EventBus
from app.services.instrument_service import InstrumentService
from app.services.marketdata_service import MarketDataService, SAHI_WS_MAX_SUBSCRIPTIONS
from app.services.order_manager import OrderManager


@pytest.mark.asyncio
async def test_feed_state_machine_reconnect_and_targeted_stale_check(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(
        "app.services.marketdata_service.get_market_phase",
        lambda: {
            "phase": "OPEN",
            "is_open": True,
            "in_maintenance": False,
            "ist_time": "11:00:00 IST",
        },
    )
    monkeypatch.setattr("app.services.marketdata_service._RECONNECT_BACKOFF_SECONDS", (0.05,))

    init_db_engine(f"sqlite+aiosqlite:///{(tmp_path / 'p8_feed.db').as_posix()}")
    await create_all_tables()
    try:
        factory = get_session_factory()
        async with factory() as session:
            session.add_all(
                [
                    Instrument(
                        id=1001,
                        symbol="RELIANCE",
                        underlying_symbol="RELIANCE",
                        exchange="NSE",
                        segment="NSE",
                        instrument_type="STK",
                        lot_size=1,
                        tick_size=0.05,
                        freeze_quantity=0,
                    ),
                    Instrument(
                        id=1002,
                        symbol="TCS",
                        underlying_symbol="TCS",
                        exchange="NSE",
                        segment="NSE",
                        instrument_type="STK",
                        lot_size=1,
                        tick_size=0.05,
                        freeze_quantity=0,
                    ),
                    Instrument(
                        id=1003,
                        symbol="NIFTY29DEC26C26000",
                        underlying_symbol="NIFTY",
                        exchange="NSE",
                        segment="NFO",
                        instrument_type="OPTIDX",
                        option_type="CE",
                        expiry_date="2026-12-29",
                        strike_price=26000.0,
                        lot_size=65,
                        tick_size=0.05,
                        freeze_quantity=1800,
                    ),
                    Instrument(
                        id=1004,
                        symbol="INFY",
                        underlying_symbol="INFY",
                        exchange="NSE",
                        segment="NSE",
                        instrument_type="STK",
                        lot_size=1,
                        tick_size=0.05,
                        freeze_quantity=0,
                    ),
                ]
            )
            await session.commit()

        bus = EventBus()
        callbacks_holder: dict[str, object] = {}

        broker = MagicMock()
        broker.is_authenticated = True
        broker.token_expires_at = None
        broker.token_scopes = ["marketdata.read", "orders.read"]

        async def _fake_start_streams(**kwargs):
            callbacks_holder.update(kwargs)

        broker.start_streams = AsyncMock(side_effect=_fake_start_streams)
        broker.stop_streams = AsyncMock()
        broker.subscribe_instruments = AsyncMock()
        broker.unsubscribe_instruments = AsyncMock()
        broker.get_quotes = AsyncMock(return_value={})

        auth = AuthService(broker, Settings(), bus)
        auth._session_info = AuthTokenInfo(key_id="pk_1", user_id="U1", user_name="T")
        inst_svc = InstrumentService("https://example.com/inst.csv", bus)
        md = MarketDataService(broker, auth, bus, stale_seconds=15)
        paper = PaperBroker(bus)
        om = OrderManager(broker, paper, auth, inst_svc, md, bus)
        risk = RiskEngine(Settings(block_on_stale_feed=True), auth, md, bus)
        om.attach_risk_and_alerts(risk, None)

        # Start streams -> CONNECTED even before symbols subscribed
        await md.start()
        h0 = md.get_health()
        assert h0["state"] == "CONNECTED"
        assert h0["feed_stale"] is False
        assert h0["subscription_limit"] == SAHI_WS_MAX_SUBSCRIPTIONS

        # Deduplicate duplicate instrument IDs on subscribe
        await md.subscribe([1001, 1001, 1002], mode="QUOTE")
        assert len(md._subscribed_ids) == 2
        broker.subscribe_instruments.assert_awaited_once_with([1001, 1002], mode="QUOTE")

        # Targeted stale rule: 1001 is fresh, unrelated 1002 is stale (60s old)
        now = datetime.now(timezone.utc)
        md._record_tick(TickDTO(instrument_id=1001, last_trade_price=2500.0))
        md._last_tick_at_by_id[1002] = now - timedelta(seconds=60)
        assert md.is_feed_stale(1001) is False
        assert md.is_feed_stale(1002) is True

        # Order on 1001 succeeds despite unrelated 1002 being stale
        oids_1001 = await om.place_order(
            OrderRequestDTO(
                exchange_segment="NSE",
                symbol="RELIANCE",
                txn_type="B",
                qty=2,
                order_type="LMT",
                product="C",
                validity="DAY",
                price=2500.0,
            ),
            reference_ltp=2500.0,
        )
        assert len(oids_1001) == 1

        # Simulate fatal WS disconnect (4408) -> triggers self-healing reconnect + resubscribe!
        start_calls_before = broker.start_streams.await_count
        callbacks_holder["on_stream_error"]("Missed heartbeat", 4408)
        assert md.get_health()["state"] == "RECONNECTING"
        assert md.get_health()["last_close_code"] == 4408
        await asyncio.sleep(0.15)
        assert broker.start_streams.await_count > start_calls_before
        assert md.get_health()["state"] == "CONNECTED"
        # Resubscribed 1001 & 1002 after reconnect
        assert broker.subscribe_instruments.await_count >= 2

        # Instrument 1003 has no WS tick -> REST quote fallback succeeds before rejecting!
        broker.get_quotes = AsyncMock(
            return_value={
                1003: TickDTO(instrument_id=1003, last_trade_price=180.0, volume_today=5000)
            }
        )
        oids_1003 = await om.place_order(
            OrderRequestDTO(
                exchange_segment="NFO",
                symbol="NIFTY29DEC26C26000",
                txn_type="B",
                qty=65,
                order_type="MKT",
                product="M",
                validity="DAY",
                price=0.0,
            )
        )
        assert len(oids_1003) == 1
        broker.get_quotes.assert_awaited_with([1003])

        # Instrument 1004 has no WS tick AND REST fallback returns empty -> RiskRejectedError with exact reason!
        broker.get_quotes = AsyncMock(return_value={})
        with pytest.raises(RiskRejectedError) as exc_info:
            await om.place_order(
                OrderRequestDTO(
                    exchange_segment="NSE",
                    symbol="INFY",
                    txn_type="B",
                    qty=1,
                    order_type="LMT",
                    product="C",
                    validity="DAY",
                    price=1500.0,
                )
            )
        assert exc_info.value.code == "RISK_STALE_FEED"
        assert "INFY" in exc_info.value.message
        assert "instrument_last_tick=" in exc_info.value.message
        assert "overall_last_tick=" in exc_info.value.message

        await md.stop()
    finally:
        await dispose_db()


def test_paper_mode_margin_isolation_breakdown_and_reset(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{(tmp_path / 'p8_margin.db').as_posix()}")
    monkeypatch.setenv("SAHI_KEY_ID", "")
    monkeypatch.setenv("SAHI_SECRET", "")
    from app import config

    config.get_settings.cache_clear()
    app = create_app()

    with TestClient(app) as client:
        container = app.state.container
        # Simulate user signed into Sahi (is_authenticated=True) while remaining in PAPER mode!
        broker = container.broker
        broker.get_funds = AsyncMock(
            return_value=FundsDTO(stocks_delivery=3392.01, intraday_and_fno_selling=3392.01)
        )
        broker.get_order_margin = AsyncMock(
            return_value=MarginQuoteDTO(
                required_margin=25000.0, available_margin=3392.01, affordable=False
            )
        )
        broker.get_basket_margin = AsyncMock(
            return_value=MarginQuoteDTO(
                required_margin=50000.0, available_margin=3392.01, affordable=False
            )
        )
        broker.place_order = AsyncMock(return_value=["LIVE-SHOULD-NOT-RUN"])

        # Fake active Sahi authentication WITHOUT leaving PAPER mode
        container.auth_service._broker = MagicMock(
            wraps=broker,
            is_authenticated=True,
            token_expires_at=None,
            token_scopes=["marketdata.read", "funds.read", "orders.write"],
        )
        container.auth_service._broker.get_funds = broker.get_funds
        container.auth_service._broker.get_order_margin = broker.get_order_margin
        container.auth_service._broker.get_basket_margin = broker.get_basket_margin
        container.auth_service._broker.place_order = broker.place_order
        container.auth_service._broker.get_quotes = AsyncMock(return_value={})
        container.auth_service._broker.start_streams = AsyncMock()
        container.auth_service._broker.stop_streams = AsyncMock()
        container.auth_service._session_info = AuthTokenInfo(
            key_id="pk_test", user_id="U1", user_name="Tester"
        )
        container.order_manager._broker = container.auth_service._broker
        container.portfolio_service._broker = container.auth_service._broker
        container.options_service._broker = container.auth_service._broker

        assert container.auth_service.execution_mode == "PAPER"
        assert container.auth_service.is_authenticated is True

        # 1. Dashboard funds must be 10,00,000 PAPER, not real 3,392.01
        funds_res = client.get("/api/account/funds").json()
        assert funds_res["account_mode"] == "PAPER"
        assert funds_res["summary"]["available_funds"] == 1_000_000.0

        # 2. Equity Delivery BUY Check Margin = qty * price + estimated charges, Avail = 10,00,000
        m_del = client.post(
            "/api/orders/margin",
            json={
                "exchange_segment": "NSE",
                "symbol": "RELIANCE",
                "txn_type": "B",
                "qty": 10,
                "order_type": "LMT",
                "product": "C",
                "validity": "DAY",
                "price": 2500.0,
            },
        )
        assert m_del.status_code == 200
        del_data = m_del.json()
        expected_charges = round(
            estimate_indian_charges(
                turnover=25000.0, txn_type="B", segment="NSE", product="C"
            ),
            2,
        )
        assert del_data["account_mode"] == "PAPER"
        assert del_data["available_margin"] == 1_000_000.0
        assert del_data["price_used"] == 2500.0
        assert del_data["qty"] == 10
        assert del_data["charges"] == expected_charges
        assert del_data["required_margin"] == round(25000.0 + expected_charges, 2)
        assert del_data["total_required"] == del_data["required_margin"]
        assert del_data["is_estimated"] is False

        # 3. F&O margin in PAPER mode is labeled estimated and uses PAPER balance
        m_fno = client.post(
            "/api/orders/margin",
            json={
                "exchange_segment": "NFO",
                "symbol": "NIFTY29DEC26C26000",
                "txn_type": "B",
                "qty": 65,
                "order_type": "LMT",
                "product": "M",
                "validity": "DAY",
                "price": 150.0,
            },
        )
        assert m_fno.status_code == 200
        fno_data = m_fno.json()
        assert fno_data["account_mode"] == "PAPER"
        assert fno_data["is_estimated"] is True
        assert "estimated" in fno_data["margin_note"].lower()
        assert fno_data["available_margin"] == 1_000_000.0

        # 4. Basket margin in PAPER mode also stays 100% isolated from live Sahi API
        b_res = client.post(
            "/api/orders/basket-margin",
            json={
                "legs": [
                    {
                        "exchange_segment": "NFO",
                        "symbol": "NIFTY29DEC26C26000",
                        "txn_type": "B",
                        "qty": 65,
                        "order_type": "LMT",
                        "product": "M",
                        "validity": "DAY",
                        "price": 150.0,
                    }
                ]
            },
        )
        assert b_res.status_code == 200
        assert b_res.json()["available_margin"] == 1_000_000.0
        assert b_res.json()["account_mode"] == "PAPER"

        # 5. Pre-order PAPER funds rejection (never places live order)
        client.put(
            "/api/risk/limits",
            json={
                "block_on_stale_feed": False,
                "max_order_value_inr": 50_000_000,
                "max_position_value_inr": 50_000_000,
            },
        )
        big_order = client.post(
            "/api/orders",
            json={
                "exchange_segment": "NSE",
                "symbol": "RELIANCE",
                "txn_type": "B",
                "qty": 500,
                "order_type": "LMT",
                "product": "C",
                "validity": "DAY",
                "price": 3000.0,
                "reference_ltp": 3000.0,
            },
        )
        assert big_order.status_code == 400
        assert big_order.json()["detail"]["code"] == "INSUFFICIENT_PAPER_FUNDS"

        # 6. Reset paper balance endpoint updates both dashboard and margin check
        rst = client.post("/api/account/paper/reset", json={"initial_capital": 500000})
        assert rst.status_code == 200
        assert rst.json()["summary"]["available_funds"] == 500000.0
        m_after = client.post(
            "/api/orders/margin",
            json={
                "exchange_segment": "NSE",
                "symbol": "RELIANCE",
                "txn_type": "B",
                "qty": 1,
                "order_type": "LMT",
                "product": "C",
                "validity": "DAY",
                "price": 2500.0,
            },
        ).json()
        assert m_after["available_margin"] == 500000.0

        # 7. Diagnostics & manual reconnect endpoints work
        diag = client.get("/api/marketdata/feed-diagnostics")
        assert diag.status_code == 200
        assert diag.json()["subscription_limit"] == 1000
        rec = client.post("/api/marketdata/reconnect")
        assert rec.status_code == 200

        # CRITICAL ASSERTION: zero live Sahi funds/margin/order calls occurred in PAPER mode
        broker.get_funds.assert_not_called()
        broker.get_order_margin.assert_not_called()
        broker.get_basket_margin.assert_not_called()
        broker.place_order.assert_not_called()

    config.get_settings.cache_clear()
