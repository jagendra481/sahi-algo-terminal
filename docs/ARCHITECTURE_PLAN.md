# Sahi Algorithmic Trading Platform — Architecture & Build Plan

## 1. System Overview

A production-grade algorithmic trading terminal for Indian markets (NSE, BSE, NFO, BFO) powered by the Sahi Broker API (`sahiapi` Python SDK), built with a **FastAPI + asyncio** backend and a **React + TypeScript + Tailwind + TradingView Lightweight Charts** frontend.

### Non-Negotiable Safety & Correctness Invariants
1. **PAPER Mode by Default**: The platform boots into `PAPER` mode (`ExecutionMode.PAPER`). Switching to `LIVE` requires an explicit session confirmation dialog (with typed/checked acknowledgement) and is never persisted across restarts or enabled during tests.
2. **Paise ↔ Rupees Boundary**: All Sahi API/WS payloads use integer **paise**. All conversion happens exclusively inside `SahiBrokerAdapter`. The domain layer, strategies, risk engine, DB models (stored in rupees `Decimal`/`float` or explicit integer paise? Domain & UI work in rupees; DB stores rupees with high precision or explicit units), backtester, and UI operate strictly in **rupees**.
3. **Broker Abstraction**: Every Sahi SDK call (`SahiAPI`, `SahiFeed`) lives strictly behind `BrokerAdapter` in `/backend/broker/`. Swapping brokers or running a simulated `PaperBrokerAdapter` requires zero changes in strategy, risk, or UI layers.
4. **Backend-Enforced Risk Engine**: All risk checks (kill switch, max daily loss, max strategy loss, position/order limits, fat-finger price deviation, trading hours, stale-feed block) run synchronously in the backend before any order reaches the broker (and apply in both PAPER and LIVE modes).
5. **Secrets Hygiene**: `SAHI_KEY_ID`, `SAHI_SECRET`, `SAHI_TOTP_SECRET`, Telegram tokens, and SMTP passwords live only in `.env` / OS keychain (`keyring`) or encrypted local vault—never hardcoded, never logged (enforced via structured log masking filter), and never sent to the browser.

---

## 2. Directory Structure

```text
sahi-algo-terminal/
├── backend/
│   ├── app/
│   │   ├── main.py                  # FastAPI entrypoint, lifespan (scheduler, feed, reconciliation)
│   │   ├── config.py                # Pydantic BaseSettings (.env + optional OS keyring)
│   │   ├── logging_config.py        # Structured JSON/console logging + SecretMaskFilter + rotation
│   │   ├── api/                     # FastAPI routers & WebSocket relay
│   │   │   ├── auth.py              # Login (Regular/TOTP), session status, token expiry, mode switch
│   │   │   ├── account.py           # Profile, funds, margins (single + basket)
│   │   │   ├── portfolio.py         # Positions, holdings, one-click square-off
│   │   │   ├── orders.py            # Place, modify, cancel, orderbook, tradebook
│   │   │   ├── marketdata.py        # Instrument search, quotes, candles, option chain, watchlists
│   │   │   ├── strategies.py        # CRUD, versions, visual rules, Python code, templates, start/pause/stop
│   │   │   ├── backtest.py          # Run backtest, grid optimization, results
│   │   │   ├── risk.py              # Risk limits config, kill switch, risk rejections log
│   │   │   ├── reports.py           # P&L analytics, trade journal, CSV/Excel/PDF export
│   │   │   ├── settings.py          # App settings, static IP check, Telegram/email test
│   │   │   └── ws_relay.py          # Multiplexed WebSocket relay to React UI (ticks, candles, orders, logs)
│   │   ├── broker/
│   │   │   ├── base.py              # Abstract BrokerAdapter + normalized domain DTOs (in rupees)
│   │   │   ├── rate_limiter.py      # Central per-endpoint-group token-bucket + queue + Retry-After backoff
│   │   │   ├── sahi_adapter.py      # SahiAPI + SahiFeed wrapper, paise<->rupees, token rotation, Stream+Snapshot
│   │   │   └── paper_broker.py      # Realistic live-tick paper fill simulator (SL/LMT/MKT, slippage, charges)
│   │   ├── models/
│   │   │   ├── database.py          # SQLAlchemy async/sync engine (SQLite dev -> PostgreSQL prod via DATABASE_URL)
│   │   │   └── tables.py            # ORM models: SessionMeta, Instrument, Watchlist, OrderRecord, TradeRecord,
│   │   │                            # Strategy, StrategyVersion, StrategySignal, BacktestRun, RiskConfig,
│   │   │                            # RiskEvent, JournalEntry, AuditLog, AppSetting
│   │   ├── services/
│   │   │   ├── auth_service.py      # Token caching, 06:00 IST rotation, TOTP auto-mint, maintenance handling
│   │   │   ├── instrument_service.py# Daily 06:05 IST scrip master download + SQLite FTS/indexed lookup
│   │   │   ├── marketdata_service.py# Single shared SahiFeed manager, tick cache, multi-TF candle builder (1s..1D)
│   │   │   ├── order_manager.py     # Idempotent signal->order pipeline, freeze-qty slicing, timeout lookup, reconciliation
│   │   │   ├── portfolio_service.py # Position/holding enrichment with live LTP & unrealized P&L
│   │   │   ├── alert_service.py     # Async Telegram bot + SMTP email dispatcher with rate control
│   │   │   └── report_service.py    # Equity curve, Sharpe/Sortino, journal, CSV/XLSX/PDF generation
│   │   ├── risk/
│   │   │   └── engine.py            # Pre-trade checks, fat-finger check, kill switch, EOD auto square-off
│   │   ├── strategy_engine/
│   │   │   ├── base.py              # Strategy base class (on_init, on_tick, on_candle, on_order_update)
│   │   │   ├── indicators.py        # Vectorized & streaming indicators (SMA, EMA, WMA, RSI, MACD, BB, ATR,
│   │   │   │                        # Supertrend, VWAP, ADX, Stoch, CCI, OBV, Donchian, Keltner, Pivots)
│   │   │   ├── patterns.py          # Candlestick patterns + price-action detectors (SR, breakouts, HH/LL, gaps)
│   │   │   ├── rule_evaluator.py    # Recursive AST evaluator for visual AND/OR/NOT + crosses_above/below/within_N
│   │   │   ├── sandbox.py           # Restricted Python AST check + safe builtins + execution timeout guard
│   │   │   ├── templates.py         # Built-in cloneable strategy templates (12+ equity, PA, & multi-leg options)
│   │   │   └── runner.py            # Multi-strategy, multi-symbol orchestrator, exit manager (SL/TP/TSL/time/rev)
│   │   └── backtest/
│   │       ├── engine.py            # Event-driven/bar-by-bar backtester with Indian brokerage/STT/GST/slippage
│   │       ├── metrics.py           # CAGR, Sharpe, Sortino, MaxDD, expectancy, profit factor, monthly heatmap
│   │       └── optimizer.py         # Grid search optimizer + overfitting warnings
│   └── requirements.txt
├── frontend/
│   ├── src/
│   │   ├── api/                     # Typed REST client & WebSocket hook
│   │   ├── store/                   # Zustand stores (session, market, orders, positions, strategies, uiLayout)
│   │   ├── components/              # Terminal shell, TopBar, Sidebar, OrderTicket, ChartPanel, RuleBuilder,
│   │   │                            # MonacoEditor, OptionChain, RiskBanner, ToastProvider
│   │   └── pages/                   # Dashboard, Strategies, Backtest, Orders, Positions, OptionChain,
│   │                                # Charts, Risk, Logs, Settings, Login
│   ├── package.json
│   └── vite.config.ts
├── tests/                           # Pytest suite (mocked SahiAPI/SahiFeed; zero live orders)
├── docs/
│   ├── SAHI_NOTES.md
│   └── ARCHITECTURE_PLAN.md
├── docker-compose.yml
├── Dockerfile.backend
├── Dockerfile.frontend
├── .env.example
└── README.md
```

---

## 3. Key Technical Designs

### 3.1 Central Rate Limiter (`broker/rate_limiter.py`)
- Implements a **per-endpoint-group** async rate limiter matching Sahi's exact buckets:
  - `order_write`: 10/s, 250/min, 10,000/day
  - `order_read`: 5/s, 250/min, 10,000/day
  - `positions`: 5/s, 250/min, 10,000/day
  - `holdings`: 5/s, 250/min, 10,000/day
  - `funds`: 1/s
  - `margins`: 5/s, 250/min, 10,000/day
  - `profile`: 1/s
  - `ltp`: 1/s (batches up to 100 `instrument_id`s)
  - `quotes`: 1/s (batches up to 100 `instrument_id`s)
  - `candles`: 2/s, 250/min, 100,000/day
  - `optionchain`: 2/s, 120/min, 20,000/day
  - `expiries`: 5/s, 250/min, 10,000/day
  - `ws_connect`: 5/s, 250/min, 10,000/day
- Sliding-window / token-bucket queue with priority (risk/kill-switch cancellations > strategy exits > entries > polling).
- Respects `Retry-After` headers on `429` (`SahiRateLimitException`) with exponential jittered backoff for reads/non-write calls; never blindly retries timed-out `POST /v1/orders` without checking `GET /v1/orders` first.

### 3.2 Shared Market Data Engine (`services/marketdata_service.py`)
- Single `SahiFeed` instance running in a dedicated background thread, pushing decoded `ltp_tick`, `quote_tick`, `depth_tick`, and `order_update` events into an `asyncio.Queue` via `loop.call_soon_threadsafe`.
- Maintains an in-memory latest-tick store (converted to rupees) and a **multi-timeframe OHLCV candle aggregator** (`1s`, `1m`, `3m`, `5m`, `15m`, `30m`, `1h`, `1d`) aligned to IST market boundaries (`09:15 IST`).
- Automatically warms up historical bars via `GET /v1/marketdata/candles` (using `get_candle_history` for >2500 bars) and stitches live ticks onto the active bar.
- Tracks feed health (`last_tick_at`, stale threshold configurable e.g. 10s during market hours) so the Risk Engine blocks new orders on stale/disconnected feeds.

### 3.3 Order Manager & Idempotency (`services/order_manager.py`)
- Every strategy signal carries a deterministic or UUID `signal_id`.
- Per-`(strategy_id, symbol)` `asyncio.Lock` + `StrategySignal` unique index in DB ensures a duplicate signal never produces duplicate broker orders.
- **Freeze-Quantity Slicer**: Checks `instrument.freeze_quantity`; if `qty > freeze_quantity > 0`, splits into sequential slice orders (with per-slice tracking) and reports aggregate fill status.
- **Timeout Recovery**: Because Sahi has no `client_order_id`, on `SahiTimeoutException` the Order Manager waits 1s and queries `GET /v1/orders` matching `(symbol, txn_type, qty, created_at >= sent_at - 5000)` before marking state or alerting the operator.
- **Stream + Snapshot & Reconciliation**: On `SahiFeed` order-stream connect/reconnect, fetches `GET /v1/orders` and merges by `order_id` keeping the higher `last_modified_at`. Periodically (every 2 minutes) reconciles broker positions (`GET /v1/positions`) against internal strategy position tracking.
- **Static IP & Maintenance Detection**: Catches `SahiIpNotAllowedException` (`403 IP_NOT_ALLOWED`) and surfaces an urgent UI banner + current detected egress IP; catches `SahiMaintenanceException` (`503 UNDER_MAINTENANCE`, 04:45–07:00 IST) cleanly.

### 3.4 Strategy Engine & Sandboxing (`strategy_engine/`)
- **Visual Rule Builder**: JSON rule tree supporting nested `AND`/`OR`/`NOT` groups, left/right operands (indicator + params, OHLCV, price level, constant, N-bars-ago offset), and operators (`>`, `<`, `>=`, `<=`, `==`, `crosses_above`, `crosses_below`, `within_n_bars`).
- **Python Code Strategies**: Subclass `BaseStrategy` (`on_init`, `on_tick`, `on_candle`, `on_order_update`) with helpers (`self.indicators`, `self.buy`, `self.sell`, `self.position`, `self.log`). Executed via AST validation (whitelisted imports like `math`, `numpy`, `pandas`, `datetime`; banned `os`, `sys`, `subprocess`, `open`, `eval`, `exec`, dunder attribute traversal) and per-hook wall-clock timeout guards.
- **Templates**: 12+ prebuilt templates (EMA Crossover, Supertrend Trend-Following, RSI Mean Reversion, Bollinger Band Breakout, VWAP Pullback, Opening Range Breakout (ORB), Prev-Day High/Low Breakout, Candlestick Patterns [Engulfing/Inside Bar/Hammer/Doji], MACD Momentum, Donchian Channel Breakout, Pivot Point Intraday, Multi-leg Options [Short Straddle, Strangle, Iron Condor, Bull Call Spread]).
- **Exit & Sizing Engine**: Supports fixed SL, fixed target, trailing SL (points / % / ATR), time-based exit, indicator exit, signal reversal, EOD square-off (e.g., 15:15 IST), and 4 sizing modes (`fixed_qty`, `fixed_capital`, `pct_capital`, `risk_per_trade`).

### 3.5 Frontend Terminal UX (`/frontend`)
- Dark-first professional terminal (`#0B0E14` canvas, `#131722` panels, `#1E222D` borders, tabular monospace numbers, green/red flash animations on price ticks).
- **Persistent TopBar**: Connection pills (`REST`, `Market Feed`, `Order Feed`), Market Open/Closed status, API Latency ms, Token Expiry countdown (to 06:00 IST), `PAPER` / `LIVE` mode badge, Global **KILL SWITCH** button.
- **Customizable Resizable Grid** on Dashboard (`react-grid-layout` or resizable split panels saved in `localStorage` / backend user prefs) + keyboard shortcuts (`B` Buy, `S` Sell, `Esc` Close modal, `/` Search symbol).

---

## 4. Phased Build & Verification Plan

Each phase ends with concrete automated tests and verification before asking to proceed:

- **Phase 1 — Foundation, Auth, Scrip Master, Market Feed & Core Dashboard**
  - Project scaffolding (`backend/`, `frontend/`, `.env.example`), SQLAlchemy DB layer, config & secret-masking logging.
  - `BrokerAdapter` interface + `SahiBrokerAdapter` (auth, TOTP/Regular login, token persistence & 06:00 IST rotation, central rate limiter, scrip master daily downloader + searchable SQLite index, `SahiFeed` bridge).
  - FastAPI endpoints for auth, account/profile, funds, positions, holdings, orders (read), instrument search, and WebSocket relay.
  - React terminal shell, Login screen (with optional TOTP & Regular daily-approval helper), Dashboard home (TopBar, Account Tiles, Live Positions, Order Book, Trade Book, Holdings, Live Log Console).
  - *Verification*: Unit tests for paise conversion, rate limiter, auth error mapping, scrip master parser; API integration tests; frontend typecheck & build.

- **Phase 2 — Charts, Watchlist, Manual Order Ticket & Paper/Order Manager**
  - Multi-timeframe candle aggregator (`1s`..`1d`) + historical candle pagination.
  - `PaperBrokerAdapter` / paper execution engine (live-tick fills, slippage, brokerage/taxes) + unified `OrderManager` (idempotency, freeze-qty slicing, margin check via `/v1/margins/order` & `/v1/margins/basket`, AMO handling).
  - Frontend: TradingView Lightweight Charts (candles + volume + overlays + strategy markers), Watchlists with live LTP/% change & hover depth, Manual Buy/Sell Order Ticket with live margin quote, Option Chain viewer with IV & Greeks.
  - *Verification*: Unit tests for candle builder, freeze-qty slicer, order manager idempotency & paper fills; UI verification.

- **Phase 3 — Strategy Engine, Indicators, Visual Rule Builder, Code Editor & Templates**
  - Full indicator library (17+ indicators) + candlestick patterns + price-action detectors.
  - Visual Rule Builder evaluator + Python Strategy base class + AST sandbox + Strategy Runner (multi-strategy, multi-symbol, exits, sizing).
  - 12+ ready-made templates (including multi-leg options).
  - Frontend: Strategies page with Visual Rule Builder (nested AND/OR/NOT), Monaco Python Editor, Template gallery, Parameter editor, Version history, Start/Pause/Stop/Square-off controls.
  - *Verification*: Unit tests for all indicators, candlestick patterns, rule AST evaluator (`crosses_above`, `within_n_bars`, etc.), and sandbox security rejections.

- **Phase 4 — Backtesting, Optimization, Risk Engine, Kill Switch & Alerts**
  - Event-driven backtester (slippage, Indian STT/exchange/SEBI/stamp/GST model) + metrics (CAGR, Sharpe, Sortino, MaxDD, expectancy, monthly heatmap) + grid search optimizer.
  - Hard backend Risk Engine (kill switch, daily max loss, strategy max loss, fat-finger, order rate/value/qty limits, trading hours, EOD square-off, stale-feed block).
  - Telegram bot & SMTP email notifications + Trade Journal & CSV/Excel/PDF report exports + Equity curve & day-wise P&L charts.
  - *Verification*: Unit tests for backtest accounting/metrics, every risk rejection rule, kill switch, and alert formatting.

- **Phase 5 — LIVE Mode Hardening, Reconciliation, Docker & Documentation**
  - Explicit LIVE mode confirmation workflow, periodic broker-truth reconciliation, `403 IP_NOT_ALLOWED` & `503 UNDER_MAINTENANCE` resilience, static IP check endpoint.
  - `Dockerfile.backend`, `Dockerfile.frontend`, `docker-compose.yml` (with PostgreSQL option for VPS deployment).
  - Full `README.md` (Sahi API key creation, static IP registration, Docker/VPS deployment), full test run across the entire suite.
