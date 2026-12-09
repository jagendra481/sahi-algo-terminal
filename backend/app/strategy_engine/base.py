"""BaseStrategy interface and execution context exposed to user & template strategies."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

import pandas as pd

from app.broker.base import CandleDTO, OrderDTO, TickDTO
from app.strategy_engine import indicators as ind
from app.strategy_engine.patterns import detect_candlestick_patterns, detect_price_action
from app.strategy_engine.regime import RegimeEvaluation, evaluate_market_regime


@dataclass
class NoTradeDecision:
    """Explicit NO_TRADE state emitted when a strategy or filter blocks trading."""

    symbol: str
    reason: str
    filter_key: str = "strategy_rule"
    regime: str = "SIDEWAYS"
    adx: float = 0.0
    atr_pct: float = 0.0
    details: dict[str, Any] = field(default_factory=dict)


@dataclass
class StrategySignalEvent:
    """Emitted by a strategy hook when requesting an entry, exit, or multi-leg order."""

    symbol: str
    exchange_segment: Literal["NSE", "NFO", "BSE", "BFO"]
    txn_type: Literal["B", "S"]
    qty: int | None = None
    order_type: Literal["MKT", "LMT", "SL-LMT", "SL-MKT"] = "MKT"
    product: Literal["C", "I", "M", "F"] = "I"
    price: float = 0.0
    trigger_price: float | None = None
    reason: str = ""
    is_exit: bool = False
    leg_group: str | None = None


class StrategyContext:
    """Safe helper API passed to Strategy hooks (indicators, positions, options & orders)."""

    def __init__(
        self,
        *,
        strategy_id: int,
        strategy_name: str,
        params: dict[str, Any],
        candles_by_symbol: dict[str, pd.DataFrame],
        positions_by_symbol: dict[str, int],
        segment_by_symbol: dict[str, str],
        option_chains: dict[str, dict[str, Any]] | None = None,
        ltp_by_symbol: dict[str, float] | None = None,
        leg_groups_by_symbol: dict[str, str | None] | None = None,
    ) -> None:
        self.strategy_id = strategy_id
        self.strategy_name = strategy_name
        self.params = dict(params)
        self._candles = candles_by_symbol
        self._positions = positions_by_symbol
        self._segments = segment_by_symbol
        self._option_chains = option_chains or {}
        self._ltp = ltp_by_symbol or {}
        self._leg_groups = leg_groups_by_symbol or {}
        self.signals: list[StrategySignalEvent] = []
        self.no_trade_decisions: list[NoTradeDecision] = []
        self.logs: list[str] = []

    @property
    def indicators(self) -> Any:
        return ind

    def get_candles(self, symbol: str) -> pd.DataFrame:
        return self._candles.get(symbol, pd.DataFrame())

    def detect_patterns(self, symbol: str) -> pd.DataFrame:
        df = self.get_candles(symbol)
        if df.empty:
            return pd.DataFrame()
        return detect_candlestick_patterns(df)

    def detect_price_action(self, symbol: str, lookback: int = 20) -> dict[str, Any]:
        df = self.get_candles(symbol)
        if df.empty:
            return {}
        return detect_price_action(df, lookback=lookback)

    def position(self, symbol: str) -> int:
        return self._positions.get(symbol, 0)

    def buy(
        self,
        symbol: str,
        qty: int | None = None,
        *,
        order_type: Literal["MKT", "LMT", "SL-LMT", "SL-MKT"] = "MKT",
        price: float = 0.0,
        trigger_price: float | None = None,
        product: Literal["C", "I", "M", "F"] | None = None,
        exchange_segment: Literal["NSE", "NFO", "BSE", "BFO"] | None = None,
        reason: str = "strategy_buy",
        leg_group: str | None = None,
    ) -> None:
        seg = exchange_segment or self._segments.get(symbol, "NSE")
        prod = product or ("M" if seg in ("NFO", "BFO") else "I")
        self.signals.append(
            StrategySignalEvent(
                symbol=symbol,
                exchange_segment=seg,  # type: ignore[arg-type]
                txn_type="B",
                qty=qty,
                order_type=order_type,
                product=prod,
                price=price,
                trigger_price=trigger_price,
                reason=reason,
                leg_group=leg_group,
            )
        )

    def sell(
        self,
        symbol: str,
        qty: int | None = None,
        *,
        order_type: Literal["MKT", "LMT", "SL-LMT", "SL-MKT"] = "MKT",
        price: float = 0.0,
        trigger_price: float | None = None,
        product: Literal["C", "I", "M", "F"] | None = None,
        exchange_segment: Literal["NSE", "NFO", "BSE", "BFO"] | None = None,
        reason: str = "strategy_sell",
        leg_group: str | None = None,
    ) -> None:
        seg = exchange_segment or self._segments.get(symbol, "NSE")
        prod = product or ("M" if seg in ("NFO", "BFO") else "I")
        self.signals.append(
            StrategySignalEvent(
                symbol=symbol,
                exchange_segment=seg,  # type: ignore[arg-type]
                txn_type="S",
                qty=qty,
                order_type=order_type,
                product=prod,
                price=price,
                trigger_price=trigger_price,
                reason=reason,
                leg_group=leg_group,
            )
        )

    def exit_position(self, symbol: str, reason: str = "strategy_exit") -> None:
        qty = self.position(symbol)
        if qty == 0:
            return
        seg = self._segments.get(symbol, "NSE")
        prod = "M" if seg in ("NFO", "BFO") else "I"
        self.signals.append(
            StrategySignalEvent(
                symbol=symbol,
                exchange_segment=seg,  # type: ignore[arg-type]
                txn_type="S" if qty > 0 else "B",
                qty=abs(qty),
                order_type="MKT",
                product=prod,
                reason=reason,
                is_exit=True,
                leg_group=self._leg_groups.get(symbol),
            )
        )

    def exit_group(self, leg_group: str, reason: str = "group_exit") -> None:
        """Exit all open legs belonging to a multi-leg group."""
        for sym, qty in list(self._positions.items()):
            if qty != 0 and self._leg_groups.get(sym) == leg_group:
                self.exit_position(sym, reason=reason)

    def no_trade(
        self,
        symbol: str,
        reason: str,
        *,
        filter_key: str = "strategy_rule",
        regime: str = "SIDEWAYS",
        adx: float = 0.0,
        atr_pct: float = 0.0,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Explicitly declare a NO_TRADE decision with a human-readable filter reason."""
        self.no_trade_decisions.append(
            NoTradeDecision(
                symbol=symbol,
                reason=reason,
                filter_key=filter_key,
                regime=regime,
                adx=adx,
                atr_pct=atr_pct,
                details=details or {},
            )
        )

    def check_regime(
        self,
        symbol: str,
        thresholds: dict[str, Any] | None = None,
        *,
        spread_pct: float | None = None,
        dte_days: int | None = None,
        day_pnl: float = 0.0,
    ) -> RegimeEvaluation:
        """Evaluate ADX + ATR + VWAP market regime and operational filters for symbol."""
        df = self.get_candles(symbol)
        merged = {**(self.params.get("regime_filter") or {}), **(thresholds or {})}
        ev = evaluate_market_regime(
            df,
            thresholds=merged,
            spread_pct=spread_pct,
            dte_days=dte_days,
            day_pnl=day_pnl,
        )
        if not ev.allow_trade:
            self.no_trade(
                symbol,
                ev.reason,
                filter_key=ev.failed_filters[0] if ev.failed_filters else "regime_blocked",
                regime=ev.regime,
                adx=ev.adx,
                atr_pct=ev.atr_pct,
                details=ev.to_dict(),
            )
        return ev

    # ------------------------------------------------------------------
    # Options Analytics Helpers exposed to Strategies
    # ------------------------------------------------------------------

    def get_option_chain(
        self, underlying_symbol: str | None = None, expiry: str | None = None
    ) -> dict[str, Any]:
        """Return pre-fetched option chain dictionary for underlying/expiry."""
        if not self._option_chains:
            return {}
        if underlying_symbol:
            u = underlying_symbol.strip().upper()
            if expiry and f"{u}:{expiry}" in self._option_chains:
                return self._option_chains[f"{u}:{expiry}"]
            for k, ch in self._option_chains.items():
                if k.startswith(f"{u}:") or ch.get("underlying_symbol") == u:
                    return ch
        return next(iter(self._option_chains.values()), {})

    def get_atm_strike(
        self, underlying_symbol: str | None = None, expiry: str | None = None
    ) -> float | None:
        ch = self.get_option_chain(underlying_symbol, expiry)
        if not ch:
            return None
        if ch.get("atm_strike") is not None:
            return float(ch["atm_strike"])
        spot = float(ch.get("last_price") or 0.0)
        strikes = [float(r["strike"]) for r in ch.get("strikes", [])]
        if not strikes:
            return None
        return min(strikes, key=lambda x: abs(x - spot)) if spot > 0 else strikes[len(strikes) // 2]

    def _find_chain_leg(
        self,
        *,
        symbol: str | None = None,
        strike: float | None = None,
        option_type: str = "CE",
        underlying_symbol: str | None = None,
        expiry: str | None = None,
    ) -> dict[str, Any] | None:
        ch = self.get_option_chain(underlying_symbol, expiry)
        side_key = "ce" if option_type.upper() == "CE" else "pe"
        for row in ch.get("strikes", []):
            for sk in ("ce", "pe"):
                leg = row.get(sk)
                if not leg:
                    continue
                if symbol and leg.get("symbol") == symbol:
                    return leg
            if strike is not None and float(row["strike"]) == float(strike):
                return row.get(side_key)
        return None

    def get_strike_by_delta(
        self,
        option_type: Literal["CE", "PE"] = "CE",
        target_delta: float = 0.30,
        underlying_symbol: str | None = None,
        expiry: str | None = None,
    ) -> dict[str, Any] | None:
        """Select option contract leg closest to target Delta (signed or absolute)."""
        ch = self.get_option_chain(underlying_symbol, expiry)
        side_key = "ce" if option_type.upper() == "CE" else "pe"
        best_leg: dict[str, Any] | None = None
        best_diff = float("inf")
        want_abs = abs(float(target_delta))
        for row in ch.get("strikes", []):
            leg = row.get(side_key)
            if not leg or not leg.get("greeks") or leg["greeks"].get("delta") is None:
                continue
            d = float(leg["greeks"]["delta"])
            diff = abs(abs(d) - want_abs)
            if diff < best_diff:
                best_diff = diff
                best_leg = {**leg, "strike": row["strike"], "option_type": option_type.upper()}
        return best_leg

    def get_strike_by_premium(
        self,
        option_type: Literal["CE", "PE"] = "CE",
        target_premium: float = 100.0,
        underlying_symbol: str | None = None,
        expiry: str | None = None,
    ) -> dict[str, Any] | None:
        """Select option contract leg whose LTP is closest to target_premium (INR)."""
        ch = self.get_option_chain(underlying_symbol, expiry)
        side_key = "ce" if option_type.upper() == "CE" else "pe"
        best_leg: dict[str, Any] | None = None
        best_diff = float("inf")
        for row in ch.get("strikes", []):
            leg = row.get(side_key)
            if not leg or float(leg.get("last_trade_price") or 0.0) <= 0:
                continue
            diff = abs(float(leg["last_trade_price"]) - float(target_premium))
            if diff < best_diff:
                best_diff = diff
                best_leg = {**leg, "strike": row["strike"], "option_type": option_type.upper()}
        return best_leg

    def select_strike(
        self,
        *,
        mode: Literal["ATM", "OFFSET", "DELTA", "PREMIUM"] = "ATM",
        option_type: Literal["CE", "PE"] = "CE",
        strike_offset: int = 0,
        target_delta: float = 0.25,
        target_premium: float = 100.0,
        underlying_symbol: str | None = None,
        expiry: str | None = None,
    ) -> dict[str, Any] | None:
        """Unified strike selection by ATM, ATM +/- N steps, Delta, or Premium."""
        if mode == "DELTA":
            return self.get_strike_by_delta(option_type, target_delta, underlying_symbol, expiry)
        if mode == "PREMIUM":
            return self.get_strike_by_premium(option_type, target_premium, underlying_symbol, expiry)
        ch = self.get_option_chain(underlying_symbol, expiry)
        rows = ch.get("strikes", [])
        if not rows:
            return None
        atm = self.get_atm_strike(underlying_symbol, expiry) or rows[len(rows) // 2]["strike"]
        atm_idx = min(range(len(rows)), key=lambda i: abs(float(rows[i]["strike"]) - float(atm)))
        idx = max(0, min(len(rows) - 1, atm_idx + int(strike_offset)))
        row = rows[idx]
        side_key = "ce" if option_type.upper() == "CE" else "pe"
        leg = row.get(side_key)
        if not leg:
            return None
        return {**leg, "strike": row["strike"], "option_type": option_type.upper()}

    def get_ltp(self, symbol: str) -> float:
        if symbol in self._ltp:
            return float(self._ltp[symbol])
        leg = self._find_chain_leg(symbol=symbol)
        if leg and leg.get("last_trade_price"):
            return float(leg["last_trade_price"])
        df = self._candles.get(symbol)
        if df is not None and not df.empty:
            return float(df["close"].iloc[-1])
        return 0.0

    def get_iv(
        self,
        symbol: str | None = None,
        *,
        strike: float | None = None,
        option_type: str = "CE",
        underlying_symbol: str | None = None,
        expiry: str | None = None,
    ) -> float | None:
        leg = self._find_chain_leg(
            symbol=symbol,
            strike=strike,
            option_type=option_type,
            underlying_symbol=underlying_symbol,
            expiry=expiry,
        )
        return leg.get("implied_volatility") if leg else None

    def get_oi(
        self,
        symbol: str | None = None,
        *,
        strike: float | None = None,
        option_type: str = "CE",
        underlying_symbol: str | None = None,
        expiry: str | None = None,
    ) -> int | None:
        leg = self._find_chain_leg(
            symbol=symbol,
            strike=strike,
            option_type=option_type,
            underlying_symbol=underlying_symbol,
            expiry=expiry,
        )
        return int(leg["open_interest"]) if leg and leg.get("open_interest") is not None else None

    def get_straddle_premium(
        self,
        strike: float | None = None,
        underlying_symbol: str | None = None,
        expiry: str | None = None,
    ) -> float:
        target = strike if strike is not None else self.get_atm_strike(underlying_symbol, expiry)
        if target is None:
            return 0.0
        ce = self._find_chain_leg(strike=target, option_type="CE", underlying_symbol=underlying_symbol, expiry=expiry)
        pe = self._find_chain_leg(strike=target, option_type="PE", underlying_symbol=underlying_symbol, expiry=expiry)
        return round(
            float((ce or {}).get("last_trade_price") or 0.0) + float((pe or {}).get("last_trade_price") or 0.0),
            2,
        )

    def get_spot_candles(self, underlying_symbol: str | None = None) -> pd.DataFrame:
        if underlying_symbol and underlying_symbol in self._candles:
            return self._candles[underlying_symbol]
        for sym, df in self._candles.items():
            if self._segments.get(sym) in ("NSE", "BSE"):
                return df
        return next(iter(self._candles.values()), pd.DataFrame())

    def get_future_candles(self, underlying_symbol: str | None = None) -> pd.DataFrame:
        for sym, df in self._candles.items():
            if "FUT" in sym.upper() and (not underlying_symbol or sym.upper().startswith(underlying_symbol.upper())):
                return df
        return pd.DataFrame()

    def log(self, message: str) -> None:
        self.logs.append(str(message))


class BaseStrategy:
    """Clean Strategy base class for custom Python strategies and templates."""

    def on_init(self, ctx: StrategyContext) -> None:
        """Called once when strategy starts."""

    def on_tick(self, ctx: StrategyContext, symbol: str, tick: TickDTO) -> None:
        """Called on every incoming tick for subscribed symbols."""

    def on_candle(self, ctx: StrategyContext, symbol: str, candle: CandleDTO) -> None:
        """Called when a bar updates or closes on the strategy timeframe."""

    def on_order_update(self, ctx: StrategyContext, order: OrderDTO) -> None:
        """Called on order lifecycle updates."""
