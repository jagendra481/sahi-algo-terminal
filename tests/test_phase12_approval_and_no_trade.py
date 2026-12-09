"""Tests for User-Approved Execution (Off/Approve/Auto, Risk Re-check, Price Drift, Expiry) and NO_TRADE / Regime Filter."""

from __future__ import annotations

import asyncio
import time
from datetime import datetime
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.broker.base import BrokerValidationError, OrderRequestDTO, ProtectiveSpec, TickDTO
from app.broker.paper_broker import PaperBroker
from app.config import Settings
from app.main import app
from app.models.database import create_all_tables, dispose_db, get_session_factory, init_db_engine
from app.models.tables import AuditLog, Instrument, Strategy, StrategySignal
from app.risk.engine import RiskEngine, RiskRejectedError
from app.services.alert_service import AlertService
from app.services.approval_service import ApprovalService
from app.services.auth_service import AuthService
from app.services.candle_service import CandleService
from app.services.event_bus import EventBus
from app.services.instrument_service import InstrumentService
from app.services.marketdata_service import MarketDataService
from app.services.order_manager import OrderManager
from app.services.protective_orders import ProtectiveOrderManager
from app.backtest.engine import run_backtest
from app.strategy_engine.regime import evaluate_market_regime
from app.strategy_engine.runner import StrategyRunner

IST = ZoneInfo("Asia/Kolkata")


async def _build_approval_stack(tmp_path, monkeypatch, db_name: str = "apr.db"):
    db_url = f"sqlite+aiosqlite:///{(tmp_path / db_name).as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    init_db_engine(db_url)
    await create_all_tables()

    factory = get_session_factory()
    async with factory() as s:
        s.add(
            Instrument(
                id=55001,
                symbol="NIFTY27NOV26C26000",
                underlying_symbol="NIFTY",
                segment="NFO",
                instrument_type="OPTIDX",
                option_type="CE",
                strike_price=26000.0,
                lot_size=65,
                freeze_quantity=1800,
                tick_size=0.05,
            )
        )
        await s.commit()

    bus = EventBus()
    broker = AsyncMock()
    broker.token_scopes = ["orders.write", "marketdata.read"]
    settings = Settings()
    settings.max_qty_per_order = 1800
    settings.max_order_value_inr = 250_000.0
    auth = AuthService(broker, settings, bus, live_locked_by_default=True)
    paper = PaperBroker(bus, initial_capital=1_000_000.0, slippage_bps=0.0)
    inst = InstrumentService("", bus)
    md = MarketDataService(broker, auth, bus, stale_seconds=15)
    # Seed a fresh tick so Risk Engine stale-feed check passes for 55001
    md._latest_ticks[55001] = TickDTO(
        instrument_id=55001,
        exchange_segment="NFO",
        last_trade_price=200.0,
        source="paper_sim",
        received_at_ms=int(time.time() * 1000),
    )
    from datetime import timezone
    md._last_tick_at_by_id[55001] = datetime.now(timezone.utc)

    alerts = AlertService(settings, bus)
    alerts.send_alert = AsyncMock()
    risk = RiskEngine(settings, auth, md, bus)
    risk.limits.block_on_stale_feed = False
    om = OrderManager(broker, paper, auth, inst, md, bus)
    om.attach_risk_and_alerts(risk, alerts)
    pm = ProtectiveOrderManager(broker, paper, auth, inst, md, alerts, bus)
    om.attach_protective_manager(pm)
    apr = ApprovalService(
        order_manager=om,
        auth_service=auth,
        marketdata_service=md,
        risk_engine=risk,
        alert_service=alerts,
        bus=bus,
        default_mode="APPROVE",
        default_ttl_seconds=60,
        price_drift_warn_pct=1.0,
        price_drift_block_pct=3.0,
    )
    candles = CandleService(broker, auth, bus)
    runner = StrategyRunner(candles, om, bus)
    runner.attach_risk_engine(risk)
    runner.attach_protective_manager(pm)
    runner.attach_approval_service(apr)
    return paper, auth, md, risk, alerts, om, pm, apr, runner


@pytest.mark.asyncio
async def test_approval_flow_approve_modify_reject_expire_drift_and_risk(tmp_path, monkeypatch) -> None:
    paper, auth, md, risk, alerts, om, pm, apr, runner = await _build_approval_stack(tmp_path, monkeypatch, "apr1.db")
    try:
        # 1. Default mode is APPROVE, and AUTO cannot be enabled without confirm_auto=True
        assert apr.placement_mode == "APPROVE"
        assert auth.live_unlocked is False  # LIVE stays locked
        with pytest.raises(BrokerValidationError) as exc_auto:
            apr.set_config(placement_mode="AUTO", confirm_auto=False)
        assert exc_auto.value.code == "AUTO_MODE_CONFIRM_REQUIRED"

        req = OrderRequestDTO(
            exchange_segment="NFO",
            symbol="NIFTY27NOV26C26000",
            txn_type="B",
            qty=65,
            order_type="MKT",
            product="M",
            validity="DAY",
        )
        spec = ProtectiveSpec(sl_order_type="SL-MKT", sl_pct=5.0, target_pct=10.0)

        # 2. Pre-card Risk Engine check runs BEFORE queuing card (max_qty violation blocks card creation!)
        risk.update_limits({"max_qty_per_order": 50})
        with pytest.raises(RiskRejectedError):
            await apr.queue_signal_for_approval(
                signal_id="SIG-TOO-BIG",
                strategy_id=1,
                strategy_name="TrendStrat",
                req=req,
                reference_ltp=200.0,
                reasons=["ema_cross"],
                protective_spec=spec,
            )
        assert len(await apr.list_approvals()) == 0
        risk.update_limits({"max_qty_per_order": 1800})

        # 3. Queue valid signal -> generates card with SL, Target, Risk Rs, R:R, Margin & Telegram alert
        card1 = await apr.queue_signal_for_approval(
            signal_id="SIG-OK-1",
            strategy_id=1,
            strategy_name="TrendStrat",
            req=req,
            reference_ltp=200.0,
            reasons=["EMA9 > EMA21", "ADX 26"],
            protective_spec=spec,
        )
        assert card1["lots"] == 1
        assert card1["qty"] == 65
        assert card1["sl_trigger_price"] == 190.0
        assert card1["target_price"] == 220.0
        assert card1["risk_inr"] == 650.0  # (200 - 190) * 65
        assert card1["risk_reward"] == 2.0  # (220 - 200) / (200 - 190)
        assert card1["margin_required"] > 0
        alerts.send_alert.assert_awaited()

        # 4. Price drift warning (1.5% > 1.0% warn threshold) asks re-confirmation, then confirm succeeds;
        # also re-checks risk at approval time (e.g. kill switch active blocks approval!)
        risk._kill_switch_active = True
        with pytest.raises(RiskRejectedError):
            await apr.approve_signal(card1["approval_id"], latest_ltp_override=200.5)
        risk._kill_switch_active = False

        # Warn on 1.5% drift
        with pytest.raises(BrokerValidationError) as exc_drift:
            await apr.approve_signal(card1["approval_id"], latest_ltp_override=203.0, confirm_price_drift=False)
        assert exc_drift.value.code == "PRICE_DRIFT_CONFIRM_REQUIRED"

        # Block on 4.0% drift (>= 3.0% block threshold)
        with pytest.raises(BrokerValidationError) as exc_blk:
            await apr.approve_signal(card1["approval_id"], latest_ltp_override=208.0, confirm_price_drift=True)
        assert exc_blk.value.code == "PRICE_DRIFT_BLOCKED"

        # Modify qty to 2 lots (130), SL=188, Target=225 and confirm with 1.5% drift -> executes PAPER order + broker SL!
        approved = await apr.approve_signal(
            card1["approval_id"],
            qty=130,
            sl_trigger_price=188.0,
            target_price=225.0,
            confirm_price_drift=True,
            latest_ltp_override=203.0,
        )
        assert approved["ok"] is True
        assert approved["approval"]["status"] == "APPROVED"
        assert len(approved["order_ids"]) == 1
        await pm.drain_pending_tasks()
        # Protective SL + Target should have been automatically placed by ProtectiveOrderManager!
        brks = pm.list_brackets()
        assert len(brks) == 1
        assert brks[0]["sl_protected_qty"] == 130
        assert brks[0]["sl_trigger_price"] == 188.0

        # 5. Reject flow + audit trail check
        card2 = await apr.queue_signal_for_approval(
            signal_id="SIG-REJ-2",
            strategy_id=1,
            strategy_name="TrendStrat",
            req=req,
            reference_ltp=200.0,
            reasons=["vwap_break"],
            protective_spec=spec,
        )
        rej = await apr.reject_signal(card2["approval_id"], reason="Manual skip")
        assert rej["approval"]["status"] == "REJECTED"

        # 6. Countdown expiry flow
        apr.set_config(signal_ttl_seconds=10)
        card3 = await apr.queue_signal_for_approval(
            signal_id="SIG-EXP-3",
            strategy_id=1,
            strategy_name="TrendStrat",
            req=req,
            reference_ltp=200.0,
            reasons=["supertrend_flip"],
            protective_spec=spec,
        )
        # Force expiry timestamp into past cleanly
        apr._approvals[card3["approval_id"]].expires_at_ms = int(time.time() * 1000) - 1000
        with pytest.raises(BrokerValidationError) as exc_exp:
            await apr.approve_signal(card3["approval_id"])
        assert exc_exp.value.code == "SIGNAL_EXPIRED"

        # 7. Verify timestamped AuditLog entries for all lifecycle transitions
        factory = get_session_factory()
        async with factory() as s:
            cats = [r[0] for r in (await s.execute(select(AuditLog.category))).all()]
        assert "SIGNAL_PENDING" in cats
        assert "SIGNAL_APPROVED" in cats
        assert "SIGNAL_REJECTED" in cats
        assert "SIGNAL_EXPIRED" in cats
    finally:
        await dispose_db()


def _make_candles(mode: str, n: int = 40) -> list[dict]:
    base_ts = int(datetime(2026, 11, 10, 9, 15, tzinfo=IST).timestamp() * 1000)
    rows = []
    px = 1000.0
    for i in range(n):
        if mode == "SIDEWAYS":
            # Tight range oscillating across VWAP -> low ADX, multiple VWAP crosses
            px = 1000.0 + (2.0 if i % 2 == 0 else -2.0)
            hi, lo = px + 1.5, px - 1.5
        elif mode == "TRENDING":
            px = px + 6.0
            hi, lo = px + 3.0, px - 1.0
        else:  # VOLATILE
            px = px + (35.0 if i % 2 == 0 else -30.0)
            hi, lo = px + 40.0, max(10.0, px - 40.0)
        rows.append(
            {
                "timestamp": base_ts + i * 300_000,
                "open": round(px, 2),
                "high": round(hi, 2),
                "low": round(lo, 2),
                "close": round(px, 2),
                "volume": 1000,
            }
        )
    return rows


def test_regime_filter_and_backtest_with_without_comparison() -> None:
    sideways_df = pd.DataFrame(_make_candles("SIDEWAYS", 35))
    ev_sw = evaluate_market_regime(
        sideways_df,
        thresholds={"enabled": True, "adx_trend_min": 20.0, "adx_sideways_max": 18.0, "allowed_regimes": ["TRENDING"]},
    )
    assert ev_sw.decision == "NO_TRADE"
    assert ev_sw.regime == "SIDEWAYS"
    assert "sideways" in ev_sw.reason.lower()

    trend_df = pd.DataFrame(_make_candles("TRENDING", 35))
    ev_tr = evaluate_market_regime(
        trend_df,
        thresholds={"enabled": True, "adx_trend_min": 20.0, "adx_sideways_max": 18.0, "allowed_regimes": ["TRENDING"]},
    )
    assert ev_tr.decision == "TRADE"
    assert ev_tr.regime == "TRENDING"

    # Event-day, wide spread, DTE & outside-window NO_TRADE checks
    ev_event = evaluate_market_regime(trend_df, thresholds={"event_day_block": True, "allowed_regimes": ["TRENDING"]})
    assert ev_event.decision == "NO_TRADE" and "event_day" in ev_event.failed_filters

    ev_dte = evaluate_market_regime(trend_df, thresholds={"min_dte_days": 2, "allowed_regimes": ["TRENDING"]}, dte_days=0)
    assert ev_dte.decision == "NO_TRADE" and "close_to_expiry" in ev_dte.failed_filters

    ev_spread = evaluate_market_regime(trend_df, thresholds={"max_spread_pct": 0.5, "allowed_regimes": ["TRENDING"]}, spread_pct=1.4)
    assert ev_spread.decision == "NO_TRADE" and "wide_spread" in ev_spread.failed_filters

    # Mixed market (sideways chop followed by trend) -> backtest shows with_filters vs without_filters!
    mixed_candles = _make_candles("SIDEWAYS", 30) + _make_candles("TRENDING", 30)
    # Fix timestamps sequentially
    base_ts = int(datetime(2026, 11, 10, 9, 15, tzinfo=IST).timestamp() * 1000)
    for idx, c in enumerate(mixed_candles):
        c["timestamp"] = base_ts + idx * 300_000

    res = run_backtest(
        candles=mixed_candles,
        symbol="RELIANCE",
        kind="PYTHON",
        python_code="""
class RegimeTest(BaseStrategy):
    def on_candle(self, ctx, symbol, candle):
        if ctx.position(symbol) == 0:
            ctx.buy(symbol, 10, reason="always_try_buy")
        else:
            ctx.exit_position(symbol, reason="next_bar_exit")
""",
        params={
            "regime_filter": {
                "enabled": True,
                "adx_trend_min": 20.0,
                "adx_sideways_max": 18.0,
                "allowed_regimes": ["TRENDING"],
            }
        },
        compare_filters=True,
    )
    assert "comparison" in res
    comp = res["comparison"]
    assert comp["with_filters"]["total_trades"] < comp["without_filters"]["total_trades"]
    assert comp["trades_blocked_by_filter"] > 0
    assert comp["bars_blocked"] > 0


@pytest.mark.asyncio
async def test_runner_no_trade_state_and_filter_block_counts(tmp_path, monkeypatch) -> None:
    _, auth, _, _, _, om, pm, apr, runner = await _build_approval_stack(tmp_path, monkeypatch, "rnt.db")
    try:
        # Insert a PYTHON strategy that explicitly calls ctx.no_trade when sideways, else buys
        factory = get_session_factory()
        async with factory() as s:
            row = Strategy(
                name="Regime Guarded Python",
                kind="PYTHON",
                status="STOPPED",
                timeframe="5m",
                symbols_json='[{"instrument_id": 55001, "symbol": "NIFTY27NOV26C26000", "exchange_segment": "NFO"}]',
                direction="LONG",
                product="M",
                python_code="""
class Guarded(BaseStrategy):
    def on_candle(self, ctx, symbol, candle):
        ev = ctx.check_regime(symbol, {"enabled": True, "adx_trend_min": 20, "adx_sideways_max": 18, "allowed_regimes": ["TRENDING"]})
        if not ev.allow_trade:
            return
        ctx.buy(symbol, 65, reason="trend_confirmed")
""",
                params_json='{"regime_filter": {"enabled": true, "adx_trend_min": 20, "adx_sideways_max": 18, "allowed_regimes": ["TRENDING"]}}',
                sizing_json='{"mode": "fixed_qty", "qty": 65}',
                exit_config_json='{"sl_pct": 5.0}',
            )
            s.add(row)
            await s.commit()
            await s.refresh(row)
            sid = row.id

        # Feed sideways candles to CandleService
        from app.broker.base import CandleDTO
        bars = [CandleDTO(**c) for c in _make_candles("SIDEWAYS", 25)]
        runner._candles._series[(55001, "5m")].extend(bars)

        await runner.start_strategy(sid)
        st = runner._active[sid]
        await runner._evaluate_strategy_on_candle(st, "NIFTY27NOV26C26000", bars[-1])

        snap = runner.get_runtime_snapshot(sid)
        assert snap["decision"] == "NO_TRADE"
        assert "NO TRADE:" in snap["state_reason"]
        assert snap["regime"] == "SIDEWAYS"
        assert sum(snap["filter_block_counts"].values()) >= 1
        assert len(await apr.list_approvals()) == 0  # NO order queued while NO_TRADE
    finally:
        await dispose_db()


def test_strategy_approval_and_states_api_routes(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{(tmp_path / 'p12api.db').as_posix()}")
    monkeypatch.setenv("DEFAULT_EXECUTION_MODE", "PAPER")

    with TestClient(app) as client:
        # Default placement mode is APPROVE; LIVE remains strictly LOCKED
        cfg = client.get("/api/strategies/execution-mode").json()
        assert cfg["placement_mode"] == "APPROVE"
        assert cfg["auto_explicitly_enabled"] is False

        health = client.get("/api/system/health").json()
        assert health["mode"]["live_unlocked"] is False

        # Blocking unconfirmed AUTO switch
        bad_auto = client.post("/api/strategies/execution-mode", json={"placement_mode": "AUTO", "confirm_auto": False})
        assert bad_auto.status_code == 400

        # Explicit AUTO enable + switch back to APPROVE
        ok_auto = client.post("/api/strategies/execution-mode", json={"placement_mode": "AUTO", "confirm_auto": True})
        assert ok_auto.status_code == 200 and ok_auto.json()["placement_mode"] == "AUTO"
        back = client.post("/api/strategies/execution-mode", json={"placement_mode": "APPROVE"})
        assert back.status_code == 200 and back.json()["placement_mode"] == "APPROVE"

        # Strategy states & approvals endpoints respond cleanly
        st = client.get("/api/strategies/states")
        assert st.status_code == 200 and "states" in st.json() and "recent_signals" in st.json()
        aprs = client.get("/api/strategies/approvals")
        assert aprs.status_code == 200 and "approvals" in aprs.json()
