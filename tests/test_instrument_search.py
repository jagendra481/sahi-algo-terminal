"""Unit tests for token-based smart InstrumentService search and expiry filtering."""

from __future__ import annotations

from datetime import date, datetime

import pytest

from app.models.database import create_all_tables, dispose_db, get_session_factory, init_db_engine
from app.models.tables import Instrument
from app.services.event_bus import EventBus
from app.services.instrument_service import InstrumentService, parse_scrip_master_csv

SEARCH_SAMPLE_CSV = """id,isin,symbol,company_name,series,underlying_symbol,exchange,segment,token,instrument_type,option_type,expiry_date,strike_price,lot_size,tick_size,freeze_quantity,price_precision,price_multiplier
10854,,,Nifty 50,,,NSE,NSE,26000,IDX,,,0.00,0,0.00,0,0,0
12027,INE002A01018,RELIANCE,Reliance Industries Ltd,EQ,,NSE,NSE,2885,STK,,,0.00,1,0.05,0,2,1
12028,,RELIANCE29DEC26F,,,RELIANCE,NSE,NFO,2886,FUTSTK,,29-12-2026,0.00,500,0.05,20000,2,1
20001,,NIFTY08DEC26F,,,NIFTY,NSE,NFO,20001,FUTIDX,,08-12-2026,0.00,65,0.05,1800,2,1
20002,,NIFTY29DEC26C26000,,,NIFTY,NSE,NFO,20002,OPTIDX,CE,29-12-2026,26000.00,65,0.05,1800,2,1
20003,,NIFTY29DEC26P26000,,,NIFTY,NSE,NFO,20003,OPTIDX,PE,29-12-2026,26000.00,65,0.05,1800,2,1
20004,,NIFTY25JAN27C26000,,,NIFTY,NSE,NFO,20004,OPTIDX,CE,25-01-2027,26000.00,65,0.05,1800,2,1
20005,,NIFTY08DEC26C26000,,,NIFTY,NSE,NFO,20005,OPTIDX,CE,08-12-2026,26000.00,65,0.05,1800,2,1
20006,,NIFTY01JAN20C26000,,,NIFTY,NSE,NFO,20006,OPTIDX,CE,01-01-2020,26000.00,65,0.05,1800,2,1
30001,,BANKNIFTY29DEC26P55000,,,BANKNIFTY,NSE,NFO,30001,OPTIDX,PE,29-12-2026,55000.00,30,0.05,900,2,1
40001,,SENSEX18DEC26C85000,,,SENSEX,BSE,BFO,40001,OPTIDX,CE,18-12-2026,85000.00,20,0.05,1000,2,1
"""


def test_parse_excludes_expired_contracts() -> None:
    rows = parse_scrip_master_csv(SEARCH_SAMPLE_CSV, exclude_expired=True, today_ist=date(2026, 12, 4))
    ids = {r["id"] for r in rows}
    assert 20006 not in ids  # 01-01-2020 excluded
    assert {20002, 20003, 20005, 30001, 40001}.issubset(ids)


@pytest.mark.asyncio
async def test_smart_token_based_instrument_search_queries(tmp_path, monkeypatch) -> None:
    class _FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 4, 10, 0, tzinfo=tz)

    monkeypatch.setattr("app.services.instrument_service.datetime", _FrozenDateTime)
    db_path = (tmp_path / "search_test.db").as_posix()
    init_db_engine(f"sqlite+aiosqlite:///{db_path}")
    await create_all_tables()
    try:
        rows = parse_scrip_master_csv(SEARCH_SAMPLE_CSV, exclude_expired=False)
        factory = get_session_factory()
        async with factory() as db:
            await db.run_sync(lambda s: s.bulk_insert_mappings(Instrument, rows))
            await db.commit()

        svc = InstrumentService("https://example.com/instruments.csv", EventBus())
        async with factory() as db:
            # 1) "nifty 26000" -> returns all unexpired CE and PE at strike 26000 sorted nearest expiry first
            res1 = await svc.search(db, query="nifty 26000")
            syms1 = [r.symbol for r in res1]
            assert "NIFTY01JAN20C26000" not in syms1  # expired filtered dynamically
            assert "NIFTY08DEC26C26000" == syms1[0]  # nearest expiry first
            assert "NIFTY29DEC26C26000" in syms1
            assert "NIFTY29DEC26P26000" in syms1
            assert "NIFTY25JAN27C26000" in syms1

            # 2) "nifty 26000 ce" -> strictly CE strikes
            res2 = await svc.search(db, query="nifty 26000 ce")
            assert len(res2) == 3
            assert all(r.option_type == "CE" and r.strike_price == 26000.0 for r in res2)

            # 3) "banknifty 55000 pe"
            res3 = await svc.search(db, query="banknifty 55000 pe")
            assert [r.symbol for r in res3] == ["BANKNIFTY29DEC26P55000"]

            # 4) "nifty dec 26000"
            res4 = await svc.search(db, query="nifty dec 26000")
            assert all("DEC" in r.symbol for r in res4)
            assert len(res4) == 3

            # 5) "nifty fut"
            res5 = await svc.search(db, query="nifty fut")
            assert [r.symbol for r in res5] == ["NIFTY08DEC26F"]

            # 6) "reliance" -> equity ranked ahead of futures/derivatives
            res6 = await svc.search(db, query="reliance")
            assert res6[0].symbol == "RELIANCE"
            assert res6[0].instrument_type == "STK"

            # 7) "sensex 85000 ce"
            res7 = await svc.search(db, query="sensex 85000 ce")
            assert [r.symbol for r in res7] == ["SENSEX18DEC26C85000"]
            assert res7[0].segment == "BFO"

            # 8) Normalized compact symbol: "NIFTY26DEC26000CE"
            res8 = await svc.search(db, query="NIFTY26DEC26000CE")
            assert len(res8) >= 1
            assert res8[0].underlying_symbol == "NIFTY"
            assert res8[0].strike_price == 26000.0
            assert res8[0].option_type == "CE"
            assert "DEC" in res8[0].symbol

            # 9) Category chip & expiry/option_type filter
            meta = await svc.search_with_meta(db, query="nifty", category="INDEX_OPTIONS", option_type="PE")
            assert all(r.option_type == "PE" for r in meta["instruments"])
            assert "2026-12-29" in meta["expiries"]
    finally:
        await dispose_db()
