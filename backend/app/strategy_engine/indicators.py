"""Technical indicators library (17+ indicators + custom indicator hook)."""

from __future__ import annotations

from typing import Any, Callable

import numpy as np
import pandas as pd


CustomIndicatorFn = Callable[[pd.DataFrame, dict[str, Any]], pd.Series | dict[str, pd.Series]]
_CUSTOM_INDICATORS: dict[str, CustomIndicatorFn] = {}


def register_custom_indicator(name: str, fn: CustomIndicatorFn) -> None:
    """Register a user-defined custom indicator function."""
    _CUSTOM_INDICATORS[name.lower()] = fn


def list_registered_custom_indicators() -> list[str]:
    return sorted(_CUSTOM_INDICATORS.keys())


def sma(series: pd.Series, period: int = 20) -> pd.Series:
    return series.rolling(window=max(1, period), min_periods=1).mean()


def ema(series: pd.Series, period: int = 20) -> pd.Series:
    return series.ewm(span=max(1, period), adjust=False).mean()


def wma(series: pd.Series, period: int = 20) -> pd.Series:
    p = max(1, period)
    weights = np.arange(1, p + 1, dtype=float)
    return series.rolling(window=p, min_periods=p).apply(
        lambda x: float(np.dot(x, weights) / weights.sum()), raw=True
    )


def rsi(series: pd.Series, period: int = 14) -> pd.Series:
    p = max(1, period)
    delta = series.diff()
    gain = delta.clip(lower=0.0)
    loss = -delta.clip(upper=0.0)
    avg_gain = gain.ewm(alpha=1.0 / p, min_periods=p, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1.0 / p, min_periods=p, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0.0, np.nan)
    out = 100.0 - (100.0 / (1.0 + rs))
    return out.fillna(50.0)


def macd(
    series: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9
) -> dict[str, pd.Series]:
    fast_ema = ema(series, fast)
    slow_ema = ema(series, slow)
    macd_line = fast_ema - slow_ema
    signal_line = ema(macd_line, signal)
    hist = macd_line - signal_line
    return {"macd": macd_line, "signal": signal_line, "histogram": hist}


def bollinger_bands(
    series: pd.Series, period: int = 20, std_dev: float = 2.0
) -> dict[str, pd.Series]:
    mid = sma(series, period)
    sd = series.rolling(window=max(1, period), min_periods=1).std(ddof=0).fillna(0.0)
    return {
        "upper": mid + std_dev * sd,
        "middle": mid,
        "lower": mid - std_dev * sd,
    }


def true_range(df: pd.DataFrame) -> pd.Series:
    prev_close = df["close"].shift(1).fillna(df["close"])
    tr1 = df["high"] - df["low"]
    tr2 = (df["high"] - prev_close).abs()
    tr3 = (df["low"] - prev_close).abs()
    return pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)


def atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    tr = true_range(df)
    return tr.ewm(alpha=1.0 / max(1, period), adjust=False).mean()


def supertrend(
    df: pd.DataFrame, period: int = 10, multiplier: float = 3.0
) -> dict[str, pd.Series]:
    atr_s = atr(df, period)
    hl2 = (df["high"] + df["low"]) / 2.0
    upper_basic = (hl2 + multiplier * atr_s).to_numpy()
    lower_basic = (hl2 - multiplier * atr_s).to_numpy()
    close = df["close"].to_numpy()
    n = len(df)
    final_upper = upper_basic.copy()
    final_lower = lower_basic.copy()
    st = np.zeros(n, dtype=float)
    direction = np.ones(n, dtype=int)  # 1 = bullish, -1 = bearish

    for i in range(1, n):
        if upper_basic[i] < final_upper[i - 1] or close[i - 1] > final_upper[i - 1]:
            final_upper[i] = upper_basic[i]
        else:
            final_upper[i] = final_upper[i - 1]

        if lower_basic[i] > final_lower[i - 1] or close[i - 1] < final_lower[i - 1]:
            final_lower[i] = lower_basic[i]
        else:
            final_lower[i] = final_lower[i - 1]

        if direction[i - 1] == 1:
            if close[i] < final_lower[i]:
                direction[i] = -1
                st[i] = final_upper[i]
            else:
                direction[i] = 1
                st[i] = final_lower[i]
        else:
            if close[i] > final_upper[i]:
                direction[i] = 1
                st[i] = final_lower[i]
            else:
                direction[i] = -1
                st[i] = final_upper[i]
    if n > 0:
        st[0] = final_lower[0]
    return {
        "supertrend": pd.Series(st, index=df.index),
        "direction": pd.Series(direction, index=df.index),
    }


def vwap(df: pd.DataFrame) -> pd.Series:
    typical = (df["high"] + df["low"] + df["close"]) / 3.0
    vol = df["volume"].replace(0, np.nan)
    if "timestamp" in df.columns:
        dates = pd.to_datetime(df["timestamp"], unit="ms", utc=True).dt.tz_convert("Asia/Kolkata").dt.date
        pv = (typical * df["volume"]).groupby(dates).cumsum()
        cv = df["volume"].groupby(dates).cumsum().replace(0, np.nan)
        return (pv / cv).fillna(typical)
    pv = (typical * df["volume"]).cumsum()
    cv = vol.cumsum()
    return (pv / cv).fillna(typical)


def adx(df: pd.DataFrame, period: int = 14) -> dict[str, pd.Series]:
    p = max(1, period)
    up_move = df["high"].diff()
    down_move = -df["low"].diff()
    plus_dm = np.where((up_move > down_move) & (up_move > 0), up_move, 0.0)
    minus_dm = np.where((down_move > up_move) & (down_move > 0), down_move, 0.0)
    tr_s = true_range(df).replace(0.0, np.nan)
    plus_di = 100.0 * pd.Series(plus_dm, index=df.index).ewm(alpha=1.0 / p, adjust=False).mean() / tr_s.ewm(alpha=1.0 / p, adjust=False).mean()
    minus_di = 100.0 * pd.Series(minus_dm, index=df.index).ewm(alpha=1.0 / p, adjust=False).mean() / tr_s.ewm(alpha=1.0 / p, adjust=False).mean()
    dx = (100.0 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0.0, np.nan)).fillna(0.0)
    adx_s = dx.ewm(alpha=1.0 / p, adjust=False).mean()
    return {"adx": adx_s.fillna(0.0), "plus_di": plus_di.fillna(0.0), "minus_di": minus_di.fillna(0.0)}


def stochastic(
    df: pd.DataFrame, k_period: int = 14, d_period: int = 3
) -> dict[str, pd.Series]:
    low_min = df["low"].rolling(window=max(1, k_period), min_periods=1).min()
    high_max = df["high"].rolling(window=max(1, k_period), min_periods=1).max()
    denom = (high_max - low_min).replace(0.0, np.nan)
    k = (100.0 * (df["close"] - low_min) / denom).fillna(50.0)
    d = sma(k, d_period)
    return {"k": k, "d": d}


def cci(df: pd.DataFrame, period: int = 20) -> pd.Series:
    tp = (df["high"] + df["low"] + df["close"]) / 3.0
    ma = sma(tp, period)
    mad = tp.rolling(window=max(1, period), min_periods=1).apply(
        lambda x: float(np.mean(np.abs(x - np.mean(x)))), raw=True
    )
    denom = (0.015 * mad).replace(0.0, np.nan)
    return ((tp - ma) / denom).fillna(0.0)


def obv(df: pd.DataFrame) -> pd.Series:
    direction = np.sign(df["close"].diff().fillna(0.0))
    return (direction * df["volume"]).cumsum()


def donchian(df: pd.DataFrame, period: int = 20) -> dict[str, pd.Series]:
    p = max(1, period)
    upper = df["high"].rolling(window=p, min_periods=1).max()
    lower = df["low"].rolling(window=p, min_periods=1).min()
    return {"upper": upper, "middle": (upper + lower) / 2.0, "lower": lower}


def keltner(
    df: pd.DataFrame, period: int = 20, multiplier: float = 2.0
) -> dict[str, pd.Series]:
    mid = ema(df["close"], period)
    atr_s = atr(df, period)
    return {
        "upper": mid + multiplier * atr_s,
        "middle": mid,
        "lower": mid - multiplier * atr_s,
    }


def pivot_points(df: pd.DataFrame) -> dict[str, pd.Series]:
    """Classic floor pivot points calculated from previous bar's HLC."""
    h = df["high"].shift(1).fillna(df["high"])
    l = df["low"].shift(1).fillna(df["low"])
    c = df["close"].shift(1).fillna(df["close"])
    p = (h + l + c) / 3.0
    r1 = 2.0 * p - l
    s1 = 2.0 * p - h
    r2 = p + (h - l)
    s2 = p - (h - l)
    r3 = h + 2.0 * (p - l)
    s3 = l - 2.0 * (h - p)
    return {"p": p, "r1": r1, "r2": r2, "r3": r3, "s1": s1, "s2": s2, "s3": s3}


def compute_indicator_series(
    df: pd.DataFrame, name: str, params: dict[str, Any] | None = None
) -> pd.Series:
    """Uniform dispatcher returning a single Series for any indicator + field."""
    p = params or {}
    key = name.lower()
    src_col = str(p.get("source", "close"))
    src = df[src_col] if src_col in df.columns else df["close"]

    if key == "sma":
        return sma(src, int(p.get("period", 20)))
    if key == "ema":
        return ema(src, int(p.get("period", 20)))
    if key == "wma":
        return wma(src, int(p.get("period", 20)))
    if key == "rsi":
        return rsi(src, int(p.get("period", 14)))
    if key == "macd":
        res = macd(src, int(p.get("fast", 12)), int(p.get("slow", 26)), int(p.get("signal", 9)))
        return res[str(p.get("field", "macd"))]
    if key in ("bb", "bollinger", "bollinger_bands"):
        res = bollinger_bands(src, int(p.get("period", 20)), float(p.get("std_dev", 2.0)))
        return res[str(p.get("field", "upper"))]
    if key == "atr":
        return atr(df, int(p.get("period", 14)))
    if key == "supertrend":
        res = supertrend(df, int(p.get("period", 10)), float(p.get("multiplier", 3.0)))
        return res[str(p.get("field", "supertrend"))]
    if key == "vwap":
        return vwap(df)
    if key == "adx":
        res = adx(df, int(p.get("period", 14)))
        return res[str(p.get("field", "adx"))]
    if key in ("stoch", "stochastic"):
        res = stochastic(df, int(p.get("k_period", 14)), int(p.get("d_period", 3)))
        return res[str(p.get("field", "k"))]
    if key == "cci":
        return cci(df, int(p.get("period", 20)))
    if key == "obv":
        return obv(df)
    if key == "donchian":
        res = donchian(df, int(p.get("period", 20)))
        return res[str(p.get("field", "upper"))]
    if key == "keltner":
        res = keltner(df, int(p.get("period", 20)), float(p.get("multiplier", 2.0)))
        return res[str(p.get("field", "upper"))]
    if key in ("pivot", "pivot_points"):
        res = pivot_points(df)
        return res[str(p.get("field", "p"))]
    if key == "avg_volume":
        return sma(df["volume"], int(p.get("period", 20)))
    if key in _CUSTOM_INDICATORS:
        custom_res = _CUSTOM_INDICATORS[key](df, p)
        if isinstance(custom_res, dict):
            field = str(p.get("field", next(iter(custom_res.keys()))))
            return custom_res[field]
        return custom_res
    raise ValueError(f"Unknown indicator: {name}")
