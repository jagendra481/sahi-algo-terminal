"""ORM table definitions for instruments, orders, trades, strategies, risk, and audit logs."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, Float, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Instrument(Base):
    """Cached Sahi scrip master instrument row (prices stored in rupees)."""

    __tablename__ = "instruments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    isin: Mapped[str] = mapped_column(String(32), default="", index=True)
    symbol: Mapped[str] = mapped_column(String(64), default="", index=True)
    company_name: Mapped[str] = mapped_column(String(200), default="", index=True)
    series: Mapped[str] = mapped_column(String(16), default="")
    underlying_symbol: Mapped[str] = mapped_column(String(64), default="", index=True)
    exchange: Mapped[str] = mapped_column(String(16), default="")
    segment: Mapped[str] = mapped_column(String(16), default="", index=True)
    token: Mapped[int] = mapped_column(Integer, default=0)
    instrument_type: Mapped[str] = mapped_column(String(24), default="", index=True)
    option_type: Mapped[str] = mapped_column(String(8), default="")
    expiry_date: Mapped[str] = mapped_column(String(16), default="")
    strike_price: Mapped[float] = mapped_column(Float, default=0.0)
    lot_size: Mapped[int] = mapped_column(Integer, default=1)
    tick_size: Mapped[float] = mapped_column(Float, default=0.05)
    freeze_quantity: Mapped[int] = mapped_column(Integer, default=0)
    price_precision: Mapped[int] = mapped_column(Integer, default=2)
    price_multiplier: Mapped[float] = mapped_column(Float, default=1.0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    __table_args__ = (
        Index("ix_instruments_segment_symbol", "segment", "symbol"),
        Index("ix_instruments_underlying_expiry", "underlying_symbol", "expiry_date"),
    )


class SessionMeta(Base):
    """Non-secret metadata about the active Sahi session."""

    __tablename__ = "session_meta"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    key_id: Mapped[str] = mapped_column(String(64), index=True)
    key_type: Mapped[str] = mapped_column(String(16), default="REGULAR")
    user_id: Mapped[str] = mapped_column(String(64), default="")
    user_name: Mapped[str] = mapped_column(String(128), default="")
    scopes: Mapped[str] = mapped_column(Text, default="")
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_mint_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class OrderRecord(Base):
    """Local persisted order lifecycle record (all prices in rupees)."""

    __tablename__ = "orders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    exchange_order_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    signal_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    strategy_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    execution_mode: Mapped[str] = mapped_column(String(16), default="PAPER", index=True)
    exchange_segment: Mapped[str] = mapped_column(String(16))
    symbol: Mapped[str] = mapped_column(String(64), index=True)
    txn_type: Mapped[str] = mapped_column(String(4))
    order_type: Mapped[str] = mapped_column(String(16))
    product: Mapped[str] = mapped_column(String(4))
    validity: Mapped[str] = mapped_column(String(8), default="DAY")
    variant: Mapped[str] = mapped_column(String(16), default="REGULAR")
    qty: Mapped[int] = mapped_column(Integer)
    filled_qty: Mapped[int] = mapped_column(Integer, default=0)
    disclosed_qty: Mapped[int] = mapped_column(Integer, default=0)
    price: Mapped[float] = mapped_column(Float, default=0.0)
    trigger_price: Mapped[float] = mapped_column(Float, default=0.0)
    avg_price: Mapped[float] = mapped_column(Float, default=0.0)
    status: Mapped[str] = mapped_column(String(24), default="Open", index=True)
    rejection_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at_ms: Mapped[int] = mapped_column(Integer, default=0)
    placed_at_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_modified_at_ms: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


class TradeRecord(Base):
    """Individual fill / trade execution record (prices in rupees)."""

    __tablename__ = "trades"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    exchange_trade_id: Mapped[str] = mapped_column(String(64), index=True)
    order_id: Mapped[str] = mapped_column(String(64), index=True)
    exchange_order_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    execution_mode: Mapped[str] = mapped_column(String(16), default="PAPER", index=True)
    exchange_segment: Mapped[str] = mapped_column(String(16))
    symbol: Mapped[str] = mapped_column(String(64), index=True)
    txn_type: Mapped[str] = mapped_column(String(4))
    product: Mapped[str] = mapped_column(String(4))
    qty: Mapped[int] = mapped_column(Integer)
    price: Mapped[float] = mapped_column(Float)
    charges: Mapped[float] = mapped_column(Float, default=0.0)
    traded_at_ms: Mapped[int] = mapped_column(Integer, default=0)
    strategy_id: Mapped[int | None] = mapped_column(Integer, nullable=True)

    __table_args__ = (
        UniqueConstraint("order_id", "exchange_trade_id", name="uq_trade_order_exchange_id"),
    )


class WatchlistItem(Base):
    """User watchlist entries referencing Sahi instrument_id."""

    __tablename__ = "watchlist_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    watchlist_name: Mapped[str] = mapped_column(String(64), default="Default", index=True)
    instrument_id: Mapped[int] = mapped_column(Integer, index=True)
    symbol: Mapped[str] = mapped_column(String(64))
    exchange_segment: Mapped[str] = mapped_column(String(16))
    sort_order: Mapped[int] = mapped_column(Integer, default=0)

    __table_args__ = (
        UniqueConstraint("watchlist_name", "instrument_id", name="uq_watchlist_instrument"),
    )


class Strategy(Base):
    """User or template-cloned trading strategy definition."""

    __tablename__ = "strategies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(128), index=True)
    description: Mapped[str] = mapped_column(Text, default="")
    kind: Mapped[str] = mapped_column(String(16), default="VISUAL")  # VISUAL | PYTHON
    status: Mapped[str] = mapped_column(String(16), default="STOPPED", index=True)  # RUNNING | PAUSED | STOPPED
    timeframe: Mapped[str] = mapped_column(String(8), default="5m")
    symbols_json: Mapped[str] = mapped_column(Text, default="[]")  # [{instrument_id, symbol, exchange_segment}]
    direction: Mapped[str] = mapped_column(String(16), default="BOTH")  # LONG | SHORT | BOTH
    entry_order_type: Mapped[str] = mapped_column(String(16), default="MKT")
    product: Mapped[str] = mapped_column(String(4), default="I")
    params_json: Mapped[str] = mapped_column(Text, default="{}")
    rules_json: Mapped[str] = mapped_column(Text, default="{}")
    python_code: Mapped[str] = mapped_column(Text, default="")
    sizing_json: Mapped[str] = mapped_column(Text, default='{"mode":"fixed_qty","qty":1}')
    exit_config_json: Mapped[str] = mapped_column(Text, default="{}")
    active_version: Mapped[int] = mapped_column(Integer, default=1)
    realised_pnl: Mapped[float] = mapped_column(Float, default=0.0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


class StrategyVersion(Base):
    """Immutable snapshot of each saved strategy revision."""

    __tablename__ = "strategy_versions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    strategy_id: Mapped[int] = mapped_column(Integer, index=True)
    version: Mapped[int] = mapped_column(Integer)
    params_json: Mapped[str] = mapped_column(Text, default="{}")
    rules_json: Mapped[str] = mapped_column(Text, default="{}")
    python_code: Mapped[str] = mapped_column(Text, default="")
    sizing_json: Mapped[str] = mapped_column(Text, default="{}")
    exit_config_json: Mapped[str] = mapped_column(Text, default="{}")
    note: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class StrategySignal(Base):
    """Logged signals emitted by strategies."""

    __tablename__ = "strategy_signals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    signal_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    strategy_id: Mapped[int] = mapped_column(Integer, index=True)
    symbol: Mapped[str] = mapped_column(String(64), index=True)
    txn_type: Mapped[str] = mapped_column(String(4))
    qty: Mapped[int] = mapped_column(Integer)
    price: Mapped[float] = mapped_column(Float, default=0.0)
    reason: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(24), default="EXECUTED")
    order_ids_json: Mapped[str] = mapped_column(Text, default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class AuditLog(Base):
    """Full audit trail of signals, orders, risk rejections, and system events."""

    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)
    level: Mapped[str] = mapped_column(String(16), default="INFO", index=True)
    category: Mapped[str] = mapped_column(String(32), default="SYSTEM", index=True)
    execution_mode: Mapped[str] = mapped_column(String(16), default="PAPER")
    message: Mapped[str] = mapped_column(Text)
    details_json: Mapped[str | None] = mapped_column(Text, nullable=True)


class AppSetting(Base):
    """Key-value persisted application settings (non-secret)."""

    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    value_json: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


class BacktestRun(Base):
    """Persisted historical backtest summary."""

    __tablename__ = "backtest_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    strategy_name: Mapped[str] = mapped_column(String(128), index=True)
    symbol: Mapped[str] = mapped_column(String(64))
    timeframe: Mapped[str] = mapped_column(String(8))
    total_return_pct: Mapped[float] = mapped_column(Float, default=0.0)
    sharpe_ratio: Mapped[float] = mapped_column(Float, default=0.0)
    max_drawdown_pct: Mapped[float] = mapped_column(Float, default=0.0)
    win_rate_pct: Mapped[float] = mapped_column(Float, default=0.0)
    total_trades: Mapped[int] = mapped_column(Integer, default=0)
    metrics_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class JournalEntry(Base):
    """Trader journal notes and tags for trade reviews."""

    __tablename__ = "journal_entries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    symbol: Mapped[str] = mapped_column(String(64), default="", index=True)
    trade_date: Mapped[str] = mapped_column(String(32), default="")
    pnl: Mapped[float] = mapped_column(Float, default=0.0)
    tags: Mapped[str] = mapped_column(String(200), default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class ChartLayout(Base):
    """Saved Multi-Chart workspace layout (grid geometry, panels, indicators, sync state)."""

    __tablename__ = "chart_layouts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    layout_type: Mapped[str] = mapped_column(String(24), default="2x2")
    panels_json: Mapped[str] = mapped_column(Text, default="[]")
    sync_json: Mapped[str] = mapped_column(Text, default="{}")
    split_ratios_json: Mapped[str] = mapped_column(Text, default="{}")
    is_active: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


class ChartDrawing(Base):
    """Persisted chart drawings keyed per symbol."""

    __tablename__ = "chart_drawings"

    symbol: Mapped[str] = mapped_column(String(64), primary_key=True)
    instrument_id: Mapped[int] = mapped_column(Integer, default=0)
    drawings_json: Mapped[str] = mapped_column(Text, default="[]")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


class ChartAlert(Base):
    """Chart-level price alert triggered on live ticks."""

    __tablename__ = "chart_alerts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    instrument_id: Mapped[int] = mapped_column(Integer, index=True)
    symbol: Mapped[str] = mapped_column(String(64), index=True)
    exchange_segment: Mapped[str] = mapped_column(String(16), default="NSE")
    target_price: Mapped[float] = mapped_column(Float)
    condition: Mapped[str] = mapped_column(String(12), default="ABOVE")  # ABOVE | BELOW
    note: Mapped[str] = mapped_column(String(200), default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    triggered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class ProtectiveBracket(Base):
    """Persisted broker-side SL / Target / Trailing OCO bracket state for restart reconciliation."""

    __tablename__ = "protective_brackets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    bracket_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    execution_mode: Mapped[str] = mapped_column(String(16), default="PAPER", index=True)
    symbol: Mapped[str] = mapped_column(String(64), index=True)
    exchange_segment: Mapped[str] = mapped_column(String(16))
    instrument_id: Mapped[int] = mapped_column(Integer, default=0)
    product: Mapped[str] = mapped_column(String(4), default="I")
    entry_side: Mapped[str] = mapped_column(String(4))  # B | S
    entry_order_ids_json: Mapped[str] = mapped_column(Text, default="[]")
    strategy_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    tick_size: Mapped[float] = mapped_column(Float, default=0.05)
    freeze_quantity: Mapped[int] = mapped_column(Integer, default=0)

    entry_target_qty: Mapped[int] = mapped_column(Integer, default=0)
    entry_filled_qty: Mapped[int] = mapped_column(Integer, default=0)
    entry_avg_price: Mapped[float] = mapped_column(Float, default=0.0)

    # Configured stop / target / trailing rules
    sl_order_type: Mapped[str] = mapped_column(String(16), default="SL-MKT")  # SL-MKT | SL-LMT
    sl_trigger_price: Mapped[float] = mapped_column(Float, default=0.0)
    sl_limit_price: Mapped[float] = mapped_column(Float, default=0.0)
    sl_pct: Mapped[float] = mapped_column(Float, default=0.0)
    sl_pts: Mapped[float] = mapped_column(Float, default=0.0)
    sl_limit_buffer_pct: Mapped[float] = mapped_column(Float, default=2.0)

    target_price: Mapped[float] = mapped_column(Float, default=0.0)
    target_pct: Mapped[float] = mapped_column(Float, default=0.0)
    target_pts: Mapped[float] = mapped_column(Float, default=0.0)

    trailing_sl_pct: Mapped[float] = mapped_column(Float, default=0.0)
    trailing_sl_pts: Mapped[float] = mapped_column(Float, default=0.0)
    peak_price: Mapped[float] = mapped_column(Float, default=0.0)
    trough_price: Mapped[float] = mapped_column(Float, default=0.0)

    # Broker-side order IDs & covered quantities
    sl_order_ids_json: Mapped[str] = mapped_column(Text, default="[]")
    sl_protected_qty: Mapped[int] = mapped_column(Integer, default=0)
    target_order_ids_json: Mapped[str] = mapped_column(Text, default="[]")
    target_protected_qty: Mapped[int] = mapped_column(Integer, default=0)
    squareoff_order_ids_json: Mapped[str] = mapped_column(Text, default="[]")

    status: Mapped[str] = mapped_column(String(32), default="ENTRY_PENDING", index=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


class AiSuggestionRecord(Base):
    """Persisted AI Analyst suggestions, snapshots, and outcome tracking (R-multiples)."""

    __tablename__ = "ai_suggestions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    suggestion_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    symbol: Mapped[str] = mapped_column(String(64), index=True)
    exchange_segment: Mapped[str] = mapped_column(String(16), default="NSE")
    instrument_id: Mapped[int] = mapped_column(Integer, default=0, index=True)
    timeframe: Mapped[str] = mapped_column(String(8), default="5m", index=True)
    trigger_type: Mapped[str] = mapped_column(String(24), default="MANUAL")  # MANUAL | CANDLE_CLOSE | SIGNAL
    strategy_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    strategy_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    signal_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)

    action: Mapped[str] = mapped_column(String(16), default="NO_TRADE", index=True)  # BUY | SELL | EXIT | HOLD | NO_TRADE
    confidence: Mapped[int] = mapped_column(Integer, default=0)
    entry_price: Mapped[float] = mapped_column(Float, default=0.0)
    entry_low: Mapped[float] = mapped_column(Float, default=0.0)
    entry_high: Mapped[float] = mapped_column(Float, default=0.0)
    stop_loss: Mapped[float] = mapped_column(Float, default=0.0)
    targets_json: Mapped[str] = mapped_column(Text, default="[]")
    risk_reward: Mapped[float] = mapped_column(Float, default=0.0)
    key_reasons_json: Mapped[str] = mapped_column(Text, default="[]")
    invalidation: Mapped[str] = mapped_column(Text, default="")
    regime_comment: Mapped[str] = mapped_column(Text, default="")

    second_opinion: Mapped[str | None] = mapped_column(String(16), nullable=True)  # AGREE | CAUTION | DISAGREE
    second_opinion_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    sanity_passed: Mapped[bool] = mapped_column(Boolean, default=True)
    sanity_flags_json: Mapped[str] = mapped_column(Text, default="[]")
    user_disposition: Mapped[str] = mapped_column(String(24), default="PENDING")  # PENDING | SENT_TO_APPROVAL | DISMISSED | BLOCKED

    outcome: Mapped[str] = mapped_column(String(24), default="OPEN", index=True)  # OPEN | TARGET_HIT | SL_HIT | EXPIRED | N_A
    pnl_r: Mapped[float] = mapped_column(Float, default=0.0)
    exit_price: Mapped[float] = mapped_column(Float, default=0.0)
    snapshot_json: Mapped[str] = mapped_column(Text, default="{}")
    model: Mapped[str] = mapped_column(String(64), default="")
    latency_ms: Mapped[float] = mapped_column(Float, default=0.0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)
    evaluated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AiAuditRecord(Base):
    """Audit trail of prompts, raw AI responses, latency, tokens, and USD cost."""

    __tablename__ = "ai_audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    suggestion_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    symbol: Mapped[str] = mapped_column(String(64), default="", index=True)
    model: Mapped[str] = mapped_column(String(64), default="")
    trigger_type: Mapped[str] = mapped_column(String(24), default="MANUAL")
    included_image: Mapped[bool] = mapped_column(Boolean, default=False)
    prompt_text: Mapped[str] = mapped_column(Text, default="")
    response_text: Mapped[str] = mapped_column(Text, default="")
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    latency_ms: Mapped[float] = mapped_column(Float, default=0.0)
    status: Mapped[str] = mapped_column(String(24), default="OK")  # OK | ERROR | TIMEOUT | INVALID_JSON | RATE_LIMITED | COST_LIMITED
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)
