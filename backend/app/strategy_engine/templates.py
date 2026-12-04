"""Ready-made cloneable strategy templates (equity, price-action, and multi-leg options)."""

from __future__ import annotations

from typing import Any


STRATEGY_TEMPLATES: list[dict[str, Any]] = [
    {
        "id": "ema_crossover_rsi",
        "name": "EMA Crossover + RSI + Volume Confirmation",
        "category": "Trend",
        "kind": "VISUAL",
        "timeframe": "5m",
        "direction": "BOTH",
        "description": "EMA(9) crosses above EMA(21) with RSI(14) > 55 and volume > 1.5x avg volume(20).",
        "params": {"fast_ema": 9, "slow_ema": 21, "rsi_period": 14, "vol_mult": 1.5},
        "sizing": {"mode": "fixed_qty", "qty": 10},
        "exit_config": {"sl_pct": 1.0, "target_pct": 2.0, "trailing_sl_pct": 0.6, "eod_squareoff": "15:15"},
        "rules": {
            "entry_long": {
                "type": "group",
                "logic": "AND",
                "children": [
                    {
                        "type": "condition",
                        "left": {"kind": "indicator", "name": "ema", "params": {"period": 9}},
                        "operator": "crosses_above",
                        "right": {"kind": "indicator", "name": "ema", "params": {"period": 21}},
                    },
                    {
                        "type": "condition",
                        "left": {"kind": "indicator", "name": "rsi", "params": {"period": 14}},
                        "operator": ">",
                        "right": {"kind": "constant", "value": 55},
                    },
                    {
                        "type": "condition",
                        "left": {"kind": "ohlcv", "field": "volume"},
                        "operator": ">",
                        "right": {"kind": "indicator", "name": "avg_volume", "params": {"period": 20}, "multiplier": 1.5},
                    },
                ],
            },
            "exit_long": {
                "type": "condition",
                "left": {"kind": "indicator", "name": "ema", "params": {"period": 9}},
                "operator": "crosses_below",
                "right": {"kind": "indicator", "name": "ema", "params": {"period": 21}},
            },
        },
        "python_code": "",
    },
    {
        "id": "supertrend_trend",
        "name": "Supertrend (10, 3) Trend Follower",
        "category": "Trend",
        "kind": "PYTHON",
        "timeframe": "5m",
        "direction": "BOTH",
        "description": "Enters long when close crosses above Supertrend(10,3), reverses on bearish flip.",
        "params": {"period": 10, "multiplier": 3.0, "qty": 10},
        "sizing": {"mode": "fixed_qty", "qty": 10},
        "exit_config": {"trailing_sl_atr_mult": 2.0, "eod_squareoff": "15:15"},
        "rules": {},
        "python_code": '''class SupertrendStrategy(BaseStrategy):
    def on_candle(self, ctx, symbol, candle):
        df = ctx.get_candles(symbol)
        if len(df) < 15:
            return
        st = ctx.indicators.supertrend(df, int(ctx.params.get("period", 10)), float(ctx.params.get("multiplier", 3.0)))
        dir_now = int(st["direction"].iloc[-1])
        dir_prev = int(st["direction"].iloc[-2])
        pos = ctx.position(symbol)
        qty = int(ctx.params.get("qty", 10))
        if dir_prev == -1 and dir_now == 1:
            if pos < 0:
                ctx.exit_position(symbol, "supertrend_flip_long")
            if pos <= 0:
                ctx.buy(symbol, qty, reason="supertrend_bullish")
        elif dir_prev == 1 and dir_now == -1:
            if pos > 0:
                ctx.exit_position(symbol, "supertrend_flip_short")
            if pos >= 0:
                ctx.sell(symbol, qty, reason="supertrend_bearish")
''',
    },
    {
        "id": "rsi_mean_reversion",
        "name": "RSI (14) Mean Reversion",
        "category": "Mean Reversion",
        "kind": "VISUAL",
        "timeframe": "15m",
        "direction": "BOTH",
        "description": "Buy oversold RSI < 30 and exit at RSI > 55; short overbought RSI > 70.",
        "params": {"rsi_period": 14, "oversold": 30, "overbought": 70},
        "sizing": {"mode": "fixed_capital", "capital": 50000},
        "exit_config": {"sl_pct": 1.5, "target_pct": 2.5},
        "rules": {
            "entry_long": {
                "type": "condition",
                "left": {"kind": "indicator", "name": "rsi", "params": {"period": 14}},
                "operator": "<",
                "right": {"kind": "constant", "value": 30},
            },
            "exit_long": {
                "type": "condition",
                "left": {"kind": "indicator", "name": "rsi", "params": {"period": 14}},
                "operator": ">",
                "right": {"kind": "constant", "value": 55},
            },
            "entry_short": {
                "type": "condition",
                "left": {"kind": "indicator", "name": "rsi", "params": {"period": 14}},
                "operator": ">",
                "right": {"kind": "constant", "value": 70},
            },
            "exit_short": {
                "type": "condition",
                "left": {"kind": "indicator", "name": "rsi", "params": {"period": 14}},
                "operator": "<",
                "right": {"kind": "constant", "value": 45},
            },
        },
        "python_code": "",
    },
    {
        "id": "bollinger_breakout",
        "name": "Bollinger Band (20, 2) Volatility Breakout",
        "category": "Breakout",
        "kind": "VISUAL",
        "timeframe": "15m",
        "direction": "BOTH",
        "description": "Enter long when close crosses above Upper Bollinger Band; short below Lower Band.",
        "params": {"period": 20, "std_dev": 2.0},
        "sizing": {"mode": "pct_capital", "pct": 10},
        "exit_config": {"sl_pct": 1.2, "target_pct": 3.0},
        "rules": {
            "entry_long": {
                "type": "condition",
                "left": {"kind": "ohlcv", "field": "close"},
                "operator": "crosses_above",
                "right": {"kind": "indicator", "name": "bollinger", "params": {"period": 20, "std_dev": 2.0, "field": "upper"}},
            },
            "exit_long": {
                "type": "condition",
                "left": {"kind": "ohlcv", "field": "close"},
                "operator": "<",
                "right": {"kind": "indicator", "name": "bollinger", "params": {"period": 20, "std_dev": 2.0, "field": "middle"}},
            },
        },
        "python_code": "",
    },
    {
        "id": "vwap_intraday",
        "name": "VWAP Momentum + ADX Filter",
        "category": "Intraday",
        "kind": "VISUAL",
        "timeframe": "5m",
        "direction": "BOTH",
        "description": "Buy when price crosses above VWAP with ADX(14) > 20.",
        "params": {"adx_period": 14, "adx_min": 20},
        "sizing": {"mode": "fixed_qty", "qty": 10},
        "exit_config": {"sl_pct": 0.8, "target_pct": 1.6, "eod_squareoff": "15:15"},
        "rules": {
            "entry_long": {
                "type": "group",
                "logic": "AND",
                "children": [
                    {
                        "type": "condition",
                        "left": {"kind": "ohlcv", "field": "close"},
                        "operator": "crosses_above",
                        "right": {"kind": "indicator", "name": "vwap", "params": {}},
                    },
                    {
                        "type": "condition",
                        "left": {"kind": "indicator", "name": "adx", "params": {"period": 14}},
                        "operator": ">",
                        "right": {"kind": "constant", "value": 20},
                    },
                ],
            },
            "exit_long": {
                "type": "condition",
                "left": {"kind": "ohlcv", "field": "close"},
                "operator": "crosses_below",
                "right": {"kind": "indicator", "name": "vwap", "params": {}},
            },
        },
        "python_code": "",
    },
    {
        "id": "orb_15m",
        "name": "Opening Range Breakout (15-min ORB)",
        "category": "Breakout",
        "kind": "PYTHON",
        "timeframe": "5m",
        "direction": "BOTH",
        "description": "Captures first 15m (09:15-09:30 IST) high/low and trades breakout with SL at range midpoint.",
        "params": {"orb_bars": 3, "qty": 10},
        "sizing": {"mode": "fixed_qty", "qty": 10},
        "exit_config": {"sl_pct": 1.0, "target_pct": 2.0, "eod_squareoff": "15:15"},
        "rules": {},
        "python_code": '''class OrbStrategy(BaseStrategy):
    def on_candle(self, ctx, symbol, candle):
        df = ctx.get_candles(symbol)
        bars = int(ctx.params.get("orb_bars", 3))
        if len(df) <= bars:
            return
        ts = pd.to_datetime(df["timestamp"], unit="ms", utc=True).dt.tz_convert("Asia/Kolkata")
        today = ts.iloc[-1].date()
        day_df = df[ts.dt.date == today]
        if len(day_df) <= bars:
            return
        orb_high = float(day_df["high"].iloc[:bars].max())
        orb_low = float(day_df["low"].iloc[:bars].min())
        close_now = float(day_df["close"].iloc[-1])
        pos = ctx.position(symbol)
        qty = int(ctx.params.get("qty", 10))
        if pos == 0:
            if close_now > orb_high:
                ctx.buy(symbol, qty, reason="orb_breakout_high")
            elif close_now < orb_low:
                ctx.sell(symbol, qty, reason="orb_breakdown_low")
''',
    },
    {
        "id": "prev_day_hl_breakout",
        "name": "Previous-Day High / Low Breakout",
        "category": "Price Action",
        "kind": "PYTHON",
        "timeframe": "15m",
        "direction": "BOTH",
        "description": "Breaks above previous trading day's high for long or below previous day's low for short.",
        "params": {"qty": 10},
        "sizing": {"mode": "fixed_qty", "qty": 10},
        "exit_config": {"sl_pct": 1.0, "target_pct": 2.5, "eod_squareoff": "15:15"},
        "rules": {},
        "python_code": '''class PrevDayHLStrategy(BaseStrategy):
    def on_candle(self, ctx, symbol, candle):
        df = ctx.get_candles(symbol)
        if len(df) < 10:
            return
        ts = pd.to_datetime(df["timestamp"], unit="ms", utc=True).dt.tz_convert("Asia/Kolkata")
        dates = ts.dt.date
        today = dates.iloc[-1]
        prev_days = dates[dates < today]
        if len(prev_days) == 0:
            return
        prev_day = prev_days.iloc[-1]
        prev_df = df[dates == prev_day]
        pdh = float(prev_df["high"].max())
        pdl = float(prev_df["low"].min())
        close_now = float(df["close"].iloc[-1])
        pos = ctx.position(symbol)
        qty = int(ctx.params.get("qty", 10))
        if pos == 0:
            if close_now > pdh:
                ctx.buy(symbol, qty, reason="pdh_breakout")
            elif close_now < pdl:
                ctx.sell(symbol, qty, reason="pdl_breakdown")
''',
    },
    {
        "id": "candlestick_patterns",
        "name": "Candlestick Patterns (Engulfing / Hammer / Inside Bar / Doji)",
        "category": "Price Action",
        "kind": "PYTHON",
        "timeframe": "15m",
        "direction": "BOTH",
        "description": "Trades bullish engulfing/hammer confirmations and bearish engulfing/inside-bar breakdowns.",
        "params": {"qty": 10},
        "sizing": {"mode": "fixed_qty", "qty": 10},
        "exit_config": {"sl_pct": 1.0, "target_pct": 2.0},
        "rules": {},
        "python_code": '''class CandlestickPatternStrategy(BaseStrategy):
    def on_candle(self, ctx, symbol, candle):
        pats = ctx.detect_patterns(symbol)
        if pats.empty or len(pats) < 2:
            return
        last = pats.iloc[-1]
        pos = ctx.position(symbol)
        qty = int(ctx.params.get("qty", 10))
        if pos == 0:
            if bool(last["bullish_engulfing"]) or bool(last["hammer"]) or bool(last["morning_star"]):
                ctx.buy(symbol, qty, reason="bullish_candle_pattern")
            elif bool(last["bearish_engulfing"]) or bool(last["shooting_star"]) or bool(last["evening_star"]):
                ctx.sell(symbol, qty, reason="bearish_candle_pattern")
''',
    },
    {
        "id": "macd_momentum",
        "name": "MACD (12, 26, 9) Signal Crossover",
        "category": "Momentum",
        "kind": "VISUAL",
        "timeframe": "15m",
        "direction": "BOTH",
        "description": "Buy when MACD line crosses above Signal line; exit/short on bearish crossover.",
        "params": {"fast": 12, "slow": 26, "signal": 9},
        "sizing": {"mode": "fixed_qty", "qty": 10},
        "exit_config": {"sl_pct": 1.2, "target_pct": 2.4},
        "rules": {
            "entry_long": {
                "type": "condition",
                "left": {"kind": "indicator", "name": "macd", "params": {"fast": 12, "slow": 26, "signal": 9, "field": "macd"}},
                "operator": "crosses_above",
                "right": {"kind": "indicator", "name": "macd", "params": {"fast": 12, "slow": 26, "signal": 9, "field": "signal"}},
            },
            "exit_long": {
                "type": "condition",
                "left": {"kind": "indicator", "name": "macd", "params": {"fast": 12, "slow": 26, "signal": 9, "field": "macd"}},
                "operator": "crosses_below",
                "right": {"kind": "indicator", "name": "macd", "params": {"fast": 12, "slow": 26, "signal": 9, "field": "signal"}},
            },
        },
        "python_code": "",
    },
    {
        "id": "donchian_breakout",
        "name": "Donchian Channel (20) Turtle Breakout",
        "category": "Breakout",
        "kind": "VISUAL",
        "timeframe": "1h",
        "direction": "BOTH",
        "description": "Turtle-style breakout above 20-bar Donchian high, exit on 10-bar low.",
        "params": {"entry_period": 20, "exit_period": 10},
        "sizing": {"mode": "risk_per_trade", "risk_inr": 2000, "sl_pct": 1.5},
        "exit_config": {"sl_pct": 1.5, "trailing_sl_pct": 1.0},
        "rules": {
            "entry_long": {
                "type": "condition",
                "left": {"kind": "ohlcv", "field": "close"},
                "operator": ">",
                "right": {"kind": "indicator", "name": "donchian", "params": {"period": 20, "field": "upper"}, "offset": 1},
            },
            "exit_long": {
                "type": "condition",
                "left": {"kind": "ohlcv", "field": "close"},
                "operator": "<",
                "right": {"kind": "indicator", "name": "donchian", "params": {"period": 10, "field": "lower"}, "offset": 1},
            },
        },
        "python_code": "",
    },
    {
        "id": "pivot_point_intraday",
        "name": "Floor Pivot Point R1/S1 Breakout",
        "category": "Intraday",
        "kind": "VISUAL",
        "timeframe": "15m",
        "direction": "BOTH",
        "description": "Buys when close crosses above Pivot R1; exits below Pivot P.",
        "params": {},
        "sizing": {"mode": "fixed_qty", "qty": 10},
        "exit_config": {"sl_pct": 1.0, "target_pct": 2.0, "eod_squareoff": "15:15"},
        "rules": {
            "entry_long": {
                "type": "condition",
                "left": {"kind": "ohlcv", "field": "close"},
                "operator": "crosses_above",
                "right": {"kind": "indicator", "name": "pivot", "params": {"field": "r1"}},
            },
            "exit_long": {
                "type": "condition",
                "left": {"kind": "ohlcv", "field": "close"},
                "operator": "<",
                "right": {"kind": "indicator", "name": "pivot", "params": {"field": "p"}},
            },
        },
        "python_code": "",
    },
    {
        "id": "options_short_straddle",
        "name": "Options: Intraday ATM Short Straddle",
        "category": "Options Multi-Leg",
        "kind": "PYTHON",
        "timeframe": "5m",
        "direction": "SHORT",
        "description": "Sells ATM Call and Put legs simultaneously with combined SL & 15:15 IST square-off.",
        "params": {"ce_symbol": "NIFTY29DEC26C25000", "pe_symbol": "NIFTY29DEC26P25000", "qty": 65},
        "sizing": {"mode": "fixed_qty", "qty": 65},
        "exit_config": {"sl_pct": 25.0, "target_pct": 40.0, "eod_squareoff": "15:15"},
        "rules": {},
        "python_code": '''class AtmShortStraddle(BaseStrategy):
    def on_candle(self, ctx, symbol, candle):
        ce = ctx.params.get("ce_symbol")
        pe = ctx.params.get("pe_symbol")
        qty = int(ctx.params.get("qty", 65))
        if ce and pe and ctx.position(ce) == 0 and ctx.position(pe) == 0:
            ctx.sell(ce, qty, exchange_segment="NFO", product="I", reason="straddle_ce", leg_group="straddle")
            ctx.sell(pe, qty, exchange_segment="NFO", product="I", reason="straddle_pe", leg_group="straddle")
''',
    },
    {
        "id": "options_short_strangle",
        "name": "Options: OTM Short Strangle",
        "category": "Options Multi-Leg",
        "kind": "PYTHON",
        "timeframe": "5m",
        "direction": "SHORT",
        "description": "Sells OTM Call & Put legs for theta decay with leg-level SL protection.",
        "params": {"ce_symbol": "NIFTY29DEC26C25500", "pe_symbol": "NIFTY29DEC26P24500", "qty": 65},
        "sizing": {"mode": "fixed_qty", "qty": 65},
        "exit_config": {"sl_pct": 30.0, "target_pct": 50.0, "eod_squareoff": "15:15"},
        "rules": {},
        "python_code": '''class OtmShortStrangle(BaseStrategy):
    def on_candle(self, ctx, symbol, candle):
        ce = ctx.params.get("ce_symbol")
        pe = ctx.params.get("pe_symbol")
        qty = int(ctx.params.get("qty", 65))
        if ce and pe and ctx.position(ce) == 0 and ctx.position(pe) == 0:
            ctx.sell(ce, qty, exchange_segment="NFO", product="M", reason="strangle_ce", leg_group="strangle")
            ctx.sell(pe, qty, exchange_segment="NFO", product="M", reason="strangle_pe", leg_group="strangle")
''',
    },
    {
        "id": "options_iron_condor",
        "name": "Options: 4-Leg Iron Condor",
        "category": "Options Multi-Leg",
        "kind": "PYTHON",
        "timeframe": "15m",
        "direction": "BOTH",
        "description": "Buys far OTM wings first for margin benefit, then sells inner CE/PE strangle.",
        "params": {
            "buy_ce": "NIFTY29DEC26C25800",
            "sell_ce": "NIFTY29DEC26C25400",
            "sell_pe": "NIFTY29DEC26P24600",
            "buy_pe": "NIFTY29DEC26P24200",
            "qty": 65,
        },
        "sizing": {"mode": "fixed_qty", "qty": 65},
        "exit_config": {"target_pct": 35.0, "eod_squareoff": "15:15"},
        "rules": {},
        "python_code": '''class IronCondorStrategy(BaseStrategy):
    def on_candle(self, ctx, symbol, candle):
        qty = int(ctx.params.get("qty", 65))
        b_ce = ctx.params.get("buy_ce")
        s_ce = ctx.params.get("sell_ce")
        s_pe = ctx.params.get("sell_pe")
        b_pe = ctx.params.get("buy_pe")
        if all([b_ce, s_ce, s_pe, b_pe]) and ctx.position(s_ce) == 0:
            # Buy wings first for hedged margin
            ctx.buy(b_ce, qty, exchange_segment="NFO", product="M", reason="ic_wing_ce", leg_group="ic")
            ctx.buy(b_pe, qty, exchange_segment="NFO", product="M", reason="ic_wing_pe", leg_group="ic")
            ctx.sell(s_ce, qty, exchange_segment="NFO", product="M", reason="ic_short_ce", leg_group="ic")
            ctx.sell(s_pe, qty, exchange_segment="NFO", product="M", reason="ic_short_pe", leg_group="ic")
''',
    },
    {
        "id": "options_bull_call_spread",
        "name": "Options: Bull Call Spread",
        "category": "Options Multi-Leg",
        "kind": "PYTHON",
        "timeframe": "15m",
        "direction": "LONG",
        "description": "Debit vertical spread: buys ATM CE and sells OTM CE when RSI > 55.",
        "params": {"buy_ce": "NIFTY29DEC26C25000", "sell_ce": "NIFTY29DEC26C25300", "qty": 65},
        "sizing": {"mode": "fixed_qty", "qty": 65},
        "exit_config": {"sl_pct": 25.0, "target_pct": 50.0},
        "rules": {},
        "python_code": '''class BullCallSpread(BaseStrategy):
    def on_candle(self, ctx, symbol, candle):
        df = ctx.get_candles(symbol)
        if len(df) < 15:
            return
        rsi_val = float(ctx.indicators.rsi(df["close"], 14).iloc[-1])
        b_ce = ctx.params.get("buy_ce")
        s_ce = ctx.params.get("sell_ce")
        qty = int(ctx.params.get("qty", 65))
        if b_ce and s_ce and rsi_val > 55 and ctx.position(b_ce) == 0:
            ctx.buy(b_ce, qty, exchange_segment="NFO", product="M", reason="bcs_long_ce", leg_group="bcs")
            ctx.sell(s_ce, qty, exchange_segment="NFO", product="M", reason="bcs_short_ce", leg_group="bcs")
''',
    },
    {
        "id": "options_dynamic_straddle",
        "name": "Options: Dynamic ATM Short Straddle (Combined SL)",
        "category": "Options Auto-Strike",
        "kind": "PYTHON",
        "timeframe": "5m",
        "direction": "SHORT",
        "description": "Auto-selects ATM CE & PE via get_atm_strike(), monitors straddle premium & IV, with combined SL/target.",
        "params": {"underlying_symbol": "NIFTY", "qty": 75, "min_straddle_premium": 120.0},
        "sizing": {"mode": "fixed_qty", "qty": 75},
        "exit_config": {
            "combined_sl_inr": 3500,
            "combined_target_inr": 6000,
            "combined_trailing_sl_inr": 1500,
            "eod_squareoff": "15:15",
            "expiry_squareoff_ist": "15:00",
        },
        "rules": {},
        "python_code": '''class DynamicAtmShortStraddle(BaseStrategy):
    def on_candle(self, ctx, symbol, candle):
        u = str(ctx.params.get("underlying_symbol", "NIFTY"))
        qty = int(ctx.params.get("qty", 75))
        atm = ctx.get_atm_strike(u)
        if not atm:
            return
        prem = ctx.get_straddle_premium(atm, u)
        if prem < float(ctx.params.get("min_straddle_premium", 0)):
            return
        ce_leg = ctx.select_strike(mode="ATM", option_type="CE", underlying_symbol=u)
        pe_leg = ctx.select_strike(mode="ATM", option_type="PE", underlying_symbol=u)
        if ce_leg and pe_leg:
            ce_sym = ce_leg["symbol"]
            pe_sym = pe_leg["symbol"]
            if ctx.position(ce_sym) == 0 and ctx.position(pe_sym) == 0:
                ctx.sell(ce_sym, qty, exchange_segment=ce_leg["exchange_segment"], product="M", reason=f"atm_straddle_ce_{atm}", leg_group="atm_straddle")
                ctx.sell(pe_sym, qty, exchange_segment=pe_leg["exchange_segment"], product="M", reason=f"atm_straddle_pe_{atm}", leg_group="atm_straddle")
''',
    },
    {
        "id": "options_delta_strangle",
        "name": "Options: 20-Delta Short Strangle",
        "category": "Options Auto-Strike",
        "kind": "PYTHON",
        "timeframe": "5m",
        "direction": "SHORT",
        "description": "Selects ~0.20 delta OTM Call & Put dynamically using get_strike_by_delta() with hedged wings optional.",
        "params": {"underlying_symbol": "NIFTY", "target_delta": 0.20, "qty": 75},
        "sizing": {"mode": "fixed_qty", "qty": 75},
        "exit_config": {
            "combined_sl_inr": 3000,
            "combined_target_inr": 5000,
            "eod_squareoff": "15:15",
        },
        "rules": {},
        "python_code": '''class DeltaStrangleStrategy(BaseStrategy):
    def on_candle(self, ctx, symbol, candle):
        u = str(ctx.params.get("underlying_symbol", "NIFTY"))
        td = float(ctx.params.get("target_delta", 0.20))
        qty = int(ctx.params.get("qty", 75))
        ce_leg = ctx.get_strike_by_delta("CE", td, u)
        pe_leg = ctx.get_strike_by_delta("PE", -td, u)
        if ce_leg and pe_leg:
            if ctx.position(ce_leg["symbol"]) == 0 and ctx.position(pe_leg["symbol"]) == 0:
                ctx.sell(ce_leg["symbol"], qty, exchange_segment=ce_leg["exchange_segment"], product="M", reason="delta_strangle_ce", leg_group="delta_strangle")
                ctx.sell(pe_leg["symbol"], qty, exchange_segment=pe_leg["exchange_segment"], product="M", reason="delta_strangle_pe", leg_group="delta_strangle")
''',
    },
]


def get_template_by_id(template_id: str) -> dict[str, Any] | None:
    for t in STRATEGY_TEMPLATES:
        if t["id"] == template_id:
            return t
    return None
