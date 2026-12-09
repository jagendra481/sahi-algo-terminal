"""Market-Regime Classification (ADX + ATR + VWAP) & NO_TRADE Filter Engine."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any, Literal
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from app.strategy_engine.indicators import adx as calc_adx
from app.strategy_engine.indicators import atr as calc_atr
from app.strategy_engine.indicators import vwap as calc_vwap

IST = ZoneInfo("Asia/Kolkata")
MarketRegime = Literal["TRENDING", "SIDEWAYS", "VOLATILE"]


DEFAULT_REGIME_CONFIG: dict[str, Any] = {
    "enabled": False,
    "adx_period": 14,
    "adx_trend_min": 20.0,
    "adx_sideways_max": 18.0,
    "atr_period": 14,
    "atr_pct_min": 0.05,
    "atr_pct_max": 2.5,
    "vwap_lookback": 12,
    "vwap_cross_max": 4,
    "allowed_regimes": ["TRENDING"],
    "allowed_start_ist": "",
    "allowed_end_ist": "",
    "max_spread_pct": 0.0,
    "min_dte_days": 0,
    "event_day_block": False,
    "daily_loss_limit_inr": 0.0,
}


@dataclass
class RegimeEvaluation:
    allow_trade: bool
    decision: Literal["TRADE", "NO_TRADE"]
    regime: MarketRegime
    reason: str
    failed_filters: list[str] = field(default_factory=list)
    adx: float = 0.0
    atr_pct: float = 0.0
    vwap_distance_pct: float = 0.0
    vwap_crosses: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def compute_regime_series(
    df: pd.DataFrame,
    thresholds: dict[str, Any] | None = None,
) -> dict[str, pd.Series]:
    """Vectorized calculation of ADX, ATR%, VWAP distance %, VWAP chop crosses, and Regime."""
    cfg = {**DEFAULT_REGIME_CONFIG, **(thresholds or {})}
    if df.empty:
        empty = pd.Series(dtype="float64")
        return {
            "adx": empty,
            "atr_pct": empty,
            "vwap_distance_pct": empty,
            "vwap_crosses": empty,
            "regime": pd.Series(dtype="object"),
        }

    adx_p = max(2, int(cfg.get("adx_period", 14)))
    atr_p = max(2, int(cfg.get("atr_period", 14)))
    adx_trend_min = float(cfg.get("adx_trend_min", 20.0))
    adx_sideways_max = float(cfg.get("adx_sideways_max", 18.0))
    atr_pct_min = float(cfg.get("atr_pct_min", 0.05))
    atr_pct_max = float(cfg.get("atr_pct_max", 2.5))
    vwap_lb = max(2, int(cfg.get("vwap_lookback", 12)))
    vwap_cross_max = max(1, int(cfg.get("vwap_cross_max", 4)))

    adx_s = calc_adx(df, adx_p)["adx"].fillna(0.0)
    atr_s = calc_atr(df, atr_p).fillna(0.0)
    close_safe = df["close"].replace(0.0, np.nan)
    atr_pct_s = ((atr_s / close_safe) * 100.0).fillna(0.0)

    vwap_df = df if "volume" in df.columns else df.assign(volume=1.0)
    vwap_s = calc_vwap(vwap_df).replace(0.0, np.nan)
    vwap_dist_pct_s = (((df["close"] - vwap_s) / vwap_s) * 100.0).fillna(0.0)

    above_vwap = (df["close"] >= vwap_s).fillna(False).astype(int)
    crosses = above_vwap.diff().abs().fillna(0.0).rolling(window=vwap_lb, min_periods=1).sum()

    regimes: list[str] = []
    for i in range(len(df)):
        a = float(adx_s.iloc[i])
        v_pct = float(atr_pct_s.iloc[i])
        c_cnt = int(crosses.iloc[i])
        if v_pct >= atr_pct_max:
            regimes.append("VOLATILE")
        elif a < adx_sideways_max or v_pct < atr_pct_min or c_cnt >= vwap_cross_max:
            regimes.append("SIDEWAYS")
        elif a >= adx_trend_min:
            regimes.append("TRENDING")
        else:
            regimes.append("SIDEWAYS")

    return {
        "adx": adx_s,
        "atr_pct": atr_pct_s,
        "vwap_distance_pct": vwap_dist_pct_s,
        "vwap_crosses": crosses,
        "regime": pd.Series(regimes, index=df.index),
    }


def evaluate_market_regime(
    df: pd.DataFrame,
    *,
    thresholds: dict[str, Any] | None = None,
    series_cache: dict[str, pd.Series] | None = None,
    bar_idx: int = -1,
    now_ist: datetime | None = None,
    spread_pct: float | None = None,
    dte_days: int | None = None,
    day_pnl: float = 0.0,
) -> RegimeEvaluation:
    """Evaluate market regime and operational filters for a single bar or live candle DataFrame."""
    cfg = {**DEFAULT_REGIME_CONFIG, **(thresholds or {})}
    if df.empty:
        return RegimeEvaluation(
            allow_trade=False,
            decision="NO_TRADE",
            regime="SIDEWAYS",
            reason="insufficient candles",
            failed_filters=["insufficient_data"],
        )

    cache = series_cache or compute_regime_series(df, cfg)
    idx = bar_idx if bar_idx >= 0 else len(df) - 1
    adx_val = round(float(cache["adx"].iloc[idx]), 2)
    atr_pct_val = round(float(cache["atr_pct"].iloc[idx]), 3)
    vwap_dist = round(float(cache["vwap_distance_pct"].iloc[idx]), 3)
    vwap_cross = int(cache["vwap_crosses"].iloc[idx])
    regime: MarketRegime = str(cache["regime"].iloc[idx])  # type: ignore[assignment]

    failed: list[str] = []
    reasons: list[str] = []

    if cfg.get("event_day_block"):
        failed.append("event_day")
        reasons.append("high-impact event day")

    start_ist = str(cfg.get("allowed_start_ist") or "").strip()
    end_ist = str(cfg.get("allowed_end_ist") or "").strip()
    if start_ist or end_ist:
        ts_val = df["timestamp"].iloc[idx] if now_ist is None and "timestamp" in df.columns else None
        bar_dt = now_ist or (datetime.fromtimestamp(int(ts_val) / 1000.0, tz=IST) if ts_val else datetime.now(IST))
        hhmm = bar_dt.strftime("%H:%M")
        if (start_ist and hhmm < start_ist) or (end_ist and hhmm > end_ist):
            failed.append("outside_time_window")
            reasons.append(f"outside window {start_ist or '09:15'}-{end_ist or '15:30'} IST ({hhmm})")

    max_spread = float(cfg.get("max_spread_pct") or 0.0)
    if max_spread > 0 and spread_pct is not None and spread_pct > max_spread:
        failed.append("wide_spread")
        reasons.append(f"spread {spread_pct:.2f}% > {max_spread:.2f}%")

    min_dte = int(cfg.get("min_dte_days") or 0)
    if min_dte > 0 and dte_days is not None and dte_days < min_dte:
        failed.append("close_to_expiry")
        reasons.append(f"DTE {dte_days}d < min {min_dte}d")

    loss_lim = float(cfg.get("daily_loss_limit_inr") or 0.0)
    if loss_lim > 0 and day_pnl <= -abs(loss_lim):
        failed.append("daily_loss_limit")
        reasons.append(f"daily loss ₹{day_pnl:,.0f} <= -₹{loss_lim:,.0f}")

    allowed_regimes = [str(r).upper() for r in (cfg.get("allowed_regimes") or ["TRENDING"])]
    if regime not in allowed_regimes:
        if atr_pct_val < float(cfg.get("atr_pct_min", 0.05)):
            failed.append("low_volatility")
            reasons.append(f"low volatility (ATR {atr_pct_val:.2f}%)")
        elif atr_pct_val >= float(cfg.get("atr_pct_max", 2.5)):
            failed.append("high_volatility")
            reasons.append(f"volatile regime (ATR {atr_pct_val:.2f}%)")
        elif adx_val < float(cfg.get("adx_sideways_max", 18.0)):
            failed.append("sideways_adx")
            reasons.append(f"sideways, ADX {adx_val:.0f}")
        elif vwap_cross >= int(cfg.get("vwap_cross_max", 4)):
            failed.append("vwap_chop")
            reasons.append(f"sideways VWAP chop ({vwap_cross} crosses)")
        else:
            failed.append("regime_blocked")
            reasons.append(f"{regime.lower()} regime (ADX {adx_val:.0f})")

    allow = len(failed) == 0
    reason_str = ", ".join(reasons) if reasons else f"{regime} (ADX {adx_val:.0f}, ATR {atr_pct_val:.2f}%)"
    return RegimeEvaluation(
        allow_trade=allow,
        decision="TRADE" if allow else "NO_TRADE",
        regime=regime,
        reason=reason_str,
        failed_filters=failed,
        adx=adx_val,
        atr_pct=atr_pct_val,
        vwap_distance_pct=vwap_dist,
        vwap_crosses=vwap_cross,
    )
