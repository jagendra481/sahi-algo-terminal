# Bugs & Known Weak Spots Tracker

Maintained in **stabilization mode**. All fixed items include root cause, resolution, and automated test verification. Open items match the code audit backlog.

---

## Fixed Bugs

### [BUG-007] AI Analyst Gemini Provider Failed With Hidden Error Details (`Client error ... Bad Request/Not Found`)
- **Reported Symptom**: Running AI Analyst with provider `gemini` failed with a generic raw httpx error (`Client error '400 Bad Request' for url https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent` or `404 Not Found`), hiding Google's actual JSON error body (`error.code`, `error.status`, `error.message`, `error.details`).
- **Root Cause**:
  1. `_post_gemini` / `_post_anthropic` in `backend/app/services/ai_analyst_service.py` called `resp.raise_for_status()`, discarding the provider's JSON error body and logging only httpx's summary string.
  2. Default `gemini_model` was set to `gemini-2.5-flash`, which returns `404 NOT_FOUND` for new keys (`"This model models/gemini-2.5-flash is no longer available to new users. Please update your code to use models/gemini-3.5-flash-lite..."`).
  3. Default `ai_timeout_seconds` (`20.0`) could also timeout during structured `responseSchema` decode on Gemini 3.5 thinking models.
- **Fix**:
  - Added unified `_post_http_json()` error parser (`AiProviderHttpError`) capturing full HTTP status, classified category (`INVALID_KEY`, `MODEL_NOT_FOUND`, `QUOTA_EXCEEDED`, `BAD_REQUEST`, `PROVIDER_ERROR`), `error.code`, `error.status`, `error.message`, `error.details`, full raw JSON body, and masked/shortened `sanitized_request` (API key stripped/masked, NEVER logged raw).
  - Updated default `gemini_model` to `gemini-3.5-flash-lite` (with `gemini-3.5-flash`, `gemini-flash-latest`, `gemini-pro-latest` in model selector) and bumped default `ai_timeout_seconds` to `30.0`.
  - Added `to_gemini_schema()` converter stripping unsupported JSON Schema keywords (`additionalProperties`, `$schema`, `$ref`, `$defs`, `oneOf`, `minimum`, `maximum`, `maxItems`) + automatic one-shot fallback to `responseMimeType="application/json"` without `responseSchema` if Gemini rejects a schema with HTTP `400`, while validating strict `AiStructuredOutput` on the backend.
  - Added `POST /api/ai/test-connection` (`"Reply with the word OK."` probe) and **Test Connection** button + expandable provider error/sanitized request viewer in Settings and the AI Analyst panel & Audit tab.
- **Tested By**: `tests/test_phase13_ai_analyst.py` (`61 passed` across full suite), live `test_connection()` calls, & `npm.cmd run build`.

### [BUG-006] Go-Live Blocker: Exits Were Software-Only Without Automatic Broker-Side SL / OCO
- **Reported Symptom**: Go-Live checklist showed `"SL placed at broker automatically after every entry"` red because exits only existed in `StrategyRunner._check_exits()` in memory — if the backend restarted or the tick stream stalled, open LIVE positions had no exchange-resting SL.
- **Root Cause**: Sahi OMS exposes single-leg orders (`LMT`, `MKT`, `SL-LMT`, `SL-MKT` — no native bracket/cover/OCO), and `OrderManager` / `StrategyRunner` did not persist bracket state or automatically place, resize, trail-modify, OCO-cancel, or recover broker-side SL/Target orders.
- **Fix**:
  - Built `ProtectiveOrderManager` (`backend/app/services/protective_orders.py`) + persisted `ProtectiveBracket` SQLite table (`backend/app/models/tables.py`).
  - Automatically places protective `SL-MKT` (SEBI `-1` auto market protection) or tick-snapped buffered `SL-LMT` for exact filled quantity on `OpenPartial`/`PartialFilled`/`Completed` entry fills, resizing resting SL orders cleanly on additional partial fills, plus paired `LMT` targets with virtual OCO cancellation.
  - Retries failed/rejected SL placements (widening buffers and falling back to `SL-MKT -1` on thin/illiquid contracts) and immediately places an emergency `MKT` (`market_protection=-1`, `is_exit=True`) square-off + fires an urgent Telegram/console alert (`URGENT_SL_FAILED_SQUAREOFF`) if all 3 attempts fail.
  - Modifies resting broker SL orders directly via `modify_order()` when trailing SL ratchets tighter, cancels resting SL/Target orders cleanly prior to time/EOD square-offs, and runs `reconcile_startup_brackets()` on server restart to re-attach tracked brackets or urgently alert & protect naked broker positions.
  - Added `simulate_partial_fill` / `simulate_reject_order` in `PaperBroker`, `POST /api/orders/paper/test-lifecycle` + UI controls in `OrderTicketModal` & **System Health**, and flipped the `broker_sl` Go-Live checklist gate green (keeping **LIVE** locked).
- **Tested By**: `tests/test_phase11_protective_sl_oco.py` (`50 passed` across full suite) & `npm.cmd run build`.

### [BUG-005] Charts Not Updating Live & Server Queue Saturation Under Ticks
- **Reported Symptom**: Live charts appeared frozen or lagged severely, server felt slow, and user suspected non-Sahi price data.
- **Root Cause**:
  1. `ChartWorkspacePanel.tsx` included `candles` in the `createChart()` `useEffect` deps, destroying and rebuilding the entire Lightweight Charts canvas + indicators on every tick; `ChartPanel.tsx` never auto-subscribed its active symbol; `useTerminalStore` kept a single `liveCandle` slot across charts; frontend aligned bars to UTC epoch (`Date.now()`) instead of `09:15 IST`, misaligning `15m`/`1h` bars.
  2. `CandleService.on_tick()` published 8 separate `candle_update` frames + 1 `tick` frame = **9 EventBus messages per tick**, overflowing the `500`-item WS queue (`4,000` dropped frames out of `4,500` in 500-tick benchmark!).
  3. Synchronous `RotatingFileHandler` logging, `PaperBroker.on_tick()` full-order scans, and unguarded `StrategyRunner.on_tick()` tasks added unnecessary per-tick event-loop work.
  4. Audited all HTTP/WS calls: 100% of market data came from Sahi (`sahiapi`), zero third-party price feeds exist, though UI lacked explicit source badges/tooltips.
- **Fix**:
  - Normalized epoch seconds/ms in `SahiBrokerAdapter._parse_tick()` & `CandleService.on_tick()`, fixed `get_candles()` gap fill, and fixed `"Completed"` chart marker casing.
  - Added 8 Hz (`125ms`) coalescing `market_batch` broadcaster in `EventBus`, `QueueHandler` async logging, `_open_order_ids` indexing in `PaperBroker`, and `active_count > 0` strategy guard.
  - Switched `ChartPanel`, `ChartWorkspacePanel`, and `OptionChartsView` to incremental `series.update()` with IST-anchored `alignBucketMs`, multi-chart `liveCandles` map, auto-subscription on load/switch, Sahi source tooltips, and end-to-end pipeline debug counters on System Health.
- **Tested By**: `tests/test_phase10_sahi_source_and_live_charts.py` (`44 passed`), `npm.cmd run build`, and before/after 500-tick pipeline benchmark.

### [BUG-004] PAPER Mode Order Ticket Margin Check Leaked Real Sahi Account Funds
- **Reported Symptom**: In PAPER mode (while signed into Sahi for market data), `OrderTicketModal` `Check Margin` displayed real Sahi balance (`Avail ₹3,392.01`) instead of PAPER balance (`₹10,00,000`).
- **Root Cause**: `OrderManager.quote_order_margin()`, `OrderManager.quote_basket_margin()`, and `OptionsService.quote_basket_margin()` checked `execution_mode == "PAPER" and not is_authenticated` before falling through to `self._broker.get_order_margin()` / `get_basket_margin()`.
- **Fix**: Enforced `if self._auth.execution_mode == "PAPER":` first in `order_manager.py` and `options_service.py` so Sahi funds/margin/order endpoints are never called in PAPER mode; added delivery charges (`qty * price + est. charges`), F&O `"estimated"` label, full margin breakdown in `OrderTicketModal`, `PAPER` badges on `AccountTiles`, and `POST /api/account/paper/reset` + Settings balance reset UI.
- **Tested By**: `tests/test_phase8_feed_and_paper_margin.py::test_paper_mode_margin_isolation_breakdown_and_reset` (`40 passed`).

### [BUG-003] `MKT FEED` Stayed Yellow During Market Hours & Blocked Orders With `RISK_STALE_FEED`
- **Reported Symptom**: During `OPEN` market hours (`09:15–15:30 IST`), `MKT FEED` stayed yellow and orders failed with `RISK_STALE_FEED`.
- **Root Cause**:
  1. `MarketDataService.is_feed_stale()` had no explicit state machine, returned `True` whenever `_last_tick_at` was `None` (even with `0` active subscriptions or after REST quote warmup) or whenever global ticks paused >15s.
  2. `RiskEngine.validate_order()` judged global staleness rather than the order's target instrument and did not attempt a REST `get_quotes` fallback.
  3. Non-fatal subscription batch errors tore down `_market_feed_connected`, and dropped `SahiFeed.consume()` threads lacked an auto-reconnect loop or manual UI reconnect button.
- **Fix**: Added `FeedState` (`CONNECTED` / `DEGRADED` / `RECONNECTING` / `DISCONNECTED`), `status_reason`, per-instrument `_last_tick_at_by_id`, subscription deduplication + `1000`-limit guard, backoff auto-reconnect + resubscription, REST quote fallback loop + pre-order `ensure_fresh_quote()`, `POST /api/marketdata/reconnect`, `GET /api/marketdata/feed-diagnostics`, and `MKT FEED` diagnostic tooltip + Reconnect button in `TopBar`.
- **Tested By**: `tests/test_phase8_feed_and_paper_margin.py::test_feed_state_machine_reconnect_and_targeted_stale_check` (`40 passed`).

### [BUG-002] F&O Order Ticket Blocked Valid Quantities (`step=65 min=1`)
- **Reported Symptom**: Typing `65` for NIFTY options triggered browser validation error *"The two nearest valid values are 1 and 66"*.
- **Root Cause**: `<input type="number" min={1} step={lotSize} />` counted valid steps from `1` (`1, 66, 131...`) instead of multiples of `lotSize`.
- **Fix**: Switched F&O ticket quantity to **LOTS** (`min=1, step=1` with `+/-` buttons and `lots * lotSize` preview), validated lot-size multiples in code, and grouped duplicate error toasts.
- **Tested By**: `tests/test_order_lot_validation.py`.

### [BUG-001] Instrument Search Missed NFO/BFO Derivative Contracts (`nifty 26000` Empty)
- **Reported Symptom**: Searching `nifty 26000` returned 0 results despite >100k loaded instruments.
- **Root Cause**: Scrip master CSV parsing & search query matching lacked multi-token AND search across underlying, strike, option type, expiry aliases, and normalized symbols.
- **Fix**: Rewrote `InstrumentService` with in-memory indexed metadata, expired contract filtering, multi-token search, category chips, expiry dropdown, and CE/PE filter.
- **Tested By**: `tests/test_instrument_search.py`.

---

## Open Weak Spots Backlog (Code Audit Order)

### 1. Market Feed
- **OPEN-FEED-01 (High)**: `AuthService.rotate_if_possible()` at 06:00:05 IST updates REST credentials without restarting `MarketDataService` / `SahiFeed`.
- **OPEN-FEED-02 (High)**: Startup/login opens `SahiFeed` with `0` subscriptions instead of auto-subscribing DB watchlist items, open positions, and active strategy symbols.
- **OPEN-FEED-03 (Medium)**: `CandleService.on_tick()` publishes 8 unthrottled `candle_update` WS messages per tick (`1s`..`1d`).
- **OPEN-FEED-04 (Medium)**: Fire-and-forget `asyncio.create_task(strategy_runner.on_tick(tick))` in `main.py` can swallow exceptions silently.

### 2. Instrument Mapping (Indices & Options)
- **OPEN-INST-01 (High)**: Hardcoded fallback IDs (`10854`, `10855`, `10856`, `12027`) and fallback lot sizes (`NIFTY=75` in `OptionChainPage.tsx`) remain in defaults alongside `MIDCPNIFTY`/`SENSEX` `fallback_id=0`.
- **OPEN-INST-02 (Medium)**: `InstrumentService._ensure_index()` invalidates only on `(db_count, bind_url)`.
- **OPEN-INST-03 (Low)**: Option chain strike merging compares raw floats (`row.strike` vs `c.strike_price`) without decimal strike normalization.

### 3. Charts & Watchlist
- **OPEN-CHRT-01 (High)**: `ChartPanel` symbol switch and initial Watchlist load do not call `subscribeInstruments()`, leaving ticks frozen if not subscribed elsewhere.
- **OPEN-CHRT-02 (High)**: `CandleService.get_candles()` skips Sahi historical fetch whenever `len(cached) >= 50`, leaving gaps after disconnects.
- **OPEN-CHRT-03 (Medium)**: Global Zustand `liveCandle` slot drops concurrent updates when multiple charts tick in the same frame.
- **OPEN-CHRT-04 (Low)**: `ChartPanel` recreates the Lightweight Charts canvas on every timeframe click.

### 4. Paper Engine (Positions, P&L, Margin)
- **OPEN-PPR-01 (High)**: `PaperBroker` positions, cash, trades, and resting open orders live only in RAM and reset on backend restart.
- **OPEN-PPR-02 (High)**: `PaperBroker.get_funds()` blocks `100%` notional on `NFO`/`BFO` (`product="M"`) open positions instead of realistic ~20% F&O SPAN approximation.
- **OPEN-PPR-03 (Medium)**: `PortfolioService.square_off_position()` in PAPER mode omits `instrument_id`, `ltp`, and `OrderRecord` DB persistence.

### 5. Order Ticket & Risk Engine
- **OPEN-RISK-01 (Critical)**: `OrderManager.place_order()` passes empty `positions = []` (`day_pnl = 0`, `open_positions = 0`) in `LIVE` mode, bypassing daily loss and max position limits.
- **OPEN-RISK-02 (High)**: `PortfolioService.square_off_position()` bypasses `OrderManager` freeze-quantity slicing (`slice_quantity`).
- **OPEN-RISK-03 (Medium)**: Runtime risk limit updates and kill-switch state reset to `.env` defaults on restart.
- **OPEN-RISK-04 (Low)**: `OrderTicketModal` sends `price: 0` on offline `MKT` margin checks when `effectiveLtp` is known locally.

### 6. Strategy Engine
- **OPEN-STRAT-01 (Critical)**: `StrategyRunner._execute_signal()` omits `is_exit=sig.is_exit` when calling `OrderManager.place_order()` and double-counts signals against `RiskEngine.max_orders_per_minute`.
- **OPEN-STRAT-02 (High)**: Starting a strategy does not subscribe its symbols or warm historical candles, and `_execute_signal()` hardcodes `lot_size=1`.
- **OPEN-STRAT-03 (High)**: `RUNNING` strategies persisted in SQLite are not restored cleanly on backend reboot.
- **OPEN-STRAT-04 (Medium)**: SL exits are software-only; automatic broker-side `SL` order placement after entry is not yet implemented.

### 7. Backtesting
- **OPEN-BT-01 (Medium)**: Python-mode backtest slices `df.iloc[:i+1]` with threadpool overhead per bar ($O(N^2)$) and does not enforce available cash sufficiency on `fixed_qty` entries.
- **OPEN-BT-02 (Low)**: Sahi `1m` minimum history and expired F&O contract limitations should surface explicit messages for all segments.

### 8. Live Order Flow
- **OPEN-LIVE-01 (Critical)**: Broker-side SL placement after LIVE fill is missing (tracked in `OPEN-STRAT-04`).
- **OPEN-LIVE-02 (High)**: `ReconciliationService` flags manual LIVE trades as `RECONCILE_MISMATCH` because it compares Sahi positions only to `StrategyRunner.open_legs` and does not reconcile pending orders.
- **OPEN-LIVE-03 (Resolved in #1 -> Verify)**: LIVE mode must remain locked until explicit Go-Live checklist verification and user unlock.
