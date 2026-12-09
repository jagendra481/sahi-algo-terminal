"""Strategy builder CRUD, versions, templates, sandbox validation, and live runner controls."""

from __future__ import annotations

import json
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import AppContainer, get_container
from app.broker.base import BrokerError
from app.models.database import get_db
from app.models.tables import Strategy, StrategySignal, StrategyVersion
from app.services.approval_service import ExecutionPlacementMode
from app.strategy_engine.sandbox import SandboxSecurityError, validate_strategy_ast
from app.strategy_engine.templates import STRATEGY_TEMPLATES, get_template_by_id

router = APIRouter(prefix="/api/strategies", tags=["strategies"])


class StrategyCreateBody(BaseModel):
    name: str = Field(min_length=2, max_length=128)
    description: str = ""
    kind: Literal["VISUAL", "PYTHON"] = "VISUAL"
    timeframe: str = "5m"
    symbols: list[dict[str, Any]] = Field(default_factory=list)
    direction: Literal["LONG", "SHORT", "BOTH"] = "BOTH"
    entry_order_type: Literal["MKT", "LMT", "SL-LMT", "SL-MKT"] = "MKT"
    product: Literal["C", "I", "M", "F"] = "I"
    params: dict[str, Any] = Field(default_factory=dict)
    rules: dict[str, Any] = Field(default_factory=dict)
    python_code: str = ""
    sizing: dict[str, Any] = Field(default_factory=lambda: {"mode": "fixed_qty", "qty": 1})
    exit_config: dict[str, Any] = Field(default_factory=dict)
    version_note: str = "Initial version"


class StrategyCloneBody(BaseModel):
    template_id: str
    name: str | None = None
    symbols: list[dict[str, Any]] = Field(default_factory=list)


class ValidateCodeBody(BaseModel):
    code: str


class ExecutionModeUpdateBody(BaseModel):
    placement_mode: ExecutionPlacementMode | None = None
    confirm_auto: bool = False
    signal_ttl_seconds: int | None = Field(default=None, ge=10, le=600)
    price_drift_warn_pct: float | None = Field(default=None, ge=0.05, le=20.0)
    price_drift_block_pct: float | None = Field(default=None, ge=0.1, le=50.0)
    sound_enabled: bool | None = None


class ApproveSignalBody(BaseModel):
    qty: int | None = Field(default=None, gt=0)
    sl_trigger_price: float | None = Field(default=None, ge=0.0)
    target_price: float | None = Field(default=None, ge=0.0)
    confirm_price_drift: bool = False
    latest_ltp_override: float | None = Field(default=None, gt=0.0)


class RejectSignalBody(BaseModel):
    reason: str = "Rejected by operator"


def _serialize_strategy(row: Strategy, runtime: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row.id,
        "name": row.name,
        "description": row.description,
        "kind": row.kind,
        "status": row.status,
        "timeframe": row.timeframe,
        "symbols": json.loads(row.symbols_json or "[]"),
        "direction": row.direction,
        "entry_order_type": row.entry_order_type,
        "product": row.product,
        "params": json.loads(row.params_json or "{}"),
        "rules": json.loads(row.rules_json or "{}"),
        "python_code": row.python_code,
        "sizing": json.loads(row.sizing_json or "{}"),
        "exit_config": json.loads(row.exit_config_json or "{}"),
        "active_version": row.active_version,
        "realised_pnl": row.realised_pnl,
        "runtime": runtime,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


@router.get("/templates")
async def list_templates() -> dict[str, object]:
    """Return all built-in ready-made strategy templates."""
    return {"templates": STRATEGY_TEMPLATES}


@router.post("/validate-code")
async def validate_python_code(body: ValidateCodeBody) -> dict[str, object]:
    """Validate user Python strategy code against AST sandbox rules."""
    try:
        validate_strategy_ast(body.code)
        return {"valid": True}
    except SandboxSecurityError as exc:
        return {"valid": False, "error": str(exc)}


@router.get("/execution-mode")
async def get_execution_mode(
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    """Return strategy execution placement mode (OFF / APPROVE / AUTO) and approval settings."""
    return container.approval_service.get_config()


@router.post("/execution-mode")
async def update_execution_mode(
    body: ExecutionModeUpdateBody,
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    """Update strategy order placement mode (AUTO requires confirm_auto=true)."""
    try:
        cfg = container.approval_service.set_config(
            placement_mode=body.placement_mode,
            confirm_auto=body.confirm_auto,
            signal_ttl_seconds=body.signal_ttl_seconds,
            price_drift_warn_pct=body.price_drift_warn_pct,
            price_drift_block_pct=body.price_drift_block_pct,
            sound_enabled=body.sound_enabled,
        )
        return {"ok": True, **cfg}
    except BrokerError as exc:
        raise HTTPException(
            status_code=exc.status or 400,
            detail={"code": exc.code or "EXECUTION_MODE_ERROR", "message": exc.message},
        ) from exc


@router.get("/approvals")
async def list_approvals(
    include_resolved: bool = True,
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    """List pending and recent strategy trade approval cards."""
    items = await container.approval_service.list_approvals(include_resolved=include_resolved)
    return {"approvals": items, "config": container.approval_service.get_config()}


@router.post("/approvals/{approval_id}/approve")
async def approve_pending_signal(
    approval_id: str,
    body: ApproveSignalBody,
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    """Approve (with optional qty/SL/target edits), re-run risk checks, and execute signal."""
    try:
        return await container.approval_service.approve_signal(
            approval_id,
            qty=body.qty,
            sl_trigger_price=body.sl_trigger_price,
            target_price=body.target_price,
            confirm_price_drift=body.confirm_price_drift,
            latest_ltp_override=body.latest_ltp_override,
        )
    except BrokerError as exc:
        raise HTTPException(
            status_code=exc.status or 400,
            detail={"code": exc.code or "APPROVAL_ERROR", "message": exc.message},
        ) from exc


@router.post("/approvals/{approval_id}/reject")
async def reject_pending_signal(
    approval_id: str,
    body: RejectSignalBody,
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    """Reject a pending strategy trade approval."""
    try:
        return await container.approval_service.reject_signal(approval_id, reason=body.reason)
    except BrokerError as exc:
        raise HTTPException(
            status_code=exc.status or 400,
            detail={"code": exc.code or "REJECT_ERROR", "message": exc.message},
        ) from exc


@router.get("/states")
async def get_strategy_states(
    db: AsyncSession = Depends(get_db),
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    """Return per-strategy BUY/SELL/NO_TRADE states, regime diagnostics, filter block counts, and recent signals."""
    states = container.strategy_runner.get_all_states()
    res = await db.execute(select(StrategySignal).order_by(StrategySignal.id.desc()).limit(50))
    sigs = list(res.scalars().all())
    return {
        "states": states,
        "recent_signals": [
            {
                "signal_id": s.signal_id,
                "strategy_id": s.strategy_id,
                "symbol": s.symbol,
                "txn_type": s.txn_type,
                "qty": s.qty,
                "price": s.price,
                "reason": s.reason,
                "status": s.status,
                "order_ids": json.loads(s.order_ids_json or "[]"),
                "created_at": s.created_at.isoformat() if s.created_at else None,
            }
            for s in sigs
        ],
    }


@router.get("")
async def list_strategies(
    db: AsyncSession = Depends(get_db),
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    res = await db.execute(select(Strategy).order_by(Strategy.id.desc()))
    rows = list(res.scalars().all())
    return {
        "strategies": [
            _serialize_strategy(r, container.strategy_runner.get_runtime_snapshot(r.id))
            for r in rows
        ]
    }


@router.post("")
async def create_strategy(
    body: StrategyCreateBody,
    db: AsyncSession = Depends(get_db),
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    if body.kind == "PYTHON":
        try:
            validate_strategy_ast(body.python_code)
        except SandboxSecurityError as exc:
            raise HTTPException(status_code=400, detail={"code": "SANDBOX_ERROR", "message": str(exc)}) from exc

    row = Strategy(
        name=body.name,
        description=body.description,
        kind=body.kind,
        timeframe=body.timeframe,
        symbols_json=json.dumps(body.symbols),
        direction=body.direction,
        entry_order_type=body.entry_order_type,
        product=body.product,
        params_json=json.dumps(body.params),
        rules_json=json.dumps(body.rules),
        python_code=body.python_code,
        sizing_json=json.dumps(body.sizing),
        exit_config_json=json.dumps(body.exit_config),
        active_version=1,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)

    db.add(
        StrategyVersion(
            strategy_id=row.id,
            version=1,
            params_json=row.params_json,
            rules_json=row.rules_json,
            python_code=row.python_code,
            sizing_json=row.sizing_json,
            exit_config_json=row.exit_config_json,
            note=body.version_note,
        )
    )
    await db.commit()
    return {"strategy": _serialize_strategy(row, container.strategy_runner.get_runtime_snapshot(row.id))}


@router.post("/clone")
async def clone_template(
    body: StrategyCloneBody,
    db: AsyncSession = Depends(get_db),
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    tpl = get_template_by_id(body.template_id)
    if tpl is None:
        raise HTTPException(status_code=404, detail={"code": "TEMPLATE_NOT_FOUND", "message": "Unknown template."})

    create_body = StrategyCreateBody(
        name=body.name or f"{tpl['name']} (Clone)",
        description=tpl["description"],
        kind=tpl["kind"],
        timeframe=tpl["timeframe"],
        symbols=body.symbols or [{"instrument_id": 12027, "symbol": "RELIANCE", "exchange_segment": "NSE"}],
        direction=tpl["direction"],
        params=tpl.get("params", {}),
        rules=tpl.get("rules", {}),
        python_code=tpl.get("python_code", ""),
        sizing=tpl.get("sizing", {"mode": "fixed_qty", "qty": 1}),
        exit_config=tpl.get("exit_config", {}),
        version_note=f"Cloned from template '{tpl['id']}'",
    )
    return await create_strategy(create_body, db=db, container=container)


@router.put("/{strategy_id}")
async def update_strategy(
    strategy_id: int,
    body: StrategyCreateBody,
    db: AsyncSession = Depends(get_db),
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    row = await db.get(Strategy, strategy_id)
    if row is None:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "Strategy not found."})
    if body.kind == "PYTHON":
        try:
            validate_strategy_ast(body.python_code)
        except SandboxSecurityError as exc:
            raise HTTPException(status_code=400, detail={"code": "SANDBOX_ERROR", "message": str(exc)}) from exc

    row.name = body.name
    row.description = body.description
    row.kind = body.kind
    row.timeframe = body.timeframe
    row.symbols_json = json.dumps(body.symbols)
    row.direction = body.direction
    row.entry_order_type = body.entry_order_type
    row.product = body.product
    row.params_json = json.dumps(body.params)
    row.rules_json = json.dumps(body.rules)
    row.python_code = body.python_code
    row.sizing_json = json.dumps(body.sizing)
    row.exit_config_json = json.dumps(body.exit_config)
    row.active_version += 1

    db.add(
        StrategyVersion(
            strategy_id=row.id,
            version=row.active_version,
            params_json=row.params_json,
            rules_json=row.rules_json,
            python_code=row.python_code,
            sizing_json=row.sizing_json,
            exit_config_json=row.exit_config_json,
            note=body.version_note or f"v{row.active_version}",
        )
    )
    await db.commit()
    await db.refresh(row)
    return {"strategy": _serialize_strategy(row, container.strategy_runner.get_runtime_snapshot(row.id))}


@router.get("/{strategy_id}/versions")
async def list_versions(strategy_id: int, db: AsyncSession = Depends(get_db)) -> dict[str, object]:
    res = await db.execute(
        select(StrategyVersion)
        .where(StrategyVersion.strategy_id == strategy_id)
        .order_by(StrategyVersion.version.desc())
    )
    versions = list(res.scalars().all())
    return {
        "versions": [
            {
                "version": v.version,
                "note": v.note,
                "params": json.loads(v.params_json or "{}"),
                "created_at": v.created_at.isoformat() if v.created_at else None,
            }
            for v in versions
        ]
    }


@router.get("/{strategy_id}/signals")
async def list_signals(strategy_id: int, db: AsyncSession = Depends(get_db)) -> dict[str, object]:
    res = await db.execute(
        select(StrategySignal)
        .where(StrategySignal.strategy_id == strategy_id)
        .order_by(StrategySignal.id.desc())
        .limit(100)
    )
    sigs = list(res.scalars().all())
    return {
        "signals": [
            {
                "signal_id": s.signal_id,
                "symbol": s.symbol,
                "txn_type": s.txn_type,
                "qty": s.qty,
                "price": s.price,
                "reason": s.reason,
                "status": s.status,
                "order_ids": json.loads(s.order_ids_json or "[]"),
                "created_at": s.created_at.isoformat() if s.created_at else None,
            }
            for s in sigs
        ]
    }


@router.post("/{strategy_id}/start")
async def start_strategy(
    strategy_id: int,
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    try:
        row = await container.strategy_runner.start_strategy(strategy_id)
        return {"ok": True, "strategy": _serialize_strategy(row, container.strategy_runner.get_runtime_snapshot(row.id))}
    except Exception as exc:
        raise HTTPException(status_code=400, detail={"code": "START_ERROR", "message": str(exc)}) from exc


@router.post("/{strategy_id}/pause")
async def pause_strategy(
    strategy_id: int,
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    row = await container.strategy_runner.pause_strategy(strategy_id)
    return {"ok": True, "strategy": _serialize_strategy(row, container.strategy_runner.get_runtime_snapshot(row.id))}


@router.post("/{strategy_id}/stop")
async def stop_strategy(
    strategy_id: int,
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    row = await container.strategy_runner.stop_strategy(strategy_id)
    return {"ok": True, "strategy": _serialize_strategy(row, container.strategy_runner.get_runtime_snapshot(row.id))}


@router.post("/{strategy_id}/square-off")
async def square_off_strategy(
    strategy_id: int,
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    oids = await container.strategy_runner.square_off_strategy(strategy_id)
    return {"ok": True, "order_ids": oids}
