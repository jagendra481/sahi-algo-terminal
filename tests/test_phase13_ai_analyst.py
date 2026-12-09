"""Tests for AI Analyst snapshot, Anthropic schema validation, sanity checks, limits, second opinion, and R tracker."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import httpx
import pytest
from fastapi.testclient import TestClient

from app.broker.base import CandleDTO, TickDTO
from app.broker.paper_broker import PaperBroker
from app.config import Settings
from app.main import app
from app.models.database import create_all_tables, dispose_db, get_session_factory, init_db_engine
from app.models.tables import Instrument, Strategy
from app.risk.engine import RiskEngine
from app.services.ai_analyst_service import (
    AI_OUTPUT_JSON_SCHEMA,
    GEMINI_RESPONSE_SCHEMA,
    AiAnalystService,
    AiProviderHttpError,
    AiStructuredOutput,
    run_sanity_checks,
    to_gemini_schema,
)
from app.services.ai_analyst_snapshot import build_market_snapshot
from app.services.alert_service import AlertService
from app.services.approval_service import ApprovalService
from app.services.auth_service import AuthService
from app.services.candle_service import CandleService
from app.services.event_bus import EventBus
from app.services.instrument_service import InstrumentService
from app.services.marketdata_service import MarketDataService
from app.services.order_manager import OrderManager
from app.services.protective_orders import ProtectiveOrderManager
from app.strategy_engine.runner import StrategyRunner

IST = ZoneInfo("Asia/Kolkata")


def _sample_candles(n: int = 80) -> list[CandleDTO]:
    prev_day = datetime(2026, 12, 8, 9, 15, tzinfo=IST)
    today = datetime(2026, 12, 9, 9, 15, tzinfo=IST)
    out: list[CandleDTO] = []
    px = 1000.0
    for i in range(20):
        px += 2.0
        ts = int((prev_day + timedelta(minutes=5 * i)).timestamp() * 1000)
        out.append(CandleDTO(timestamp=ts, open=px - 1, high=px + 3, low=px - 2, close=px, volume=1500))
    for i in range(n - 20):
        px += 3.5
        ts = int((today + timedelta(minutes=5 * i)).timestamp() * 1000)
        out.append(CandleDTO(timestamp=ts, open=px - 1, high=px + 4, low=px - 2, close=px, volume=2200))
    return out


def test_snapshot_builder_and_sanity_checks() -> None:
    candles = _sample_candles(60)
    tick = TickDTO(instrument_id=12027, exchange_segment="NSE", last_trade_price=candles[-1].close, source="sahi_ws")
    opt_chain = {
        "underlying_symbol": "NIFTY",
        "expiry": "2026-12-29",
        "last_price": 26100.0,
        "spot_open": 25950.0,
        "atm_strike": 26100.0,
        "pcr_oi": 1.18,
        "pcr_volume": 1.05,
        "strikes": [
            {
                "strike": 26100.0,
                "ce": {"last_trade_price": 180.0, "implied_volatility": 13.5},
                "pe": {"last_trade_price": 165.0, "implied_volatility": 14.2},
            }
        ],
    }
    snap = build_market_snapshot(
        symbol="RELIANCE",
        exchange_segment="NSE",
        instrument_id=12027,
        timeframe="5m",
        candles=candles,
        tick=tick,
        option_chain=opt_chain,
    )
    assert snap["candle_count"] == 60
    assert snap["indicators"]["ema_9"] is not None
    assert snap["indicators"]["supertrend"] is not None
    assert snap["indicators"]["adx_14"] is not None
    assert snap["levels"]["previous_day"] is not None
    assert snap["levels"]["today"]["open"] is not None
    assert snap["levels"]["orb"]["orb_15m_high"] is not None
    assert snap["options_context"]["pcr_oi"] == 1.18
    assert snap["options_context"]["spot_trend"] == "BULLISH"

    ltp = snap["price"]["current_ltp"]
    atr = snap["indicators"]["atr_14"]

    # Valid BUY setup passes sanity checks
    good = AiStructuredOutput(
        action="BUY",
        confidence=78,
        entry_price=ltp,
        entry_low=ltp - 2,
        entry_high=ltp + 2,
        stop_loss=round(ltp - atr * 1.5, 2),
        targets=[round(ltp + atr * 3.0, 2)],
        risk_reward=2.0,
        key_reasons=["EMA9 > EMA21", "ADX trending"],
        invalidation="Close below VWAP",
        regime_comment="Trending upward",
    )
    ok, flags = run_sanity_checks(good, snap, min_risk_reward=1.2)
    assert ok is True and flags == []

    # Wrong-side SL, far entry & low R:R rejected cleanly
    bad = AiStructuredOutput(
        action="BUY",
        confidence=70,
        entry_price=ltp * 1.25,
        entry_low=ltp * 1.24,
        entry_high=ltp * 1.26,
        stop_loss=ltp * 1.30,  # SL above entry on BUY!
        targets=[ltp * 1.26],
        risk_reward=0.2,
        key_reasons=["bad"],
        invalidation="none",
        regime_comment="bad",
    )
    ok_bad, flags_bad = run_sanity_checks(bad, snap, min_risk_reward=1.2)
    assert ok_bad is False and len(flags_bad) >= 2


async def _build_ai_stack(tmp_path, monkeypatch, db_name: str = "ai.db"):
    db_url = f"sqlite+aiosqlite:///{(tmp_path / db_name).as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    init_db_engine(db_url)
    await create_all_tables()

    factory = get_session_factory()
    async with factory() as s:
        s.add(
            Instrument(
                id=12027,
                symbol="RELIANCE",
                segment="NSE",
                instrument_type="STK",
                lot_size=1,
                freeze_quantity=10000,
                tick_size=0.05,
            )
        )
        await s.commit()

    bus = EventBus()
    broker = AsyncMock()
    broker.token_scopes = ["orders.write", "marketdata.read"]
    settings = Settings()
    settings.ai_provider = "anthropic"
    settings.gemini_api_key = ""
    settings.anthropic_api_key = "sk-ant-test-mock-key"
    settings.anthropic_model = "claude-sonnet-5-5"
    settings.ai_max_calls_per_minute = 3
    settings.ai_daily_call_limit = 5
    settings.ai_daily_cost_limit_usd = 0.01

    auth = AuthService(broker, settings, bus, live_locked_by_default=True)
    paper = PaperBroker(bus, initial_capital=1_000_000.0)
    inst = InstrumentService("", bus)
    md = MarketDataService(broker, auth, bus, stale_seconds=15)
    candles_svc = CandleService(broker, auth, bus)
    bars = _sample_candles(60)
    candles_svc._series[(12027, "5m")].extend(bars)
    ltp = bars[-1].close
    md._latest_ticks[12027] = TickDTO(instrument_id=12027, exchange_segment="NSE", last_trade_price=ltp, source="sahi_ws")

    alerts = AlertService(settings, bus)
    alerts.send_alert = AsyncMock()
    risk = RiskEngine(settings, auth, md, bus)
    risk.limits.block_on_stale_feed = False
    om = OrderManager(broker, paper, auth, inst, md, bus)
    om.attach_risk_and_alerts(risk, alerts)
    pm = ProtectiveOrderManager(broker, paper, auth, inst, md, alerts, bus)
    om.attach_protective_manager(pm)
    apr = ApprovalService(order_manager=om, auth_service=auth, marketdata_service=md, risk_engine=risk, alert_service=alerts, bus=bus)
    ai = AiAnalystService(
        settings=settings,
        candle_service=candles_svc,
        marketdata_service=md,
        instrument_service=inst,
        order_manager=om,
        approval_service=apr,
        portfolio_service=None,
        protective_manager=pm,
        options_service=None,
        bus=bus,
    )
    runner = StrategyRunner(candles_svc, om, bus)
    runner.attach_risk_engine(risk)
    runner.attach_protective_manager(pm)
    runner.attach_approval_service(apr)
    runner.attach_ai_analyst(ai)
    return ltp, paper, auth, md, risk, om, apr, ai, runner


@pytest.mark.asyncio
async def test_ai_calls_cache_limits_timeouts_and_approval_flow(tmp_path, monkeypatch) -> None:
    ltp, paper, auth, md, risk, om, apr, ai, _ = await _build_ai_stack(tmp_path, monkeypatch, "ai1.db")
    try:
        valid_json = {
            "action": "BUY",
            "confidence": 82,
            "entry_price": ltp,
            "entry_low": round(ltp - 3, 2),
            "entry_high": round(ltp + 3, 2),
            "stop_loss": round(ltp - 10, 2),
            "targets": [round(ltp + 20, 2)],
            "risk_reward": 2.0,
            "key_reasons": ["Bullish EMA alignment", "Rising ADX 25"],
            "invalidation": "Break below session low",
            "regime_comment": "TRENDING upward",
        }
        ai._post_anthropic = AsyncMock(
            return_value=(
                {
                    "content": [{"type": "text", "text": json.dumps(valid_json)}],
                    "usage": {"input_tokens": 1200, "output_tokens": 200},
                },
                142.5,
            )
        )

        # 1. Manual analyze with optional chart screenshot included -> validates vision block & returns valid suggestion
        res1 = await ai.analyze(
            instrument_id=12027,
            symbol="RELIANCE",
            timeframe="5m",
            include_chart_image=True,
            chart_image_base64="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==",
        )
        assert res1["available"] is True
        assert res1["sanity_passed"] is True
        assert res1["action"] == "BUY"
        sent_blocks = ai._post_anthropic.call_args.args[0]["messages"][0]["content"]
        assert sent_blocks[0]["type"] == "image"  # image block ordered first per Claude docs

        # 2. Caching avoids repeated API calls inside TTL
        cached_res = await ai.analyze(instrument_id=12027, symbol="RELIANCE", timeframe="5m", force_refresh=False)
        assert cached_res["cached"] is True

        # 3. AI NEVER places orders directly; sending to approval creates a PendingTradeApproval card only
        sent = await ai.send_suggestion_to_approval(res1["suggestion_id"], lots=1)
        assert sent["ok"] is True
        assert len(paper.get_orders()) == 0  # ZERO orders placed automatically!
        assert len(await apr.list_approvals(include_resolved=False)) == 1
        assert auth.live_unlocked is False  # LIVE remains locked

        # 4. Timeout and invalid JSON gracefully degrade to "AI unavailable"
        ai._post_anthropic = AsyncMock(side_effect=httpx.ReadTimeout("timed out"))
        to_res = await ai.analyze(instrument_id=12027, symbol="RELIANCE", timeframe="5m", force_refresh=True)
        assert to_res["available"] is False and to_res["error"] == "AI unavailable"

        ai._post_anthropic = AsyncMock(return_value=({"content": [{"type": "text", "text": "not json {bad"}], "usage": {}}, 50.0))
        bad_json = await ai.analyze(instrument_id=12027, symbol="RELIANCE", timeframe="5m", force_refresh=True)
        assert bad_json["available"] is False and bad_json["status"] == "INVALID_JSON"

        # 5. Rate limit triggered cleanly after 3 calls/min
        rl_res = await ai.analyze(instrument_id=12027, symbol="RELIANCE", timeframe="5m", force_refresh=True)
        assert rl_res["available"] is False and rl_res["status"] == "RATE_LIMITED"

        # 6. Cost limit check
        ai._call_timestamps.clear()
        ai._daily_cost_usd = 0.02  # exceeds 0.01 limit
        cl_res = await ai.analyze(instrument_id=12027, symbol="RELIANCE", timeframe="5m", force_refresh=True)
        assert cl_res["available"] is False and cl_res["status"] == "COST_LIMITED"

        audits = await ai.get_audit_logs()
        statuses = {a["status"] for a in audits}
        assert {"OK", "TIMEOUT", "INVALID_JSON", "RATE_LIMITED", "COST_LIMITED"}.issubset(statuses)
    finally:
        await dispose_db()


@pytest.mark.asyncio
async def test_ai_second_opinion_and_performance_tracker_r_multiples(tmp_path, monkeypatch) -> None:
    ltp, paper, auth, md, risk, om, apr, ai, runner = await _build_ai_stack(tmp_path, monkeypatch, "ai2.db")
    try:
        # Insert a strategy that buys RELIANCE
        factory = get_session_factory()
        async with factory() as s:
            row = Strategy(
                name="Momentum Strat",
                kind="PYTHON",
                status="STOPPED",
                timeframe="5m",
                symbols_json='[{"instrument_id": 12027, "symbol": "RELIANCE", "exchange_segment": "NSE"}]',
                direction="LONG",
                product="I",
                python_code="class S(BaseStrategy):\n    def on_candle(self, ctx, sym, c):\n        ctx.buy(sym, 5, reason='breakout')\n",
                exit_config_json='{"sl_pct": 1.0, "target_pct": 2.0}',
            )
            s.add(row)
            await s.commit()
            await s.refresh(row)
            sid = row.id

        await runner.start_strategy(sid)
        st = runner._active[sid]
        bar = runner._candles.get_cached_candles(12027, "5m")[-1]

        # 1. Strong AI DISAGREE in "show_only" mode -> queues approval card WITH DISAGREE badge
        ai.second_opinion_mode = "show_only"
        ai._post_anthropic = AsyncMock(
            return_value=(
                {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(
                                {
                                    "action": "SELL",
                                    "confidence": 85,
                                    "entry_price": ltp,
                                    "entry_low": ltp - 1,
                                    "entry_high": ltp + 1,
                                    "stop_loss": round(ltp + 10, 2),
                                    "targets": [round(ltp - 20, 2)],
                                    "risk_reward": 2.0,
                                    "key_reasons": ["Overbought exhaustion at resistance"],
                                    "invalidation": "New high above resistance",
                                    "regime_comment": "Reversal risk",
                                }
                            ),
                        }
                    ],
                    "usage": {"input_tokens": 500, "output_tokens": 120},
                },
                95.0,
            )
        )
        await runner._evaluate_strategy_on_candle(st, "RELIANCE", bar)
        aprs = await apr.list_approvals(include_resolved=False)
        assert len(aprs) == 1
        assert aprs[0]["ai_opinion"] == "DISAGREE"
        assert "SELL" in (aprs[0]["ai_opinion_reason"] or "")

        # 2. Switch policy to "block_strong_disagree" -> blocks strongly disagreed signal cleanly
        ai.second_opinion_mode = "block_strong_disagree"
        ai._cache.clear()
        await runner._evaluate_strategy_on_candle(st, "RELIANCE", bar)
        aprs_after = await apr.list_approvals(include_resolved=False)
        assert len(aprs_after) == 1  # No new card added because AI strongly disagreed!

        # 3. Also test AI BUY suggestion -> Target Hit evaluation -> Performance Report (Win Rate, Avg R, Filtered Comparison)
        ai._cache.clear()
        ai._post_anthropic = AsyncMock(
            return_value=(
                {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(
                                {
                                    "action": "BUY",
                                    "confidence": 80,
                                    "entry_price": ltp,
                                    "entry_low": ltp - 1,
                                    "entry_high": ltp + 1,
                                    "stop_loss": round(ltp - 10, 2),
                                    "targets": [round(ltp + 20, 2)],
                                    "risk_reward": 2.0,
                                    "key_reasons": ["Strong momentum continuation"],
                                    "invalidation": "Drop below EMA21",
                                    "regime_comment": "TRENDING bullish",
                                }
                            ),
                        }
                    ],
                    "usage": {"input_tokens": 500, "output_tokens": 120},
                },
                88.0,
            )
        )
        await runner._evaluate_strategy_on_candle(st, "RELIANCE", bar)
        # Simulate price dropping 22 pts (hits SELL suggestion target, hits BUY SL -> both evaluated cleanly!)
        evaluated = await ai.evaluate_tick_outcomes(
            TickDTO(instrument_id=12027, exchange_segment="NSE", last_trade_price=ltp - 22.0)
        )
        assert evaluated >= 1
        perf = await ai.get_performance_report()
        assert perf["overall"]["evaluated"] >= 1
        assert "5m" in perf["by_timeframe"]
        assert "Momentum Strat" in perf["by_strategy"]
        assert "strategy_alone" in perf["strategy_comparison"]
        assert "strategy_filtered_by_ai" in perf["strategy_comparison"]
    finally:
        await dispose_db()


def test_ai_routes_with_fastapi_client(tmp_path, monkeypatch) -> None:
    from app.config import get_settings

    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{(tmp_path / 'p13api.db').as_posix()}")
    monkeypatch.setenv("DEFAULT_EXECUTION_MODE", "PAPER")
    monkeypatch.setenv("AI_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    get_settings.cache_clear()

    with TestClient(app) as client:
        # LIVE stays locked
        h = client.get("/api/system/health").json()
        assert h["mode"]["live_unlocked"] is False

        # Config endpoint never leaks API key and returns configured fields
        cfg = client.get("/api/ai/config")
        assert cfg.status_code == 200
        assert "api_key_configured" in cfg.json()
        assert "anthropic_api_key" not in cfg.json()
        assert "gemini_api_key" not in cfg.json()

        # Without key configured -> graceful "AI unavailable" (status 200 payload, no crash)
        ana = client.post(
            "/api/ai/analyze",
            json={"instrument_id": 12027, "symbol": "RELIANCE", "exchange_segment": "NSE", "timeframe": "5m"},
        )
        assert ana.status_code == 200
        assert ana.json()["available"] is False
        assert ana.json()["error"] == "AI unavailable"

        assert client.get("/api/ai/performance").status_code == 200
        assert client.get("/api/ai/audit").status_code == 200
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_gemini_provider_request_and_response_parsing(tmp_path, monkeypatch) -> None:
    ltp, _, auth, _, _, _, apr, ai, _ = await _build_ai_stack(tmp_path, monkeypatch, "aigem.db")
    try:
        ai._settings.gemini_api_key = "test-gemini-key"
        ai.update_config({"provider": "gemini", "model": "gemini-2.5-flash"})
        cfg = ai.get_config()
        assert cfg["active_provider"] == "gemini"
        assert cfg["gemini_api_key_configured"] is True
        assert cfg["model"] == "gemini-2.5-flash"

        gemini_payload = {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {
                                "text": json.dumps(
                                    {
                                        "action": "BUY",
                                        "confidence": 81,
                                        "entry_price": ltp,
                                        "entry_low": round(ltp - 2, 2),
                                        "entry_high": round(ltp + 2, 2),
                                        "stop_loss": round(ltp - 10, 2),
                                        "targets": [round(ltp + 20, 2)],
                                        "risk_reward": 2.0,
                                        "key_reasons": ["Trend aligned on Gemini"],
                                        "invalidation": "Close below VWAP",
                                        "regime_comment": "TRENDING",
                                    }
                                )
                            }
                        ]
                    }
                }
            ],
            "usageMetadata": {"promptTokenCount": 1000, "candidatesTokenCount": 150},
        }
        ai._post_gemini = AsyncMock(return_value=(gemini_payload, 110.0))

        res = await ai.analyze(
            instrument_id=12027,
            symbol="RELIANCE",
            timeframe="5m",
            include_chart_image=True,
            chart_image_base64="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==",
            force_refresh=True,
        )
        assert res["available"] is True
        assert res["provider"] == "gemini"
        assert res["model"] == "gemini-2.5-flash"
        assert res["sanity_passed"] is True
        assert res["cost_usd"] > 0
        sent_parts = ai._post_gemini.call_args.args[1]["contents"][0]["parts"]
        assert "inlineData" in sent_parts[0]
        assert auth.live_unlocked is False
    finally:
        await dispose_db()


def test_to_gemini_schema_strips_unsupported_keywords() -> None:
    converted = to_gemini_schema(
        {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$defs": {"ignored": {"type": "string"}},
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "confidence": {"type": "integer", "minimum": 0, "maximum": 100},
                "targets": {"type": "array", "items": {"type": "number"}, "maxItems": 4},
                "action": {"type": "string", "enum": ["BUY", "SELL", "NO_TRADE"]},
            },
            "required": ["confidence", "targets", "action", "nonexistent"],
        }
    )
    assert converted["type"] == "OBJECT"
    assert "additionalProperties" not in converted
    assert "$schema" not in converted
    assert "$defs" not in converted
    assert converted["properties"]["confidence"] == {"type": "INTEGER"}
    assert converted["properties"]["targets"] == {"type": "ARRAY", "items": {"type": "NUMBER"}}
    assert converted["required"] == ["confidence", "targets", "action"]
    assert "additionalProperties" not in GEMINI_RESPONSE_SCHEMA
    assert set(GEMINI_RESPONSE_SCHEMA["required"]) == set(AI_OUTPUT_JSON_SCHEMA["required"])


@pytest.mark.asyncio
async def test_gemini_http_error_diagnostics_and_test_connection_cases(tmp_path, monkeypatch) -> None:
    ltp, _, _, _, _, _, _, ai, _ = await _build_ai_stack(tmp_path, monkeypatch, "aigem_http.db")
    secret_key = "AQ.SECRET_TEST_TOKEN_DO_NOT_LEAK_999"
    try:
        ai._settings.gemini_api_key = f"  \n\"{secret_key}\"  "
        ai.update_config({"provider": "gemini", "model": "gemini-3.5-flash-lite"})

        def _make_resp(status: int, body: dict) -> httpx.Response:
            req = httpx.Request("POST", "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent")
            return httpx.Response(status_code=status, json=body, request=req)

        # 1. Success ("OK")
        async def _post_ok(self, url, headers=None, json=None, **kwargs):  # noqa: ARG001
            assert headers["x-goog-api-key"] == secret_key  # whitespace/quotes stripped cleanly
            return _make_resp(
                200,
                {"candidates": [{"content": {"parts": [{"text": "OK"}]}}]},
            )

        monkeypatch.setattr(httpx.AsyncClient, "post", _post_ok)
        ok_res = await ai.test_connection()
        assert ok_res["ok"] is True
        assert ok_res["http_status"] == 200
        assert ok_res["category"] == "OK"
        assert ok_res["reply_preview"] == "OK"
        assert secret_key not in json.dumps(ok_res)
        assert ok_res["sanitized_request"]["headers"]["x-goog-api-key"] == "AQ.S..._999"

        # 2. Invalid key (400 API_KEY_INVALID)
        async def _post_bad_key(self, url, headers=None, json=None, **kwargs):  # noqa: ARG001
            return _make_resp(
                400,
                {
                    "error": {
                        "code": 400,
                        "message": "API key not valid. Please pass a valid API key.",
                        "status": "INVALID_ARGUMENT",
                        "details": [{"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": "API_KEY_INVALID"}],
                    }
                },
            )

        monkeypatch.setattr(httpx.AsyncClient, "post", _post_bad_key)
        inv_res = await ai.test_connection()
        assert inv_res["ok"] is False
        assert inv_res["http_status"] == 400
        assert inv_res["category"] == "INVALID_KEY"
        assert "API key not valid" in inv_res["error"]["message"]
        assert inv_res["error"]["details"][0]["reason"] == "API_KEY_INVALID"
        assert secret_key not in json.dumps(inv_res)

        # 3. 429 quota exceeded (RESOURCE_EXHAUSTED)
        async def _post_429(self, url, headers=None, json=None, **kwargs):  # noqa: ARG001
            return _make_resp(
                429,
                {
                    "error": {
                        "code": 429,
                        "message": "You exceeded your current quota, please check your plan and billing details.",
                        "status": "RESOURCE_EXHAUSTED",
                    }
                },
            )

        monkeypatch.setattr(httpx.AsyncClient, "post", _post_429)
        q_res = await ai.test_connection()
        assert q_res["ok"] is False
        assert q_res["http_status"] == 429
        assert q_res["category"] == "QUOTA_EXCEEDED"
        assert q_res["error"]["status"] == "RESOURCE_EXHAUSTED"

        # 4. 404 model not found (NOT_FOUND) + verify Audit log stores sanitized details cleanly
        async def _post_404(self, url, headers=None, json=None, **kwargs):  # noqa: ARG001
            return _make_resp(
                404,
                {
                    "error": {
                        "code": 404,
                        "message": "This model models/gemini-2.5-flash is no longer available to new users.",
                        "status": "NOT_FOUND",
                    }
                },
            )

        monkeypatch.setattr(httpx.AsyncClient, "post", _post_404)
        nf_res = await ai.test_connection(model_override="gemini-2.5-flash")
        assert nf_res["ok"] is False
        assert nf_res["http_status"] == 404
        assert nf_res["category"] == "MODEL_NOT_FOUND"
        assert "no longer available" in nf_res["message"]

        # 5. 400 schema error on analyze -> first captures 400, auto-retries without responseSchema -> succeeds!
        call_payloads: list[dict] = []

        async def _post_schema_fallback(self, url, headers=None, json=None, **kwargs):  # noqa: ARG001
            call_payloads.append(json or {})
            if "responseSchema" in ((json or {}).get("generationConfig") or {}):
                return _make_resp(
                    400,
                    {
                        "error": {
                            "code": 400,
                            "message": "Invalid JSON payload received. Unknown name \"additionalProperties\" at 'generation_config.response_schema'",
                            "status": "INVALID_ARGUMENT",
                        }
                    },
                )
            return _make_resp(
                200,
                {
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {
                                        "text": __import__("json").dumps(
                                            {
                                                "action": "NO_TRADE",
                                                "confidence": 40,
                                                "entry_price": 0.0,
                                                "entry_low": 0.0,
                                                "entry_high": 0.0,
                                                "stop_loss": 0.0,
                                                "targets": [],
                                                "risk_reward": 0.0,
                                                "key_reasons": ["Choppy range"],
                                                "invalidation": "Break above high",
                                                "regime_comment": "SIDEWAYS",
                                            }
                                        )
                                    }
                                ]
                            }
                        }
                    ],
                    "usageMetadata": {"promptTokenCount": 500, "candidatesTokenCount": 80},
                },
            )

        monkeypatch.setattr(httpx.AsyncClient, "post", _post_schema_fallback)
        fb_res = await ai.analyze(instrument_id=12027, symbol="RELIANCE", timeframe="5m", force_refresh=True)
        assert fb_res["available"] is True
        assert fb_res["action"] == "NO_TRADE"
        assert len(call_payloads) == 2
        assert "responseSchema" in call_payloads[0]["generationConfig"]
        assert "responseSchema" not in call_payloads[1]["generationConfig"]

        # 6. Persistent 400 schema error on analyze exposes full Google body & sanitized request in Audit tab + response
        async def _post_persistent_400(self, url, headers=None, json=None, **kwargs):  # noqa: ARG001
            return _make_resp(
                400,
                {
                    "error": {
                        "code": 400,
                        "message": "Request contains an invalid argument.",
                        "status": "INVALID_ARGUMENT",
                        "details": [{"field": "contents"}],
                    }
                },
            )

        monkeypatch.setattr(httpx.AsyncClient, "post", _post_persistent_400)
        err_res = await ai.analyze(instrument_id=12027, symbol="RELIANCE", timeframe="5m", force_refresh=True)
        assert err_res["available"] is False
        assert err_res["status"] == "BAD_REQUEST"
        assert "Request contains an invalid argument." in err_res["detail"]
        assert err_res["error_detail"]["http_status"] == 400
        assert err_res["error_detail"]["error"]["status"] == "INVALID_ARGUMENT"
        assert secret_key not in json.dumps(err_res)

        audits = await ai.get_audit_logs(limit=10)
        latest_audit = audits[0]
        assert latest_audit["status"] == "BAD_REQUEST"
        assert "Request contains an invalid argument." in latest_audit["response_preview"]
        assert "AQ.S..._999" in latest_audit["prompt_preview"]
        assert secret_key not in json.dumps(audits)
    finally:
        await dispose_db()
