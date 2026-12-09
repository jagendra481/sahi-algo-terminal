import { useEffect, useRef, useState } from "react";
import {
  CandlestickSeries,
  ColorType,
  createChart,
  createSeriesMarkers,
  HistogramSeries,
  LineSeries,
  LineStyle,
  type IChartApi,
  type IPriceLine,
  type ISeriesApi,
  type ISeriesMarkersPluginApi,
  type SeriesMarker,
  type Time,
  type UTCTimestamp,
} from "lightweight-charts";
import { api } from "../api/client";
import { useTerminalStore } from "../store/useTerminalStore";
import type { Candle, Timeframe } from "../types/trading";
import { alignBucketMs, formatPriceSourceTooltip, normalizeTsMs } from "../utils/chartTime";

const TIMEFRAMES: Timeframe[] = ["1s", "1m", "3m", "5m", "15m", "30m", "1h", "1d"];

function computeEma(candles: Candle[], period: number): { time: UTCTimestamp; value: number }[] {
  if (candles.length === 0) return [];
  const k = 2 / (period + 1);
  let ema = candles[0].close;
  return candles.map((c, idx) => {
    ema = idx === 0 ? c.close : c.close * k + ema * (1 - k);
    return { time: Math.floor(c.timestamp / 1000) as UTCTimestamp, value: Number(ema.toFixed(2)) };
  });
}

export function ChartPanel() {
  const {
    activeSymbol,
    theme,
    liveCandles,
    orders,
    openOrderTicket,
    ticks,
    session,
    aiSuggestions,
    setActiveTimeframe,
    setChartCaptureFn,
    bumpChartSeriesUpdates,
  } = useTerminalStore();

  const [timeframe, setTimeframe] = useState<Timeframe>("5m");
  const [showEma, setShowEma] = useState(true);
  const [candles, setCandles] = useState<Candle[]>([]);
  const [loading, setLoading] = useState(false);

  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const candleSeriesRef = useRef<ISeriesApi<"Candlestick"> | null>(null);
  const volSeriesRef = useRef<ISeriesApi<"Histogram"> | null>(null);
  const ema9Ref = useRef<ISeriesApi<"Line"> | null>(null);
  const ema21Ref = useRef<ISeriesApi<"Line"> | null>(null);
  const markersPluginRef = useRef<ISeriesMarkersPluginApi<Time> | null>(null);
  const aiPriceLinesRef = useRef<IPriceLine[]>([]);
  const lastCandleRef = useRef<Candle | null>(null);

  // Auto-subscribe the active chart instrument on SahiFeed so ticks stream immediately
  useEffect(() => {
    if (!session?.authenticated || activeSymbol.instrument_id <= 0) return;
    api.subscribeInstruments([activeSymbol.instrument_id], "QUOTE").catch(() => {});
  }, [activeSymbol.instrument_id, session?.authenticated]);

  // Load candles on instrument / timeframe change
  useEffect(() => {
    let cancelled = false;
    const load = async () => {
      setLoading(true);
      try {
        const res = await api.getCandles(activeSymbol.instrument_id, timeframe, timeframe === "1d" ? 180 : 5);
        if (!cancelled) {
          setCandles(res.candles);
          lastCandleRef.current = res.candles[res.candles.length - 1] ?? null;
        }
      } catch {
        if (!cancelled) {
          setCandles([]);
          lastCandleRef.current = null;
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    };
    load();
    return () => {
      cancelled = true;
    };
  }, [activeSymbol.instrument_id, timeframe]);

  // Create & configure TradingView Lightweight Chart (only recreated on theme switch)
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
        secondsVisible: timeframe === "1s",
        borderColor: isDark ? "#1E222D" : "#E2E8F0",
      },
      rightPriceScale: {
        borderColor: isDark ? "#1E222D" : "#E2E8F0",
      },
      crosshair: { mode: 0 },
      width: el.clientWidth,
      height: el.clientHeight || 360,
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
    chart.priceScale("volume").applyOptions({
      scaleMargins: { top: 0.8, bottom: 0 },
    });

    const e9 = chart.addSeries(LineSeries, { color: "#38BDF8", lineWidth: 1, title: "EMA 9" });
    const e21 = chart.addSeries(LineSeries, { color: "#F59E0B", lineWidth: 1, title: "EMA 21" });
    markersPluginRef.current = createSeriesMarkers(cSeries, []);

    chartRef.current = chart;
    candleSeriesRef.current = cSeries;
    volSeriesRef.current = vSeries;
    ema9Ref.current = e9;
    ema21Ref.current = e21;

    const ro = new ResizeObserver((entries) => {
      for (const entry of entries) {
        chart.applyOptions({
          width: entry.contentRect.width,
          height: entry.contentRect.height,
        });
      }
    });
    ro.observe(el);

    return () => {
      ro.disconnect();
      markersPluginRef.current = null;
      chart.remove();
      chartRef.current = null;
    };
  }, [theme]);

  useEffect(() => {
    setActiveTimeframe(timeframe);
    chartRef.current?.timeScale().applyOptions({ secondsVisible: timeframe === "1s" });
  }, [timeframe, setActiveTimeframe]);

  // Register screenshot helper for optional AI chart-image toggle
  useEffect(() => {
    setChartCaptureFn(() => {
      try {
        return chartRef.current?.takeScreenshot().toDataURL("image/png") ?? null;
      } catch {
        return null;
      }
    });
    return () => setChartCaptureFn(null);
  }, [setChartCaptureFn]);

  // Draw dashed Entry / SL / Target lines from AI Analyst suggestion on chart
  const activeAi = aiSuggestions[activeSymbol.symbol];
  useEffect(() => {
    const cSeries = candleSeriesRef.current;
    if (!cSeries) return;
    for (const ln of aiPriceLinesRef.current) {
      try {
        cSeries.removePriceLine(ln);
      } catch {
        // ignore stale lines
      }
    }
    aiPriceLinesRef.current = [];
    if (!activeAi?.available || (activeAi.action !== "BUY" && activeAi.action !== "SELL")) {
      return;
    }
    if (activeAi.entry_price && activeAi.entry_price > 0) {
      aiPriceLinesRef.current.push(
        cSeries.createPriceLine({
          price: activeAi.entry_price,
          color: "#A855F7",
          lineWidth: 1,
          lineStyle: LineStyle.Dashed,
          axisLabelVisible: true,
          title: `AI ${activeAi.action}`,
        })
      );
    }
    if (activeAi.stop_loss && activeAi.stop_loss > 0) {
      aiPriceLinesRef.current.push(
        cSeries.createPriceLine({
          price: activeAi.stop_loss,
          color: "#EF4444",
          lineWidth: 1,
          lineStyle: LineStyle.Dashed,
          axisLabelVisible: true,
          title: "AI SL",
        })
      );
    }
    if (activeAi.targets && activeAi.targets[0] > 0) {
      aiPriceLinesRef.current.push(
        cSeries.createPriceLine({
          price: activeAi.targets[0],
          color: "#10B981",
          lineWidth: 1,
          lineStyle: LineStyle.Dashed,
          axisLabelVisible: true,
          title: "AI Target",
        })
      );
    }
  }, [activeAi, activeSymbol.symbol]);

  // Populate series + order markers when candles or orders update
  useEffect(() => {
    const cSeries = candleSeriesRef.current;
    const vSeries = volSeriesRef.current;
    const e9 = ema9Ref.current;
    const e21 = ema21Ref.current;
    if (!cSeries || !vSeries || !e9 || !e21) return;

    const sorted = [...candles].sort((a, b) => a.timestamp - b.timestamp);
    lastCandleRef.current = sorted[sorted.length - 1] ?? null;

    const cData = sorted.map((c) => ({
      time: Math.floor(c.timestamp / 1000) as UTCTimestamp,
      open: c.open,
      high: c.high,
      low: c.low,
      close: c.close,
    }));
    const vData = sorted.map((c) => ({
      time: Math.floor(c.timestamp / 1000) as UTCTimestamp,
      value: c.volume,
      color: c.close >= c.open ? "rgba(16,185,129,0.35)" : "rgba(239,68,68,0.35)",
    }));

    cSeries.setData(cData);
    vSeries.setData(vData);

    if (showEma) {
      e9.setData(computeEma(sorted, 9));
      e21.setData(computeEma(sorted, 21));
    } else {
      e9.setData([]);
      e21.setData([]);
    }

    // Overlay filled order markers for the active symbol
    const markers: SeriesMarker<Time>[] = orders
      .filter((o) => o.symbol === activeSymbol.symbol && o.status.toUpperCase() === "COMPLETED" && o.created_at > 0)
      .map((o) => ({
        time: Math.floor(o.created_at / 1000) as UTCTimestamp,
        position: o.txn_type === "B" ? ("belowBar" as const) : ("aboveBar" as const),
        color: o.txn_type === "B" ? "#10B981" : "#EF4444",
        shape: o.txn_type === "B" ? ("arrowUp" as const) : ("arrowDown" as const),
        text: `${o.txn_type} ${o.filled_qty} @ ${o.avg_price.toFixed(1)}`,
      }))
      .sort((a, b) => Number(a.time) - Number(b.time));

    markersPluginRef.current?.setMarkers(markers);
  }, [candles, orders, activeSymbol.symbol, showEma]);

  // Apply real-time WebSocket candle updates incrementally via series.update()
  const activeCandleKey = `${activeSymbol.instrument_id}:${timeframe}`;
  const liveCandle = liveCandles[activeCandleKey];
  useEffect(() => {
    if (!liveCandle) return;
    const prev = lastCandleRef.current;
    if (prev && liveCandle.timestamp < prev.timestamp) return;
    lastCandleRef.current = liveCandle;
    const t = Math.floor(liveCandle.timestamp / 1000) as UTCTimestamp;
    candleSeriesRef.current?.update({
      time: t,
      open: liveCandle.open,
      high: liveCandle.high,
      low: liveCandle.low,
      close: liveCandle.close,
    });
    volSeriesRef.current?.update({
      time: t,
      value: liveCandle.volume,
      color: liveCandle.close >= liveCandle.open ? "rgba(16,185,129,0.35)" : "rgba(239,68,68,0.35)",
    });
    bumpChartSeriesUpdates();
  }, [liveCandle, bumpChartSeriesUpdates]);

  // Immediate tick stitching fallback if tick arrived ahead of batch candle frame
  const activeTick = ticks[activeSymbol.instrument_id];
  useEffect(() => {
    if (!activeTick || activeTick.last_trade_price <= 0) return;
    const px = activeTick.last_trade_price;
    const bucketMs = alignBucketMs(normalizeTsMs(activeTick.last_trade_time), timeframe);
    const prev = lastCandleRef.current;
    let nextBar: Candle;
    if (!prev || bucketMs > prev.timestamp) {
      const openPx = prev ? prev.close : px;
      nextBar = {
        timestamp: bucketMs,
        open: openPx,
        high: Math.max(openPx, px),
        low: Math.min(openPx, px),
        close: px,
        volume: 1,
      };
    } else if (bucketMs === prev.timestamp) {
      if (prev.close === px && prev.high >= px && prev.low <= px) return;
      nextBar = {
        ...prev,
        high: Math.max(prev.high, px),
        low: Math.min(prev.low, px),
        close: px,
      };
    } else {
      return;
    }
    lastCandleRef.current = nextBar;
    const t = Math.floor(nextBar.timestamp / 1000) as UTCTimestamp;
    candleSeriesRef.current?.update({
      time: t,
      open: nextBar.open,
      high: nextBar.high,
      low: nextBar.low,
      close: nextBar.close,
    });
    bumpChartSeriesUpdates();
  }, [activeTick?.last_trade_price, activeTick?.received_at_ms, timeframe, bumpChartSeriesUpdates]);

  const ltp = activeTick?.last_trade_price ?? candles[candles.length - 1]?.close ?? 0;

  return (
    <div className="flex flex-col rounded-md border border-slate-200 bg-white dark:border-[#1E222D] dark:bg-[#131722]">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 px-3 py-2 dark:border-[#1E222D]">
        <div className="flex items-center gap-2.5">
          <span className="text-xs font-bold">{activeSymbol.symbol}</span>
          <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-semibold text-slate-500 dark:bg-[#1E222D] dark:text-slate-400">
            {activeSymbol.exchange_segment}
          </span>
          {ltp > 0 && (
            <span
              title={formatPriceSourceTooltip(activeTick, "Sahi REST Candles")}
              className="cursor-help font-mono text-xs font-bold tabular-nums text-emerald-400"
            >
              ₹{ltp.toFixed(2)}
            </span>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-1">
          {TIMEFRAMES.map((tf) => (
            <button
              key={tf}
              onClick={() => setTimeframe(tf)}
              className={`rounded px-2 py-0.5 text-[11px] font-semibold transition ${
                timeframe === tf
                  ? "bg-blue-600 text-white"
                  : "text-slate-500 hover:bg-slate-100 dark:text-slate-400 dark:hover:bg-[#1E222D]"
              }`}
            >
              {tf}
            </button>
          ))}
          <button
            onClick={() => setShowEma(!showEma)}
            className={`ml-2 rounded border px-2 py-0.5 text-[10px] font-semibold ${
              showEma
                ? "border-sky-500/40 bg-sky-500/15 text-sky-400"
                : "border-slate-300 text-slate-400 dark:border-[#1E222D]"
            }`}
          >
            EMA 9/21
          </button>
          <button
            onClick={() =>
              openOrderTicket({
                exchange_segment: activeSymbol.exchange_segment,
                symbol: activeSymbol.symbol,
                instrument_id: activeSymbol.instrument_id,
                txn_type: "B",
                qty: activeSymbol.lot_size ?? 1,
                lot_size: activeSymbol.lot_size,
                price: ltp,
              })
            }
            className="ml-2 rounded bg-emerald-600 px-2.5 py-0.5 text-[11px] font-bold text-white hover:bg-emerald-500"
          >
            Buy (B)
          </button>
          <button
            onClick={() =>
              openOrderTicket({
                exchange_segment: activeSymbol.exchange_segment,
                symbol: activeSymbol.symbol,
                instrument_id: activeSymbol.instrument_id,
                txn_type: "S",
                qty: activeSymbol.lot_size ?? 1,
                lot_size: activeSymbol.lot_size,
                price: ltp,
              })
            }
            className="rounded bg-red-600 px-2.5 py-0.5 text-[11px] font-bold text-white hover:bg-red-500"
          >
            Sell (S)
          </button>
        </div>
      </div>

      <div className="relative h-[360px] w-full">
        <div ref={containerRef} className="h-full w-full" />
        {loading && (
          <div className="pointer-events-none absolute inset-0 flex items-center justify-center bg-white/60 text-xs text-slate-700 dark:bg-black/20 dark:text-slate-300">
            Loading candles...
          </div>
        )}
        {!loading && candles.length === 0 && (
          <div className="pointer-events-none absolute inset-0 flex items-center justify-center text-xs text-slate-500">
            No candle history yet for {activeSymbol.symbol}. Connect Sahi or wait for live ticks.
          </div>
        )}
      </div>
    </div>
  );
}
