"""Phase 6 tests: Options chain builder, BS Greeks/IV, OI structure, payoff, basket safety, and strategy helpers."""

from __future__ import annotations

import math
from unittest.mock import AsyncMock, MagicMock

import pandas as pd
import pytest

from app.broker.base import DepthLevelDTO, TickDTO
from app.broker.paper_broker import PaperBroker
from app.config import Settings
from app.models.database import create_all_tables, dispose_db, get_session_factory, init_db_engine
from app.options.pricing import (
    bs_greeks,
    bs_price,
    classify_oi_buildup,
    compute_max_pain,
    compute_payoff,
    compute_pcr,
    implied_volatility,
)
from app.services.auth_service import AuthService
from app.services.event_bus import EventBus
from app.services.instrument_service import InstrumentService, parse_scrip_master_csv
from app.services.marketdata_service import MarketDataService
from app.services.options_service import OptionsService
from app.services.order_manager import OrderManager
from app.strategy_engine.base import StrategyContext
from app.strategy_engine.sandbox import compile_sandboxed_strategy
from app.strategy_engine.templates import get_template_by_id


OPTIONS_SCRIP_CSV = """id,isin,symbol,company_name,series,underlying_symbol,exchange,segment,token,instrument_type,option_type,expiry_date,strike_price,lot_size,tick_size,freeze_quantity,price_precision,price_multiplier
10854,,,Nifty 50,,,NSE,NSE,26000,IDX,,,0.00,0,0.00,0,0,0
90001,,NIFTY29DEC26F,,,NIFTY,NSE,NFO,90001,FUTIDX,,29-12-2026,0.00,75,0.05,1800,2,1
91001,,NIFTY29DEC26C24000,,,NIFTY,NSE,NFO,91001,OPTIDX,CE,29-12-2026,24000.00,75,0.05,1800,2,1
91002,,NIFTY29DEC26P24000,,,NIFTY,NSE,NFO,91002,OPTIDX,PE,29-12-2026,24000.00,75,0.05,1800,2,1
91003,,NIFTY29DEC26C24200,,,NIFTY,NSE,NFO,91003,OPTIDX,CE,29-12-2026,24200.00,75,0.05,1800,2,1
91004,,NIFTY29DEC26P24200,,,NIFTY,NSE,NFO,91004,OPTIDX,PE,29-12-2026,24200.00,75,0.05,1800,2,1
91005,,NIFTY29DEC26C24400,,,NIFTY,NSE,NFO,91005,OPTIDX,CE,29-12-2026,24400.00,75,0.05,1800,2,1
91006,,NIFTY29DEC26P24400,,,NIFTY,NSE,NFO,91006,OPTIDX,PE,29-12-2026,24400.00,75,0.05,1800,2,1
"""


def test_black_scholes_parity_greeks_and_iv_roundtrip() -> None:
    spot = 24200.0
    strike = 24200.0
    t = 14.0 / 365.0
    r = 0.0675
    sigma = 0.165

    c = bs_price(spot, strike, t, r, sigma, "CE")
    p = bs_price(spot, strike, t, r, sigma, "PE")
    # Put-Call Parity: C - P = S - K * exp(-rt)
    assert abs((c - p) - (spot - strike * math.exp(-r * t))) < 1e-4

    g_ce = bs_greeks(spot, strike, t, r, sigma, "CE")
    g_pe = bs_greeks(spot, strike, t, r, sigma, "PE")
    assert 0.45 < g_ce["delta"] < 0.65
    assert -0.55 < g_pe["delta"] < -0.35
    assert abs((g_ce["delta"] - g_pe["delta"]) - 1.0) < 0.01
    assert g_ce["gamma"] > 0
    assert g_ce["theta"] < 0
    assert g_ce["vega"] > 0

    solved_ce_iv = implied_volatility(c, spot, strike, t, r, "CE")
    solved_pe_iv = implied_volatility(p, spot, strike, t, r, "PE")
    assert solved_ce_iv is not None and abs(solved_ce_iv - 16.5) < 0.1
    assert solved_pe_iv is not None and abs(solved_pe_iv - 16.5) < 0.1


def test_oi_analytics_max_pain_pcr_and_buildup() -> None:
    strikes_oi = [
        (24000.0, 100_000, 900_000),
        (24200.0, 500_000, 600_000),
        (24400.0, 850_000, 150_000),
    ]
    pcr = compute_pcr(strikes_oi)
    assert pcr["total_ce_oi"] == 1_450_000
    assert pcr["total_pe_oi"] == 1_650_000
    assert pcr["pcr_oi"] == round(1_650_000 / 1_450_000, 3)

    mp = compute_max_pain(strikes_oi)
    assert mp == 24200.0

    assert classify_oi_buildup(5.0, 1000) == "Long Buildup"
    assert classify_oi_buildup(-5.0, 1000) == "Short Buildup"
    assert classify_oi_buildup(-5.0, -1000) == "Long Unwinding"
    assert classify_oi_buildup(5.0, -1000) == "Short Covering"


def test_payoff_calculator_bull_call_spread_and_short_straddle() -> None:
    # Bull Call Spread: Buy 24000 CE @ 220, Sell 24400 CE @ 60 (100 qty) -> Debit 160 * 100 = 16000
    spread = compute_payoff(
        legs=[
            {"txn_type": "B", "option_type": "CE", "strike": 24000, "premium": 220, "qty": 100, "iv": 16, "expiry_date": "2026-12-29"},
            {"txn_type": "S", "option_type": "CE", "strike": 24400, "premium": 60, "qty": 100, "iv": 16, "expiry_date": "2026-12-29"},
        ],
        spot=24200.0,
        spot_range_pct=0.05,
        points=81,
    )
    assert spread["net_premium"] == -16000.0
    assert spread["max_loss"] is not None and abs(spread["max_loss"] - (-16000.0)) < 50.0
    assert spread["max_profit"] is not None and abs(spread["max_profit"] - 24000.0) < 50.0
    assert len(spread["breakevens"]) == 1
    assert abs(spread["breakevens"][0] - 24160.0) < 10.0

    # Short Straddle: Sell ATM CE & PE -> unlimited risk (max_loss None)
    straddle = compute_payoff(
        legs=[
            {"txn_type": "S", "option_type": "CE", "strike": 24200, "premium": 150, "qty": 75, "iv": 15, "expiry_date": "2026-12-29"},
            {"txn_type": "S", "option_type": "PE", "strike": 24200, "premium": 140, "qty": 75, "iv": 15, "expiry_date": "2026-12-29"},
        ],
        spot=24200.0,
    )
    assert straddle["net_premium"] == round(290.0 * 75, 2)
    assert straddle["max_loss"] is None
    assert straddle["max_profit"] is not None and straddle["max_profit"] > 20000.0
    assert len(straddle["breakevens"]) == 2


@pytest.mark.asyncio
async def test_scrip_master_chain_builder_ws_window_and_basket_order(tmp_path) -> None:
    db_path = (tmp_path / "opt_test.db").as_posix()
    init_db_engine(f"sqlite+aiosqlite:///{db_path}")
    await create_all_tables()

    try:
        from app.models.tables import Instrument

        factory = get_session_factory()
        rows = parse_scrip_master_csv(OPTIONS_SCRIP_CSV)
        async with factory() as db:
            await db.run_sync(lambda s: s.bulk_insert_mappings(Instrument, rows))
            await db.commit()

        bus = EventBus()
        broker = MagicMock()
        broker.is_authenticated = False
        broker.token_expires_at = None
        broker.token_scopes = []
        broker.subscribe_instruments = AsyncMock()
        broker.unsubscribe_instruments = AsyncMock()
        broker.get_quotes = AsyncMock(return_value={})

        auth = AuthService(broker, Settings(), bus)
        paper = PaperBroker(bus)
        inst_svc = InstrumentService("https://example.com/instruments.csv", bus)
        md = MarketDataService(broker, auth, bus)
        om = OrderManager(broker, paper, auth, inst_svc, md, bus)
        opt_svc = OptionsService(broker, auth, md, om, bus)

        # Populate live WS ticks into MarketDataService cache
        md._latest_ticks[10854] = TickDTO(instrument_id=10854, last_trade_price=24210.0)
        md._latest_ticks[90001] = TickDTO(instrument_id=90001, last_trade_price=24285.0)
        md._latest_ticks[91003] = TickDTO(
            instrument_id=91003,
            last_trade_price=215.0,
            prev_close_price=195.0,
            volume_today=500000,
            open_interest=1200000,
            prev_open_interest=1000000,
            best_buys=[DepthLevelDTO(price=214.5, qty=150, num_orders=2)],
            best_sells=[DepthLevelDTO(price=215.5, qty=75, num_orders=1)],
        )
        md._latest_ticks[91004] = TickDTO(
            instrument_id=91004,
            last_trade_price=190.0,
            prev_close_price=210.0,
            volume_today=450000,
            open_interest=1500000,
            prev_open_interest=1300000,
            best_buys=[DepthLevelDTO(price=189.5, qty=150, num_orders=2)],
            best_sells=[DepthLevelDTO(price=190.5, qty=75, num_orders=1)],
        )

        async with factory() as db:
            underlyings = await opt_svc.list_underlyings(db)
            nifty_preset = next(p for p in underlyings["presets"] if p["underlying_symbol"] == "NIFTY")
            assert nifty_preset["instrument_id"] == 10854
            assert nifty_preset["lot_size"] == 75

            exp_info = await opt_svc.get_expiries(db, underlying_id=10854, underlying_symbol="NIFTY")
            assert "2026-12-29" in exp_info["expiries"]

            chain = await opt_svc.get_option_chain(
                db, underlying_id=10854, underlying_symbol="NIFTY", expiry="2026-12-29"
            )
            assert chain["last_price"] == 24210.0
            assert chain["atm_strike"] == 24200.0
            assert chain["futures"]["last_price"] == 24285.0
            assert chain["total_ce_oi"] == 1200000
            assert chain["total_pe_oi"] == 1500000
            assert chain["pcr_oi"] == 1.25

            atm_row = next(r for r in chain["strikes"] if r["strike"] == 24200.0)
            assert atm_row["ce"]["greeks_source"] == "black_scholes"
            assert atm_row["ce"]["implied_volatility"] is not None
            assert atm_row["ce"]["greeks"]["delta"] > 0.4
            assert atm_row["ce"]["buildup"] == "Long Buildup"
            assert atm_row["pe"]["buildup"] == "Short Buildup"

        # WS window subscribe + clean unsubscribe on page exit
        sub_res = await opt_svc.subscribe_window([91003, 91004])
        assert sub_res["subscribed"] == 2
        unsub_res = await opt_svc.unsubscribe_all()
        assert unsub_res["unsubscribed"] == 2

        # Verify BUY legs execute before SELL legs in Paper basket execution
        placed_sequence: list[str] = []
        orig_place = om.place_order

        async def _spy_place(req, **kwargs):
            placed_sequence.append(req.txn_type)
            return await orig_place(req, **kwargs)

        om.place_order = _spy_place  # type: ignore[method-assign]
        basket_res = await opt_svc.place_basket_orders(
            legs=[
                {"exchange_segment": "NFO", "symbol": "NIFTY29DEC26C24200", "txn_type": "S", "qty": 75, "price": 215.0},
                {"exchange_segment": "NFO", "symbol": "NIFTY29DEC26C24400", "txn_type": "B", "qty": 75, "price": 95.0},
            ]
        )
        assert basket_res["ok"] is True
        assert placed_sequence == ["B", "S"]
    finally:
        await dispose_db()


def test_strategy_context_option_helpers_and_templates() -> None:
    chain = {
        "underlying_symbol": "NIFTY",
        "expiry": "2026-12-29",
        "last_price": 24210.0,
        "atm_strike": 24200.0,
        "strikes": [
            {
                "strike": 24000.0,
                "ce": {"symbol": "NIFTY_24000_CE", "exchange_segment": "NFO", "last_trade_price": 280.0, "implied_volatility": 15.1, "open_interest": 100000, "greeks": {"delta": 0.68}},
                "pe": {"symbol": "NIFTY_24000_PE", "exchange_segment": "NFO", "last_trade_price": 75.0, "implied_volatility": 16.0, "open_interest": 300000, "greeks": {"delta": -0.32}},
            },
            {
                "strike": 24200.0,
                "ce": {"symbol": "NIFTY_24200_CE", "exchange_segment": "NFO", "last_trade_price": 155.0, "implied_volatility": 14.8, "open_interest": 250000, "greeks": {"delta": 0.51}},
                "pe": {"symbol": "NIFTY_24200_PE", "exchange_segment": "NFO", "last_trade_price": 145.0, "implied_volatility": 15.2, "open_interest": 260000, "greeks": {"delta": -0.49}},
            },
            {
                "strike": 24400.0,
                "ce": {"symbol": "NIFTY_24400_CE", "exchange_segment": "NFO", "last_trade_price": 68.0, "implied_volatility": 14.5, "open_interest": 400000, "greeks": {"delta": 0.22}},
                "pe": {"symbol": "NIFTY_24400_PE", "exchange_segment": "NFO", "last_trade_price": 260.0, "implied_volatility": 15.9, "open_interest": 120000, "greeks": {"delta": -0.78}},
            },
        ],
    }
    ctx = StrategyContext(
        strategy_id=1,
        strategy_name="OptTest",
        params={"underlying_symbol": "NIFTY"},
        candles_by_symbol={"NIFTY": pd.DataFrame([{"timestamp": 1, "open": 24200, "high": 24220, "low": 24190, "close": 24210, "volume": 100}])},
        positions_by_symbol={"NIFTY_24200_CE": -75, "NIFTY_24200_PE": -75},
        segment_by_symbol={"NIFTY": "NSE", "NIFTY_24200_CE": "NFO", "NIFTY_24200_PE": "NFO"},
        option_chains={"NIFTY:2026-12-29": chain},
        leg_groups_by_symbol={"NIFTY_24200_CE": "straddle", "NIFTY_24200_PE": "straddle"},
    )
    assert ctx.get_atm_strike("NIFTY") == 24200.0
    assert ctx.get_straddle_premium(None, "NIFTY") == 300.0
    assert ctx.get_iv("NIFTY_24200_CE") == 14.8
    assert ctx.get_oi("NIFTY_24400_CE") == 400000
    assert ctx.get_strike_by_delta("CE", 0.20, "NIFTY")["symbol"] == "NIFTY_24400_CE"
    assert ctx.get_strike_by_premium("PE", 80.0, "NIFTY")["symbol"] == "NIFTY_24000_PE"
    assert ctx.select_strike(mode="OFFSET", option_type="CE", strike_offset=1, underlying_symbol="NIFTY")["symbol"] == "NIFTY_24400_CE"

    ctx.exit_group("straddle")
    assert len(ctx.signals) == 2
    assert all(s.is_exit and s.txn_type == "B" and s.qty == 75 for s in ctx.signals)

    for tpl_id in ("options_dynamic_straddle", "options_delta_strangle"):
        tpl = get_template_by_id(tpl_id)
        assert tpl is not None
        compiled = compile_sandboxed_strategy(tpl["python_code"])
        compiled.on_candle(ctx, "NIFTY", None)
