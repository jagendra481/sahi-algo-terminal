"""Compact, verifiable JSON market snapshot builder for the AI Analyst."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd

from app.broker.base import CandleDTO, TickDTO
from app.strategy_engine import indicators as ind
from app.strategy_engine.patterns import detect_price_action
from app.strategy_engine.regime import evaluate_market_regime

IST = ZoneInfo("Asia/Kolkata")


def _safe_float(val: Any, digits: int = 2) -> float | None:
    try:
        if val is None or pd.isna(val):
            return None
        return round(float(val), digits)
    except Exception:
        return None


def build_market_snapshot(
    *,
    symbol: str,
    exchange_segment: str,
    instrument_id: int,
    timeframe: str,
    candles: list[CandleDTO],
    tick: TickDTO | None = None,
    position: dict[str, Any] | None = None,
    option_chain: dict[str, Any] | None = None,
    strategy_signal: dict[str, Any] | None = None,
    max_candles: int = 100,
) -> dict[str, Any]:
    """Assemble a compact structured JSON payload with OHLCV, indicators, PDH/L/C, ORB, S/R, regime & option context."""
    tail = candles[-max(10, min(120, max_candles)) :] if candles else []
    now_utc = datetime.now(timezone.utc)

    if tail:
        df = pd.DataFrame([c.model_dump() for c in tail])
        ema9 = ind.ema(df["close"], 9)
        ema21 = ind.ema(df["close"], 21)
        rsi14 = ind.rsi(df["close"], 14)
        vwap_s = ind.vwap(df)
        st_res = ind.supertrend(df, 10, 3.0)
        atr14 = ind.atr(df, 14)
        adx14 = ind.adx(df, 14)
        bb = ind.bollinger_bands(df["close"], 20, 2.0)
        pa = detect_price_action(df, lookback=20)
        regime = evaluate_market_regime(df, now_ist=datetime.now(IST))

        # Session grouping in IST for Previous Day High/Low/Close + Today O/H/L + ORB (first 15m/30m)
        dt_ist = pd.to_datetime(df["timestamp"], unit="ms", utc=True).dt.tz_convert(IST)
        df_sess = df.assign(ist_dt=dt_ist, ist_date=dt_ist.dt.date)
        latest_date = df_sess["ist_date"].iloc[-1]
        today_rows = df_sess[df_sess["ist_date"] == latest_date]
        prev_rows = df_sess[df_sess["ist_date"] < latest_date]
        prev_day = None
        if not prev_rows.empty:
            prev_last_date = prev_rows["ist_date"].iloc[-1]
            pd_df = prev_rows[prev_rows["ist_date"] == prev_last_date]
            prev_day = {
                "date": prev_last_date.isoformat(),
                "high": _safe_float(pd_df["high"].max()),
                "low": _safe_float(pd_df["low"].min()),
                "close": _safe_float(pd_df["close"].iloc[-1]),
            }

        today_summary = {
            "date": latest_date.isoformat(),
            "open": _safe_float(today_rows["open"].iloc[0]),
            "high": _safe_float(today_rows["high"].max()),
            "low": _safe_float(today_rows["low"].min()),
            "current": _safe_float(today_rows["close"].iloc[-1]),
        }

        open_anchor = datetime(latest_date.year, latest_date.month, latest_date.day, 9, 15, tzinfo=IST)
        orb15_rows = today_rows[today_rows["ist_dt"] < open_anchor + pd.Timedelta(minutes=15)]
        orb30_rows = today_rows[today_rows["ist_dt"] < open_anchor + pd.Timedelta(minutes=30)]
        orb = {
            "orb_15m_high": _safe_float(orb15_rows["high"].max()) if not orb15_rows.empty else None,
            "orb_15m_low": _safe_float(orb15_rows["low"].min()) if not orb15_rows.empty else None,
            "orb_30m_high": _safe_float(orb30_rows["high"].max()) if not orb30_rows.empty else None,
            "orb_30m_low": _safe_float(orb30_rows["low"].min()) if not orb30_rows.empty else None,
        }

        indicators_summary = {
            "ema_9": _safe_float(ema9.iloc[-1]),
            "ema_21": _safe_float(ema21.iloc[-1]),
            "rsi_14": _safe_float(rsi14.iloc[-1]),
            "vwap": _safe_float(vwap_s.iloc[-1]),
            "supertrend": _safe_float(st_res["supertrend"].iloc[-1]),
            "supertrend_direction": int(st_res["direction"].iloc[-1]),
            "atr_14": _safe_float(atr14.iloc[-1]),
            "adx_14": _safe_float(adx14["adx"].iloc[-1]),
            "plus_di": _safe_float(adx14["plus_di"].iloc[-1]),
            "minus_di": _safe_float(adx14["minus_di"].iloc[-1]),
            "bb_upper": _safe_float(bb["upper"].iloc[-1]),
            "bb_middle": _safe_float(bb["middle"].iloc[-1]),
            "bb_lower": _safe_float(bb["lower"].iloc[-1]),
            "nearest_support": _safe_float(pa["support"].iloc[-1]),
            "nearest_resistance": _safe_float(pa["resistance"].iloc[-1]),
        }
        compact_candles = [
            {
                "t": int(c.timestamp),
                "o": round(c.open, 2),
                "h": round(c.high, 2),
                "l": round(c.low, 2),
                "c": round(c.close, 2),
                "v": int(c.volume),
            }
            for c in tail
        ]
        last_close = float(tail[-1].close)
        data_ts_ms = int(tail[-1].timestamp)
        regime_dict = regime.to_dict()
    else:
        indicators_summary = {}
        prev_day = None
        today_summary = {}
        orb = {}
        compact_candles = []
        last_close = 0.0
        data_ts_ms = 0
        regime_dict = {"regime": "UNKNOWN", "decision": "NO_TRADE", "reason": "no candles loaded"}

    current_ltp = (
        float(tick.last_trade_price)
        if tick is not None and tick.last_trade_price > 0
        else last_close
    )
    tick_age_s = (
        round((now_utc.timestamp() * 1000.0 - tick.received_at_ms) / 1000.0, 2)
        if tick is not None and tick.received_at_ms > 0
        else None
    )

    # Compact option context when cached for this underlying/expiry
    opt_summary = None
    if option_chain:
        atm = option_chain.get("atm_strike")
        strikes = option_chain.get("strikes") or []
        atm_row = next((r for r in strikes if r.get("strike") == atm), None)
        ce_leg = (atm_row or {}).get("ce") or {}
        pe_leg = (atm_row or {}).get("pe") or {}
        iv_vals = [
            v
            for v in (ce_leg.get("implied_volatility"), pe_leg.get("implied_volatility"))
            if isinstance(v, (int, float)) and v > 0
        ]
        spot_px = float(option_chain.get("last_price") or 0.0)
        spot_open = float(option_chain.get("spot_open") or 0.0)
        opt_summary = {
            "underlying": option_chain.get("underlying_symbol"),
            "expiry": option_chain.get("expiry"),
            "spot_price": spot_px,
            "spot_trend": (
                "BULLISH"
                if spot_open > 0 and spot_px > spot_open * 1.001
                else "BEARISH"
                if spot_open > 0 and spot_px < spot_open * 0.999
                else "FLAT"
            ),
            "atm_strike": atm,
            "atm_ce_ltp": ce_leg.get("last_trade_price"),
            "atm_pe_ltp": pe_leg.get("last_trade_price"),
            "pcr_oi": option_chain.get("pcr_oi"),
            "pcr_volume": option_chain.get("pcr_volume"),
            "atm_iv_pct": round(sum(iv_vals) / len(iv_vals), 2) if iv_vals else None,
        }

    return {
        "instrument": {
            "symbol": symbol,
            "exchange_segment": exchange_segment,
            "instrument_id": instrument_id,
            "timeframe": timeframe,
        },
        "price": {
            "current_ltp": round(current_ltp, 2),
            "tick_source": tick.source if tick else "candles",
            "tick_age_seconds": tick_age_s,
            "last_candle_ts_ms": data_ts_ms,
            "generated_at": now_utc.isoformat(),
        },
        "candle_count": len(compact_candles),
        "candles": compact_candles,
        "indicators": indicators_summary,
        "levels": {
            "previous_day": prev_day,
            "today": today_summary,
            "orb": orb,
        },
        "market_regime": regime_dict,
        "options_context": opt_summary,
        "current_position": position,
        "strategy_signal": strategy_signal,
    }
