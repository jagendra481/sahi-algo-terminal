# SahiQuant — Algorithmic Trading Platform for Indian Markets

Production-grade algorithmic trading terminal for **NSE, BSE, NFO, and BFO** powered by the **Sahi Broker API (`sahiapi`)**, **FastAPI**, **React + TypeScript**, and **TradingView Lightweight Charts**.

> **Safety First**: The platform always boots into **PAPER** mode using live market data with simulated fills. Switching to **LIVE** mode requires an explicit confirmation dialog each session.

---

## Architecture Overview

- **`backend/app/broker/`**: `BrokerAdapter` interface, `SahiBrokerAdapter` (strict paise ↔ rupees boundary, token cache, `SahiFeed` WebSocket bridge), `CentralRateLimiter` (exact Sahi per-endpoint `1s / 1m / 1d` budgets + `Retry-After`), and `PaperBroker` (live-tick matching & Indian brokerage/STT/GST estimator).
- **`backend/app/services/`**: `AuthService` (`06:00 IST` token expiry & TOTP rotation), `InstrumentService` (daily scrip master CSV indexer), `MarketDataService` (single shared `SahiFeed` stream), `CandleService` (`1s`–`1d` aggregator), `OrderManager` (idempotency, freeze-qty slicing, timeout recovery), `ReconciliationService`, `AlertService`, and `ReportService`.
- **`backend/app/strategy_engine/`**: 17+ indicators + custom hook, candlestick & price-action detectors, recursive Visual Rule Builder (`AND`/`OR`/`NOT`, `crosses_above`, `within_n_bars`), sandboxed Python `BaseStrategy` runner (AST whitelist + wall-clock timeout guard), and 15 cloneable templates (including multi-leg options).
- **`backend/app/backtest/`**: Bar-by-bar backtester with slippage, Indian taxes/charges, CAGR/Sharpe/Sortino/MaxDD/monthly heatmap, and grid-search optimizer with overfitting warnings.
- **`backend/app/risk/`**: Hard backend pre-trade safeguards (Global Kill Switch, max daily/strategy loss, max position/order value, fat-finger protection, trading windows, EOD square-off, stale-feed block).
- **`frontend/`**: Dark-first trading terminal (`#0B0E14`) with Light toggle, TradingView Lightweight Charts, L2 hover depth Watchlist, Manual Order Ticket with margin check, Option Chain with IV & Greeks, Visual Rule Builder, Monaco Python Editor, Backtest & Risk consoles.

---

## 1. Creating Sahi API Keys & Registering Static IP

1. Log into your **Sahi API Dashboard** and complete two-factor verification.
2. **Create an API Key**:
   - Choose **Regular** (requires clicking *Approve* daily in Sahi dashboard) or **TOTP** (recommended for unattended bots; scan QR / save the Base32 TOTP secret).
   - Select required scopes (`orders.write`, `orders.read`, `positions.read`, `holdings.read`, `funds.read`, `profile.read`, `marketdata.read`).
   - Copy your `key_id` (`pk_...`) and `secret` (`sahi_sk_...`, shown once).
3. **Register Your Static IP** (SEBI requirement for order writes):
   - Only `POST /v1/orders`, `PUT /v1/orders/{id}`, and `DELETE /v1/orders/{id}` require a registered public egress IP (`403 IP_NOT_ALLOWED` otherwise). Market data and WebSockets work without it.
   - Check your VPS public IP (or use **Settings → Check Egress IP** in the UI) and register it in Sahi's API Dashboard (Primary / Secondary slots; note Sahi enforces a **7-day lock** per slot after changes).
4. **Sahi Daily Boundaries (IST)**:
   - Tokens expire daily at **06:00 IST** (TOTP keys with `SAHI_TOTP_SECRET` auto-rotate at `06:00:05 IST`; Regular keys prompt for daily re-approval).
   - Scrip master refreshes daily at **06:05 IST**.
   - Daily OMS maintenance window: **04:45–07:00 IST** (`503 UNDER_MAINTENANCE` handled gracefully).

---

## 2. Local Development Setup

### Backend
```bash
cp .env.example .env
# Edit .env with optional SAHI_KEY_ID, SAHI_SECRET, SAHI_TOTP_SECRET, Telegram/SMTP settings

cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate  |  Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

### Frontend
```bash
cd frontend
npm install
npm run dev
```
Open `http://localhost:5173`.

---

## 3. Running Tests (Mocked Sahi API — Zero Live Orders)

```bash
pytest tests -v
```

---

## 4. Docker & VPS Deployment (Static IP)

1. Provision a VPS with a dedicated static IPv4 address and register that IP in your Sahi API Dashboard.
2. Copy `.env.example` to `.env` and set your credentials and risk limits.
3. Build and launch:
   ```bash
   docker compose up -d --build
   ```
   Or with PostgreSQL enabled:
   ```bash
   # Update DATABASE_URL in .env to postgresql+asyncpg://sahi:sahi_changeme@postgres:5432/sahi_terminal
   docker compose --profile postgres up -d --build
   ```
4. Access the terminal at `http://<YOUR_VPS_IP>/` (place behind Caddy/Nginx TLS + basic auth or VPN/SSH tunnel for internet exposure).
