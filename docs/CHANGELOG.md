# Changelog

## [Unreleased - Stabilization Mode]

### Fixed — Gemini AI Provider Error Diagnostics, Schema Conversion & Test Connection
- **Sanitized Error Extraction (`AiProviderHttpError`, `_post_http_json`)**: Replaced `resp.raise_for_status()` so full Gemini/Anthropic JSON error payloads (`error.code`, `error.status`, `error.message`, `error.details`), HTTP status, classification (`INVALID_KEY`, `MODEL_NOT_FOUND`, `QUOTA_EXCEEDED`, `BAD_REQUEST`, `PROVIDER_ERROR`), and shortened requests with trimmed & masked API keys are logged, stored in `AiAuditRecord`, and returned to UI.
- **Gemini 3.5 Compatibility & Schema Fallback**: Updated default `gemini_model` to `gemini-3.5-flash-lite` (replacing deprecated `gemini-2.5-flash`), bumped `ai_timeout_seconds` to `30.0`, added `to_gemini_schema()` (stripping `additionalProperties`, `$ref`, `$defs`, `minimum`, `maximum`, `maxItems`), and added automatic fallback to `responseMimeType="application/json"` on HTTP `400 BAD_REQUEST` schema rejections.
- **Test Connection (`POST /api/ai/test-connection`)**: Added backend tiny `"OK"` probe + **Test Connection** UI button & error inspector in `SettingsPage`, `AiAnalystPanel`, and Audit tab (`61 passed` + `npm.cmd run build`).

### Added — AI Analyst Module (Backend Anthropic Claude, Sanity Checks, Second Opinion & R-Multiple Tracker)
- **Structured Market Snapshot (`ai_analyst_snapshot.py`)**: Builds compact JSON snapshots (`~100` OHLCV candles, EMA 9/21, RSI 14, VWAP, Supertrend, ATR 14, ADX 14, Bollinger Bands, PDH/PDL/PDC, Today O/H/L, ORB 15m/30m, nearest S/R, option spot trend/ATM premiums/OI/PCR/IV, open position/SL, and market regime), plus optional chart `<canvas>` screenshot toggle.
- **Backend-Only Anthropic Messages Integration (`ai_analyst_service.py`, `api/ai_analyst.py`)**:
  - Configurable Claude or Google Gemini provider/model ID (`gemini-2.5-flash` / `claude-sonnet-5-5` via backend `GEMINI_API_KEY` / `ANTHROPIC_API_KEY`), `max_calls_per_minute`, `daily_call_limit`, `daily_cost_limit_usd`, TTL cache, and timeout, keeping all API keys strictly on the backend.
  - Validates strict JSON schema (`action`, `confidence`, `entry_low`/`entry_high`/`entry_price`, `stop_loss`, `targets`, `risk_reward`, `key_reasons` max 4, `invalidation`, `regime_comment`) and runs ATR/side/distance/min-R:R sanity checks; degrades cleanly to `"AI unavailable"` on timeout or invalid responses.
  - Suggestion-only guarantee: **AI never places orders automatically**; **Send to approval** routes through `ApprovalService` + `RiskEngine` + `Approve each trade`.
  - Attaches **AI Second Opinion** badges (`AGREE` / `CAUTION` / `DISAGREE`) onto strategy approval cards with `show_only` vs `block_strong_disagree` policy in Settings.
  - Tracks every AI suggestion (`TARGET_HIT`, `SL_HIT`, `EXPIRED`, `pnl_r`) in SQLite (`AiSuggestionRecord`, `AiAuditRecord`), computing win rate, average R, and **Strategy Alone vs Strategy Filtered by AI** per strategy & timeframe, plus full prompt/response/token/cost/latency audit logs.
- **UI**: Added `AiAnalystPanel` side-by-side with `ChartPanel` (including dashed Entry/SL/Target overlays on chart), second-opinion badge in `TradeApprovalModal`, and AI settings card in `SettingsPage`.
- **Verified By**: `tests/test_phase13_ai_analyst.py` (`58 passed` across full suite) & `npm.cmd run build`.

### Added — User-Approved Strategy Execution & NO_TRADE Market-Regime Filter
- **User-Approved Execution (`ApprovalService`, `TopBar`, `TradeApprovalModal`)**:
  - Added 3 strategy placement modes (`OFF` / `APPROVE` / `AUTO`), defaulting to **`APPROVE`** (`AUTO` disabled unless explicitly confirmed via `confirm_auto=true` / confirmation dialog; **LIVE** remains locked).
  - Pre-card Risk Engine checks run before queuing signals; confirmation cards display contract, side, lots + quantity, entry/SL/target, risk in ₹, R:R ratio, margin required, firing reasons, countdown timer, Web Audio chime toggle, and Telegram alerts.
  - Supports **Approve**, **Modify** (`qty`, `sl_trigger_price`, `target_price`), and **Reject**, re-validating Risk Engine checks and price drift at approval time before routing through `OrderManager` + `ProtectiveOrderManager` and writing timestamped `AuditLog` + `StrategySignal` entries.
- **`NO_TRADE` State & Market-Regime Filter (`regime.py`, `StrategyRunner`, `StrategyContext`, `BacktestEngine`)**:
  - Strategies can emit `BUY`, `SELL`, or `NO_TRADE` (`ctx.no_trade(...)` / `ctx.check_regime(...)`) with human-readable reasons (`NO TRADE: sideways, ADX 14`, low volatility, wide spread, high-impact event day, close to expiry, outside IST window, daily loss limit).
  - Classified `TRENDING` / `SIDEWAYS` / `VOLATILE` via ADX + ATR% + VWAP behaviour with editable thresholds in `StrategiesPage`, live per-strategy state & filter-block counts in `StrategySignalsPanel`, and **With Filters vs Without Filters** comparison in `BacktestPage`.
  - Verified via `tests/test_phase12_approval_and_no_trade.py` (`54 passed` across full suite) & `npm.cmd run build`.

### Added / Fixed — Automatic Broker-Side Protective SL, Virtual OCO & Restart Recovery
- **Broker-Side Protective SL & Virtual OCO (`ProtectiveOrderManager`)**:
  - Added `ProtectiveBracket` SQLite persistence (`tables.py`) and `ProtectiveSpec` (`broker/base.py`, `OrderManager`, `StrategyRunner`, `OrderTicketModal`).
  - Automatically places Sahi `SL-MKT` (`market_protection=-1`) or tick-snapped buffered `SL-LMT` orders on every filled entry (including `OpenPartial` / `PartialFilled` partial fills, dynamically resizing SL/Target qty as remaining slices fill).
  - Retries rejected/failed SL placements up to 3x (buffer widening + `SL-MKT -1` fallback for illiquid options) and executes immediate `MKT` emergency square-off + Telegram `URGENT_SL_FAILED_SQUAREOFF` alert if all attempts fail.
  - Enforces software virtual OCO (Target fill cancels SL; SL fill cancels Target), modifies trailing SL orders directly on the broker via `modify_order`, cancels resting SL/Target before time/EOD square-offs, and reconciles open brackets/naked positions on startup (`reconcile_startup_brackets`).
  - Added `PaperBroker.simulate_partial_fill()`, `POST /api/orders/paper/test-lifecycle`, and **System Health -> Run PAPER SL / OCO Test** button (`broker_sl` checklist item now green; **LIVE** stays locked).
  - Verified with `tests/test_phase11_protective_sl_oco.py` (`50 passed`).

### Added / Fixed — Live Chart Pipeline, 100% Sahi Source Audit & Latency Optimization
- **Data Source Audit & Attribution**: Confirmed 0 third-party market feeds across backend/frontend (`lightweight-charts` is canvas-only). Added explicit `source` (`sahi_ws` / `sahi_rest`) + `received_at_ms` on `TickDTO`, a `Data Source: 100% Sahi API (WS + REST)` badge in System Health, and hover tooltips showing source + tick age across charts, watchlist, positions, and option chain.
- **Live Chart Fix (`ChartPanel`, `ChartWorkspacePanel`, `OptionChartsView`)**:
  - Normalized `last_trade_time` epoch seconds vs milliseconds in `SahiBrokerAdapter._parse_tick` & `CandleService.on_tick`.
  - Fixed `ChartWorkspacePanel` (`Charts 4X`) rebuilding the entire Lightweight Charts instance on every tick; now applies incremental `series.update()` only.
  - Replaced UTC epoch floor alignment with NSE `09:15 IST`-anchored `alignBucketMs` (`utils/chartTime.ts`), keyed `liveCandles` per `(instrument_id, timeframe)` in Zustand, auto-subscribed active chart/watchlist/position IDs, fixed `"Completed"` order marker filter, and fixed `CandleService.get_candles()` stale-gap skip at `>= 50` bars.
- **Performance & Queue Coalescing**:
  - Replaced per-tick 9-message EventBus spam with an 8 Hz (`125ms`) coalescing `market_batch` broadcaster (`EventBus`), eliminating queue overflows and dropped frames (`0` dropped frames across 500/1000 ticks).
  - Moved rotating file logging onto non-blocking stdlib `QueueHandler` + `QueueListener`, indexed `PaperBroker._open_order_ids`, guarded empty `StrategyRunner` tick dispatch, and added live pipeline + CPU/RAM/lag telemetry to **System Health**.

### Added — Step #1 (Health Visibility, Documentation & LIVE Safety Lock)
- Added stabilization governance files: `docs/BUGS.md`, `docs/CHANGELOG.md`, `docs/TEST_CHECKLIST.md`.
- Added **System Health** page (`GET /api/system/health`, `POST /api/system/verify-checklist`) displaying live REST auth status, token expiry countdown, market feed state & reason, order feed status, last tick timestamp, rolling tick rate (`ticks/sec`), active subscriptions vs Sahi `1000` limit, server latency, PAPER/LIVE mode & lock state, rate limiter usage, and last 20 system errors.
- Added rolling `tick_rate_per_sec` tracking in `MarketDataService` and recent error ring buffer (`get_recent_errors(limit=20)`) in `EventBus`.
- Locked **LIVE** execution mode by default at backend boot (`live_locked_by_default=True`) behind an explicit `POST /api/auth/live-unlock` gate and code-computed **Go-Live Checklist** (`orders.write` scope, static IP check, broker SL after entry policy, reconciliation verified, kill switch tested, max loss risk limits configured, and 1-lot test plan).

## [f949026] — Self-Healing Feed Diagnostics & Strict PAPER Margin Isolation
- Replaced binary feed staleness check with explicit `FeedState` (`CONNECTED` / `DEGRADED` / `RECONNECTING` / `DISCONNECTED`), `status_reason`, per-instrument `_last_tick_at_by_id`, backoff auto-reconnect, REST quote fallback (`ensure_fresh_quote`), `POST /api/marketdata/reconnect`, and UI diagnostic tooltip + Reconnect button.
- Isolated PAPER mode margin quotes (`OrderManager`, `OptionsService`, `PaperBroker`) from live Sahi funds/margin endpoints while signed in; added `PAPER` badges on dashboard/ticket, charge-inclusive delivery margin, F&O `estimated` labels, breakdown UI, and `POST /api/account/paper/reset` + Settings control.

## [79f0b8d] — Order Ticket Lots UX & Smart Instrument Search
- Switched F&O order ticket input to lots (`lots * lot_size`), code lot-multiple validation, scrip master staleness warning, and toast grouping.
- Implemented token-based in-memory search across 100k+ instruments excluding expired contracts.
