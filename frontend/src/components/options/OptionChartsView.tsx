import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  CandlestickSeries,
  ColorType,
  createChart,
  createSeriesMarkers,
  HistogramSeries,
  LineSeries,
  type IChartApi,
  type ISeriesApi,
  type LogicalRange,
  type SeriesMarker,
  type Time,
  type UTCTimestamp,
} from "lightweight-charts";
import { RefreshCw } from "lucide-react";
import { api } from "../../api/client";
import { useTerminalStore } from "../../store/useTerminalStore";
import type { Candle, OptionChain, Order, Timeframe } from "../../types/trading";
import { alignBucketMs, normalizeTsMs } from "../../utils/chartTime";

const OPT_TIMEFRAMES: Timeframe[] = ["1m", "3m", "5m", "15m"];

type ChartLayoutMode = "spot_contract" | "ce_vs_pe" | "straddle";

function computeEma(candles: Candle[], period: number): { time: UTCTimestamp; value: number }[] {
  if (candles.length === 0) return [];
  const k = 2 / (period + 1);
  let ema = candles[0].close;
  return candles.map((c, i) => {
    ema = i === 0 ? c.close : c.close * k + ema * (1 - k);
    return { time: Math.floor(c.timestamp / 1000) as UTCTimestamp, value: Number(ema.toFixed(2)) };
  });
}

function computeVwap(candles: Candle[]): { time: UTCTimestamp; value: number }[] {
  let cumPv = 0;
  let cumVol = 0;
  let lastDay = "";
  return candles.map((c) => {
    const day = new Date(c.timestamp).toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" });
    if (day !== lastDay) {
      cumPv = 0;
      cumVol = 0;
      lastDay = day;
    }
    const tp = (c.high + c.low + c.close) / 3;
    const v = c.volume > 0 ? c.volume : 1;
    cumPv += tp * v;
    cumVol += v;
    return {
      time: Math.floor(c.timestamp / 1000) as UTCTimestamp,
      value: Number((cumPv / cumVol).toFixed(2)),
    };
  });
}

function computeSupertrend(
  candles: Candle[],
  period = 10,
  multiplier = 3.0
): { time: UTCTimestamp; value: number }[] {
  if (candles.length === 0) return [];
  const trs: number[] = candles.map((c, i) => {
    if (i === 0) return c.high - c.low;
    const pc = candles[i - 1].close;
    return Math.max(c.high - c.low, Math.abs(c.high - pc), Math.abs(c.low - pc));
  });

  const atrs: number[] = [];
  let prevAtr = trs[0];
  for (let i = 0; i < trs.length; i++) {
    prevAtr = i === 0 ? trs[0] : (prevAtr * (period - 1) + trs[i]) / period;
    atrs.push(prevAtr);
  }

  const finalUpper = new Array<number>(candles.length).fill(0);
  const finalLower = new Array<number>(candles.length).fill(0);
  const st = new Array<number>(candles.length).fill(0);
  const dir = new Array<number>(candles.length).fill(1);

  for (let i = 0; i < candles.length; i++) {
    const hl2 = (candles[i].high + candles[i].low) / 2;
    const ub = hl2 + multiplier * atrs[i];
    const lb = hl2 - multiplier * atrs[i];
    if (i === 0) {
      finalUpper[0] = ub;
      finalLower[0] = lb;
      st[0] = lb;
      continue;
    }
    finalUpper[i] = ub < finalUpper[i - 1] || candles[i - 1].close > finalUpper[i - 1] ? ub : finalUpper[i - 1];
    finalLower[i] = lb > finalLower[i - 1] || candles[i - 1].close < finalLower[i - 1] ? lb : finalLower[i - 1];
    if (dir[i - 1] === 1) {
      if (candles[i].close < finalLower[i]) {
        dir[i] = -1;
        st[i] = finalUpper[i];
      } else {
        dir[i] = 1;
        st[i] = finalLower[i];
      }
    } else {
      if (candles[i].close > finalUpper[i]) {
        dir[i] = 1;
        st[i] = finalLower[i];
      } else {
        dir[i] = -1;
        st[i] = finalUpper[i];
      }
    }
  }

  return candles.map((c, i) => ({
    time: Math.floor(c.timestamp / 1000) as UTCTimestamp,
    value: Number(st[i].toFixed(2)),
  }));
}

interface CandlePaneProps {
  title: string;
  symbolMatch?: string;
  candles: Candle[];
  orders: Order[];
  theme: "dark" | "light";
  timeframe: Timeframe;
  showVwap: boolean;
  showEma: boolean;
  showSupertrend: boolean;
  height?: number;
  syncTime?: number | null;
  syncLogicalRange?: LogicalRange | null;
  onCrosshairTime?: (t: number | null) => void;
  onLogicalRangeChange?: (r: LogicalRange | null) => void;
}

function OptionCandlePane({
  title,
  symbolMatch,
  candles,
  orders,
  theme,
  timeframe,
  showVwap,
  showEma,
  showSupertrend,
  height = 330,
  syncTime,
  syncLogicalRange,
  onCrosshairTime,
  onLogicalRangeChange,
}: CandlePaneProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const candleSeriesRef = useRef<ISeriesApi<"Candlestick"> | null>(null);
  const volSeriesRef = useRef<ISeriesApi<"Histogram"> | null>(null);
  const vwapRef = useRef<ISeriesApi<"Line"> | null>(null);
  const ema9Ref = useRef<ISeriesApi<"Line"> | null>(null);
  const ema21Ref = useRef<ISeriesApi<"Line"> | null>(null);
  const stRef = useRef<ISeriesApi<"Line"> | null>(null);
  const syncingRef = useRef(false);
  const lastCandleCountRef = useRef(0);
  const lastTitleRef = useRef("");
  const lastTfRef = useRef<Timeframe>(timeframe);

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const isDark = theme === "dark";
    const chart = createChart(el, {
      layout: {
        background: { type: ColorType.Solid, color: isDark ? "#131722" : "#FFFFFF" },
        textColor: isDark ? "#94A3B8" : "#334155",
      },
      grid: {
        vertLines: { color: isDark ? "#1E222D" : "#F1F5F9" },
        horzLines: { color: isDark ? "#1E222D" : "#F1F5F9" },
      },
      timeScale: {
        timeVisible: true,
        borderColor: isDark ? "#1E222D" : "#E2E8F0",
      },
      rightPriceScale: {
        borderColor: isDark ? "#1E222D" : "#E2E8F0",
      },
      crosshair: { mode: 0 },
      width: el.clientWidth,
      height,
    });

    const cSeries = chart.addSeries(CandlestickSeries, {
      upColor: "#10B981",
      downColor: "#EF4444",
      borderVisible: false,
      wickUpColor: "#10B981",
      wickDownColor: "#EF4444",
    });

    const vSeries = chart.addSeries(HistogramSeries, {
      priceFormat: { type: "volume" },
      priceScaleId: "volume",
    });
    chart.priceScale("volume").applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });

    const vwapS = chart.addSeries(LineSeries, { color: "#A855F7", lineWidth: 2, title: "VWAP" });
    const e9 = chart.addSeries(LineSeries, { color: "#38BDF8", lineWidth: 1, title: "EMA 9" });
    const e21 = chart.addSeries(LineSeries, { color: "#F59E0B", lineWidth: 1, title: "EMA 21" });
    const stS = chart.addSeries(LineSeries, { color: "#EC4899", lineWidth: 1, title: "Supertrend" });

    chartRef.current = chart;
    candleSeriesRef.current = cSeries;
    volSeriesRef.current = vSeries;
    vwapRef.current = vwapS;
    ema9Ref.current = e9;
    ema21Ref.current = e21;
    stRef.current = stS;

    chart.subscribeCrosshairMove((param) => {
      if (syncingRef.current || !onCrosshairTime) return;
      onCrosshairTime(typeof param.time === "number" ? param.time : null);
    });

    chart.timeScale().subscribeVisibleLogicalRangeChange((range) => {
      if (syncingRef.current || !onLogicalRangeChange) return;
      onLogicalRangeChange(range);
    });

    const ro = new ResizeObserver((entries) => {
      for (const entry of entries) {
        chart.applyOptions({ width: entry.contentRect.width, height });
      }
    });
    ro.observe(el);

    return () => {
      ro.disconnect();
      chart.remove();
      chartRef.current = null;
    };
  }, [theme, timeframe, height]);

  // Populate series cleanly, using incremental update() when only the live bar changes
  useEffect(() => {
    const cSeries = candleSeriesRef.current;
    const vSeries = volSeriesRef.current;
    if (!cSeries || !vSeries) return;

    const sorted = [...candles].sort((a, b) => a.timestamp - b.timestamp);
    const sameContext =
      lastTitleRef.current === title &&
      lastTfRef.current === timeframe &&
      lastCandleCountRef.current > 0 &&
      (sorted.length === lastCandleCountRef.current || sorted.length === lastCandleCountRef.current + 1);

    if (sameContext && sorted.length > 0) {
      const last = sorted[sorted.length - 1];
      const t = Math.floor(last.timestamp / 1000) as UTCTimestamp;
      cSeries.update({
        time: t,
        open: last.open,
        high: last.high,
        low: last.low,
        close: last.close,
      });
      vSeries.update({
        time: t,
        value: last.volume,
        color: last.close >= last.open ? "rgba(16,185,129,0.28)" : "rgba(239,68,68,0.28)",
      });
      lastCandleCountRef.current = sorted.length;
      return;
    }

    lastTitleRef.current = title;
    lastTfRef.current = timeframe;
    lastCandleCountRef.current = sorted.length;

    cSeries.setData(
      sorted.map((c) => ({
        time: Math.floor(c.timestamp / 1000) as UTCTimestamp,
        open: c.open,
        high: c.high,
        low: c.low,
        close: c.close,
      }))
    );
    vSeries.setData(
      sorted.map((c) => ({
        time: Math.floor(c.timestamp / 1000) as UTCTimestamp,
        value: c.volume,
        color: c.close >= c.open ? "rgba(16,185,129,0.28)" : "rgba(239,68,68,0.28)",
      }))
    );

    vwapRef.current?.setData(showVwap ? computeVwap(sorted) : []);
    ema9Ref.current?.setData(showEma ? computeEma(sorted, 9) : []);
    ema21Ref.current?.setData(showEma ? computeEma(sorted, 21) : []);
    stRef.current?.setData(showSupertrend ? computeSupertrend(sorted) : []);

    if (symbolMatch && sorted.length > 0) {
      const symOrders = orders.filter(
        (o) => o.symbol === symbolMatch && o.status.toUpperCase() === "COMPLETED" && o.avg_price > 0
      );
      const markers: SeriesMarker<Time>[] = symOrders
        .map((o) => ({
          time: Math.floor((o.last_modified_at || o.created_at) / 1000) as UTCTimestamp,
          position: (o.txn_type === "B" ? "belowBar" : "aboveBar") as "belowBar" | "aboveBar",
          color: o.txn_type === "B" ? "#10B981" : "#EF4444",
          shape: (o.txn_type === "B" ? "arrowUp" : "arrowDown") as "arrowUp" | "arrowDown",
          text: `${o.txn_type} ${o.qty} @ ${o.avg_price.toFixed(1)}`,
        }))
        .sort((a, b) => Number(a.time) - Number(b.time));
      createSeriesMarkers(cSeries, markers);
    }

    chartRef.current?.timeScale().fitContent();
  }, [candles, orders, symbolMatch, showVwap, showEma, showSupertrend, title, timeframe]);

  // Apply external synchronized crosshair
  useEffect(() => {
    const chart = chartRef.current;
    const series = candleSeriesRef.current;
    if (!chart || !series) return;
    syncingRef.current = true;
    try {
      if (syncTime != null) {
        const match = candles.find((c) => Math.floor(c.timestamp / 1000) === syncTime);
        if (match) {
          chart.setCrosshairPosition(match.close, syncTime as UTCTimestamp, series);
        }
      } else {
        chart.clearCrosshairPosition();
      }
    } catch {
      // ignore out-of-range sync points
    } finally {
      syncingRef.current = false;
    }
  }, [syncTime, candles]);

  // Apply external synchronized range
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart || !syncLogicalRange) return;
    syncingRef.current = true;
    try {
      chart.timeScale().setVisibleLogicalRange(syncLogicalRange);
    } catch {
      // ignore
    } finally {
      syncingRef.current = false;
    }
  }, [syncLogicalRange]);

  return (
    <div className="overflow-hidden rounded-md border border-slate-200 bg-white dark:border-[#1E222D] dark:bg-[#131722]">
      <div className="flex items-center justify-between border-b border-slate-200 px-3 py-1.5 text-xs dark:border-[#1E222D]">
        <span className="font-bold">{title}</span>
        <span className="font-mono text-[11px] text-slate-500">
          {candles.length > 0
            ? `LTP ₹${candles[candles.length - 1].close.toFixed(2)} (${candles.length} bars)`
            : "Waiting for candles/ticks"}
        </span>
      </div>
      <div ref={containerRef} style={{ height }} className="w-full" />
    </div>
  );
}

interface OptionChartsViewProps {
  chain: OptionChain | null;
  underlyingId: number;
  underlyingSymbol: string;
  initialContract: {
    side: "CE" | "PE";
    strike: number;
    instrumentId: number;
    symbol: string;
    pairedInstrumentId?: number;
  } | null;
}

export function OptionChartsView({
  chain,
  underlyingId,
  underlyingSymbol,
  initialContract,
}: OptionChartsViewProps) {
  const { theme, orders, ticks } = useTerminalStore();

  const [layoutMode, setLayoutMode] = useState<ChartLayoutMode>("spot_contract");
  const [timeframe, setTimeframe] = useState<Timeframe>("5m");
  const [ceStrike, setCeStrike] = useState<number>(initialContract?.strike ?? chain?.atm_strike ?? 0);
  const [peStrike, setPeStrike] = useState<number>(initialContract?.strike ?? chain?.atm_strike ?? 0);
  const [focusSide, setFocusSide] = useState<"CE" | "PE">(initialContract?.side ?? "CE");

  const [showVwap, setShowVwap] = useState(true);
  const [showEma, setShowEma] = useState(true);
  const [showSupertrend, setShowSupertrend] = useState(false);

  const [spotCandles, setSpotCandles] = useState<Candle[]>([]);
  const [ceCandles, setCeCandles] = useState<Candle[]>([]);
  const [peCandles, setPeCandles] = useState<Candle[]>([]);
  const [combinedCandles, setCombinedCandles] = useState<Candle[]>([]);
  const [loading, setLoading] = useState(false);

  // Sync crosshair + range across charts
  const [crosshairA, setCrosshairA] = useState<number | null>(null);
  const [crosshairB, setCrosshairB] = useState<number | null>(null);
  const [logicalRange, setLogicalRange] = useState<LogicalRange | null>(null);

  useEffect(() => {
    if (initialContract) {
      setCeStrike(initialContract.strike);
      setPeStrike(initialContract.strike);
      setFocusSide(initialContract.side);
    } else if (chain?.atm_strike && ceStrike === 0) {
      setCeStrike(chain.atm_strike);
      setPeStrike(chain.atm_strike);
    }
  }, [initialContract, chain?.atm_strike]);

  const strikeRows = chain?.strikes ?? [];
  const selectedCeLeg = useMemo(
    () => strikeRows.find((r) => r.strike === ceStrike)?.ce ?? null,
    [strikeRows, ceStrike]
  );
  const selectedPeLeg = useMemo(
    () => strikeRows.find((r) => r.strike === peStrike)?.pe ?? null,
    [strikeRows, peStrike]
  );

  const ceId = selectedCeLeg?.instrument_id ?? (focusSide === "CE" ? initialContract?.instrumentId ?? 0 : 0);
  const peId = selectedPeLeg?.instrument_id ?? (focusSide === "PE" ? initialContract?.instrumentId ?? 0 : 0);

  const loadBundle = useCallback(async () => {
    setLoading(true);
    try {
      const res = await api.getOptionCandlesBundle({
        spotId: underlyingId,
        ceId,
        peId,
        timeframe,
        days: timeframe === "1m" ? 2 : 5,
      });
      setSpotCandles(res.spot_candles);
      setCeCandles(res.ce_candles);
      setPeCandles(res.pe_candles);
      setCombinedCandles(res.combined_candles);
    } catch {
      // keep existing series on transient errors
    } finally {
      setLoading(false);
    }
  }, [underlyingId, ceId, peId, timeframe]);

  useEffect(() => {
    loadBundle();
  }, [loadBundle]);

  // Stitch live WS ticks onto the active contract candles + combined straddle premium (IST-anchored)
  const mergeLiveCandle = (base: Candle[], iid: number, fallbackPrice: number): Candle[] => {
    const live = ticks[iid];
    const px = live?.last_trade_price || fallbackPrice;
    if (!px || px <= 0) return base;
    const bucket = alignBucketMs(normalizeTsMs(live?.last_trade_time), timeframe);
    if (base.length === 0) {
      return [{ timestamp: bucket, open: px, high: px, low: px, close: px, volume: live?.volume_today ?? 1 }];
    }
    const next = [...base];
    const last = next[next.length - 1];
    if (last.timestamp === bucket) {
      next[next.length - 1] = {
        ...last,
        high: Math.max(last.high, px),
        low: Math.min(last.low, px),
        close: px,
      };
    } else if (bucket > last.timestamp) {
      next.push({ timestamp: bucket, open: last.close, high: Math.max(last.close, px), low: Math.min(last.close, px), close: px, volume: 1 });
    }
    return next;
  };

  const liveCeCandles = useMemo(
    () => mergeLiveCandle(ceCandles, ceId, selectedCeLeg?.last_trade_price ?? 0),
    [ceCandles, ceId, ticks[ceId]?.last_trade_price, selectedCeLeg?.last_trade_price, timeframe]
  );
  const livePeCandles = useMemo(
    () => mergeLiveCandle(peCandles, peId, selectedPeLeg?.last_trade_price ?? 0),
    [peCandles, peId, ticks[peId]?.last_trade_price, selectedPeLeg?.last_trade_price, timeframe]
  );
  const liveSpotCandles = useMemo(
    () => mergeLiveCandle(spotCandles, underlyingId, chain?.last_price ?? 0),
    [spotCandles, underlyingId, ticks[underlyingId]?.last_trade_price, chain?.last_price, timeframe]
  );

  const liveCombined = useMemo(() => {
    const ceLtp = ticks[ceId]?.last_trade_price || selectedCeLeg?.last_trade_price || 0;
    const peLtp = ticks[peId]?.last_trade_price || selectedPeLeg?.last_trade_price || 0;
    if (combinedCandles.length > 0 && ceLtp > 0 && peLtp > 0) {
      const next = [...combinedCandles];
      const last = next[next.length - 1];
      const comb = Number((ceLtp + peLtp).toFixed(2));
      next[next.length - 1] = {
        ...last,
        high: Math.max(last.high, comb),
        low: Math.min(last.low, comb),
        close: comb,
      };
      return next;
    }
    if (ceLtp > 0 && peLtp > 0 && combinedCandles.length === 0) {
      const sum = Number((ceLtp + peLtp).toFixed(2));
      return [{ timestamp: Math.floor(Date.now() / 60_000) * 60_000, open: sum, high: sum, low: sum, close: sum, volume: 1 }];
    }
    return combinedCandles;
  }, [combinedCandles, ceId, peId, ticks, selectedCeLeg?.last_trade_price, selectedPeLeg?.last_trade_price]);

  const primaryCandles = focusSide === "CE" ? liveCeCandles : livePeCandles;
  const primaryTitle =
    focusSide === "CE"
      ? `${underlyingSymbol} ${ceStrike} CE`
      : `${underlyingSymbol} ${peStrike} PE`;

  return (
    <div className="space-y-3">
      {/* Controls Bar */}
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-slate-200 bg-white px-3 py-2 text-xs dark:border-[#1E222D] dark:bg-[#131722]">
        <div className="flex flex-wrap items-center gap-1.5">
          {(
            [
              { id: "spot_contract", label: "Spot + Contract (Linked)" },
              { id: "ce_vs_pe", label: "CE vs PE Side-by-Side" },
              { id: "straddle", label: "Straddle / Strangle + VWAP" },
            ] as const
          ).map((m) => (
            <button
              key={m.id}
              onClick={() => setLayoutMode(m.id)}
              className={`rounded px-2.5 py-1 font-semibold ${
                layoutMode === m.id
                  ? "bg-blue-600 text-white"
                  : "border border-slate-300 text-slate-700 hover:bg-slate-100 dark:border-[#1E222D] dark:text-slate-300 dark:hover:bg-[#1E222D]"
              }`}
            >
              {m.label}
            </button>
          ))}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {layoutMode === "spot_contract" && (
            <div className="flex rounded border border-slate-300 dark:border-[#1E222D]">
              {(["CE", "PE"] as const).map((s) => (
                <button
                  key={s}
                  onClick={() => setFocusSide(s)}
                  className={`px-2 py-0.5 font-semibold ${
                    focusSide === s ? "bg-blue-600 text-white" : "text-slate-500"
                  }`}
                >
                  {s}
                </button>
              ))}
            </div>
          )}

          <label className="flex items-center gap-1">
            <span className="text-slate-500">CE:</span>
            <select
              value={ceStrike}
              onChange={(e) => setCeStrike(Number(e.target.value))}
              className="rounded border border-slate-300 bg-slate-50 px-2 py-1 font-mono dark:border-[#1E222D] dark:bg-[#0B0E14]"
            >
              {strikeRows.map((r) => (
                <option key={r.strike} value={r.strike}>
                  {r.strike.toFixed(0)} CE
                </option>
              ))}
            </select>
          </label>

          <label className="flex items-center gap-1">
            <span className="text-slate-500">PE:</span>
            <select
              value={peStrike}
              onChange={(e) => setPeStrike(Number(e.target.value))}
              className="rounded border border-slate-300 bg-slate-50 px-2 py-1 font-mono dark:border-[#1E222D] dark:bg-[#0B0E14]"
            >
              {strikeRows.map((r) => (
                <option key={r.strike} value={r.strike}>
                  {r.strike.toFixed(0)} PE
                </option>
              ))}
            </select>
          </label>

          <div className="flex rounded border border-slate-300 dark:border-[#1E222D]">
            {OPT_TIMEFRAMES.map((tf) => (
              <button
                key={tf}
                onClick={() => setTimeframe(tf)}
                className={`px-2 py-1 font-mono ${
                  timeframe === tf ? "bg-blue-600 text-white" : "text-slate-500 hover:bg-slate-100 dark:hover:bg-[#1E222D]"
                }`}
              >
                {tf}
              </button>
            ))}
          </div>

          <label className="flex items-center gap-1 text-[11px]">
            <input type="checkbox" checked={showVwap} onChange={(e) => setShowVwap(e.target.checked)} />
            VWAP
          </label>
          <label className="flex items-center gap-1 text-[11px]">
            <input type="checkbox" checked={showEma} onChange={(e) => setShowEma(e.target.checked)} />
            EMA 9/21
          </label>
          <label className="flex items-center gap-1 text-[11px]">
            <input type="checkbox" checked={showSupertrend} onChange={(e) => setShowSupertrend(e.target.checked)} />
            Supertrend
          </label>

          <button
            onClick={loadBundle}
            disabled={loading}
            className="flex items-center gap-1 rounded border border-slate-300 px-2 py-1 hover:bg-slate-100 dark:border-[#1E222D] dark:hover:bg-[#1E222D]"
          >
            <RefreshCw className={`h-3 w-3 ${loading ? "animate-spin" : ""}`} /> Sync
          </button>
        </div>
      </div>

      {/* Charts Grid */}
      {layoutMode === "spot_contract" && (
        <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
          <OptionCandlePane
            title={`${underlyingSymbol} Spot (Crosshair Linked)`}
            candles={liveSpotCandles}
            orders={orders}
            theme={theme}
            timeframe={timeframe}
            showVwap={showVwap}
            showEma={showEma}
            showSupertrend={showSupertrend}
            syncTime={crosshairB}
            syncLogicalRange={logicalRange}
            onCrosshairTime={setCrosshairA}
            onLogicalRangeChange={setLogicalRange}
          />
          <OptionCandlePane
            title={primaryTitle}
            symbolMatch={focusSide === "CE" ? selectedCeLeg?.symbol : selectedPeLeg?.symbol}
            candles={primaryCandles}
            orders={orders}
            theme={theme}
            timeframe={timeframe}
            showVwap={showVwap}
            showEma={showEma}
            showSupertrend={showSupertrend}
            syncTime={crosshairA}
            syncLogicalRange={logicalRange}
            onCrosshairTime={setCrosshairB}
            onLogicalRangeChange={setLogicalRange}
          />
        </div>
      )}

      {layoutMode === "ce_vs_pe" && (
        <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
          <OptionCandlePane
            title={`${underlyingSymbol} ${ceStrike} CE`}
            symbolMatch={selectedCeLeg?.symbol}
            candles={liveCeCandles}
            orders={orders}
            theme={theme}
            timeframe={timeframe}
            showVwap={showVwap}
            showEma={showEma}
            showSupertrend={showSupertrend}
            syncTime={crosshairB}
            syncLogicalRange={logicalRange}
            onCrosshairTime={setCrosshairA}
            onLogicalRangeChange={setLogicalRange}
          />
          <OptionCandlePane
            title={`${underlyingSymbol} ${peStrike} PE`}
            symbolMatch={selectedPeLeg?.symbol}
            candles={livePeCandles}
            orders={orders}
            theme={theme}
            timeframe={timeframe}
            showVwap={showVwap}
            showEma={showEma}
            showSupertrend={showSupertrend}
            syncTime={crosshairA}
            syncLogicalRange={logicalRange}
            onCrosshairTime={setCrosshairB}
            onLogicalRangeChange={setLogicalRange}
          />
        </div>
      )}

      {layoutMode === "straddle" && (
        <div className="space-y-3">
          <OptionCandlePane
            title={`Combined ${ceStrike === peStrike ? "Straddle" : "Strangle"} Premium (${ceStrike} CE + ${peStrike} PE) + VWAP`}
            candles={liveCombined}
            orders={orders}
            theme={theme}
            timeframe={timeframe}
            showVwap={true}
            showEma={showEma}
            showSupertrend={showSupertrend}
            height={360}
          />
        </div>
      )}
    </div>
  );
}
