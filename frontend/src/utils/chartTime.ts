import type { Tick, Timeframe } from "../types/trading";

export const INTERVAL_MS: Record<Timeframe, number> = {
  "1s": 1_000,
  "1m": 60_000,
  "3m": 180_000,
  "5m": 300_000,
  "15m": 900_000,
  "30m": 1_800_000,
  "1h": 3_600_000,
  "1d": 86_400_000,
};

// Market opens at 09:15 IST = 03:45 UTC; aligns intraday bars consistently with backend CandleService
const IST_SESSION_ANCHOR_OFFSET_MS = (3 * 3600 + 45 * 60) * 1000;
const IST_UTC_OFFSET_MS = (5 * 3600 + 30 * 60) * 1000;

export function normalizeTsMs(rawTs?: number | null): number {
  if (!rawTs || rawTs <= 0) return Date.now();
  return rawTs < 10_000_000_000 ? rawTs * 1000 : rawTs;
}

export function alignBucketMs(tsMs: number, timeframe: Timeframe): number {
  const interval = INTERVAL_MS[timeframe] ?? 300_000;
  if (timeframe === "1d") {
    // 00:00 IST in epoch ms
    const shifted = tsMs + IST_UTC_OFFSET_MS;
    const dayStart = Math.floor(shifted / 86_400_000) * 86_400_000;
    return dayStart - IST_UTC_OFFSET_MS;
  }
  if (timeframe === "1s") {
    return Math.floor(tsMs / 1000) * 1000;
  }
  const shifted = tsMs - IST_SESSION_ANCHOR_OFFSET_MS;
  return Math.floor(shifted / interval) * interval + IST_SESSION_ANCHOR_OFFSET_MS;
}

export function formatPriceSourceTooltip(tick?: Tick | null, fallbackSource = "Sahi REST"): string {
  if (!tick) {
    return `Data source: ${fallbackSource} (awaiting tick)`;
  }
  const srcLabel =
    tick.source === "sahi_rest" ? "Sahi REST API" : "SahiFeed WebSocket";
  const ts = tick.received_at_ms || normalizeTsMs(tick.last_trade_time);
  if (!ts) {
    return `Data source: ${srcLabel}`;
  }
  const ageSec = Math.max(0, Math.round((Date.now() - ts) / 1000));
  const istStr = new Date(ts).toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata" });
  return `Data source: ${srcLabel}\nLast tick: ${ageSec}s ago (${istStr} IST)`;
}
