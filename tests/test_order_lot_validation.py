"""Tests for F&O lots-to-qty conversion, lot-size validation, and scrip master staleness."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.broker.base import BrokerValidationError, OrderRequestDTO
from app.broker.paper_broker import PaperBroker
from app.config import Settings
from app.models.database import create_all_tables, dispose_db, get_session_factory, init_db_engine
from app.models.tables import Instrument
from app.services.auth_service import AuthService
from app.services.event_bus import EventBus
from app.services.instrument_service import InstrumentService, parse_scrip_master_csv
from app.services.marketdata_service import MarketDataService
from app.services.order_manager import OrderManager, lots_to_quantity, validate_order_quantity

LOT_SAMPLE_CSV = """id,isin,symbol,company_name,series,underlying_symbol,exchange,segment,token,instrument_type,option_type,expiry_date,strike_price,lot_size,tick_size,freeze_quantity,price_precision,price_multiplier
12027,INE002A01018,RELIANCE,Reliance Industries,EQ,,NSE,NSE,2885,STK,,,0.00,1,0.05,0,2,1
466184,,NIFTY29DEC26C26000,,,NIFTY,NSE,NFO,51441,OPTIDX,CE,29-12-2026,26000.00,65,0.05,1800,2,1
"""


def test_lots_to_quantity_and_validation() -> None:
    assert lots_to_quantity(1, 65) == 65
    assert lots_to_quantity(2, 65) == 130
    assert lots_to_quantity(4, 30) == 120
    assert lots_to_quantity(10, 1) == 10

    with pytest.raises(BrokerValidationError):
        lots_to_quantity(0, 65)
    with pytest.raises(BrokerValidationError):
        lots_to_quantity(-2, 65)

    # F&O lot_size = 65
    assert validate_order_quantity(65, 65, is_fno=True) == (True, None)
    assert validate_order_quantity(130, 65, is_fno=True) == (True, None)
    ok1, err1 = validate_order_quantity(1, 65, is_fno=True, symbol="NIFTY29DEC26C26000")
    assert ok1 is False and err1 == "Quantity (1) must be a multiple of lot_size (65) for NIFTY29DEC26C26000."
    ok2, err2 = validate_order_quantity(66, 65, is_fno=True)
    assert ok2 is False and err2 == "Quantity (66) must be a multiple of lot_size (65)."
    ok0, _ = validate_order_quantity(0, 65, is_fno=True)
    assert ok0 is False

    # Equity lot_size = 1 allows any positive integer
    assert validate_order_quantity(1, 1, is_fno=False) == (True, None)
    assert validate_order_quantity(17, 1, is_fno=False) == (True, None)


def test_scrip_master_staleness_detection() -> None:
    svc = InstrumentService("https://example.com/instruments.csv", EventBus())
    svc._count = 100
    svc._last_refresh_at = datetime.now(timezone.utc) - timedelta(hours=30)
    assert svc.status["is_stale"] is True

    svc._last_refresh_at = datetime.now(timezone.utc) - timedelta(hours=2)
    assert svc.status["is_stale"] is False


@pytest.mark.asyncio
async def test_order_manager_enforces_lot_multiples_from_scrip_master(tmp_path) -> None:
    db_path = (tmp_path / "lot_om.db").as_posix()
    init_db_engine(f"sqlite+aiosqlite:///{db_path}")
    await create_all_tables()
    try:
        rows = parse_scrip_master_csv(LOT_SAMPLE_CSV)
        factory = get_session_factory()
        async with factory() as db:
            await db.run_sync(lambda s: s.bulk_insert_mappings(Instrument, rows))
            await db.commit()

        bus = EventBus()
        broker = MagicMock()
        broker.is_authenticated = False
        broker.token_expires_at = None
        broker.token_scopes = []
        auth = AuthService(broker, Settings(), bus)
        paper = PaperBroker(bus)
        inst_svc = InstrumentService("https://example.com/instruments.csv", bus)
        md = MarketDataService(broker, auth, bus)
        om = OrderManager(broker, paper, auth, inst_svc, md, bus)

        # Invalid quantities (1 or 66) rejected cleanly
        for bad_qty in (1, 66):
            with pytest.raises(BrokerValidationError, match="multiple of lot_size"):
                await om.place_order(
                    OrderRequestDTO(
                        exchange_segment="NFO",
                        symbol="NIFTY29DEC26C26000",
                        txn_type="B",
                        qty=bad_qty,
                        order_type="LMT",
                        product="M",
                        validity="DAY",
                        price=120.0,
                    ),
                    reference_ltp=120.0,
                )

        # Valid lot multiple (65 and 130) succeeds in PAPER mode
        oids = await om.place_order(
            OrderRequestDTO(
                exchange_segment="NFO",
                symbol="NIFTY29DEC26C26000",
                txn_type="B",
                qty=lots_to_quantity(2, 65),
                order_type="LMT",
                product="M",
                validity="DAY",
                price=120.0,
            ),
            reference_ltp=120.0,
        )
        assert len(oids) == 1

        # Equity RELIANCE allows qty 7
        eq_oids = await om.place_order(
            OrderRequestDTO(
                exchange_segment="NSE",
                symbol="RELIANCE",
                txn_type="B",
                qty=7,
                order_type="LMT",
                product="I",
                validity="DAY",
                price=2500.0,
            ),
            reference_ltp=2500.0,
        )
        assert len(eq_oids) == 1
    finally:
        await dispose_db()
