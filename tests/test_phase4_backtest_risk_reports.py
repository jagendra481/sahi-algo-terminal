"""Phase 4 tests: backtester, grid optimizer, backend risk safeguards, kill switch, reports."""

from __future__ import annotations

from datetime import datetime
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.backtest.engine import run_backtest
from app.backtest.optimizer import optimize_strategy_grid
from app.broker.base import OrderRequestDTO
from app.config import Settings
from app.main import create_app
from app.risk.engine import RiskEngine, RiskRejectedError
from app.services.event_bus import EventBus

IST = ZoneInfo("Asia/Kolkata")


def _synthetic_candles(n: int = 80) -> list[dict]:
    base_ts = int(datetime(2026, 11, 2, 9, 15, tzinfo=IST).timestamp() * 1000)
    out = []
    for i in range(n):
        c = 1000.0 + 30.0 * np.sin(i / 4.0) + i * 0.4
        out.append(
            {
                "timestamp": base_ts + i * 3_600_000,
                "open": round(c - 2.0, 2),
                "high": round(c + 5.0, 2),
                "low": round(c - 5.0, 2),
                "close": round(c, 2),
                "volume": 10_000,
            }
        )
    return out


def test_backtest_visual_python_and_optimizer() -> None:
    candles = _synthetic_candles(90)
    res = run_backtest(
        candles=candles,
        symbol="RELIANCE",
        kind="VISUAL",
        rules={
            "entry_long": {
                "type": "condition",
                "left": {"kind": "indicator", "name": "ema", "params": {"period": 5}},
                "operator": "crosses_above",
                "right": {"kind": "indicator", "name": "ema", "params": {"period": 12}},
            },
            "exit_long": {
                "type": "condition",
                "left": {"kind": "indicator", "name": "ema", "params": {"period": 5}},
                "operator": "crosses_below",
                "right": {"kind": "indicator", "name": "ema", "params": {"period": 12}},
            },
        },
        exit_config={"sl_pct": 2.0, "target_pct": 4.0},
        initial_capital=500_000.0,
    )
    assert res["metrics"]["total_trades"] >= 1
    assert len(res["equity_curve"]) == len(candles)
    assert "sharpe_ratio" in res["metrics"]
    assert "max_drawdown_pct" in res["metrics"]

    code = """
class GridEma(BaseStrategy):
    def on_candle(self, ctx, symbol, candle):
        df = ctx.get_candles(symbol)
        f = int(ctx.params.get("fast", 5))
        s = int(ctx.params.get("slow", 12))
        if len(df) < s + 2:
            return
        ef = ctx.indicators.ema(df["close"], f)
        es = ctx.indicators.ema(df["close"], s)
        if ef.iloc[-2] <= es.iloc[-2] and ef.iloc[-1] > es.iloc[-1] and ctx.position(symbol) == 0:
            ctx.buy(symbol, 10)
        elif ef.iloc[-1] < es.iloc[-1] and ctx.position(symbol) > 0:
            ctx.exit_position(symbol)
"""
    opt = optimize_strategy_grid(
        candles=candles,
        symbol="RELIANCE",
        kind="PYTHON",
        python_code=code,
        param_grid={"fast": [3, 5], "slow": [10, 14]},
    )
    assert opt["evaluated"] == 4
    assert len(opt["overfitting_warnings"]) >= 1


def test_risk_engine_all_safeguards() -> None:
    bus = EventBus()
    auth = MagicMock()
    auth.execution_mode = "LIVE"
    md = MagicMock()
    md.is_feed_stale.return_value = False
    re = RiskEngine(Settings(), auth, md, bus)
    re.update_limits(
        {
            "max_daily_loss_inr": 5000.0,
            "max_strategy_loss_inr": 2000.0,
            "max_qty_per_order": 100,
            "max_order_value_inr": 50_000.0,
            "max_position_value_inr": 60_000.0,
            "max_open_positions": 2,
            "max_orders_per_minute": 3,
            "fat_finger_pct": 5.0,
        }
    )

    open_dt = datetime(2026, 12, 3, 10, 30, tzinfo=IST)
    base_req = OrderRequestDTO(
        exchange_segment="NSE",
        symbol="RELIANCE",
        txn_type="B",
        qty=10,
        order_type="LMT",
        product="I",
        validity="DAY",
        price=1000.0,
    )

    # Stale feed blocks entries, allows exits
    md.is_feed_stale.return_value = True
    with pytest.raises(RiskRejectedError, match="stale"):
        re.validate_order(base_req, ltp=1000.0, now_ist=open_dt)
    re.validate_order(base_req, ltp=1000.0, is_exit=True, now_ist=open_dt)
    md.is_feed_stale.return_value = False

    # Trading hours check
    after_hours = datetime(2026, 12, 3, 16, 0, tzinfo=IST)
    with pytest.raises(RiskRejectedError, match="outside allowed window"):
        re.validate_order(base_req, ltp=1000.0, now_ist=after_hours)

    # Daily loss & strategy loss
    with pytest.raises(RiskRejectedError, match="Max daily loss"):
        re.validate_order(base_req, ltp=1000.0, day_pnl=-6000.0, now_ist=open_dt)
    with pytest.raises(RiskRejectedError, match="breached max loss"):
        re.validate_order(base_req, ltp=1000.0, strategy_id=1, strategy_pnl=-2500.0, now_ist=open_dt)

    # Qty, order value, fat-finger, open positions
    with pytest.raises(RiskRejectedError, match="max_qty_per_order"):
        re.validate_order(base_req.model_copy(update={"qty": 200}), ltp=100.0, now_ist=open_dt)
    with pytest.raises(RiskRejectedError, match="max_order_value_inr"):
        re.validate_order(base_req.model_copy(update={"qty": 60, "price": 1000.0}), ltp=1000.0, now_ist=open_dt)
    with pytest.raises(RiskRejectedError, match="deviates"):
        re.validate_order(base_req.model_copy(update={"price": 1200.0}), ltp=1000.0, now_ist=open_dt)
    with pytest.raises(RiskRejectedError, match="max_open_positions"):
        re.validate_order(base_req, ltp=1000.0, open_positions_count=2, now_ist=open_dt)

    # Order rate (reset window, then verify 3 per minute allowed and 4th blocked)
    re._order_timestamps.clear()
    re.validate_order(base_req, ltp=1000.0, now_ist=open_dt)
    re.validate_order(base_req, ltp=1000.0, now_ist=open_dt)
    re.validate_order(base_req, ltp=1000.0, now_ist=open_dt)
    with pytest.raises(RiskRejectedError, match="max_orders_per_minute"):
        re.validate_order(base_req, ltp=1000.0, now_ist=open_dt)


def test_phase4_api_routes_kill_switch_and_exports(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{(tmp_path / 'p4.db').as_posix()}")
    monkeypatch.setenv("SAHI_KEY_ID", "")
    monkeypatch.setenv("SAHI_SECRET", "")
    from app import config

    config.get_settings.cache_clear()
    app = create_app()
    with TestClient(app) as client:
        client.put("/api/risk/limits", json={"block_on_stale_feed": False})
        # Place a paper order so position & export have data
        p_res = client.post(
            "/api/orders",
            json={
                "exchange_segment": "NSE",
                "symbol": "RELIANCE",
                "txn_type": "B",
                "qty": 5,
                "order_type": "MKT",
                "product": "I",
                "validity": "DAY",
                "price": 0.0,
                "reference_ltp": 2500.0,
            },
        )
        assert p_res.status_code == 200

        # Trigger Global Kill Switch -> squares off open paper position
        ks = client.post("/api/risk/kill-switch", json={"reason": "Test halt", "square_off_positions": True})
        assert ks.status_code == 200
        assert ks.json()["kill_switch_active"] is True
        assert len(ks.json()["squared_off_orders"]) == 1

        # New order blocked while kill switch active
        blocked = client.post(
            "/api/orders",
            json={
                "exchange_segment": "NSE",
                "symbol": "RELIANCE",
                "txn_type": "B",
                "qty": 1,
                "order_type": "MKT",
                "product": "I",
                "validity": "DAY",
                "price": 0.0,
                "reference_ltp": 2500.0,
            },
        )
        assert blocked.status_code == 403
        assert "RISK_KILL_SWITCH" in blocked.json()["detail"]["code"]

        # Reset kill switch
        assert client.post("/api/risk/reset-kill-switch").status_code == 200

        # Backtest endpoint with inline candles
        bt = client.post(
            "/api/backtest/run",
            json={
                "symbol": "RELIANCE",
                "kind": "VISUAL",
                "candles": _synthetic_candles(40),
                "rules": {
                    "entry_long": {
                        "type": "condition",
                        "left": {"kind": "indicator", "name": "ema", "params": {"period": 3}},
                        "operator": "crosses_above",
                        "right": {"kind": "indicator", "name": "ema", "params": {"period": 8}},
                    }
                },
            },
        )
        assert bt.status_code == 200
        assert "metrics" in bt.json()

        # Journal & Exports (CSV, XLSX, PDF, Audit CSV)
        j = client.post(
            "/api/reports/journal",
            json={"symbol": "RELIANCE", "trade_date": "2026-12-03", "pnl": 1250.0, "tags": "orb", "notes": "Clean entry"},
        )
        assert j.status_code == 200
        assert client.get("/api/reports/pnl").status_code == 200
        assert client.get("/api/reports/export?format=csv").status_code == 200
        assert client.get("/api/reports/export?format=xlsx").status_code == 200
        assert client.get("/api/reports/export?format=pdf").status_code == 200
        assert client.get("/api/reports/audit-csv").status_code == 200
    config.get_settings.cache_clear()
