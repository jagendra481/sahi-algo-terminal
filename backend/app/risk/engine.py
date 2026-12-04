"""Backend-enforced Risk Management Engine & Global Kill Switch."""

from __future__ import annotations

import logging
import time
from collections import deque
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from app.broker.base import BrokerError, OrderRequestDTO
from app.config import Settings
from app.services.auth_service import AuthService
from app.services.event_bus import EventBus
from app.services.marketdata_service import MarketDataService

logger = logging.getLogger(__name__)
IST = ZoneInfo("Asia/Kolkata")


class RiskRejectedError(BrokerError):
    """Raised when an order violates a backend risk safeguard."""


@dataclass
class RiskLimits:
    max_daily_loss_inr: float = 25_000.0
    max_strategy_loss_inr: float = 10_000.0
    max_position_value_inr: float = 500_000.0
    max_open_positions: int = 10
    max_order_value_inr: float = 250_000.0
    max_orders_per_minute: int = 20
    max_qty_per_order: int = 1800
    fat_finger_pct: float = 5.0
    trading_start_ist: str = "09:15"
    trading_end_ist: str = "15:25"
    auto_squareoff_ist: str = "15:15"
    block_on_stale_feed: bool = True
    enforce_trading_hours_in_paper: bool = False


class RiskEngine:
    """Hard pre-trade & intraday risk safeguards enforced on the backend."""

    def __init__(
        self,
        settings: Settings,
        auth_service: AuthService,
        marketdata_service: MarketDataService,
        bus: EventBus,
    ) -> None:
        self._auth = auth_service
        self._md = marketdata_service
        self._bus = bus
        self._limits = RiskLimits(
            max_daily_loss_inr=settings.max_daily_loss_inr,
            max_strategy_loss_inr=settings.max_strategy_loss_inr,
            max_position_value_inr=settings.max_position_value_inr,
            max_open_positions=settings.max_open_positions,
            max_order_value_inr=settings.max_order_value_inr,
            max_orders_per_minute=settings.max_orders_per_minute,
            max_qty_per_order=settings.max_qty_per_order,
            fat_finger_pct=settings.fat_finger_pct,
            trading_start_ist=settings.trading_start_ist,
            trading_end_ist=settings.trading_end_ist,
            auto_squareoff_ist=settings.auto_squareoff_ist,
        )
        self._kill_switch_active: bool = False
        self._kill_reason: str | None = None
        self._order_timestamps: deque[float] = deque()
        self._rejections: deque[dict[str, Any]] = deque(maxlen=200)
        self._alert_service: Any = None
        self._portfolio_provider: Any = None
        self._strategy_stopper: Any = None

    def attach_callbacks(
        self,
        *,
        alert_service: Any = None,
        portfolio_provider: Any = None,
        strategy_stopper: Any = None,
    ) -> None:
        self._alert_service = alert_service
        self._portfolio_provider = portfolio_provider
        self._strategy_stopper = strategy_stopper

    @property
    def limits(self) -> RiskLimits:
        return self._limits

    def update_limits(self, updates: dict[str, Any]) -> RiskLimits:
        for k, v in updates.items():
            if hasattr(self._limits, k):
                setattr(self._limits, k, v)
        self._bus.emit_log("INFO", "RISK", "Updated backend risk limits.")
        return self._limits

    @property
    def kill_switch_active(self) -> bool:
        return self._kill_switch_active

    def reset_kill_switch(self) -> None:
        self._kill_switch_active = False
        self._kill_reason = None
        self._bus.emit_log("WARNING", "RISK", "Global Kill Switch reset by operator.")

    def _reject(self, rule: str, message: str, details: dict[str, Any] | None = None) -> None:
        evt = {
            "timestamp": datetime.now(IST).isoformat(),
            "rule": rule,
            "message": message,
            "details": details or {},
        }
        self._rejections.appendleft(evt)
        self._bus.emit_log("ERROR", "RISK_REJECT", f"[{rule}] {message}", details)
        raise RiskRejectedError(message, status=403, code=f"RISK_{rule}")

    def validate_order(
        self,
        req: OrderRequestDTO,
        *,
        ltp: float = 0.0,
        strategy_id: int | None = None,
        strategy_pnl: float = 0.0,
        day_pnl: float = 0.0,
        open_positions_count: int = 0,
        current_symbol_qty: int = 0,
        is_exit: bool = False,
        now_ist: datetime | None = None,
        instrument_id: int | None = None,
        instrument_tick_fresh: bool | None = None,
        feed_reason: str | None = None,
    ) -> None:
        """Synchronously enforce all hard backend risk rules before order routing."""
        # 1. Kill switch blocks all non-exit orders
        if self._kill_switch_active and not is_exit:
            self._reject(
                "KILL_SWITCH",
                f"Global Kill Switch is ACTIVE ({self._kill_reason or 'manual'}).",
            )

        # 2. Stale / disconnected feed check on target instrument (allow risk-reducing exits!)
        if self._limits.block_on_stale_feed and not is_exit:
            is_stale = (
                (not instrument_tick_fresh)
                if instrument_tick_fresh is not None
                else bool(self._md.is_feed_stale())
            )
            if is_stale:
                detail_msg = feed_reason
                if not detail_msg and hasattr(self._md, "describe_staleness"):
                    candidate = self._md.describe_staleness(instrument_id)
                    if isinstance(candidate, str):
                        detail_msg = candidate
                self._reject(
                    "STALE_FEED",
                    f"Market data feed stale for {req.symbol} ({detail_msg or 'no fresh tick or REST fallback quote available'}).",
                    {"symbol": req.symbol, "instrument_id": instrument_id, "reason": detail_msg},
                )

        # 3. Trading time window (for REGULAR non-exit orders in LIVE, or if enforced in PAPER)
        now = now_ist or datetime.now(IST)
        enforce_hours = (
            self._auth.execution_mode == "LIVE" or self._limits.enforce_trading_hours_in_paper
        )
        if enforce_hours and req.variant == "REGULAR" and not is_exit:
            hhmm = now.strftime("%H:%M")
            if not (self._limits.trading_start_ist <= hhmm <= self._limits.trading_end_ist):
                self._reject(
                    "TRADING_HOURS",
                    f"Order outside allowed window {self._limits.trading_start_ist}-{self._limits.trading_end_ist} IST (now {hhmm}).",
                )

        # 4. Max Daily Loss
        if not is_exit and day_pnl <= -abs(self._limits.max_daily_loss_inr):
            self._reject(
                "MAX_DAILY_LOSS",
                f"Max daily loss ₹{self._limits.max_daily_loss_inr:,.2f} breached (Day P&L ₹{day_pnl:,.2f}).",
            )

        # 5. Max Loss per Strategy
        if strategy_id is not None and not is_exit and strategy_pnl <= -abs(self._limits.max_strategy_loss_inr):
            self._reject(
                "MAX_STRATEGY_LOSS",
                f"Strategy #{strategy_id} breached max loss ₹{self._limits.max_strategy_loss_inr:,.2f}.",
            )

        # 6. Max Quantity per Order (skip blocking risk-reducing exits; OrderManager slices them)
        if not is_exit and req.qty > self._limits.max_qty_per_order:
            self._reject(
                "MAX_QTY",
                f"Order qty {req.qty} exceeds max_qty_per_order ({self._limits.max_qty_per_order}).",
            )

        # 7. Max Order Value
        ref_px = req.price if req.price > 0 else ltp
        order_val = ref_px * req.qty
        if ref_px > 0 and order_val > self._limits.max_order_value_inr and not is_exit:
            self._reject(
                "MAX_ORDER_VALUE",
                f"Order value ₹{order_val:,.2f} exceeds max_order_value_inr (₹{self._limits.max_order_value_inr:,.2f}).",
            )

        # 8. Max Position Size & Max Open Positions
        if not is_exit:
            projected_qty = abs(current_symbol_qty + (req.qty if req.txn_type == "B" else -req.qty))
            if ref_px > 0 and projected_qty * ref_px > self._limits.max_position_value_inr:
                self._reject(
                    "MAX_POSITION_SIZE",
                    f"Projected position value ₹{projected_qty * ref_px:,.2f} exceeds limit ₹{self._limits.max_position_value_inr:,.2f}.",
                )
            if current_symbol_qty == 0 and open_positions_count >= self._limits.max_open_positions:
                self._reject(
                    "MAX_OPEN_POSITIONS",
                    f"Open positions ({open_positions_count}) reached max_open_positions ({self._limits.max_open_positions}).",
                )

        # 9. Fat-finger price deviation check for entry limit orders (protective SL/Targets vary wider on options)
        if not is_exit and req.order_type in ("LMT", "SL-LMT") and req.price > 0 and ltp > 0:
            dev_pct = abs(req.price - ltp) / ltp * 100.0
            if dev_pct > self._limits.fat_finger_pct:
                self._reject(
                    "FAT_FINGER",
                    f"Limit price ₹{req.price:.2f} deviates {dev_pct:.2f}% from LTP ₹{ltp:.2f} (max {self._limits.fat_finger_pct}%).",
                )

        # 10. Max Orders Per Minute (never rate-limit emergency/protective exit orders)
        t_now = time.monotonic()
        while self._order_timestamps and t_now - self._order_timestamps[0] > 60.0:
            self._order_timestamps.popleft()
        if not is_exit and len(self._order_timestamps) >= self._limits.max_orders_per_minute:
            self._reject(
                "ORDER_RATE",
                f"Exceeded max_orders_per_minute ({self._limits.max_orders_per_minute}).",
            )
        if not is_exit:
            self._order_timestamps.append(t_now)

    async def trigger_kill_switch(
        self,
        *,
        reason: str = "Manual Global Kill Switch",
        square_off_positions: bool = True,
    ) -> dict[str, Any]:
        """Halt all strategies, cancel pending orders, and optionally square off positions."""
        self._kill_switch_active = True
        self._kill_reason = reason
        self._bus.emit_log("ERROR", "KILL_SWITCH", f"GLOBAL KILL SWITCH TRIGGERED: {reason}")

        stopped_strategies: list[int] = []
        if self._strategy_stopper is not None:
            stopped_strategies = await self._strategy_stopper()

        cancelled_orders: list[str] = []
        squared_off: list[str] = []
        if self._portfolio_provider is not None:
            orders = self._portfolio_provider.get_cached_orders()
            for o in orders:
                if o.status in ("Open", "OpenPartial"):
                    try:
                        await self._portfolio_provider._cancel_order_cb(o.order_id)
                        cancelled_orders.append(o.order_id)
                    except Exception:
                        pass
            if square_off_positions:
                positions = await self._portfolio_provider.get_positions()
                for p in positions:
                    if p.net_qty != 0:
                        try:
                            oids = await self._portfolio_provider.square_off_position(
                                exchange_segment=p.exchange_segment,
                                symbol=p.symbol,
                                product=p.product,
                                net_qty=p.net_qty,
                            )
                            squared_off.extend(oids)
                        except Exception as exc:
                            logger.error("Kill switch square-off failed for %s: %s", p.symbol, exc)

        if self._alert_service is not None:
            await self._alert_service.send_alert(
                "KILL_SWITCH",
                f"Global Kill Switch activated: {reason}. Stopped {len(stopped_strategies)} strategies, squared off {len(squared_off)} positions.",
            )

        return {
            "kill_switch_active": True,
            "reason": reason,
            "stopped_strategies": stopped_strategies,
            "cancelled_orders": cancelled_orders,
            "squared_off_orders": squared_off,
        }

    def get_status(self) -> dict[str, Any]:
        return {
            "kill_switch_active": self._kill_switch_active,
            "kill_reason": self._kill_reason,
            "limits": asdict(self._limits),
            "rejections": list(self._rejections),
        }
