# Changelog

## [Unreleased - Stabilization Mode]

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
