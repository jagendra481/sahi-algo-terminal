"""Phase 3 tests: indicators, candlestick patterns, visual rules, AST sandbox, sizing, and APIs."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.strategy_engine import indicators as ind
from app.strategy_engine.base import StrategyContext
from app.strategy_engine.patterns import detect_candlestick_patterns, detect_price_action
from app.strategy_engine.rule_evaluator import evaluate_condition, evaluate_rule_latest
from app.strategy_engine.runner import compute_position_qty
from app.strategy_engine.sandbox import (
    SandboxSecurityError,
    compile_sandboxed_strategy,
    run_hook_with_timeout,
)
from app.strategy_engine.templates import STRATEGY_TEMPLATES


def _sample_df(n: int = 60) -> pd.DataFrame:
    base_ts = 1764733500000  # 2025-12-03 09:15 IST approx
    closes = np.linspace(100.0, 130.0, n) + np.sin(np.arange(n)) * 2.0
    return pd.DataFrame(
        {
            "timestamp": [base_ts + i * 300_000 for i in range(n)],
            "open": closes - 0.5,
            "high": closes + 1.5,
            "low": closes - 1.5,
            "close": closes,
            "volume": [1000 + (i % 5) * 300 for i in range(n)],
        }
    )


def test_all_indicators_and_custom_hook() -> None:
    df = _sample_df(60)
    assert len(ind.sma(df["close"], 10)) == 60
    assert len(ind.ema(df["close"], 10)) == 60
    assert len(ind.wma(df["close"], 10)) == 60
    rsi_s = ind.rsi(df["close"], 14)
    assert ((rsi_s >= 0) & (rsi_s <= 100)).all()
    assert set(ind.macd(df["close"]).keys()) == {"macd", "signal", "histogram"}
    assert set(ind.bollinger_bands(df["close"]).keys()) == {"upper", "middle", "lower"}
    assert len(ind.atr(df, 14)) == 60
    st = ind.supertrend(df, 10, 3.0)
    assert set(st["direction"].unique()).issubset({-1, 1})
    assert len(ind.vwap(df)) == 60
    assert set(ind.adx(df, 14).keys()) == {"adx", "plus_di", "minus_di"}
    assert set(ind.stochastic(df).keys()) == {"k", "d"}
    assert len(ind.cci(df)) == 60
    assert len(ind.obv(df)) == 60
    assert set(ind.donchian(df).keys()) == {"upper", "middle", "lower"}
    assert set(ind.keltner(df).keys()) == {"upper", "middle", "lower"}
    assert set(ind.pivot_points(df).keys()) == {"p", "r1", "r2", "r3", "s1", "s2", "s3"}

    ind.register_custom_indicator("mid_hl", lambda frame, _p: (frame["high"] + frame["low"]) / 2.0)
    mid = ind.compute_indicator_series(df, "mid_hl")
    assert np.allclose(mid.iloc[-1], (df["high"].iloc[-1] + df["low"].iloc[-1]) / 2.0)


def test_candlestick_patterns_and_price_action() -> None:
    # Craft explicit bearish candle followed by bullish engulfing + inside bar
    df = pd.DataFrame(
        {
            "open": [105.0, 99.0, 104.0, 100.0],
            "high": [106.0, 107.0, 106.0, 101.0],
            "low": [99.5, 98.5, 101.0, 99.0],
            "close": [100.0, 106.5, 105.0, 100.0],
            "volume": [1000, 2000, 900, 800],
        }
    )
    pats = detect_candlestick_patterns(df)
    assert bool(pats["bullish_engulfing"].iloc[1]) is True
    assert bool(pats["inside_bar"].iloc[2]) is True
    assert bool(pats["doji"].iloc[3]) is True

    pa = detect_price_action(_sample_df(30), lookback=10)
    assert "resistance" in pa and "support" in pa and "breakout_up" in pa


def test_visual_rule_evaluator_nested_and_crossover() -> None:
    # Construct series where EMA(3) crosses above EMA(8) on last bar with volume spike
    closes = [100, 99, 98, 97, 96, 95, 95, 95, 96, 115]
    df = pd.DataFrame(
        {
            "open": closes,
            "high": [c + 1 for c in closes],
            "low": [c - 1 for c in closes],
            "close": closes,
            "volume": [1000] * 9 + [5000],
        }
    )
    rule = {
        "type": "group",
        "logic": "AND",
        "children": [
            {
                "type": "condition",
                "left": {"kind": "indicator", "name": "ema", "params": {"period": 3}},
                "operator": "crosses_above",
                "right": {"kind": "indicator", "name": "ema", "params": {"period": 8}},
            },
            {
                "type": "condition",
                "left": {"kind": "ohlcv", "field": "volume"},
                "operator": ">",
                "right": {"kind": "indicator", "name": "avg_volume", "params": {"period": 5}, "multiplier": 1.5},
            },
            {
                "type": "group",
                "logic": "NOT",
                "children": [
                    {
                        "type": "condition",
                        "left": {"kind": "ohlcv", "field": "close"},
                        "operator": "<",
                        "right": {"kind": "constant", "value": 50},
                    }
                ],
            },
        ],
    }
    assert evaluate_rule_latest(df, rule) is True

    # Test within_n_bars window
    within_rule = {
        "type": "condition",
        "left": {"kind": "indicator", "name": "ema", "params": {"period": 3}},
        "operator": "within_n_bars",
        "within_bars": 3,
        "sub_operator": "crosses_above",
        "right": {"kind": "indicator", "name": "ema", "params": {"period": 8}},
    }
    res = evaluate_condition(df, within_rule)
    assert bool(res.iloc[-1]) is True


def test_python_sandbox_security_and_timeout() -> None:
    for bad_code in [
        "import os\nclass S(BaseStrategy): pass",
        "class S(BaseStrategy):\n  def on_init(self, ctx): eval('1+1')",
        "class S(BaseStrategy):\n  def on_init(self, ctx): return ().__class__.__bases__",
        "x = 1",  # missing BaseStrategy subclass
    ]:
        with pytest.raises(SandboxSecurityError):
            compile_sandboxed_strategy(bad_code)

    good_code = """
class ValidStrat(BaseStrategy):
    def on_candle(self, ctx, symbol, candle):
        df = ctx.get_candles(symbol)
        if float(df["close"].iloc[-1]) > 100:
            ctx.buy(symbol, 5, reason="above_100")
"""
    strat = compile_sandboxed_strategy(good_code)
    df = _sample_df(10)
    ctx = StrategyContext(
        strategy_id=1,
        strategy_name="Test",
        params={},
        candles_by_symbol={"RELIANCE": df},
        positions_by_symbol={},
        segment_by_symbol={"RELIANCE": "NSE"},
    )
    run_hook_with_timeout(strat.on_candle, ctx, "RELIANCE", None, timeout_s=1.0)
    assert len(ctx.signals) == 1
    assert ctx.signals[0].txn_type == "B"
    assert ctx.signals[0].qty == 5

    # Slow loop caught by timeout guard (terminates cleanly after ~0.8s without hogging CPU)
    slow_code = """
class SlowStrat(BaseStrategy):
    def on_init(self, ctx):
        total = 0
        for i in range(15_000_000):
            total += i
        return total
"""
    slow_strat = compile_sandboxed_strategy(slow_code)
    with pytest.raises(TimeoutError):
        run_hook_with_timeout(slow_strat.on_init, ctx, timeout_s=0.05)


def test_position_sizing_modes() -> None:
    assert compute_position_qty({"mode": "fixed_qty", "qty": 15}, entry_price=250.0) == 15
    assert compute_position_qty({"mode": "fixed_capital", "capital": 50000}, entry_price=2500.0) == 20
    assert compute_position_qty({"mode": "pct_capital", "pct": 10}, entry_price=1000.0, account_capital=500_000.0) == 50
    assert compute_position_qty({"mode": "risk_per_trade", "risk_inr": 2000}, entry_price=1000.0, sl_distance=20.0) == 100
    # F&O lot rounding
    assert compute_position_qty({"mode": "fixed_capital", "capital": 20000}, entry_price=100.0, lot_size=65) == 195


def test_phase3_strategy_apis(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{(tmp_path / 'p3.db').as_posix()}")
    monkeypatch.setenv("SAHI_KEY_ID", "")
    monkeypatch.setenv("SAHI_SECRET", "")
    from app import config

    config.get_settings.cache_clear()
    app = create_app()
    with TestClient(app) as client:
        tpl_res = client.get("/api/strategies/templates")
        assert tpl_res.status_code == 200
        assert len(tpl_res.json()["templates"]) == len(STRATEGY_TEMPLATES)
        assert len(STRATEGY_TEMPLATES) >= 15

        # Clone Supertrend template
        clone_res = client.post("/api/strategies/clone", json={"template_id": "supertrend_trend"})
        assert clone_res.status_code == 200
        sid = clone_res.json()["strategy"]["id"]

        # Start / Pause / Stop lifecycle
        assert client.post(f"/api/strategies/{sid}/start").status_code == 200
        assert client.post(f"/api/strategies/{sid}/pause").status_code == 200
        assert client.post(f"/api/strategies/{sid}/stop").status_code == 200

        # Sandbox validation endpoint
        bad = client.post("/api/strategies/validate-code", json={"code": "import subprocess"}).json()
        assert bad["valid"] is False
        good = client.post(
            "/api/strategies/validate-code",
            json={"code": "class MyS(BaseStrategy):\n    pass"},
        ).json()
        assert good["valid"] is True

        # Version history
        ver = client.get(f"/api/strategies/{sid}/versions").json()["versions"]
        assert len(ver) == 1
    config.get_settings.cache_clear()
