"""BaseStrategy interface and execution context exposed to user & template strategies."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

import pandas as pd

from app.broker.base import CandleDTO, OrderDTO, TickDTO
from app.strategy_engine import indicators as ind
from app.strategy_engine.patterns import detect_candlestick_patterns, detect_price_action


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
    """Safe helper API passed to Strategy hooks (indicators, positions, orders)."""

    def __init__(
        self,
        *,
        strategy_id: int,
        strategy_name: str,
        params: dict[str, Any],
        candles_by_symbol: dict[str, pd.DataFrame],
        positions_by_symbol: dict[str, int],
        segment_by_symbol: dict[str, str],
    ) -> None:
        self.strategy_id = strategy_id
        self.strategy_name = strategy_name
        self.params = dict(params)
        self._candles = candles_by_symbol
        self._positions = positions_by_symbol
        self._segments = segment_by_symbol
        self.signals: list[StrategySignalEvent] = []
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
            )
        )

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
