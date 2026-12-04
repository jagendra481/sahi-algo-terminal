import type { UTCTimestamp } from "lightweight-charts";
import type { Candle, Timeframe } from "../../types/trading";

export type ChartVisualType = "candles" | "heikin_ashi" | "line" | "area" | "bars";
export type LinkGroup = "NONE" | "A" | "B" | "C";
export type IndicatorKind =
  | "ema"
  | "sma"
  | "vwap"
  | "supertrend"
  | "bollinger"
  | "rsi"
  | "macd"
  | "atr"
  | "volume";

export interface ChartIndicatorConfig {
  id: string;
  type: IndicatorKind;
  period?: number;
  multiplier?: number;
  color: string;
  enabled?: boolean;
}

export type DrawingTool =
  | "pointer"
  | "trendline"
  | "hline"
  | "ray"
  | "rect"
  | "fib"
  | "text"
  | "measure";

export interface DrawingPoint {
  time: number; // UTC seconds
  price: number;
}

export interface DrawingShape {
  id: string;
  tool: Exclude<DrawingTool, "pointer">;
  p1: DrawingPoint;
  p2?: DrawingPoint;
  text?: string;
  color?: string;
}

export interface ChartAlertItem {
  id: number;
  instrument_id: number;
  symbol: string;
  exchange_segment: string;
  target_price: number;
  condition: "ABOVE" | "BELOW";
  note: string;
  is_active: boolean;
}

export interface ChartPanelConfig {
  id: string;
  instrument_id: number;
  symbol: string;
  exchange_segment: "NSE" | "NFO" | "BSE" | "BFO";
  timeframe: Timeframe;
  chartType: ChartVisualType;
  logScale: boolean;
  linkGroup: LinkGroup;
  isMaster?: boolean;
  compareSymbol?: string | null;
  compareInstrumentId?: number | null;
  indicators: ChartIndicatorConfig[];
  isStraddleSynthetic?: boolean;
  straddleCeId?: number;
  straddlePeId?: number;
}

export interface SyncSettings {
  crosshair: boolean;
  timeScale: boolean;
  symbol: boolean;
  timeframe: boolean;
}

export type MultiChartLayoutType = "2x2" | "1plus3" | "4col" | "4row" | "1x1" | "1x2" | "1x3";

export function toHeikinAshi(candles: Candle[]): Candle[] {
  const out: Candle[] = [];
  for (let i = 0; i < candles.length; i++) {
    const c = candles[i];
    const haClose = (c.open + c.high + c.low + c.close) / 4;
    const haOpen = i === 0 ? (c.open + c.close) / 2 : (out[i - 1].open + out[i - 1].close) / 2;
    out.push({
      ...c,
      open: Number(haOpen.toFixed(2)),
      high: Number(Math.max(c.high, haOpen, haClose).toFixed(2)),
      low: Number(Math.min(c.low, haOpen, haClose).toFixed(2)),
      close: Number(haClose.toFixed(2)),
    });
  }
  return out;
}

export function calcSma(candles: Candle[], period: number): { time: UTCTimestamp; value: number }[] {
  const out: { time: UTCTimestamp; value: number }[] = [];
  let sum = 0;
  const p = Math.max(1, period);
  for (let i = 0; i < candles.length; i++) {
    sum += candles[i].close;
    if (i >= p) sum -= candles[i - p].close;
    const denom = Math.min(i + 1, p);
    out.push({ time: Math.floor(candles[i].timestamp / 1000) as UTCTimestamp, value: Number((sum / denom).toFixed(2)) });
  }
  return out;
}

export function calcEma(candles: Candle[], period: number): { time: UTCTimestamp; value: number }[] {
  if (candles.length === 0) return [];
  const k = 2 / (Math.max(1, period) + 1);
  let ema = candles[0].close;
  return candles.map((c, i) => {
    ema = i === 0 ? c.close : c.close * k + ema * (1 - k);
    return { time: Math.floor(c.timestamp / 1000) as UTCTimestamp, value: Number(ema.toFixed(2)) };
  });
}

export function calcVwap(candles: Candle[]): { time: UTCTimestamp; value: number }[] {
  let cumPv = 0;
  let cumV = 0;
  let lastDay = "";
  return candles.map((c) => {
    const day = new Date(c.timestamp).toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" });
    if (day !== lastDay) {
      cumPv = 0;
      cumV = 0;
      lastDay = day;
    }
    const tp = (c.high + c.low + c.close) / 3;
    const vol = c.volume > 0 ? c.volume : 1;
    cumPv += tp * vol;
    cumV += vol;
    return { time: Math.floor(c.timestamp / 1000) as UTCTimestamp, value: Number((cumPv / cumV).toFixed(2)) };
  });
}

export function calcBollinger(candles: Candle[], period = 20, mult = 2) {
  const upper: { time: UTCTimestamp; value: number }[] = [];
  const lower: { time: UTCTimestamp; value: number }[] = [];
  const p = Math.max(2, period);
  for (let i = 0; i < candles.length; i++) {
    const start = Math.max(0, i - p + 1);
    const slice = candles.slice(start, i + 1);
    const mean = slice.reduce((acc, x) => acc + x.close, 0) / slice.length;
    const variance = slice.reduce((acc, x) => acc + (x.close - mean) ** 2, 0) / slice.length;
    const sd = Math.sqrt(variance);
    const t = Math.floor(candles[i].timestamp / 1000) as UTCTimestamp;
    upper.push({ time: t, value: Number((mean + mult * sd).toFixed(2)) });
    lower.push({ time: t, value: Number((mean - mult * sd).toFixed(2)) });
  }
  return { upper, lower };
}

export function calcSupertrend(candles: Candle[], period = 10, multiplier = 3) {
  if (candles.length === 0) return [];
  const trs = candles.map((c, i) => {
    if (i === 0) return c.high - c.low;
    const pc = candles[i - 1].close;
    return Math.max(c.high - c.low, Math.abs(c.high - pc), Math.abs(c.low - pc));
  });
  const atrs: number[] = [];
  let prev = trs[0];
  for (let i = 0; i < trs.length; i++) {
    prev = i === 0 ? trs[0] : (prev * (period - 1) + trs[i]) / period;
    atrs.push(prev);
  }
  const fu = new Array<number>(candles.length).fill(0);
  const fl = new Array<number>(candles.length).fill(0);
  const st = new Array<number>(candles.length).fill(0);
  const dir = new Array<number>(candles.length).fill(1);
  for (let i = 0; i < candles.length; i++) {
    const hl2 = (candles[i].high + candles[i].low) / 2;
    const ub = hl2 + multiplier * atrs[i];
    const lb = hl2 - multiplier * atrs[i];
    if (i === 0) {
      fu[0] = ub;
      fl[0] = lb;
      st[0] = lb;
      continue;
    }
    fu[i] = ub < fu[i - 1] || candles[i - 1].close > fu[i - 1] ? ub : fu[i - 1];
    fl[i] = lb > fl[i - 1] || candles[i - 1].close < fl[i - 1] ? lb : fl[i - 1];
    if (dir[i - 1] === 1) {
      dir[i] = candles[i].close < fl[i] ? -1 : 1;
    } else {
      dir[i] = candles[i].close > fu[i] ? 1 : -1;
    }
    st[i] = dir[i] === 1 ? fl[i] : fu[i];
  }
  return candles.map((c, i) => ({
    time: Math.floor(c.timestamp / 1000) as UTCTimestamp,
    value: Number(st[i].toFixed(2)),
  }));
}

export function calcRsi(candles: Candle[], period = 14): { time: UTCTimestamp; value: number }[] {
  if (candles.length === 0) return [];
  const p = Math.max(2, period);
  let avgG = 0;
  let avgL = 0;
  return candles.map((c, i) => {
    const t = Math.floor(c.timestamp / 1000) as UTCTimestamp;
    if (i === 0) return { time: t, value: 50 };
    const diff = c.close - candles[i - 1].close;
    const g = Math.max(0, diff);
    const l = Math.max(0, -diff);
    avgG = (avgG * (p - 1) + g) / p;
    avgL = (avgL * (p - 1) + l) / p;
    const rsi = avgL === 0 ? 100 : 100 - 100 / (1 + avgG / avgL);
    return { time: t, value: Number(rsi.toFixed(2)) };
  });
}

export function calcAtr(candles: Candle[], period = 14): { time: UTCTimestamp; value: number }[] {
  if (candles.length === 0) return [];
  const p = Math.max(1, period);
  let atr = candles[0].high - candles[0].low;
  return candles.map((c, i) => {
    const tr =
      i === 0
        ? c.high - c.low
        : Math.max(c.high - c.low, Math.abs(c.high - candles[i - 1].close), Math.abs(c.low - candles[i - 1].close));
    atr = i === 0 ? tr : (atr * (p - 1) + tr) / p;
    return { time: Math.floor(c.timestamp / 1000) as UTCTimestamp, value: Number(atr.toFixed(2)) };
  });
}

export function toNormalizedCompare(candles: Candle[]): { time: UTCTimestamp; value: number }[] {
  if (candles.length === 0 || candles[0].close <= 0) return [];
  const base = candles[0].close;
  return candles.map((c) => ({
    time: Math.floor(c.timestamp / 1000) as UTCTimestamp,
    value: Number((((c.close - base) / base) * 100).toFixed(2)),
  }));
}
