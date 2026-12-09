"""Backend-only Anthropic AI Analyst (structured snapshots, schema/sanity checks, second opinion & R tracker)."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import uuid
from collections import defaultdict, deque
from datetime import datetime, timezone
from typing import Any, Literal
from zoneinfo import ZoneInfo

import httpx
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select

from app.broker.base import (
    BrokerValidationError,
    CandleDTO,
    OrderRequestDTO,
    ProtectiveSpec,
    TickDTO,
)
from app.config import Settings
from app.models.database import get_session_factory
from app.models.tables import AiAuditRecord, AiSuggestionRecord
from app.services.ai_analyst_snapshot import build_market_snapshot
from app.services.event_bus import EventBus
from app.services.protective_orders import snap_to_tick

logger = logging.getLogger(__name__)
IST = ZoneInfo("Asia/Kolkata")
ANTHROPIC_MESSAGES_URL = "https://api.anthropic.com/v1/messages"
ANTHROPIC_VERSION = "2023-06-01"
GEMINI_MODELS_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models"

# Official pricing ($ per 1M tokens)
MODEL_PRICING_PER_MTOK: dict[str, tuple[float, float]] = {
    "gemini-2.5-flash": (0.15, 0.60),
    "gemini-2.5-pro": (1.25, 10.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-opus-5-5": (4.00, 20.00),
    "claude-fable-5-2": (8.00, 40.00),
}

AI_SYSTEM_PROMPT = (
    "You are an institutional Indian equity/F&O trading analyst assistant. "
    "Use ONLY the structured market data provided in this message. "
    "NEVER invent prices, candles, indicators, news, or external events. "
    "Output NO_TRADE whenever the setup is unclear, choppy/sideways, or risk-reward is unfavorable. "
    "For BUY or SELL, always provide realistic entry_low, entry_high, entry_price, stop_loss, target(s), "
    "risk_reward, and a concrete invalidation condition grounded strictly in the provided data. "
    "Keep key_reasons concise (max 4 bullets)."
)


class AiStructuredOutput(BaseModel):
    """Strict schema validated on every Anthropic AI Analyst response."""

    action: Literal["BUY", "SELL", "EXIT", "HOLD", "NO_TRADE"]
    confidence: int = Field(ge=0, le=100)
    entry_price: float = Field(default=0.0, ge=0.0)
    entry_low: float = Field(default=0.0, ge=0.0)
    entry_high: float = Field(default=0.0, ge=0.0)
    stop_loss: float = Field(default=0.0, ge=0.0)
    targets: list[float] = Field(default_factory=list, max_length=4)
    risk_reward: float = Field(default=0.0, ge=0.0)
    key_reasons: list[str] = Field(default_factory=list, max_length=4)
    invalidation: str = Field(min_length=1, max_length=300)
    regime_comment: str = Field(min_length=1, max_length=300)


AI_OUTPUT_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ["BUY", "SELL", "EXIT", "HOLD", "NO_TRADE"]},
        "confidence": {"type": "integer", "minimum": 0, "maximum": 100},
        "entry_price": {"type": "number"},
        "entry_low": {"type": "number"},
        "entry_high": {"type": "number"},
        "stop_loss": {"type": "number"},
        "targets": {"type": "array", "items": {"type": "number"}, "maxItems": 4},
        "risk_reward": {"type": "number"},
        "key_reasons": {"type": "array", "items": {"type": "string"}, "maxItems": 4},
        "invalidation": {"type": "string"},
        "regime_comment": {"type": "string"},
    },
    "required": [
        "action",
        "confidence",
        "entry_price",
        "entry_low",
        "entry_high",
        "stop_loss",
        "targets",
        "risk_reward",
        "key_reasons",
        "invalidation",
        "regime_comment",
    ],
    "additionalProperties": False,
}

GEMINI_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "action": {"type": "STRING", "enum": ["BUY", "SELL", "EXIT", "HOLD", "NO_TRADE"]},
        "confidence": {"type": "INTEGER"},
        "entry_price": {"type": "NUMBER"},
        "entry_low": {"type": "NUMBER"},
        "entry_high": {"type": "NUMBER"},
        "stop_loss": {"type": "NUMBER"},
        "targets": {"type": "ARRAY", "items": {"type": "NUMBER"}},
        "risk_reward": {"type": "NUMBER"},
        "key_reasons": {"type": "ARRAY", "items": {"type": "STRING"}},
        "invalidation": {"type": "STRING"},
        "regime_comment": {"type": "STRING"},
    },
    "required": [
        "action",
        "confidence",
        "entry_price",
        "entry_low",
        "entry_high",
        "stop_loss",
        "targets",
        "risk_reward",
        "key_reasons",
        "invalidation",
        "regime_comment",
    ],
}


def run_sanity_checks(
    parsed: AiStructuredOutput,
    snapshot: dict[str, Any],
    *,
    min_risk_reward: float = 1.2,
) -> tuple[bool, list[str]]:
    """Verify AI levels against snapshot LTP, ATR bounds, SL direction, and min R:R."""
    flags: list[str] = []
    if parsed.action in ("NO_TRADE", "HOLD", "EXIT"):
        return True, []

    ltp = float((snapshot.get("price") or {}).get("current_ltp") or 0.0)
    atr = float((snapshot.get("indicators") or {}).get("atr_14") or 0.0)
    candles = snapshot.get("candles") or []
    entry = parsed.entry_price or ((parsed.entry_low + parsed.entry_high) / 2.0 if parsed.entry_high > 0 else ltp)

    if entry <= 0:
        flags.append("Entry price must be positive for BUY/SELL.")
        return False, flags

    if ltp > 0:
        max_entry_dev = max(atr * 3.0 if atr > 0 else ltp * 0.05, ltp * 0.05)
        if abs(entry - ltp) > max_entry_dev:
            flags.append(
                f"Entry ₹{entry:.2f} deviates > ₹{max_entry_dev:.2f} from current LTP ₹{ltp:.2f}."
            )

    if candles:
        min_lo = min(float(c["l"]) for c in candles)
        max_hi = max(float(c["h"]) for c in candles)
        if entry < min_lo * 0.7 or entry > max_hi * 1.3:
            flags.append(f"Entry ₹{entry:.2f} outside observed candle range ₹{min_lo:.2f}–₹{max_hi:.2f}.")

    sl = parsed.stop_loss
    if sl <= 0:
        flags.append("Stop-loss missing or non-positive.")
        return False, flags

    if parsed.action == "BUY":
        if sl >= entry:
            flags.append(f"BUY SL ₹{sl:.2f} must be below entry ₹{entry:.2f}.")
        sl_dist = entry - sl
    else:
        if sl <= entry:
            flags.append(f"SELL SL ₹{sl:.2f} must be above entry ₹{entry:.2f}.")
        sl_dist = sl - entry

    if atr > 0 and sl_dist > 0:
        if sl_dist < atr * 0.20:
            flags.append(f"SL distance ₹{sl_dist:.2f} is too tight (< 0.20x ATR ₹{atr:.2f}).")
        elif sl_dist > atr * 6.0:
            flags.append(f"SL distance ₹{sl_dist:.2f} is too wide (> 6x ATR ₹{atr:.2f}).")

    if not parsed.targets or parsed.targets[0] <= 0:
        flags.append("At least one valid target price is required.")
    elif sl_dist > 0:
        t1 = parsed.targets[0]
        if parsed.action == "BUY" and t1 <= entry:
            flags.append(f"BUY target ₹{t1:.2f} must be above entry ₹{entry:.2f}.")
        elif parsed.action == "SELL" and t1 >= entry:
            flags.append(f"SELL target ₹{t1:.2f} must be below entry ₹{entry:.2f}.")
        else:
            reward = (t1 - entry) if parsed.action == "BUY" else (entry - t1)
            calc_rr = round(reward / sl_dist, 2)
            if calc_rr < min_risk_reward:
                flags.append(f"Risk-reward {calc_rr:.2f} below minimum {min_risk_reward:.2f}.")

    return len(flags) == 0, flags


def _estimate_cost_usd(model: str, in_tok: int, out_tok: int) -> float:
    in_rate, out_rate = MODEL_PRICING_PER_MTOK.get(model, (2.00, 10.00))
    return round((in_tok / 1_000_000.0) * in_rate + (out_tok / 1_000_000.0) * out_rate, 6)


class AiAnalystService:
    """Calls Anthropic Messages API from backend, enforces limits/sanity checks, and tracks R outcomes."""

    def __init__(
        self,
        *,
        settings: Settings,
        candle_service: Any,
        marketdata_service: Any,
        instrument_service: Any,
        order_manager: Any,
        approval_service: Any,
        portfolio_service: Any,
        protective_manager: Any,
        options_service: Any,
        bus: EventBus,
    ) -> None:
        self._settings = settings
        self._candles = candle_service
        self._md = marketdata_service
        self._instruments = instrument_service
        self._om = order_manager
        self._approvals = approval_service
        self._portfolio = portfolio_service
        self._protective = protective_manager
        self._options = options_service
        self._bus = bus

        self.provider: Literal["auto", "gemini", "anthropic"] = settings.ai_provider
        if self._resolve_provider() == "gemini":
            self.model: str = settings.gemini_model
        else:
            self.model = settings.anthropic_model
        self.timeout_seconds: float = settings.ai_timeout_seconds
        self.max_calls_per_minute: int = settings.ai_max_calls_per_minute
        self.daily_call_limit: int = settings.ai_daily_call_limit
        self.daily_cost_limit_usd: float = settings.ai_daily_cost_limit_usd
        self.cache_ttl_seconds: int = settings.ai_cache_ttl_seconds
        self.min_risk_reward: float = settings.ai_min_risk_reward
        self.second_opinion_mode: Literal["show_only", "block_strong_disagree"] = settings.ai_second_opinion_mode
        self.disagree_confidence_threshold: int = settings.ai_disagree_confidence_threshold
        self.auto_on_candle_close: bool = False
        self.auto_on_strategy_signal: bool = True

        self._call_timestamps: deque[float] = deque(maxlen=200)
        self._usage_date: str = datetime.now(IST).strftime("%Y-%m-%d")
        self._daily_calls: int = 0
        self._daily_cost_usd: float = 0.0
        self._cache: dict[tuple[Any, ...], tuple[float, dict[str, Any]]] = {}
        self._latest_by_symbol: dict[str, dict[str, Any]] = {}
        self._last_candle_ts_analyzed: dict[tuple[int, str], int] = {}
        self._lock = asyncio.Lock()

    def _reset_daily_if_needed(self) -> None:
        today = datetime.now(IST).strftime("%Y-%m-%d")
        if today != self._usage_date:
            self._usage_date = today
            self._daily_calls = 0
            self._daily_cost_usd = 0.0

    def _resolve_provider(self) -> Literal["gemini", "anthropic"]:
        if self.provider in ("gemini", "anthropic"):
            return self.provider  # type: ignore[return-value]
        if self._settings.gemini_api_key.strip():
            return "gemini"
        return "anthropic"

    def _active_model_for_provider(self, provider: Literal["gemini", "anthropic"]) -> str:
        cur = self.model.strip()
        if provider == "gemini":
            return cur if cur.startswith("gemini") else self._settings.gemini_model
        return cur if cur.startswith("claude") else self._settings.anthropic_model

    def get_config(self) -> dict[str, Any]:
        self._reset_daily_if_needed()
        active_prov = self._resolve_provider()
        gem_ok = bool(self._settings.gemini_api_key.strip())
        ant_ok = bool(self._settings.anthropic_api_key.strip())
        return {
            "provider": self.provider,
            "active_provider": active_prov,
            "api_key_configured": gem_ok if active_prov == "gemini" else ant_ok,
            "gemini_api_key_configured": gem_ok,
            "anthropic_api_key_configured": ant_ok,
            "model": self._active_model_for_provider(active_prov),
            "available_models": list(MODEL_PRICING_PER_MTOK.keys()),
            "timeout_seconds": self.timeout_seconds,
            "max_calls_per_minute": self.max_calls_per_minute,
            "daily_call_limit": self.daily_call_limit,
            "daily_cost_limit_usd": self.daily_cost_limit_usd,
            "daily_calls_used": self._daily_calls,
            "daily_cost_usd": round(self._daily_cost_usd, 4),
            "cache_ttl_seconds": self.cache_ttl_seconds,
            "min_risk_reward": self.min_risk_reward,
            "second_opinion_mode": self.second_opinion_mode,
            "disagree_confidence_threshold": self.disagree_confidence_threshold,
            "auto_on_candle_close": self.auto_on_candle_close,
            "auto_on_strategy_signal": self.auto_on_strategy_signal,
        }

    def update_config(self, updates: dict[str, Any]) -> dict[str, Any]:
        if updates.get("provider") in ("auto", "gemini", "anthropic"):
            self.provider = updates["provider"]
            self.model = self._active_model_for_provider(self._resolve_provider())
        if "model" in updates and str(updates["model"]).strip():
            self.model = str(updates["model"]).strip()
        if "timeout_seconds" in updates:
            self.timeout_seconds = max(3.0, min(60.0, float(updates["timeout_seconds"])))
        if "max_calls_per_minute" in updates:
            self.max_calls_per_minute = max(1, min(60, int(updates["max_calls_per_minute"])))
        if "daily_call_limit" in updates:
            self.daily_call_limit = max(1, min(5000, int(updates["daily_call_limit"])))
        if "daily_cost_limit_usd" in updates:
            self.daily_cost_limit_usd = max(0.05, min(100.0, float(updates["daily_cost_limit_usd"])))
        if "cache_ttl_seconds" in updates:
            self.cache_ttl_seconds = max(5, min(3600, int(updates["cache_ttl_seconds"])))
        if "min_risk_reward" in updates:
            self.min_risk_reward = max(0.5, min(10.0, float(updates["min_risk_reward"])))
        if updates.get("second_opinion_mode") in ("show_only", "block_strong_disagree"):
            self.second_opinion_mode = updates["second_opinion_mode"]
        if "disagree_confidence_threshold" in updates:
            self.disagree_confidence_threshold = max(50, min(99, int(updates["disagree_confidence_threshold"])))
        if "auto_on_candle_close" in updates:
            self.auto_on_candle_close = bool(updates["auto_on_candle_close"])
        if "auto_on_strategy_signal" in updates:
            self.auto_on_strategy_signal = bool(updates["auto_on_strategy_signal"])
        return self.get_config()

    async def _post_anthropic(self, payload: dict[str, Any]) -> tuple[dict[str, Any], float]:
        t0 = time.perf_counter()
        headers = {
            "x-api-key": self._settings.anthropic_api_key.strip(),
            "anthropic-version": ANTHROPIC_VERSION,
            "content-type": "application/json",
        }
        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
            resp = await client.post(ANTHROPIC_MESSAGES_URL, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()
        return data, round((time.perf_counter() - t0) * 1000.0, 1)

    async def _post_gemini(self, model: str, payload: dict[str, Any]) -> tuple[dict[str, Any], float]:
        t0 = time.perf_counter()
        headers = {
            "x-goog-api-key": self._settings.gemini_api_key.strip(),
            "Content-Type": "application/json",
        }
        url = f"{GEMINI_MODELS_BASE_URL}/{model}:generateContent"
        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
            resp = await client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()
        return data, round((time.perf_counter() - t0) * 1000.0, 1)

    def _find_option_context(self, symbol: str) -> dict[str, Any] | None:
        cache = getattr(self._options, "_last_chain_cache", {}) or {}
        if not cache:
            return None
        sym_u = symbol.upper()
        for (u_sym, _), chain in cache.items():
            if sym_u.startswith(str(u_sym).upper()):
                return chain
        return None

    async def analyze(
        self,
        *,
        instrument_id: int,
        symbol: str,
        exchange_segment: str = "NSE",
        timeframe: str = "5m",
        trigger_type: str = "MANUAL",
        include_chart_image: bool = False,
        chart_image_base64: str | None = None,
        strategy_id: int | None = None,
        strategy_name: str | None = None,
        signal_id: str | None = None,
        strategy_signal: dict[str, Any] | None = None,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        """Build market snapshot, enforce cache/rate/cost caps, call Claude backend-only, validate & track."""
        # 1. Gather candles, live tick, position/SL, and option chain context
        candles = self._candles.get_cached_candles(instrument_id, timeframe)
        if not candles and self._om is not None:
            try:
                candles = await self._candles.get_candles(instrument_id, timeframe, days=5)
            except Exception:
                candles = []

        tick = self._md.get_latest_tick(instrument_id) if instrument_id > 0 else None
        pos_dict = None
        for p in (self._portfolio.get_cached_orders() if False else []):
            pass
        if self._protective is not None:
            brk = next(
                (b for b in self._protective.list_brackets() if b["symbol"] == symbol and b["status"] == "PROTECTED"),
                None,
            )
            if brk is not None:
                pos_dict = {
                    "qty": brk["entry_filled_qty"],
                    "side": brk["entry_side"],
                    "avg_price": brk["entry_avg_price"],
                    "sl_trigger_price": brk["sl_trigger_price"],
                    "target_price": brk["target_price"],
                }

        snapshot = build_market_snapshot(
            symbol=symbol,
            exchange_segment=exchange_segment,
            instrument_id=instrument_id,
            timeframe=timeframe,
            candles=candles,
            tick=tick,
            position=pos_dict,
            option_chain=self._find_option_context(symbol),
            strategy_signal=strategy_signal,
        )

        # 2. Check cache when not explicitly forced & no image attached
        last_bar_ts = int((snapshot.get("price") or {}).get("last_candle_ts_ms") or 0)
        cache_key = (instrument_id, timeframe, last_bar_ts, trigger_type, signal_id or "")
        now_mono = time.monotonic()
        if not force_refresh and not include_chart_image and cache_key in self._cache:
            cached_at, cached_res = self._cache[cache_key]
            if (now_mono - cached_at) <= self.cache_ttl_seconds:
                return {**cached_res, "cached": True}

        # 3. Verify API key, rate limit, and daily call/cost caps cleanly
        self._reset_daily_if_needed()
        active_provider = self._resolve_provider()
        eff_model = self._active_model_for_provider(active_provider)
        key_ok = (
            bool(self._settings.gemini_api_key.strip())
            if active_provider == "gemini"
            else bool(self._settings.anthropic_api_key.strip())
        )
        if not key_ok:
            env_hint = "GEMINI_API_KEY" if active_provider == "gemini" else "ANTHROPIC_API_KEY"
            return await self._unavailable_fallback(
                symbol=symbol,
                instrument_id=instrument_id,
                timeframe=timeframe,
                trigger_type=trigger_type,
                status="NO_API_KEY",
                reason=f"AI unavailable ({env_hint} not configured on server)",
                snapshot=snapshot,
            )

        while self._call_timestamps and (now_mono - self._call_timestamps[0]) > 60.0:
            self._call_timestamps.popleft()
        if len(self._call_timestamps) >= self.max_calls_per_minute:
            return await self._unavailable_fallback(
                symbol=symbol,
                instrument_id=instrument_id,
                timeframe=timeframe,
                trigger_type=trigger_type,
                status="RATE_LIMITED",
                reason=f"AI unavailable (rate limit {self.max_calls_per_minute}/min reached)",
                snapshot=snapshot,
            )
        if self._daily_calls >= self.daily_call_limit:
            return await self._unavailable_fallback(
                symbol=symbol,
                instrument_id=instrument_id,
                timeframe=timeframe,
                trigger_type=trigger_type,
                status="CALL_LIMITED",
                reason=f"AI unavailable (daily call limit {self.daily_call_limit} reached)",
                snapshot=snapshot,
            )
        if self._daily_cost_usd >= self.daily_cost_limit_usd:
            return await self._unavailable_fallback(
                symbol=symbol,
                instrument_id=instrument_id,
                timeframe=timeframe,
                trigger_type=trigger_type,
                status="COST_LIMITED",
                reason=f"AI unavailable (daily cost limit ${self.daily_cost_limit_usd:.2f} reached)",
                snapshot=snapshot,
            )

        # 4. Build provider request (compact JSON text + optional chart image)
        snapshot_prompt = json.dumps(snapshot, separators=(",", ":"))
        used_image = False
        b64 = ""
        if include_chart_image and chart_image_base64:
            b64 = chart_image_base64.split(",", 1)[-1].strip()
            if b64:
                used_image = True

        user_instruction = (
            "Analyze this structured Sahi market snapshot and return ONLY JSON matching the schema.\n"
            f"MARKET_SNAPSHOT={snapshot_prompt}"
        )

        self._call_timestamps.append(now_mono)
        try:
            if active_provider == "gemini":
                gem_parts: list[dict[str, Any]] = []
                if used_image:
                    gem_parts.append({"inlineData": {"mimeType": "image/png", "data": b64}})
                gem_parts.append({"text": user_instruction})
                gem_payload: dict[str, Any] = {
                    "systemInstruction": {"parts": [{"text": AI_SYSTEM_PROMPT}]},
                    "contents": [{"role": "user", "parts": gem_parts}],
                    "generationConfig": {
                        "responseMimeType": "application/json",
                        "responseSchema": GEMINI_RESPONSE_SCHEMA,
                    },
                }
                raw_resp, latency_ms = await self._post_gemini(eff_model, gem_payload)
            else:
                content_blocks: list[dict[str, Any]] = []
                if used_image:
                    content_blocks.append(
                        {
                            "type": "image",
                            "source": {"type": "base64", "media_type": "image/png", "data": b64},
                        }
                    )
                content_blocks.append({"type": "text", "text": user_instruction})
                ant_payload: dict[str, Any] = {
                    "model": eff_model,
                    "max_tokens": 700,
                    "system": AI_SYSTEM_PROMPT,
                    "messages": [{"role": "user", "content": content_blocks}],
                    "output_config": {
                        "format": {"type": "json_schema", "schema": AI_OUTPUT_JSON_SCHEMA}
                    },
                }
                raw_resp, latency_ms = await self._post_anthropic(ant_payload)
        except httpx.TimeoutException as exc:
            return await self._unavailable_fallback(
                symbol=symbol,
                instrument_id=instrument_id,
                timeframe=timeframe,
                trigger_type=trigger_type,
                status="TIMEOUT",
                reason=f"AI unavailable (request timed out after {self.timeout_seconds}s: {exc})",
                snapshot=snapshot,
                prompt_text=snapshot_prompt,
                included_image=used_image,
            )
        except Exception as exc:
            return await self._unavailable_fallback(
                symbol=symbol,
                instrument_id=instrument_id,
                timeframe=timeframe,
                trigger_type=trigger_type,
                status="ERROR",
                reason=f"AI unavailable ({exc})",
                snapshot=snapshot,
                prompt_text=snapshot_prompt,
                included_image=used_image,
            )

        if active_provider == "gemini":
            um = raw_resp.get("usageMetadata") or {}
            in_tok = int(um.get("promptTokenCount") or 0)
            out_tok = int(um.get("candidatesTokenCount") or 0)
            cands = raw_resp.get("candidates") or []
            parts_out = ((cands[0].get("content") or {}).get("parts") or []) if cands else []
            raw_text = "\n".join(str(p.get("text", "")) for p in parts_out if isinstance(p, dict)).strip()
        else:
            usage = raw_resp.get("usage") or {}
            in_tok = int(usage.get("input_tokens") or 0)
            out_tok = int(usage.get("output_tokens") or 0)
            text_parts = [
                b.get("text", "")
                for b in (raw_resp.get("content") or [])
                if isinstance(b, dict) and b.get("type") == "text"
            ]
            raw_text = "\n".join(text_parts).strip()

        cost_usd = _estimate_cost_usd(eff_model, in_tok, out_tok)
        self._daily_calls += 1
        self._daily_cost_usd = round(self._daily_cost_usd + cost_usd, 6)

        parsed = self._parse_ai_json(raw_text)
        if parsed is None:
            return await self._unavailable_fallback(
                symbol=symbol,
                instrument_id=instrument_id,
                timeframe=timeframe,
                trigger_type=trigger_type,
                status="INVALID_JSON",
                reason="AI unavailable (response failed strict JSON schema validation)",
                snapshot=snapshot,
                prompt_text=snapshot_prompt,
                response_text=raw_text,
                in_tok=in_tok,
                out_tok=out_tok,
                cost_usd=cost_usd,
                latency_ms=latency_ms,
                included_image=used_image,
            )

        sanity_ok, sanity_flags = run_sanity_checks(
            parsed, snapshot, min_risk_reward=self.min_risk_reward
        )
        opinion, opinion_reason = self._evaluate_second_opinion(parsed, strategy_signal, sanity_ok, sanity_flags)

        suggestion_id = f"AI-{uuid.uuid4().hex[:10].upper()}"
        created_at = datetime.now(timezone.utc).isoformat()
        record_dict = {
            "available": True,
            "cached": False,
            "suggestion_id": suggestion_id,
            "symbol": symbol,
            "exchange_segment": exchange_segment,
            "instrument_id": instrument_id,
            "timeframe": timeframe,
            "trigger_type": trigger_type,
            "strategy_id": strategy_id,
            "strategy_name": strategy_name,
            "signal_id": signal_id,
            "action": parsed.action,
            "confidence": parsed.confidence,
            "entry_price": parsed.entry_price,
            "entry_low": parsed.entry_low,
            "entry_high": parsed.entry_high,
            "stop_loss": parsed.stop_loss,
            "targets": parsed.targets,
            "risk_reward": parsed.risk_reward,
            "key_reasons": parsed.key_reasons,
            "invalidation": parsed.invalidation,
            "regime_comment": parsed.regime_comment,
            "sanity_passed": sanity_ok,
            "sanity_flags": sanity_flags,
            "second_opinion": opinion,
            "second_opinion_reason": opinion_reason,
            "user_disposition": "PENDING",
            "outcome": "OPEN" if (parsed.action in ("BUY", "SELL") and sanity_ok) else "N_A",
            "pnl_r": 0.0,
            "current_ltp": snapshot["price"]["current_ltp"],
            "tick_age_seconds": snapshot["price"]["tick_age_seconds"],
            "provider": active_provider,
            "model": eff_model,
            "latency_ms": latency_ms,
            "cost_usd": cost_usd,
            "created_at": created_at,
        }

        await self._persist_suggestion_and_audit(
            record_dict=record_dict,
            snapshot=snapshot,
            prompt_text=snapshot_prompt,
            response_text=raw_text,
            in_tok=in_tok,
            out_tok=out_tok,
            used_image=used_image,
        )
        self._cache[cache_key] = (now_mono, record_dict)
        self._latest_by_symbol[f"{exchange_segment}:{symbol}:{timeframe}"] = record_dict
        self._latest_by_symbol[symbol] = record_dict
        self._bus.publish("ai_suggestion", record_dict)
        return record_dict

    @staticmethod
    def _parse_ai_json(raw_text: str) -> AiStructuredOutput | None:
        if not raw_text:
            return None
        candidate = raw_text.strip()
        if candidate.startswith("```"):
            candidate = re.sub(r"^```(?:json)?\s*|\s*```$", "", candidate, flags=re.DOTALL).strip()
        try:
            obj = json.loads(candidate)
            return AiStructuredOutput.model_validate(obj)
        except (json.JSONDecodeError, ValidationError):
            return None

    @staticmethod
    def _evaluate_second_opinion(
        parsed: AiStructuredOutput,
        strategy_signal: dict[str, Any] | None,
        sanity_ok: bool,
        sanity_flags: list[str],
    ) -> tuple[str | None, str | None]:
        if not strategy_signal:
            return None, None
        sig_side = "BUY" if str(strategy_signal.get("txn_type", "")).upper() == "B" else "SELL"
        if not sanity_ok:
            return "CAUTION", f"Sanity flag: {sanity_flags[0] if sanity_flags else 'level mismatch'}"
        if parsed.action == sig_side:
            if parsed.confidence >= 60:
                return "AGREE", parsed.key_reasons[0] if parsed.key_reasons else parsed.regime_comment
            return "CAUTION", f"Low AI confidence ({parsed.confidence}%): {parsed.regime_comment}"
        if parsed.action in ("HOLD", "NO_TRADE"):
            if parsed.confidence >= 75:
                return "DISAGREE", f"AI recommends {parsed.action} ({parsed.confidence}%): {parsed.regime_comment}"
            return "CAUTION", f"AI leans {parsed.action}: {parsed.regime_comment}"
        return "DISAGREE", f"AI favors {parsed.action} ({parsed.confidence}%) vs {sig_side}: {parsed.regime_comment}"

    async def _unavailable_fallback(
        self,
        *,
        symbol: str,
        instrument_id: int,
        timeframe: str,
        trigger_type: str,
        status: str,
        reason: str,
        snapshot: dict[str, Any],
        prompt_text: str = "",
        response_text: str = "",
        in_tok: int = 0,
        out_tok: int = 0,
        cost_usd: float = 0.0,
        latency_ms: float = 0.0,
        included_image: bool = False,
    ) -> dict[str, Any]:
        factory = get_session_factory()
        async with factory() as session:
            session.add(
                AiAuditRecord(
                    suggestion_id=None,
                    symbol=symbol,
                    model=self.model,
                    trigger_type=trigger_type,
                    included_image=included_image,
                    prompt_text=prompt_text[:8000],
                    response_text=response_text[:8000],
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    cost_usd=cost_usd,
                    latency_ms=latency_ms,
                    status=status,
                    error_message=reason,
                )
            )
            await session.commit()
        self._bus.emit_log("WARNING", "AI_ANALYST", f"[{symbol}] {reason}")
        return {
            "available": False,
            "error": "AI unavailable",
            "detail": reason,
            "status": status,
            "symbol": symbol,
            "instrument_id": instrument_id,
            "timeframe": timeframe,
            "current_ltp": (snapshot.get("price") or {}).get("current_ltp", 0.0),
            "created_at": datetime.now(timezone.utc).isoformat(),
        }

    async def _persist_suggestion_and_audit(
        self,
        *,
        record_dict: dict[str, Any],
        snapshot: dict[str, Any],
        prompt_text: str,
        response_text: str,
        in_tok: int,
        out_tok: int,
        used_image: bool,
    ) -> None:
        factory = get_session_factory()
        async with factory() as session:
            session.add(
                AiSuggestionRecord(
                    suggestion_id=record_dict["suggestion_id"],
                    symbol=record_dict["symbol"],
                    exchange_segment=record_dict["exchange_segment"],
                    instrument_id=record_dict["instrument_id"],
                    timeframe=record_dict["timeframe"],
                    trigger_type=record_dict["trigger_type"],
                    strategy_id=record_dict.get("strategy_id"),
                    strategy_name=record_dict.get("strategy_name"),
                    signal_id=record_dict.get("signal_id"),
                    action=record_dict["action"],
                    confidence=record_dict["confidence"],
                    entry_price=record_dict["entry_price"],
                    entry_low=record_dict["entry_low"],
                    entry_high=record_dict["entry_high"],
                    stop_loss=record_dict["stop_loss"],
                    targets_json=json.dumps(record_dict["targets"]),
                    risk_reward=record_dict["risk_reward"],
                    key_reasons_json=json.dumps(record_dict["key_reasons"]),
                    invalidation=record_dict["invalidation"],
                    regime_comment=record_dict["regime_comment"],
                    second_opinion=record_dict.get("second_opinion"),
                    second_opinion_reason=record_dict.get("second_opinion_reason"),
                    sanity_passed=record_dict["sanity_passed"],
                    sanity_flags_json=json.dumps(record_dict["sanity_flags"]),
                    user_disposition=record_dict["user_disposition"],
                    outcome=record_dict["outcome"],
                    snapshot_json=json.dumps(snapshot),
                    model=record_dict["model"],
                    latency_ms=record_dict["latency_ms"],
                    cost_usd=record_dict["cost_usd"],
                )
            )
            session.add(
                AiAuditRecord(
                    suggestion_id=record_dict["suggestion_id"],
                    symbol=record_dict["symbol"],
                    model=record_dict["model"],
                    trigger_type=record_dict["trigger_type"],
                    included_image=used_image,
                    prompt_text=prompt_text[:12000],
                    response_text=response_text[:8000],
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    cost_usd=record_dict["cost_usd"],
                    latency_ms=record_dict["latency_ms"],
                    status="OK",
                )
            )
            await session.commit()

    async def send_suggestion_to_approval(self, suggestion_id: str, *, lots: int = 1) -> dict[str, Any]:
        """Convert an accepted AI suggestion into a standard ApprovalService card (runs Risk Engine; NEVER bypasses approval!)."""
        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(AiSuggestionRecord).where(AiSuggestionRecord.suggestion_id == suggestion_id)
                )
            ).scalar_one_or_none()
            if row is None:
                raise BrokerValidationError(f"AI suggestion {suggestion_id} not found.", status=404, code="AI_NOT_FOUND")
            if row.action not in ("BUY", "SELL"):
                raise BrokerValidationError(
                    f"AI suggestion action '{row.action}' is not an entry signal.",
                    status=400,
                    code="AI_NOT_ACTIONABLE",
                )
            if not row.sanity_passed:
                flags = json.loads(row.sanity_flags_json or "[]")
                raise BrokerValidationError(
                    f"AI suggestion failed sanity checks: {'; '.join(flags)}",
                    status=400,
                    code="AI_SANITY_FAILED",
                )

            _, _, lot_size, _, tick_sz = await self._om._resolve_instrument_full(
                row.exchange_segment, row.symbol
            )
            qty = max(1, lots) * max(1, lot_size)
            targets = json.loads(row.targets_json or "[]")
            reasons = json.loads(row.key_reasons_json or "[]")
            target_px = snap_to_tick(float(targets[0]), tick_sz) if targets else 0.0
            sl_px = snap_to_tick(float(row.stop_loss), tick_sz) if row.stop_loss > 0 else 0.0
            prod = "M" if row.exchange_segment in ("NFO", "BFO") else "I"

            req = OrderRequestDTO(
                exchange_segment=row.exchange_segment,  # type: ignore[arg-type]
                symbol=row.symbol,
                txn_type="B" if row.action == "BUY" else "S",
                qty=qty,
                order_type="MKT",
                product=prod,  # type: ignore[arg-type]
                validity="DAY",
            )
            spec = ProtectiveSpec(
                enabled=True,
                sl_order_type="SL-MKT",
                sl_trigger_price=sl_px,
                target_price=target_px,
            )
            sig_id = f"AISIG-{row.suggestion_id}"
            card = await self._approvals.queue_signal_for_approval(
                signal_id=sig_id,
                strategy_id=row.strategy_id or 0,
                strategy_name=f"AI Analyst ({row.model})",
                req=req,
                reference_ltp=row.entry_price,
                reasons=reasons or [row.regime_comment],
                protective_spec=spec,
            )
            row.user_disposition = "SENT_TO_APPROVAL"
            row.signal_id = sig_id
            await session.commit()

        self._bus.emit_log("INFO", "AI_ANALYST", f"Sent AI suggestion {suggestion_id} to trade approval queue -> {card['approval_id']}")
        return {"ok": True, "approval": card}

    async def dismiss_suggestion(self, suggestion_id: str) -> dict[str, Any]:
        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(AiSuggestionRecord).where(AiSuggestionRecord.suggestion_id == suggestion_id)
                )
            ).scalar_one_or_none()
            if row is None:
                raise BrokerValidationError("Suggestion not found.", status=404, code="AI_NOT_FOUND")
            row.user_disposition = "DISMISSED"
            await session.commit()
        return {"ok": True, "suggestion_id": suggestion_id, "user_disposition": "DISMISSED"}

    async def evaluate_tick_outcomes(self, tick: TickDTO) -> int:
        """Evaluate OPEN AI BUY/SELL suggestions against latest price ticks in R-multiples."""
        if tick.last_trade_price <= 0:
            return 0
        px = tick.last_trade_price
        updated = 0
        now_utc = datetime.now(timezone.utc)
        factory = get_session_factory()
        async with factory() as session:
            rows = (
                await session.execute(
                    select(AiSuggestionRecord).where(
                        AiSuggestionRecord.instrument_id == tick.instrument_id,
                        AiSuggestionRecord.outcome == "OPEN",
                    )
                )
            ).scalars().all()
            for r in rows:
                entry = r.entry_price
                sl = r.stop_loss
                targets = json.loads(r.targets_json or "[]")
                t1 = float(targets[0]) if targets else 0.0
                if entry <= 0 or sl <= 0:
                    continue
                risk = abs(entry - sl)
                if risk <= 0:
                    continue
                is_buy = r.action == "BUY"
                if (is_buy and px <= sl) or (not is_buy and px >= sl):
                    r.outcome = "SL_HIT"
                    r.exit_price = sl
                    r.pnl_r = -1.0
                    r.evaluated_at = now_utc
                    updated += 1
                elif t1 > 0 and ((is_buy and px >= t1) or (not is_buy and px <= t1)):
                    r.outcome = "TARGET_HIT"
                    r.exit_price = t1
                    reward = (t1 - entry) if is_buy else (entry - t1)
                    r.pnl_r = round(reward / risk, 2)
                    r.evaluated_at = now_utc
                    updated += 1
                else:
                    created = r.created_at if r.created_at.tzinfo else r.created_at.replace(tzinfo=timezone.utc)
                    if (now_utc - created).total_seconds() >= 86400:
                        r.outcome = "EXPIRED"
                        r.exit_price = px
                        move = (px - entry) if is_buy else (entry - px)
                        r.pnl_r = round(move / risk, 2)
                        r.evaluated_at = now_utc
                        updated += 1
            if updated:
                await session.commit()
        return updated

    async def get_performance_report(self) -> dict[str, Any]:
        """Compute Win Rate, Avg R, and 'Strategy Alone vs Strategy Filtered by AI' per strategy & timeframe."""
        factory = get_session_factory()
        async with factory() as session:
            rows = (
                await session.execute(
                    select(AiSuggestionRecord).order_by(AiSuggestionRecord.id.desc()).limit(500)
                )
            ).scalars().all()

        def _agg(subset: list[AiSuggestionRecord]) -> dict[str, Any]:
            evaluated = [r for r in subset if r.outcome in ("TARGET_HIT", "SL_HIT", "EXPIRED")]
            wins = sum(1 for r in evaluated if r.outcome == "TARGET_HIT" or r.pnl_r > 0)
            avg_r = round(sum(r.pnl_r for r in evaluated) / len(evaluated), 2) if evaluated else 0.0
            win_rate = round((wins / len(evaluated)) * 100.0, 1) if evaluated else 0.0
            return {
                "total": len(subset),
                "evaluated": len(evaluated),
                "open": sum(1 for r in subset if r.outcome == "OPEN"),
                "wins": wins,
                "win_rate_pct": win_rate,
                "avg_r": avg_r,
                "total_r": round(sum(r.pnl_r for r in evaluated), 2),
            }

        actionable = [r for r in rows if r.action in ("BUY", "SELL")]
        strat_rows = [r for r in actionable if r.trigger_type == "SIGNAL" or r.strategy_id is not None]
        strat_filtered = [r for r in strat_rows if r.second_opinion != "DISAGREE"]

        by_tf: dict[str, list[AiSuggestionRecord]] = defaultdict(list)
        by_strat: dict[str, list[AiSuggestionRecord]] = defaultdict(list)
        for r in actionable:
            by_tf[r.timeframe].append(r)
            if r.strategy_name or r.strategy_id is not None:
                by_strat[r.strategy_name or f"Strategy #{r.strategy_id}"].append(r)

        return {
            "overall": _agg(actionable),
            "strategy_comparison": {
                "strategy_alone": _agg(strat_rows),
                "strategy_filtered_by_ai": _agg(strat_filtered),
                "disagreed_blocked_count": len(strat_rows) - len(strat_filtered),
            },
            "by_timeframe": {tf: _agg(lst) for tf, lst in sorted(by_tf.items())},
            "by_strategy": {name: _agg(lst) for name, lst in sorted(by_strat.items())},
            "recent_suggestions": [
                {
                    "suggestion_id": r.suggestion_id,
                    "symbol": r.symbol,
                    "timeframe": r.timeframe,
                    "trigger_type": r.trigger_type,
                    "action": r.action,
                    "confidence": r.confidence,
                    "entry_price": r.entry_price,
                    "stop_loss": r.stop_loss,
                    "targets": json.loads(r.targets_json or "[]"),
                    "risk_reward": r.risk_reward,
                    "second_opinion": r.second_opinion,
                    "outcome": r.outcome,
                    "pnl_r": r.pnl_r,
                    "sanity_passed": r.sanity_passed,
                    "user_disposition": r.user_disposition,
                    "cost_usd": r.cost_usd,
                    "latency_ms": r.latency_ms,
                    "created_at": r.created_at.isoformat() if r.created_at else None,
                }
                for r in rows[:30]
            ],
        }

    async def get_audit_logs(self, limit: int = 50) -> list[dict[str, Any]]:
        factory = get_session_factory()
        async with factory() as session:
            rows = (
                await session.execute(
                    select(AiAuditRecord).order_by(AiAuditRecord.id.desc()).limit(max(1, min(200, limit)))
                )
            ).scalars().all()
        return [
            {
                "id": r.id,
                "suggestion_id": r.suggestion_id,
                "symbol": r.symbol,
                "model": r.model,
                "trigger_type": r.trigger_type,
                "included_image": r.included_image,
                "prompt_preview": r.prompt_text[:300],
                "response_preview": r.response_text[:400],
                "input_tokens": r.input_tokens,
                "output_tokens": r.output_tokens,
                "cost_usd": r.cost_usd,
                "latency_ms": r.latency_ms,
                "status": r.status,
                "error_message": r.error_message,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ]
