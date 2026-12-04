"""Comprehensive tests for broker-side protective SL, Target, OCO, Partial Fills, Trailing Modify & Restart Reconcile."""

from __future__ import annotations

import uuid
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app.broker.base import (
    BrokerValidationError,
    ModifyOrderRequestDTO,
    OrderDTO,
    OrderRequestDTO,
    PositionDTO,
    ProtectiveSpec,
    TickDTO,
)
from app.broker.paper_broker import PaperBroker
from app.config import Settings
from app.main import app
from app.models.database import create_all_tables, dispose_db, get_session_factory, init_db_engine
from app.models.tables import Instrument
from app.services.alert_service import AlertService
from app.services.auth_service import AuthService
from app.services.event_bus import EventBus
from app.services.instrument_service import InstrumentService
from app.services.marketdata_service import MarketDataService
from app.services.order_manager import OrderManager
from app.services.protective_orders import (
    ProtectiveOrderManager,
    compute_sl_prices,
    snap_to_tick,
)
from app.services.reconciliation_service import ReconciliationService


def test_tick_snapping_and_illiquid_option_sl_rules() -> None:
    assert snap_to_tick(123.43, 0.05) == 123.45
    assert snap_to_tick(123.42, 0.05, direction="down") == 123.4

    # Long option entry @ 120.0, trigger 5% SL -> 114.0, SL-LMT buffered below trigger
    trig, lim = compute_sl_prices(
        entry_side="B",
        entry_price=120.0,
        current_ltp=120.0,
        tick_size=0.05,
        sl_order_type="SL-LMT",
        sl_pct=5.0,
        sl_limit_buffer_pct=3.0,
    )
    assert trig == 114.0
    assert lim < trig
    assert round(trig / 0.05, 6).is_integer()
    assert round(lim / 0.05, 6).is_integer()

    # If LTP dropped right next to SL trigger, compute_sl_prices clamps trigger < LTP
    trig_clamped, _ = compute_sl_prices(
        entry_side="B",
        entry_price=120.0,
        current_ltp=105.0,
        tick_size=0.05,
        sl_order_type="SL-MKT",
        sl_pct=5.0,
    )
    assert trig_clamped < 105.0

    # Short position -> BUY SL must have trigger > LTP and limit >= trigger
    s_trig, s_lim = compute_sl_prices(
        entry_side="S",
        entry_price=200.0,
        current_ltp=200.0,
        tick_size=0.05,
        sl_order_type="SL-LMT",
        sl_pct=5.0,
        sl_limit_buffer_pct=2.0,
    )
    assert s_trig == 210.0
    assert s_lim >= s_trig


async def _build_stack(tmp_path, monkeypatch, db_name: str = "brk.db"):
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{(tmp_path / db_name).as_posix()}")
    init_db_engine(f"sqlite+aiosqlite:///{(tmp_path / db_name).as_posix()}")
    await create_all_tables()

    factory = get_session_factory()
    async with factory() as s:
        s.add(
            Instrument(
                id=99001,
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
    auth = AuthService(broker, settings, bus, live_locked_by_default=False)
    paper = PaperBroker(bus, initial_capital=1_000_000.0, slippage_bps=0.0)
    inst = InstrumentService("https://example.invalid/instruments.csv", bus)
    md = MarketDataService(broker, auth, bus, stale_seconds=15)
    alerts = AlertService(settings, bus)
    alerts.send_alert = AsyncMock()  # spy urgent Telegram/email alerts safely
    om = OrderManager(broker, paper, auth, inst, md, bus)
    pm = ProtectiveOrderManager(broker, paper, auth, inst, md, alerts, bus)
    om.attach_protective_manager(pm)
    return broker, paper, auth, md, alerts, om, pm


@pytest.mark.asyncio
async def test_partial_fills_oco_and_trailing_sl_paper(tmp_path, monkeypatch) -> None:
    broker, paper, auth, md, alerts, om, pm = await _build_stack(tmp_path, monkeypatch, "p1.db")
    try:
        # Place 2 lots (130 qty) NIFTY option LMT order with SL + Target + Trailing SL in PAPER mode
        entry_ids = await om.place_order(
            OrderRequestDTO(
                exchange_segment="NFO",
                symbol="NIFTY27NOV26C26000",
                txn_type="B",
                qty=130,
                order_type="LMT",
                product="M",
                validity="DAY",
                price=200.0,
            ),
            signal_id="SIG-PARTIAL-1",
            reference_ltp=205.0,  # above limit -> stays Open until partial fill
            protective=ProtectiveSpec(
                sl_order_type="SL-LMT",
                sl_pct=5.0,       # 190.0
                sl_limit_buffer_pct=3.0,
                target_pct=10.0,  # 220.0
                trailing_sl_pct=4.0,
            ),
        )
        eid = entry_ids[0]
        brk = pm.list_brackets()[0]
        assert brk["status"] == "ENTRY_PENDING"

        # Partial fill 65 of 130 -> SL and Target automatically placed for qty 65!
        o1 = paper.simulate_partial_fill(eid, 65, 200.0)
        await pm.process_order_update(o1)
        await pm.drain_pending_tasks()
        brk = pm.list_brackets()[0]
        assert brk["status"] == "PROTECTED"
        assert brk["sl_protected_qty"] == 65
        assert brk["target_protected_qty"] == 65
        sl_oid = brk["sl_order_ids"][0]
        tgt_oid = brk["target_order_ids"][0]
        orders_map = {o.order_id: o for o in paper.get_orders()}
        assert orders_map[sl_oid].qty == 65
        assert orders_map[sl_oid].order_type == "SL-LMT"
        assert orders_map[sl_oid].trigger_price == 190.0
        assert orders_map[sl_oid].price < 190.0  # protected limit buffer
        assert orders_map[tgt_oid].qty == 65
        assert orders_map[tgt_oid].price == 220.0

        # Remaining partial fill (another 65 -> 130 total) -> modifies resting SL & Target to qty=130
        o2 = paper.simulate_partial_fill(eid, 65, 200.0)
        await pm.process_order_update(o2)
        await pm.drain_pending_tasks()
        brk = pm.list_brackets()[0]
        assert brk["sl_protected_qty"] == 130
        orders_map = {o.order_id: o for o in paper.get_orders()}
        assert orders_map[sl_oid].qty == 130
        assert orders_map[tgt_oid].qty == 130

        # Price moves favorably to 215.0 -> Trailing SL (4% below 215 = 206.4) modifies broker SL order!
        tick_up = TickDTO(instrument_id=99001, last_trade_price=215.0, source="paper_sim")
        paper.on_tick(tick_up)
        await pm.on_tick(tick_up)
        await pm.drain_pending_tasks()
        orders_map = {o.order_id: o for o in paper.get_orders()}
        assert orders_map[sl_oid].trigger_price > 190.0
        assert orders_map[sl_oid].price < orders_map[sl_oid].trigger_price

        # Target @ 220.0 hits -> OCO automatically cancels SL order!
        tick_tgt = TickDTO(instrument_id=99001, last_trade_price=221.0, source="paper_sim")
        paper.on_tick(tick_tgt)
        await pm.drain_pending_tasks()
        brk = pm.list_brackets()[0]
        orders_map = {o.order_id: o for o in paper.get_orders()}
        assert brk["status"] == "CLOSED_TARGET"
        assert orders_map[tgt_oid].status == "Completed"
        assert orders_map[sl_oid].status == "Cancelled"
    finally:
        await dispose_db()


@pytest.mark.asyncio
async def test_sl_fill_cancels_target_and_time_squareoff_cancels_both(tmp_path, monkeypatch) -> None:
    _, paper, _, _, _, om, pm = await _build_stack(tmp_path, monkeypatch, "p2.db")
    try:
        # Case A: MKT entry -> immediate SL + Target -> SL triggers -> Target cancelled
        await om.place_order(
            OrderRequestDTO(
                exchange_segment="NFO",
                symbol="NIFTY27NOV26C26000",
                txn_type="B",
                qty=65,
                order_type="MKT",
                product="M",
                validity="DAY",
            ),
            signal_id="SIG-SL-HIT",
            reference_ltp=100.0,
            protective=ProtectiveSpec(sl_order_type="SL-MKT", sl_pct=5.0, target_pct=10.0),
        )
        await pm.drain_pending_tasks()
        b1 = pm.list_brackets()[0]
        assert b1["status"] == "PROTECTED"
        sl_oid = b1["sl_order_ids"][0]
        tgt_oid = b1["target_order_ids"][0]

        paper.on_tick(TickDTO(instrument_id=99001, last_trade_price=94.0))
        await pm.drain_pending_tasks()
        orders_map = {o.order_id: o for o in paper.get_orders()}
        assert orders_map[sl_oid].status == "Completed"
        assert orders_map[tgt_oid].status == "Cancelled"

        # Case B: Time-based squareoff cancels open SL & Target before placing MKT exit
        await om.place_order(
            OrderRequestDTO(
                exchange_segment="NFO",
                symbol="NIFTY27NOV26C26000",
                txn_type="B",
                qty=65,
                order_type="MKT",
                product="M",
                validity="DAY",
            ),
            signal_id="SIG-TIME-EXIT",
            reference_ltp=100.0,
            protective=ProtectiveSpec(sl_order_type="SL-MKT", sl_pct=5.0, target_pct=10.0),
        )
        await pm.drain_pending_tasks()
        b2 = pm.list_brackets()[1]
        sq_ids = await pm.square_off_by_time(bracket_id=b2["bracket_id"], reason="eod_1515")
        assert len(sq_ids) == 1
        orders_map = {o.order_id: o for o in paper.get_orders()}
        assert orders_map[b2["sl_order_ids"][0]].status == "Cancelled"
        assert orders_map[b2["target_order_ids"][0]].status == "Cancelled"
        assert orders_map[sq_ids[0]].order_type == "MKT"
        assert orders_map[sq_ids[0]].status == "Completed"
    finally:
        await dispose_db()


@pytest.mark.asyncio
async def test_live_sl_failure_retries_then_emergency_squareoff_and_alert(tmp_path, monkeypatch) -> None:
    broker, _, auth, _, alerts, om, pm = await _build_stack(tmp_path, monkeypatch, "p3.db")
    try:
        auth.set_execution_mode("LIVE", confirm_live=True)
        # Mock broker:
        # 1st call = Entry order succeeds & fills immediately
        # Calls 2, 3, 4 = 3 SL placement attempts ALL fail!
        # Call 5 = Emergency MKT square-off succeeds!
        call_reqs: list[OrderRequestDTO] = []

        async def mock_place(req: OrderRequestDTO) -> list[str]:
            call_reqs.append(req)
            if len(call_reqs) == 1:
                return ["LIVE-ENTRY-1"]
            if req.order_type in ("SL-LMT", "SL-MKT"):
                raise BrokerValidationError("RMS rejected SL", status=400, code="SL_REJECTED")
            return ["LIVE-SQOFF-1"]

        broker.place_order = AsyncMock(side_effect=mock_place)
        broker.get_order_detail = AsyncMock(
            return_value=OrderDTO(
                order_id="LIVE-ENTRY-1",
                exchange_segment="NFO",
                symbol="NIFTY27NOV26C26000",
                txn_type="B",
                order_type="MKT",
                product="M",
                validity="DAY",
                qty=65,
                filled_qty=65,
                avg_price=150.0,
                status="Completed",
            )
        )

        ids = await om.place_order(
            OrderRequestDTO(
                exchange_segment="NFO",
                symbol="NIFTY27NOV26C26000",
                txn_type="B",
                qty=65,
                order_type="MKT",
                product="M",
                validity="DAY",
            ),
            signal_id="SIG-LIVE-SL-FAIL",
            reference_ltp=150.0,
            protective=ProtectiveSpec(sl_order_type="SL-LMT", sl_pct=5.0),
        )
        assert ids == ["LIVE-ENTRY-1"]

        # Verify: 1 Entry + 3 SL retries (attempt 2 falls back SL-LMT->SL-MKT) + 1 Emergency MKT square-off!
        assert len(call_reqs) == 5
        assert call_reqs[1].order_type == "SL-LMT"
        assert call_reqs[2].order_type == "SL-LMT"
        assert call_reqs[3].order_type == "SL-MKT"
        assert call_reqs[3].market_protection == -1.0
        assert call_reqs[4].order_type == "MKT"
        assert call_reqs[4].txn_type == "S"
        assert call_reqs[4].qty == 65
        assert call_reqs[4].market_protection == -1.0

        brk = pm.list_brackets()[0]
        assert brk["status"] == "SL_FAILED_SQUARED_OFF"
        assert brk["squareoff_order_ids"] == ["LIVE-SQOFF-1"]
        alerts.send_alert.assert_awaited()
        alert_args = alerts.send_alert.call_args_list[-1].args
        assert alert_args[0] == "URGENT_SL_FAILED_SQUAREOFF"
    finally:
        await dispose_db()


@pytest.mark.asyncio
async def test_restart_reconciliation_reattaches_and_protects_naked_positions(tmp_path, monkeypatch) -> None:
    broker, paper, auth, md, alerts, om, pm = await _build_stack(tmp_path, monkeypatch, "p4.db")
    try:
        auth.set_execution_mode("LIVE", confirm_live=True)

        # Broker has 1 unprotected open position (NIFTY 65 qty) and 0 open SL orders!
        broker.get_orders = AsyncMock(return_value=[])
        broker.get_positions = AsyncMock(
            return_value=[
                PositionDTO(
                    exchange_segment="NFO",
                    symbol="NIFTY27NOV26C26000",
                    instrument_id=99001,
                    product="M",
                    net_qty=65,
                    net_avg_price=180.0,
                    ltp=185.0,
                )
            ]
        )
        broker.place_order = AsyncMock(return_value=["LIVE-RECOVERY-SL-1"])
        broker.get_order_detail = AsyncMock(
            return_value=OrderDTO(
                order_id="LIVE-RECOVERY-SL-1",
                exchange_segment="NFO",
                symbol="NIFTY27NOV26C26000",
                txn_type="S",
                order_type="SL-MKT",
                product="M",
                validity="DAY",
                qty=65,
                trigger_price=162.0,
                status="Open",
            )
        )

        # Simulate server restart with a brand new ProtectiveOrderManager instance
        pm_restarted = ProtectiveOrderManager(broker, paper, auth, InstrumentService("", EventBus()), md, alerts, EventBus())
        res = await pm_restarted.reconcile_startup_brackets()

        assert res["unprotected_found"] == 1
        assert res["recovered"] == 1
        alerts.send_alert.assert_awaited()
        assert alerts.send_alert.call_args.args[0] == "URGENT_UNPROTECTED_POSITION"
        placed_sl_req: OrderRequestDTO = broker.place_order.call_args.args[0]
        assert placed_sl_req.order_type == "SL-MKT"
        assert placed_sl_req.txn_type == "S"
        assert placed_sl_req.qty == 65
        assert placed_sl_req.market_protection == -1.0
    finally:
        await dispose_db()


def test_paper_lifecycle_endpoint_and_go_live_checklist_green(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{(tmp_path / 'p11api.db').as_posix()}")
    monkeypatch.setenv("DEFAULT_EXECUTION_MODE", "PAPER")

    with TestClient(app) as client:
        # 1. Verify Go-Live checklist marks broker_sl green while LIVE remains strictly LOCKED
        health = client.get("/api/system/health").json()
        assert health["mode"]["live_unlocked"] is False
        assert health["mode"]["execution_mode"] == "PAPER"
        broker_sl_item = next(i for i in health["go_live_checklist"]["items"] if i["id"] == "broker_sl")
        assert broker_sl_item["passed"] is True

        # 2. Run zero-money PAPER protective lifecycle test endpoint
        sim = client.post(
            "/api/orders/paper/test-lifecycle",
            json={
                "symbol": "RELIANCE",
                "exchange_segment": "NSE",
                "qty": 10,
                "entry_price": 1000.0,
                "sl_pct": 2.0,
                "target_pct": 4.0,
                "trailing_sl_pct": 1.5,
                "sl_order_type": "SL-MKT",
            },
        )
        assert sim.status_code == 200
        payload = sim.json()
        assert payload["ok"] is True
        assert payload["execution_mode"] == "PAPER"
        assert len(payload["steps"]) == 5
        assert payload["steps"][1]["sl_protected_qty"] == 5
        assert payload["steps"][2]["sl_protected_qty"] == 10
        assert payload["steps"][4]["sl_final_status"] == "Cancelled"
        assert payload["bracket"]["status"] == "CLOSED_TARGET"
