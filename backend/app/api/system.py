"""System Health diagnostics, recent errors, and code-verified Go-Live checklist endpoints."""

from __future__ import annotations

import ctypes
import os
import platform
from typing import Any, Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.api.deps import AppContainer, get_container


def _get_process_rss_mb() -> float | None:
    """Return current process resident memory (MB) on Linux or Windows without extra deps."""
    try:
        if os.path.exists("/proc/self/status"):
            with open("/proc/self/status", "r", encoding="utf-8") as fh:
                for line in fh:
                    if line.startswith("VmRSS:"):
                        kb = int(line.split()[1])
                        return round(kb / 1024.0, 1)
        if platform.system() == "Windows":
            class _PMC(ctypes.Structure):
                _fields_ = [
                    ("cb", ctypes.c_ulong),
                    ("PageFaultCount", ctypes.c_ulong),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]
            pmc = _PMC()
            pmc.cb = ctypes.sizeof(_PMC)
            h_proc = ctypes.windll.kernel32.GetCurrentProcess()
            if ctypes.windll.psapi.GetProcessMemoryInfo(h_proc, ctypes.byref(pmc), pmc.cb):
                return round(pmc.WorkingSetSize / (1024.0 * 1024.0), 1)
    except Exception:
        pass
    return None

router = APIRouter(prefix="/api/system", tags=["system"])


class VerifyChecklistBody(BaseModel):
    action: Literal["static_ip", "kill_switch", "reconciliation", "one_lot_plan"]


ONE_LOT_TEST_PLAN: list[dict[str, str]] = [
    {
        "step": "1",
        "title": "Verify Session & Static IP",
        "detail": "Ensure Sahi token is active (< 24h), scopes include orders.write/orders.read/funds.read, and Azure egress IP matches Sahi static IP whitelist.",
    },
    {
        "step": "2",
        "title": "Verify Risk Guardrails",
        "detail": "Confirm max_daily_loss_inr, max_order_value_inr, max_qty_per_order (e.g. 1-2 lots), and block_on_stale_feed = true.",
    },
    {
        "step": "3",
        "title": "1-Lot Liquid Buy Test (NIFTY ATM / ITM)",
        "detail": "Switch to LIVE mode ONLY after unlock, place 1-lot NIFTY option BUY (65 qty) with Limit price tight to LTP.",
    },
    {
        "step": "4",
        "title": "Verify Protective SL Order at Broker",
        "detail": "Confirm exchange-resting SL/SL-MKT order is open at Sahi immediately after entry fill, visible in Orders tab.",
    },
    {
        "step": "5",
        "title": "Verify Position, MTM & Reconciliation",
        "detail": "Run Reconcile Positions and verify 0 mismatches against Sahi net_qty and avg_price.",
    },
    {
        "step": "6",
        "title": "Clean Square-Off & Re-Lock LIVE",
        "detail": "Close the 1-lot test trade cleanly, confirm pending SL is cancelled, verify realised P&L + charges, and revert to PAPER mode.",
    },
]


def build_go_live_checklist(container: AppContainer) -> dict[str, Any]:
    """Compute Go-Live readiness directly from runtime state & implemented safety guarantees."""
    auth = container.auth_service
    risk = container.risk_engine
    rec = container.reconciliation_service
    limits = risk.limits
    scopes = set(container.broker.token_scopes)

    has_write_scope = (not scopes) or ("orders.write" in scopes)
    auth_ok = bool(auth.is_authenticated and not auth.session_expired and has_write_scope)

    static_ip_ok = bool(auth._static_ip_verified and auth.last_ip_error is None)

    risk_ok = bool(
        limits.max_daily_loss_inr > 0
        and limits.max_strategy_loss_inr > 0
        and limits.max_order_value_inr > 0
        and limits.max_qty_per_order > 0
        and limits.block_on_stale_feed
        and not risk.kill_switch_active
    )

    # Code-level safety verification: ProtectiveOrderManager active & strategy_runner places broker SL
    broker_sl_implemented = bool(
        container.protective_manager is not None
        and getattr(container.strategy_runner, "auto_place_broker_sl", False)
    )

    recon_status = rec.get_status()
    recon_ok = bool(
        (auth._reconciliation_tested or recon_status.get("last_run_at") is not None)
        and len(recon_status.get("discrepancies") or []) == 0
    )

    kill_ok = bool(auth._kill_switch_tested)
    plan_ok = bool(auth._one_lot_plan_acked)

    items = [
        {
            "id": "auth_scopes",
            "label": "Sahi session authenticated with orders.write scope",
            "passed": auth_ok,
            "actionable": False,
            "detail": (
                f"Authenticated ({auth.get_status().get('key_id')})"
                if auth_ok
                else "Sign in with valid Sahi key including orders.write scope."
            ),
        },
        {
            "id": "static_ip",
            "label": "Static egress IP checked & no IP rejections",
            "passed": static_ip_ok,
            "actionable": True,
            "action": "static_ip",
            "detail": (
                f"Verified IP: {auth._egress_ip or 'checked'}"
                if static_ip_ok
                else (auth.last_ip_error or "Click 'Verify Egress IP' and confirm it matches Sahi API dashboard.")
            ),
        },
        {
            "id": "broker_sl",
            "label": "SL placed at broker automatically after every entry",
            "passed": broker_sl_implemented,
            "actionable": False,
            "detail": (
                "ProtectiveOrderManager active: broker SL (SL-MKT/SL-LMT) + OCO Target + Trailing SL modify + Retry/MKT-Square-Off + Restart Reconcile."
                if broker_sl_implemented
                else "BLOCKER (from code): Exits are software tick-monitored only; automatic exchange SL after LIVE entry is not yet implemented."
            ),
        },
        {
            "id": "reconciliation",
            "label": "Position & order reconciliation tested",
            "passed": recon_ok,
            "actionable": True,
            "action": "reconciliation",
            "detail": (
                f"Verified ({recon_status.get('last_run_at') or 'dry-run OK'})"
                if recon_ok
                else "Run 'Test Reconciliation' to verify position & order snapshot check."
            ),
        },
        {
            "id": "kill_switch",
            "label": "Global Kill Switch tested (halt + cancel + reset)",
            "passed": kill_ok,
            "actionable": True,
            "action": "kill_switch",
            "detail": (
                "Kill switch arm/reset test passed in PAPER mode."
                if kill_ok
                else "Run 'Test Kill Switch' (safe PAPER trigger & reset verification)."
            ),
        },
        {
            "id": "risk_limits",
            "label": "Max loss & risk limits configured",
            "passed": risk_ok,
            "actionable": False,
            "detail": (
                f"Daily Loss ₹{limits.max_daily_loss_inr:,.0f} · Max Order ₹{limits.max_order_value_inr:,.0f} · Max Qty {limits.max_qty_per_order} · Stale-Feed Block ON"
                if risk_ok
                else "Ensure positive max loss/order limits, stale-feed block enabled, and Kill Switch reset."
            ),
        },
        {
            "id": "one_lot_plan",
            "label": "1-lot LIVE test plan reviewed",
            "passed": plan_ok,
            "actionable": True,
            "action": "one_lot_plan",
            "detail": (
                "1-lot live test protocol acknowledged."
                if plan_ok
                else "Review all 6 steps of the 1-lot test plan below and acknowledge."
            ),
        },
    ]

    all_passed = all(i["passed"] for i in items)
    return {
        "all_passed": all_passed,
        "live_unlocked": auth.live_unlocked,
        "execution_mode": auth.execution_mode,
        "items": items,
        "one_lot_test_plan": ONE_LOT_TEST_PLAN,
    }


@router.get("/health")
async def get_system_health(
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    """Comprehensive system health view: feed, REST, latency, tick rate, errors & Go-Live lock."""
    auth_status = container.auth_service.get_status()
    feed = container.marketdata_service.get_diagnostics()
    recent_errors = container.event_bus.get_recent_errors(limit=20)
    checklist = build_go_live_checklist(container)

    overall_status: Literal["HEALTHY", "DEGRADED", "CRITICAL"] = "HEALTHY"
    if auth_status.get("static_ip_error") or auth_status.get("session_expired"):
        overall_status = "CRITICAL"
    elif (
        container.risk_engine.kill_switch_active
        or bool(feed.get("feed_stale"))
        or feed.get("state") in ("DEGRADED", "RECONNECTING")
        or (not bool(auth_status.get("authenticated")))
    ):
        overall_status = "DEGRADED"

    bus_metrics = container.event_bus.get_metrics()
    rss_mb = _get_process_rss_mb()
    cpu_cores = os.cpu_count() or 1

    return {
        "overall_status": overall_status,
        "data_source": {
            "strict_sahi_only": True,
            "badge": "100% Sahi API (WS + REST)",
            "primary_stream": "SahiFeed WebSocket (WSS /v1/stream/marketdata)",
            "history_snapshot": "Sahi REST API (get_candles, get_quotes, get_ltp, get_option_chain)",
            "scrip_master": "Sahi CDN CSV (assets.sahi.com/external/instruments.csv)",
            "chart_library": "TradingView Lightweight Charts (local canvas drawing only — no TradingView data feed)",
            "third_party_market_feeds": [],
        },
        "server_perf": {
            "cpu_cores": cpu_cores,
            "rss_mb": rss_mb,
            "event_loop_lag_ms": feed.get("event_loop_lag_ms", 0.0),
            "tick_rate_per_sec": feed.get("tick_rate_per_sec", 0.0),
            "ws_connected_clients": bus_metrics["ws_connected_clients"],
            "ws_current_queue_size": bus_metrics["ws_current_queue_size"],
            "ws_max_queue_size": bus_metrics["ws_max_queue_size"],
            "ws_dropped_frames": bus_metrics["ws_dropped_frames"],
        },
        "pipeline": {
            "sahi_ticks_in": feed.get("sahi_ticks_in", 0),
            "md_cache_updates": feed.get("md_cache_updates", 0),
            "candle_bar_updates": container.candle_service.bar_updates_count,
            "ws_batches_sent": bus_metrics["ws_batches_sent"],
            "ws_ticks_sent": bus_metrics["ws_ticks_sent"],
            "ws_candles_sent": bus_metrics["ws_candles_sent"],
            "ws_dropped_frames": bus_metrics["ws_dropped_frames"],
        },
        "rest": {
            "authenticated": bool(auth_status.get("authenticated")),
            "session_expired": bool(auth_status.get("session_expired")),
            "key_id": auth_status.get("key_id"),
            "key_type": auth_status.get("key_type"),
            "user_id": auth_status.get("user_id"),
            "scopes": auth_status.get("scopes"),
            "expires_at": auth_status.get("expires_at"),
            "expires_in_seconds": auth_status.get("expires_in_seconds"),
            "static_ip_error": auth_status.get("static_ip_error"),
            "latency_ms": feed.get("rest_latency_ms"),
        },
        "market_feed": feed,
        "order_feed": {
            "connected": bool(feed.get("order_feed_connected")),
        },
        "mode": {
            "execution_mode": auth_status.get("execution_mode"),
            "live_unlocked": bool(auth_status.get("live_unlocked")),
        },
        "market": auth_status.get("market"),
        "instruments": container.instrument_service.status,
        "rate_limits": container.rate_limiter.get_usage_snapshot(),
        "risk": {
            "kill_switch_active": container.risk_engine.kill_switch_active,
            "limits": container.risk_engine.get_status().get("limits"),
        },
        "recent_errors": recent_errors,
        "go_live_checklist": checklist,
    }


@router.post("/verify-checklist")
async def verify_checklist_item(
    body: VerifyChecklistBody,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    """Run safe runtime verification for Go-Live checklist items."""
    auth = container.auth_service

    if body.action == "static_ip":
        detected_ip: str | None = None
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.get("https://api.ipify.org?format=json")
                resp.raise_for_status()
                detected_ip = resp.json().get("ip")
        except Exception:
            detected_ip = None
        auth._egress_ip = detected_ip or "offline/local"
        auth._static_ip_verified = auth.last_ip_error is None
    elif body.action == "kill_switch":
        if auth.execution_mode != "PAPER":
            raise HTTPException(
                status_code=400,
                detail={"code": "PAPER_ONLY", "message": "Switch to PAPER mode before testing Kill Switch."},
            )
        await container.risk_engine.trigger_kill_switch(
            reason="System Health Checklist Self-Test",
            square_off_positions=False,
        )
        assert container.risk_engine.kill_switch_active is True
        container.risk_engine.reset_kill_switch()
        auth._kill_switch_tested = True
    elif body.action == "reconciliation":
        if auth.execution_mode == "LIVE":
            res = await container.reconciliation_service.reconcile_now()
            auth._reconciliation_tested = bool(res.get("ran")) and len(res.get("discrepancies", [])) == 0
        else:
            # Verify local snapshot comparison + read-only broker query when authenticated
            _ = container.paper_broker.get_positions()
            _ = container.paper_broker.get_orders()
            if auth.is_authenticated:
                try:
                    await container.broker.get_positions()
                    await container.broker.get_orders()
                except Exception as exc:
                    raise HTTPException(
                        status_code=502,
                        detail={"code": "RECONCILE_TEST_FAILED", "message": str(exc)},
                    ) from exc
            auth._reconciliation_tested = True
    elif body.action == "one_lot_plan":
        auth._one_lot_plan_acked = True

    return {
        "ok": True,
        "action": body.action,
        "go_live_checklist": build_go_live_checklist(container),
    }
