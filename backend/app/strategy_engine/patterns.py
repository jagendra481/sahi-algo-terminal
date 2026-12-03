"""Candlestick pattern recognition and price-action detectors."""

from __future__ import annotations

import pandas as pd


def detect_candlestick_patterns(df: pd.DataFrame) -> pd.DataFrame:
    """Return boolean columns for common 1-bar, 2-bar, and 3-bar candlestick patterns."""
    o = df["open"]
    h = df["high"]
    l = df["low"]
    c = df["close"]

    body = (c - o).abs()
    rng = (h - l).replace(0.0, 1e-9)
    upper_wick = h - pd.concat([o, c], axis=1).max(axis=1)
    lower_wick = pd.concat([o, c], axis=1).min(axis=1) - l

    is_bull = c > o
    is_bear = c < o
    prev_o = o.shift(1)
    prev_c = c.shift(1)
    prev_h = h.shift(1)
    prev_l = l.shift(1)
    prev_body = (prev_c - prev_o).abs()

    o2, c2 = o.shift(2), c.shift(2)
    body2 = (c2 - o2).abs()

    doji = body <= (0.1 * rng)
    hammer = (lower_wick >= 2.0 * body) & (upper_wick <= 0.35 * body) & (body > 0)
    shooting_star = (upper_wick >= 2.0 * body) & (lower_wick <= 0.35 * body) & (body > 0)

    bullish_engulfing = (
        is_bull
        & (prev_c < prev_o)
        & (o <= prev_c)
        & (c >= prev_o)
        & (body > prev_body)
    )
    bearish_engulfing = (
        is_bear
        & (prev_c > prev_o)
        & (o >= prev_c)
        & (c <= prev_o)
        & (body > prev_body)
    )

    bullish_harami = (
        is_bull
        & (prev_c < prev_o)
        & (o >= prev_c)
        & (c <= prev_o)
        & (body < prev_body)
    )
    bearish_harami = (
        is_bear
        & (prev_c > prev_o)
        & (o <= prev_c)
        & (c >= prev_o)
        & (body < prev_body)
    )

    morning_star = (
        (c2 < o2)
        & (body2 > 0)
        & (prev_body <= 0.4 * body2)
        & is_bull
        & (c > (o2 + c2) / 2.0)
    )
    evening_star = (
        (c2 > o2)
        & (body2 > 0)
        & (prev_body <= 0.4 * body2)
        & is_bear
        & (c < (o2 + c2) / 2.0)
    )

    bullish_marubozu = is_bull & (body >= 0.85 * rng)
    bearish_marubozu = is_bear & (body >= 0.85 * rng)
    inside_bar = (h <= prev_h) & (l >= prev_l)

    return pd.DataFrame(
        {
            "doji": doji.fillna(False),
            "hammer": hammer.fillna(False),
            "shooting_star": shooting_star.fillna(False),
            "bullish_engulfing": bullish_engulfing.fillna(False),
            "bearish_engulfing": bearish_engulfing.fillna(False),
            "bullish_harami": bullish_harami.fillna(False),
            "bearish_harami": bearish_harami.fillna(False),
            "morning_star": morning_star.fillna(False),
            "evening_star": evening_star.fillna(False),
            "bullish_marubozu": bullish_marubozu.fillna(False),
            "bearish_marubozu": bearish_marubozu.fillna(False),
            "inside_bar": inside_bar.fillna(False),
        },
        index=df.index,
    )


def detect_price_action(df: pd.DataFrame, lookback: int = 20) -> dict[str, pd.Series | float]:
    """Compute swing support/resistance, breakouts, HH/LL, and gap percentages."""
    lb = max(2, lookback)
    prev_high_n = df["high"].shift(1).rolling(window=lb, min_periods=1).max()
    prev_low_n = df["low"].shift(1).rolling(window=lb, min_periods=1).min()
    breakout_up = df["close"] > prev_high_n
    breakdown_down = df["close"] < prev_low_n

    higher_high = df["high"] > df["high"].shift(1)
    lower_low = df["low"] < df["low"].shift(1)
    gap_pct = ((df["open"] - df["close"].shift(1)) / df["close"].shift(1).replace(0.0, 1.0)) * 100.0

    # Local swing pivots (3-bar centered check lagged by 1 for no lookahead)
    swing_high = (df["high"].shift(1) > df["high"].shift(2)) & (df["high"].shift(1) > df["high"])
    swing_low = (df["low"].shift(1) < df["low"].shift(2)) & (df["low"].shift(1) < df["low"])
    resistance = df["high"].shift(1).where(swing_high).ffill().fillna(prev_high_n)
    support = df["low"].shift(1).where(swing_low).ffill().fillna(prev_low_n)

    return {
        "resistance": resistance,
        "support": support,
        "breakout_up": breakout_up.fillna(False),
        "breakdown_down": breakdown_down.fillna(False),
        "higher_high": higher_high.fillna(False),
        "lower_low": lower_low.fillna(False),
        "gap_pct": gap_pct.fillna(0.0),
    }
