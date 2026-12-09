# Market-Hours Manual Verification Checklist

Run this checklist in **PAPER mode** during live NSE/BSE market hours (`09:15–15:30 IST`) after any deployment or stabilization fix.

---

## 1. Pre-Market Check (09:00 – 09:14 IST)
- [ ] Open **Settings** → verify Sahi API session (`Key ID`, `Key Type`), valid `scopes` (`marketdata.read`, `funds.read`, `orders.read`, `orders.write`, `positions.read`).
- [ ] Click **Check Egress IP** → confirm your Azure public IP matches your Sahi API dashboard static IP.
- [ ] Confirm scrip master count (`> 50,000` instruments) and age `< 24h`; if stale, click Sync / Refresh Instruments.
- [ ] Confirm TopBar shows **`PAPER MODE`** (never switch to LIVE unless executing a scheduled Go-Live 1-lot test).

## 2. System Health & Live Feed Check (09:15 – 09:20 IST)
- [ ] Open **System Health** in the sidebar.
- [ ] Verify **REST Status** = Connected (`authenticated: true`), **Token Expiry** countdown > `1h`, **Server Latency** `< 1000 ms`.
- [ ] Verify **Market Feed State** = `CONNECTED` (`feed_stale: false`) and **Order Feed** = Connected.
- [ ] Subscribe 2–3 watchlist symbols / open Charts or Option Chain:
  - [ ] Confirm **Active Subscriptions** increases cleanly without exceeding `1000`.
  - [ ] Confirm **Tick Rate (`ticks/sec`)** > `0` and **Last Tick Time** updates within the last `1–5s`.
- [ ] Click **Reconnect Feed** once → verify state recovers cleanly to `CONNECTED`, subscriptions replay automatically, and **Last 20 Errors** shows `0` new feed errors.

## 3. Instrument Mapping & Option Chain Check
- [ ] Search `"nifty 26000 ce"`, `"banknifty pe"`, `"reliance"`, `"sensex"` in Dashboard search bar → verify exact unexpired contracts load with valid strike, expiry, and `lot_size` (`65` for NIFTY, etc.).
- [ ] Open **Options** (`Option Chain`) → switch between `NIFTY`, `BANKNIFTY`, `FINNIFTY`, `SENSEX` → confirm ATM strike highlights, spot LTP is live, PCR / Max Pain / IV / Greeks populate, and leaving the page reduces subscription count cleanly.

## 4. Charts & Watchlist Check
- [ ] Open **Charts 4X** (`Multi-Chart`) → confirm all 4 panels show historical candles + live forming candle without console errors.
- [ ] Toggle crosshair sync and switch timeframes (`1m`, `5m`, `15m`) → verify no chart freeze.

## 5. PAPER Order Flow, Margin & P&L Check
- [ ] Confirm **Dashboard Available Margin** displays **`PAPER`** badge and matches starting balance (`₹10,00,000` or your reset balance).
- [ ] Open Buy Ticket for **Equity Delivery** (`RELIANCE`, `Product = C`, `Qty = 2`):
  - [ ] Verify `Avail (PAPER)` equals Dashboard Available Margin (`₹10,00,000`).
  - [ ] Verify breakdown shows `Price used`, `Qty`, `Est. Charges`, and `Total Req = (2 × Price) + Est. Charges`.
- [ ] Open Buy Ticket for **NIFTY Option** (`Product = M`, `Lots = 1`):
  - [ ] Verify `1 lot = 65 qty` (or current scrip master lot size) and `estimated` tag is shown.
- [ ] Place 1 PAPER Market Buy order → verify:
  - [ ] Order completes (`Completed`), fill price matches live LTP, appears in **Orders**, updates **Positions** with live MTM P&L, and deducts charges + blocks margin accurately.
  - [ ] Square off the PAPER position → verify net qty returns to `0` and Realised P&L updates.
- [ ] Run **System Health → Run PAPER SL / OCO Test** → verify `1_entry_placed` → `2_partial_fill_sl_placed` → `3_full_fill_sl_resized` → `4_trailing_sl_modified` → `5_target_filled_oco_cancelled_sl` all succeed in PAPER mode with zero real money, and check `"SL placed at broker automatically after every entry"` is green while LIVE stays LOCKED.

## 6. Risk Engine & Safety Controls Check
- [ ] Open **Risk** / **System Health** → review `max_daily_loss_inr`, `max_order_value_inr`, `max_position_value_inr`, `max_qty_per_order`, and `block_on_stale_feed = true`.
- [ ] Verify **Global Kill Switch** test (`Verify Kill Switch` in System Health or Risk page test) arms & resets cleanly without leaving live/open orders.
- [ ] Review **Go-Live Checklist** on **System Health** → confirm `LIVE` remains **LOCKED** during stabilization until all items show green.
- [ ] Verify **Strategy Execution Mode** (`OFF` / `APPROVE` / `AUTO`) in TopBar defaults to **`APPROVE`** and `AUTO` asks for explicit confirmation.
- [ ] Run a strategy with **Market-Regime Filter** enabled → verify **Dashboard Strategy Decisions** shows `NO TRADE: ...` with ADX/ATR/regime & blocked counters, and **Backtest** displays **With Filters vs Without Filters** delta metrics.
- [ ] In **Dashboard → AI Analyst**, click **Analyze now** (optionally toggle **Include chart image**) → verify suggestions/levels draw dashed on chart, **Send to approval** queues a standard `Approve each trade` card (never auto-executes), and **Perf / Audit** tabs show R-multiple tracking and token/cost logs.
