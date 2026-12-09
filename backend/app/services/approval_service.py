"""User-Approved Strategy Execution Mode (Off / Approve Each Trade / Auto) & Approval Queue."""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal

from sqlalchemy import select

from app.broker.base import (
    BrokerError,
    BrokerValidationError,
    OrderRequestDTO,
    ProtectiveSpec,
)
from app.models.database import get_session_factory
from app.models.tables import AuditLog, StrategySignal
from app.services.alert_service import AlertService
from app.services.auth_service import AuthService
from app.services.event_bus import EventBus
from app.services.marketdata_service import MarketDataService
from app.services.order_manager import OrderManager, validate_order_quantity
from app.services.protective_orders import compute_sl_prices, compute_target_price

logger = logging.getLogger(__name__)

ExecutionPlacementMode = Literal["OFF", "APPROVE", "AUTO"]


def _now_ms() -> int:
    return int(time.time() * 1000)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class PendingTradeApproval:
    """Signal queued for explicit user confirmation, modification, or rejection."""

    approval_id: str
    signal_id: str
    strategy_id: int
    strategy_name: str
    symbol: str
    exchange_segment: Literal["NSE", "NFO", "BSE", "BFO"]
    instrument_id: int
    txn_type: Literal["B", "S"]
    order_type: Literal["MKT", "LMT", "SL-LMT", "SL-MKT"]
    product: Literal["C", "I", "M", "F"]
    lots: int
    lot_size: int
    qty: int
    entry_price: float
    sl_trigger_price: float
    target_price: float
    risk_inr: float
    risk_reward: float | None
    margin_required: float
    available_margin: float
    execution_mode: str  # PAPER | LIVE
    reasons: list[str]
    created_at_ms: int
    expires_at_ms: int
    created_at: str
    expires_at: str
    status: Literal["PENDING", "APPROVED", "REJECTED", "EXPIRED"] = "PENDING"
    sl_order_type: Literal["SL-MKT", "SL-LMT"] = "SL-MKT"
    sl_pct: float = 0.0
    target_pct: float = 0.0
    trailing_sl_pct: float = 0.0
    trailing_sl_pts: float = 0.0
    leg_group: str | None = None
    ai_opinion: str | None = None
    ai_opinion_reason: str | None = None
    ai_confidence: int | None = None
    ai_suggestion_id: str | None = None
    resolution_reason: str | None = None
    resolved_at: str | None = None
    order_ids: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["remaining_seconds"] = max(0, int((self.expires_at_ms - _now_ms()) / 1000))
        return d


class ApprovalService:
    """Manages placement mode (OFF / APPROVE / AUTO) and interactive signal confirmation cards."""

    def __init__(
        self,
        *,
        order_manager: OrderManager,
        auth_service: AuthService,
        marketdata_service: MarketDataService,
        risk_engine: Any,
        alert_service: AlertService,
        bus: EventBus,
        default_mode: ExecutionPlacementMode = "APPROVE",
        default_ttl_seconds: int = 60,
        price_drift_warn_pct: float = 1.0,
        price_drift_block_pct: float = 2.5,
    ) -> None:
        self._om = order_manager
        self._auth = auth_service
        self._md = marketdata_service
        self._risk = risk_engine
        self._alerts = alert_service
        self._bus = bus

        self._placement_mode: ExecutionPlacementMode = default_mode
        self._auto_explicitly_enabled: bool = False
        self._signal_ttl_seconds: int = max(10, int(default_ttl_seconds))
        self._price_drift_warn_pct: float = float(price_drift_warn_pct)
        self._price_drift_block_pct: float = float(price_drift_block_pct)
        self._sound_enabled: bool = True

        self._approvals: dict[str, PendingTradeApproval] = {}
        self._lock = asyncio.Lock()
        self._on_approved_leg_cb: Any = None

    def attach_callbacks(self, *, on_approved_leg: Any = None, risk_engine: Any = None) -> None:
        if on_approved_leg is not None:
            self._on_approved_leg_cb = on_approved_leg
        if risk_engine is not None:
            self._risk = risk_engine

    @property
    def placement_mode(self) -> ExecutionPlacementMode:
        return self._placement_mode

    def get_config(self) -> dict[str, Any]:
        return {
            "placement_mode": self._placement_mode,
            "auto_explicitly_enabled": self._auto_explicitly_enabled,
            "signal_ttl_seconds": self._signal_ttl_seconds,
            "price_drift_warn_pct": self._price_drift_warn_pct,
            "price_drift_block_pct": self._price_drift_block_pct,
            "sound_enabled": self._sound_enabled,
        }

    def set_config(
        self,
        *,
        placement_mode: ExecutionPlacementMode | None = None,
        confirm_auto: bool = False,
        signal_ttl_seconds: int | None = None,
        price_drift_warn_pct: float | None = None,
        price_drift_block_pct: float | None = None,
        sound_enabled: bool | None = None,
    ) -> dict[str, Any]:
        if placement_mode is not None:
            if placement_mode == "AUTO" and not confirm_auto and not self._auto_explicitly_enabled:
                raise BrokerValidationError(
                    "AUTO execution is disabled by default and requires explicit confirmation.",
                    status=400,
                    code="AUTO_MODE_CONFIRM_REQUIRED",
                )
            if placement_mode == "AUTO":
                self._auto_explicitly_enabled = True
            elif placement_mode != "AUTO" and confirm_auto is False:
                # Re-lock explicit auto flag when user switches back away from AUTO
                self._auto_explicitly_enabled = False
            self._placement_mode = placement_mode
            self._bus.emit_log("WARNING" if placement_mode == "AUTO" else "INFO", "EXECUTION_MODE", f"Strategy placement mode -> {placement_mode}")
            self._bus.publish("execution_mode", self.get_config())

        if signal_ttl_seconds is not None:
            self._signal_ttl_seconds = max(10, min(600, int(signal_ttl_seconds)))
        if price_drift_warn_pct is not None:
            self._price_drift_warn_pct = max(0.05, float(price_drift_warn_pct))
        if price_drift_block_pct is not None:
            self._price_drift_block_pct = max(0.1, float(price_drift_block_pct))
        if sound_enabled is not None:
            self._sound_enabled = bool(sound_enabled)
        return self.get_config()

    async def expire_stale_approvals(self) -> list[dict[str, Any]]:
        """Expire any PENDING approval past expires_at_ms and record audit trail."""
        now_ms = _now_ms()
        expired_items: list[PendingTradeApproval] = []
        async with self._lock:
            for item in self._approvals.values():
                if item.status == "PENDING" and now_ms >= item.expires_at_ms:
                    item.status = "EXPIRED"
                    item.resolution_reason = f"Signal countdown ({self._signal_ttl_seconds}s) expired before approval."
                    item.resolved_at = _now_iso()
                    expired_items.append(item)

        for item in expired_items:
            await self._update_signal_status(item.signal_id, "EXPIRED", [])
            await self._audit(
                "WARNING",
                "SIGNAL_EXPIRED",
                f"[{item.strategy_name}] Signal {item.signal_id} expired ({item.txn_type} {item.qty} {item.symbol} @ ₹{item.entry_price:.2f})",
                {"approval_id": item.approval_id, "signal_id": item.signal_id, "resolved_at": item.resolved_at},
            )
            self._bus.publish("approval_updated", item.to_dict())
        return [i.to_dict() for i in expired_items]

    async def list_approvals(self, *, include_resolved: bool = True) -> list[dict[str, Any]]:
        await self.expire_stale_approvals()
        items = sorted(self._approvals.values(), key=lambda x: x.created_at_ms, reverse=True)
        if not include_resolved:
            items = [i for i in items if i.status == "PENDING"]
        return [i.to_dict() for i in items[:100]]

    def _compute_metrics(
        self,
        *,
        txn_type: Literal["B", "S"],
        qty: int,
        entry_price: float,
        sl_trigger: float,
        target_price: float,
    ) -> tuple[float, float | None]:
        risk_inr = round(abs(entry_price - sl_trigger) * qty, 2) if sl_trigger > 0 and entry_price > 0 else 0.0
        if risk_inr > 0 and target_price > 0:
            reward_per_unit = (target_price - entry_price) if txn_type == "B" else (entry_price - target_price)
            rr = round(max(0.0, reward_per_unit * qty) / risk_inr, 2)
        else:
            rr = None
        return risk_inr, rr

    async def queue_signal_for_approval(
        self,
        *,
        signal_id: str,
        strategy_id: int,
        strategy_name: str,
        req: OrderRequestDTO,
        reference_ltp: float,
        reasons: list[str],
        protective_spec: ProtectiveSpec,
        strategy_pnl: float = 0.0,
        open_legs_map: dict[str, int] | None = None,
        leg_group: str | None = None,
        ai_opinion: str | None = None,
        ai_opinion_reason: str | None = None,
        ai_confidence: int | None = None,
        ai_suggestion_id: str | None = None,
    ) -> dict[str, Any]:
        """Run pre-card Risk Engine checks and enqueue confirmation card with countdown + Telegram alert."""
        iid, _, lot_size, _, tick_sz = await self._om._resolve_instrument_full(
            req.exchange_segment, req.symbol
        )
        ok_qty, qty_err = validate_order_quantity(
            req.qty, lot_size, is_fno=req.exchange_segment in ("NFO", "BFO"), symbol=req.symbol
        )
        if not ok_qty:
            raise BrokerValidationError(qty_err or f"Invalid qty {req.qty} for {req.symbol}")

        tick = self._md.get_latest_tick(iid) if iid > 0 else None
        entry_px = round(
            float(req.price if req.price > 0 else (tick.last_trade_price if tick and tick.last_trade_price > 0 else reference_ltp)),
            2,
        )
        if entry_px <= 0:
            entry_px = max(tick_sz, reference_ltp or 100.0)

        # Pre-card Risk Engine check BEFORE surfacing to user!
        await self._validate_risk_for_signal(
            req=req,
            iid=iid,
            ltp=entry_px,
            strategy_id=strategy_id,
            strategy_pnl=strategy_pnl,
            open_legs_map=open_legs_map,
        )

        # Compute SL, Target, Risk (Rs), R:R and Margin required
        sl_trig, _ = compute_sl_prices(
            entry_side=req.txn_type,
            entry_price=entry_px,
            current_ltp=entry_px,
            tick_size=tick_sz,
            sl_order_type=protective_spec.sl_order_type,
            sl_trigger_price=protective_spec.sl_trigger_price,
            sl_limit_price=protective_spec.sl_limit_price,
            sl_pct=protective_spec.sl_pct,
            sl_pts=protective_spec.sl_pts,
            sl_limit_buffer_pct=protective_spec.sl_limit_buffer_pct,
            default_sl_pct=protective_spec.default_live_sl_pct,
        )
        tgt_px = compute_target_price(
            entry_side=req.txn_type,
            entry_price=entry_px,
            tick_size=tick_sz,
            target_price=protective_spec.target_price,
            target_pct=protective_spec.target_pct,
            target_pts=protective_spec.target_pts,
        )
        risk_inr, rr = self._compute_metrics(
            txn_type=req.txn_type,
            qty=req.qty,
            entry_price=entry_px,
            sl_trigger=sl_trig,
            target_price=tgt_px,
        )

        margin_req = 0.0
        avail_margin = 0.0
        try:
            mq = await self._om.quote_order_margin(req)
            margin_req = round(mq.total_required or mq.required_margin, 2)
            avail_margin = round(mq.available_margin, 2)
        except BrokerError:
            pass

        created_ms = _now_ms()
        expires_ms = created_ms + (self._signal_ttl_seconds * 1000)
        lots = max(1, req.qty // max(1, lot_size))
        approval = PendingTradeApproval(
            approval_id=f"APR-{uuid.uuid4().hex[:10].upper()}",
            signal_id=signal_id,
            strategy_id=strategy_id,
            strategy_name=strategy_name,
            symbol=req.symbol,
            exchange_segment=req.exchange_segment,
            instrument_id=iid,
            txn_type=req.txn_type,
            order_type=req.order_type,
            product=req.product,
            lots=lots,
            lot_size=max(1, lot_size),
            qty=req.qty,
            entry_price=entry_px,
            sl_trigger_price=sl_trig,
            target_price=tgt_px,
            risk_inr=risk_inr,
            risk_reward=rr,
            margin_required=margin_req,
            available_margin=avail_margin,
            execution_mode=self._auth.execution_mode,
            reasons=reasons or ["strategy_signal"],
            created_at_ms=created_ms,
            expires_at_ms=expires_ms,
            created_at=datetime.fromtimestamp(created_ms / 1000.0, tz=timezone.utc).isoformat(),
            expires_at=datetime.fromtimestamp(expires_ms / 1000.0, tz=timezone.utc).isoformat(),
            sl_order_type=protective_spec.sl_order_type,
            sl_pct=protective_spec.sl_pct,
            target_pct=protective_spec.target_pct,
            trailing_sl_pct=protective_spec.trailing_sl_pct,
            trailing_sl_pts=protective_spec.trailing_sl_pts,
            leg_group=leg_group,
            ai_opinion=ai_opinion,
            ai_opinion_reason=ai_opinion_reason,
            ai_confidence=ai_confidence,
            ai_suggestion_id=ai_suggestion_id,
        )
        async with self._lock:
            self._approvals[approval.approval_id] = approval

        await self._record_signal_row(
            signal_id=signal_id,
            strategy_id=strategy_id,
            symbol=req.symbol,
            txn_type=req.txn_type,
            qty=req.qty,
            price=entry_px,
            reason=" | ".join(reasons),
            status="PENDING_APPROVAL",
            order_ids=[],
        )
        await self._audit(
            "INFO",
            "SIGNAL_PENDING",
            f"[{strategy_name}] Awaiting approval ({self._signal_ttl_seconds}s): {req.txn_type} {req.qty} {req.symbol} @ ₹{entry_px:.2f} | SL ₹{sl_trig:.2f} | Risk ₹{risk_inr:,.2f}",
            approval.to_dict(),
        )
        self._bus.publish("pending_approval", approval.to_dict())
        await self._alerts.send_alert(
            "SIGNAL_APPROVAL_NEEDED",
            f"[{self._auth.execution_mode}] {strategy_name}: {req.txn_type} {req.qty} {req.symbol} @ ₹{entry_px:.2f} (SL ₹{sl_trig:.2f}, Target ₹{tgt_px:.2f}, Risk ₹{risk_inr:,.0f}). Reasons: {', '.join(reasons)}",
        )
        return approval.to_dict()

    async def _validate_risk_for_signal(
        self,
        *,
        req: OrderRequestDTO,
        iid: int,
        ltp: float,
        strategy_id: int,
        strategy_pnl: float,
        open_legs_map: dict[str, int] | None,
    ) -> None:
        if self._risk is None:
            return
        positions = self._om._paper.get_positions() if self._auth.execution_mode == "PAPER" else []
        day_pnl = sum(p.realised_pnl + p.unrealised_pnl for p in positions)
        open_cnt = sum(1 for p in positions if p.net_qty != 0)
        cur_qty = next((p.net_qty for p in positions if p.symbol == req.symbol), 0)
        if cur_qty == 0 and open_legs_map:
            cur_qty = open_legs_map.get(req.symbol, 0)

        fresh, _, feed_reason = await self._md.ensure_fresh_quote(iid) if isinstance(self._md, MarketDataService) else (None, None, None)
        self._risk.validate_order(
            req,
            ltp=ltp,
            strategy_id=strategy_id,
            strategy_pnl=strategy_pnl,
            day_pnl=day_pnl,
            open_positions_count=open_cnt,
            current_symbol_qty=cur_qty,
            is_exit=False,
            instrument_id=iid,
            instrument_tick_fresh=fresh,
            feed_reason=feed_reason,
        )

    async def approve_signal(
        self,
        approval_id: str,
        *,
        qty: int | None = None,
        sl_trigger_price: float | None = None,
        target_price: float | None = None,
        confirm_price_drift: bool = False,
        latest_ltp_override: float | None = None,
    ) -> dict[str, Any]:
        """Re-check expiry, price drift & Risk Engine at approval time, then place order + broker SL."""
        await self.expire_stale_approvals()
        async with self._lock:
            item = self._approvals.get(approval_id)
            if item is None:
                raise BrokerValidationError(f"Approval {approval_id} not found.", status=404, code="APPROVAL_NOT_FOUND")
            if item.status == "EXPIRED":
                raise BrokerValidationError("Signal has expired before approval.", status=409, code="SIGNAL_EXPIRED")
            if item.status != "PENDING":
                raise BrokerValidationError(f"Signal already resolved ({item.status}).", status=409, code="ALREADY_RESOLVED")

        # Apply any user edits cleanly before re-validating
        eff_qty = int(qty) if qty is not None else item.qty
        ok_qty, qty_err = validate_order_quantity(
            eff_qty, item.lot_size, is_fno=item.exchange_segment in ("NFO", "BFO"), symbol=item.symbol
        )
        if not ok_qty:
            raise BrokerValidationError(qty_err or f"Invalid qty {eff_qty}", status=400, code="INVALID_QTY")

        eff_sl = float(sl_trigger_price) if sl_trigger_price is not None and sl_trigger_price > 0 else item.sl_trigger_price
        eff_target = float(target_price) if target_price is not None and target_price >= 0 else item.target_price

        # Resolve latest market price to detect drift since signal emission
        latest_px = item.entry_price
        if latest_ltp_override is not None and latest_ltp_override > 0:
            latest_px = float(latest_ltp_override)
        elif item.instrument_id > 0:
            tick = self._md.get_latest_tick(item.instrument_id)
            if tick and tick.last_trade_price > 0:
                latest_px = tick.last_trade_price

        if item.entry_price > 0 and latest_px > 0:
            drift_pct = abs(latest_px - item.entry_price) / item.entry_price * 100.0
            if drift_pct >= self._price_drift_block_pct:
                msg = (
                    f"Price moved {drift_pct:.2f}% from signal price ₹{item.entry_price:.2f} "
                    f"to ₹{latest_px:.2f} (exceeds max {self._price_drift_block_pct:.2f}% drift)."
                )
                await self._audit(
                    "WARNING",
                    "SIGNAL_PRICE_DRIFT_BLOCKED",
                    f"[{item.strategy_name}] {item.approval_id} blocked: {msg}",
                    {"approval_id": item.approval_id, "signal_price": item.entry_price, "latest_price": latest_px, "drift_pct": round(drift_pct, 3)},
                )
                raise BrokerValidationError(msg, status=400, code="PRICE_DRIFT_BLOCKED")
            if drift_pct >= self._price_drift_warn_pct and not confirm_price_drift:
                msg = (
                    f"Price drifted {drift_pct:.2f}% since signal (₹{item.entry_price:.2f} -> ₹{latest_px:.2f}). "
                    "Re-confirm to execute at current price."
                )
                raise BrokerValidationError(msg, status=409, code="PRICE_DRIFT_CONFIRM_REQUIRED")

        req = OrderRequestDTO(
            exchange_segment=item.exchange_segment,
            symbol=item.symbol,
            txn_type=item.txn_type,
            qty=eff_qty,
            order_type=item.order_type,
            product=item.product,
            validity="DAY",
            price=latest_px if item.order_type in ("LMT", "SL-LMT") else 0.0,
        )

        # Re-run Risk Engine with latest price & edited qty!
        await self._validate_risk_for_signal(
            req=req,
            iid=item.instrument_id,
            ltp=latest_px,
            strategy_id=item.strategy_id,
            strategy_pnl=0.0,
            open_legs_map=None,
        )

        spec = ProtectiveSpec(
            enabled=True,
            sl_order_type=item.sl_order_type,
            sl_trigger_price=eff_sl,
            sl_pct=item.sl_pct if eff_sl <= 0 else 0.0,
            target_price=eff_target,
            target_pct=item.target_pct if eff_target <= 0 else 0.0,
            trailing_sl_pct=item.trailing_sl_pct,
            trailing_sl_pts=item.trailing_sl_pts,
        )
        order_ids = await self._om.place_order(
            req,
            signal_id=item.signal_id,
            strategy_id=item.strategy_id,
            reference_ltp=latest_px,
            is_exit=False,
            protective=spec,
        )

        async with self._lock:
            item.qty = eff_qty
            item.lots = max(1, eff_qty // max(1, item.lot_size))
            item.entry_price = latest_px
            item.sl_trigger_price = eff_sl
            item.target_price = eff_target
            item.risk_inr, item.risk_reward = self._compute_metrics(
                txn_type=item.txn_type,
                qty=eff_qty,
                entry_price=latest_px,
                sl_trigger=eff_sl,
                target_price=eff_target,
            )
            item.status = "APPROVED"
            item.resolution_reason = "Approved by operator"
            item.resolved_at = _now_iso()
            item.order_ids = order_ids

        if self._on_approved_leg_cb is not None:
            try:
                await self._on_approved_leg_cb(item, order_ids)
            except Exception as exc:
                logger.warning("Approved leg callback failed: %s", exc)

        await self._update_signal_status(item.signal_id, "EXECUTED", order_ids)
        await self._audit(
            "INFO",
            "SIGNAL_APPROVED",
            f"[{item.strategy_name}] Approved {item.txn_type} {eff_qty} {item.symbol} @ ₹{latest_px:.2f} -> {order_ids}",
            {"approval_id": item.approval_id, "signal_id": item.signal_id, "order_ids": order_ids, "resolved_at": item.resolved_at},
        )
        self._bus.publish("approval_updated", item.to_dict())
        return {"ok": True, "approval": item.to_dict(), "order_ids": order_ids}

    async def reject_signal(self, approval_id: str, reason: str = "Rejected by operator") -> dict[str, Any]:
        """Reject a pending approval and record timestamped audit entry."""
        await self.expire_stale_approvals()
        async with self._lock:
            item = self._approvals.get(approval_id)
            if item is None:
                raise BrokerValidationError(f"Approval {approval_id} not found.", status=404, code="APPROVAL_NOT_FOUND")
            if item.status != "PENDING":
                raise BrokerValidationError(f"Signal already resolved ({item.status}).", status=409, code="ALREADY_RESOLVED")
            item.status = "REJECTED"
            item.resolution_reason = reason
            item.resolved_at = _now_iso()

        await self._update_signal_status(item.signal_id, "REJECTED", [])
        await self._audit(
            "WARNING",
            "SIGNAL_REJECTED",
            f"[{item.strategy_name}] Rejected {item.txn_type} {item.qty} {item.symbol} ({reason})",
            {"approval_id": item.approval_id, "signal_id": item.signal_id, "reason": reason, "resolved_at": item.resolved_at},
        )
        self._bus.publish("approval_updated", item.to_dict())
        return {"ok": True, "approval": item.to_dict()}

    async def record_blocked_off_mode(
        self, *, signal_id: str, strategy_id: int, strategy_name: str, symbol: str, txn_type: str, qty: int, price: float, reason: str
    ) -> None:
        await self._record_signal_row(
            signal_id=signal_id,
            strategy_id=strategy_id,
            symbol=symbol,
            txn_type=txn_type,
            qty=qty,
            price=price,
            reason=reason,
            status="BLOCKED_OFF",
            order_ids=[],
        )
        await self._audit(
            "INFO",
            "SIGNAL_OFF",
            f"[{strategy_name}] Signal suppressed (execution mode OFF): {txn_type} {qty} {symbol}",
            {"signal_id": signal_id, "symbol": symbol},
        )

    async def record_blocked_ai_disagree(
        self, *, signal_id: str, strategy_id: int, strategy_name: str, symbol: str, txn_type: str, qty: int, price: float, reason: str, ai_reason: str
    ) -> None:
        await self._record_signal_row(
            signal_id=signal_id,
            strategy_id=strategy_id,
            symbol=symbol,
            txn_type=txn_type,
            qty=qty,
            price=price,
            reason=f"{reason} [AI_BLOCKED: {ai_reason}]",
            status="AI_BLOCKED",
            order_ids=[],
        )
        await self._audit(
            "WARNING",
            "SIGNAL_AI_BLOCKED",
            f"[{strategy_name}] Signal blocked by strong AI DISAGREE: {txn_type} {qty} {symbol} ({ai_reason})",
            {"signal_id": signal_id, "symbol": symbol, "ai_reason": ai_reason},
        )

    async def _record_signal_row(
        self,
        *,
        signal_id: str,
        strategy_id: int,
        symbol: str,
        txn_type: str,
        qty: int,
        price: float,
        reason: str,
        status: str,
        order_ids: list[str],
    ) -> None:
        factory = get_session_factory()
        async with factory() as session:
            existing = (
                await session.execute(
                    select(StrategySignal).where(StrategySignal.signal_id == signal_id)
                )
            ).scalar_one_or_none()
            if existing is None:
                session.add(
                    StrategySignal(
                        signal_id=signal_id,
                        strategy_id=strategy_id,
                        symbol=symbol,
                        txn_type=txn_type,
                        qty=qty,
                        price=price,
                        reason=reason,
                        status=status,
                        order_ids_json=json.dumps(order_ids),
                    )
                )
            else:
                existing.status = status
                existing.order_ids_json = json.dumps(order_ids)
            await session.commit()

    async def _update_signal_status(self, signal_id: str, status: str, order_ids: list[str]) -> None:
        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(StrategySignal).where(StrategySignal.signal_id == signal_id)
                )
            ).scalar_one_or_none()
            if row is not None:
                row.status = status
                row.order_ids_json = json.dumps(order_ids)
                await session.commit()

    async def _audit(self, level: str, category: str, message: str, details: dict[str, Any]) -> None:
        self._bus.emit_log(level, category, message, details)
        factory = get_session_factory()
        async with factory() as session:
            session.add(
                AuditLog(
                    level=level,
                    category=category,
                    execution_mode=self._auth.execution_mode,
                    message=message,
                    details_json=json.dumps(details),
                )
            )
            await session.commit()
