# Sahi Broker API & Python SDK — Technical Notes

> Summarized directly from the official Sahi documentation (`https://docs.sahi.com/llms-full.txt`, covering `/api/v1/reference/*` and `/sdk/python/*`). All endpoints, field names, enums, units, and constraints below match the documented v1 contract.

---

## 1. Hosts & Base Paths

- **Auth Host (`apis.sahi.com`)**: Serves `POST /api/v1/apikeys/token` (token minting). Uses `PascalCase` error codes.
- **API Host (`direct.sahi.com`)**: Serves REST endpoints under `/v1/...` and WebSockets under `WSS /v1/stream/...`. Uses `SCREAMING_SNAKE_CASE` error codes.
- **Assets Host (`assets.sahi.com`)**: Serves the daily scrip master CSV at `https://assets.sahi.com/external/instruments.csv` (overridable via `SAHI_SCRIP_MASTER_URL`).
- **Official Python SDK**: `pip install sahiapi` (`>=0.5.0` required for full `QuoteTick` / `DepthTick` fields, `>=0.3.0` for TOTP). Exposes `SahiAPI`, `SahiFeed`, `get_access_token`, `token_expires_at`, `token_scopes`, and typed exception classes.

---

## 2. Authentication & Token Lifecycle

- **No OAuth redirect**: Auth uses an API Key (`pk_...`) and Secret (`sahi_sk_...`) created in the Sahi API Dashboard (max 5 active keys per account; revocation is immediate and retrospective across all minted tokens).
- **Key Types & Daily Approval**:
  - **Regular Key**: Must be manually approved in the Sahi dashboard each trading day (day runs **06:00 IST to 06:00 IST**). Minting an unapproved Regular key returns `403 Forbidden` (`SahiKeyNotApprovedException`). Do NOT pass `totp` for a Regular key (`400 InvalidRequest`).
  - **TOTP Key**: Self-approves on the first valid 6-digit RFC 6238 code of the trading day (`totp` string field in mint request). Supports unattended automated minting via `pyotp.TOTP(totp_secret).now()`. Clock drift > ±1 30s step returns `401 InvalidTotp` with `server_time`.
- **Mint Endpoint**: `POST /api/v1/apikeys/token`
  - Body: `{"key_id": "pk_...", "secret": "sahi_sk_...", "scopes": [...], "totp": "042917"}` (`scopes` optional to narrow key's fixed scopes; `totp` required only for TOTP keys).
  - Response `200 OK`: `access_token` (JWT Bearer), `token_type` (`"Bearer"`), `expires_in` (seconds), `expires_at` (RFC 3339 timestamp at next `06:00:00+05:30`), `scope` (space-separated).
- **Token Expiry & Rotation**:
  - Every token expires at **06:00 IST**. There are **no refresh tokens**; a fresh token must be minted after expiry.
  - **Token Reuse**: Persist the token securely across restarts until expiry (within 1-minute safety buffer) because minting has strict limits:
    - Per-minute mint limit (`429 TooManyRequests`, no `Retry-After` → wait 60s).
    - **100 tokens per key per trading day** (`429 MintLimitReached`, `Retry-After` runs to 06:00 IST).
  - Wrong TOTP codes >10/min trigger `429` for up to 60s.
- **Scopes** (fixed at key creation; tokens can only narrow them):
  - `orders.write`, `orders.read`, `positions.read`, `holdings.read`, `funds.read`, `profile.read`, `marketdata.read`.

---

## 3. Static IP & Maintenance Window

- **Static IP Enforcement**:
  - Only **order write** endpoints (`POST /v1/orders`, `PUT /v1/orders/{order_id}`, `DELETE /v1/orders/{order_id}`) require requests from a registered static IP (IPv4 or IPv6, up to 2 slots—primary & secondary—at account level, locked 7 days after change).
  - Unregistered IP returns `403 IP_NOT_ALLOWED` (`SahiIpNotAllowedException`).
  - Read endpoints (`GET /v1/...`, `POST /v1/margins/*`) and both WebSocket streams are **not** IP-checked.
- **Daily Maintenance Window (04:45–07:00 IST)**:
  - During OMS beginning-of-day processing, `POST /v1/margins/order` and `POST /v1/margins/basket` return `503 UNDER_MAINTENANCE` (`SahiMaintenanceException`). Retry after 07:00 IST.
  - Market hours for NSE/BSE cash & F&O: **09:15–15:30 IST** on trading days. `REGULAR` orders placed outside market hours are rejected with `422 VALIDATION_FAILED`.

---

## 4. Core Conventions & Units

- **Money / Prices**: Integer **paise** in all REST & WebSocket payloads (e.g., ₹2,499.55 = `249955`). Sending decimals fails with `422 VALIDATION_FAILED`. Convert paise ↔ rupees strictly at the `BrokerAdapter` boundary.
- **Quantities**: Integer **units**, never lots (e.g., 1 NIFTY lot of 65 = `qty: 65`). Must be a multiple of `lot_size` and `<= freeze_quantity` (when `freeze_quantity > 0`).
- **Timestamps**: Integer UTC epoch milliseconds (except `expiry` in option chain / expiries which is `YYYY-MM-DD` IST, and `expiry_date` in scrip master CSV which is `DD-MM-YYYY`).
- **Identifiers**: `order_id`, `exchange_order_id`, `user_id` are opaque JSON **strings** (can exceed JS `MAX_SAFE_INTEGER`). `instrument_id` is an **integer** (`id` column from scrip master).
- **Instrument Addressing**:
  - **Order & Margin APIs** use `exchange_segment` (`NSE`, `NFO`, `BSE`, `BFO`) + `symbol` (from scrip master `symbol` column).
  - **Market Data APIs & Tick Stream** use `instrument_id` (Sahi's integer `id`, **not** the exchange `token`). Indices have no `symbol` and are identified by `company_name` (e.g., `"Nifty 50"`) and `instrument_type == "IDX"`.

---

## 5. Scrip Master (`https://assets.sahi.com/external/instruments.csv`)

- Refreshed daily before pre-open (~06:00 IST); immutable for the trading day.
- Header columns (read by name):
  `id, isin, symbol, company_name, series, underlying_symbol, exchange, segment, token, instrument_type, option_type, expiry_date, strike_price, lot_size, tick_size, freeze_quantity, price_precision, price_multiplier`
- **Unit mismatch warning**: In the CSV, `strike_price` and `tick_size` are **decimal rupees** (strings, e.g., `"0.05"`), and `expiry_date` is `DD-MM-YYYY`. In the REST/WS APIs, prices/strikes are **integer paise** and expiries are `YYYY-MM-DD`.
- `freeze_quantity`: `0` means unrestricted; otherwise single order `qty <= freeze_quantity`. Larger quantities must be sliced into multiple orders client-side.

---

## 6. REST Endpoints & Enums

### Orders
- **Enums**:
  - `exchange_segment`: `NSE`, `NFO`, `BSE`, `BFO`
  - `txn_type`: `B` (buy), `S` (sell)
  - `order_type`: `LMT`, `MKT`, `SL-LMT`, `SL-MKT`
  - `product`: `C` (Delivery: NSE/BSE), `I` (Intraday: NSE/BSE/NFO/BFO), `M` (Carry-forward F&O: NFO/BFO), `F` (MTF: NSE only)
  - `validity`: `DAY`, `IOC`
  - `variant`: `REGULAR` (default), `AMO` (`LMT` / `SL-LMT` only, placed when market closed; appears as `Open` with `placed_at: null` until exchange open)
  - `status`: `Open`, `OpenPartial`, `PartialFilled`, `Completed`, `Cancelled`, `Rejected`
- **Endpoints**:
  - `POST /v1/orders` → `201 Created`: `{"order_ids": ["..."]}` (always a list, may have >1 entry).
    - **No `client_order_id` exists in Sahi API**: Timeout recovery must match `GET /v1/orders` on `(symbol, txn_type, qty, created_at >= sent_at - 5000)`.
    - **Market Protection (SEBI rule)**: `MKT` / `SL-MKT` orders require protection (`market_protection` omitted or `-1` = auto tiered %, or `0.01`–`100`; `0` is rejected). Converted one-shot on the server to `LMT` / `SL-LMT` and reported as such in `GET /v1/orders`.
    - Acceptance (`201`) != exchange acceptance: tick size & price band are checked asynchronously; check `status` / `rejection_reason`.
  - `PUT /v1/orders/{order_id}` → `200 OK`: `{"order_id": "..."}`. Modifiable states: `Open`, `OpenPartial`.
  - `DELETE /v1/orders/{order_id}` → `204 No Content`. Cancellable states: `Open`, `OpenPartial`.
  - `GET /v1/orders` → `200 OK`: `{"orders": [...]}` (all today's orders).
  - `GET /v1/orders/{order_id}` → `200 OK`: single order object.
  - `GET /v1/orders/{order_id}/trades` → `200 OK`: `{"trades": [...]}` (individual fills with `exchange_trade_id`, `qty`, `price`, `traded_at`).

### Portfolio, Account & Funds
- `GET /v1/positions` → `{"positions": [...]}` (includes squared-off positions with `net_qty: 0`, `realised_pnl`, `net_avg_price`, day/cf/open/total triples).
- `GET /v1/holdings` → `{"holdings": [...]}` (per ISIN with `instrument_ids`, `t1_qty`, `dp_qty`, `authorised_qty`, `net_qty`, nested today `position`; no LTP included—fetch via `/v1/marketdata/ltp`).
- `GET /v1/profile` → `{"user_id": "...", "name": "..."}`.
- `GET /v1/funds` → `{"available": {"stocks_delivery", "intraday_and_fno_selling", "options_buying": {"equity_fno", "mcx", "ncom"}}, "balance": {...}, "utilised": {...}, "option_premium": {...}}`.
- `POST /v1/margins/order` → `{"required_margin": int, "available_margin": int}`. Takes exact `place_order` body (not capped by `freeze_quantity`).
- `POST /v1/margins/basket` → `{"required_margin": int, "available_margin": int}` for `{"legs": [...]}` (1–10 legs, netted margin).

### Market Data
- `GET /v1/marketdata/ltp?i=<id>&...` (up to 100 `i` params) → `{"data": {"<id>": {"last_trade_price", "last_trade_time"}}}`.
- `GET /v1/marketdata/quotes?i=<id>&...` (up to 100 `i` params) → `{"data": {"<id>": {...}}}` (OHLC, `prev_close_price`, `dpr_upper`/`dpr_lower`, `yearly_high`/`low`, `open_interest`, `best_buys`/`best_sells`, `total_buy_qty`/`total_sell_qty`).
- `GET /v1/marketdata/candles?instrument_id=...&size=...&from=...&to=...&include_partial=...&oi=...`
  - `size` enum (case-sensitive): `1m`, `3m`, `5m`, `15m`, `30m`, `1h`, `1d`.
  - Max **2500 candles** per response; `has_more: true` if clipped at start → page backward using `to = first_ts - 1` (SDK `get_candle_history()` handles paging).
- `GET /v1/marketdata/optionchain/expiries?underlying_id=...` → `{"expiries": ["YYYY-MM-DD", ...]}`.
- `GET /v1/marketdata/optionchain?underlying_id=...&expiry=...` → `underlying_id`, `expiry`, `last_price`, `strikes[]` with `strike` (paise), `ce`, `pe` (LTP, OI, top bid/ask, `implied_volatility` %, `greeks` `{delta, gamma, theta, vega}`).

---

## 7. Rate Limits (Per Endpoint Group)

Every `429 RATE_LIMITED` response includes `Retry-After` (whole seconds). Never shard across keys.

| Endpoint Group | /sec | /min | /day |
|---|---|---|---|
| Order writes (`POST/PUT/DELETE /v1/orders*`) | 10 | 250 | 10,000 |
| Order reads (`GET /v1/orders*`) | 5 | 250 | 10,000 |
| `GET /v1/positions` | 5 | 250 | 10,000 |
| `GET /v1/holdings` | 5 | 250 | 10,000 |
| `GET /v1/funds` | 1 | — | — |
| Margins (`POST /v1/margins/order`, `basket`) | 5 | 250 | 10,000 |
| `GET /v1/profile` | 1 | — | — |
| `GET /v1/marketdata/ltp` | 1 | — | — |
| `GET /v1/marketdata/quotes` | 1 | — | — |
| `GET /v1/marketdata/candles` | 2 | 250 | 100,000 |
| `GET /v1/marketdata/optionchain` | 2 | 120 | 20,000 |
| `GET /v1/marketdata/optionchain/expiries` | 5 | 250 | 10,000 |
| WS upgrades (`WSS /v1/stream/orders`, `marketdata`) | 5 | 250 | 10,000 |

- Note: SDK automatically retries a `GET` on `429` once if `Retry-After <= 5s`; it **never** retries `POST` or order writes. Our central rate limiter should proactively pace requests per bucket to avoid hitting `429`.

---

## 8. WebSocket Streams (`SahiFeed`)

- **Shared Rules**:
  - Authenticated via `Authorization: Bearer <token>` on upgrade handshake.
  - Max **5 concurrent connections** per account (orders) / per token (marketdata) → `4429` if exceeded.
  - Server pings every **30s**, expects pong within **15s** → `4408` timeout.
  - Token expiry closes socket with **`4401`** (`SahiFeedAuthExpiredException`) → mint fresh token and create a **new** `SahiFeed` instance.
  - Scope error closes with **`4403`** (`SahiFeedForbiddenException`).
  - Nothing is replayed while disconnected.
- **`WSS /v1/stream/orders` (JSON text frames)**:
  - No subscribe message; scoped to JWT `sub`.
  - **Stream + Snapshot pattern**: Connect WS → fetch `GET /v1/orders` → buffer arriving WS frames during snapshot → reconcile by `order_id` keeping highest `last_modified_at`. Repeat on every reconnect (`on_connect` callback in `SahiFeed.subscribe_order_updates`).
- **`WSS /v1/stream/marketdata` (Protobuf binary frames, decoded by `SahiFeed`)**:
  - Modes: `LTP` (`LtpTick`), `QUOTE` (`QuoteTick`), `DEPTH` (`DepthTick`).
  - Max **1000 subscribed `instrument_id`s** per connection by default.
  - Connection-local subscriptions: `SahiFeed` automatically reconnects and re-subscribes on network/heartbeat drops (`4408`), and caches latest values via `last_ltp()`, `last_quote()`, `last_depth()`.
  - Every tick is a full snapshot (newest wins). Outside market hours, sends one snapshot tick with last price, then waits until next session.
