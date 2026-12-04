import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AreaSeries,
  BarSeries,
  CandlestickSeries,
  ColorType,
  createChart,
  createSeriesMarkers,
  HistogramSeries,
  LineSeries,
  PriceScaleMode,
  type IChartApi,
  type ISeriesApi,
  type LogicalRange,
  type SeriesMarker,
  type Time,
  type UTCTimestamp,
} from "lightweight-charts";
import {
  BellPlus,
  GitCompare,
  Maximize2,
  Minimize2,
  Pencil,
  Search,
  SlidersHorizontal,
  Star,
  Trash2,
} from "lucide-react";
import { api } from "../../api/client";
import { useTerminalStore } from "../../store/useTerminalStore";
import type { Candle, Instrument, Timeframe } from "../../types/trading";
import { alignBucketMs, formatPriceSourceTooltip, normalizeTsMs } from "../../utils/chartTime";
import {
  calcAtr,
  calcBollinger,
  calcEma,
  calcRsi,
  calcSma,
  calcSupertrend,
  calcVwap,
  toHeikinAshi,
  toNormalizedCompare,
  type ChartAlertItem,
  type ChartIndicatorConfig,
  type ChartPanelConfig,
  type ChartVisualType,
  type DrawingPoint,
  type DrawingShape,
  type DrawingTool,
  type IndicatorKind,
  type LinkGroup,
  type SyncSettings,
} from "./chartMath";

const TIMEFRAMES: Timeframe[] = ["1s", "1m", "3m", "5m", "15m", "30m", "1h", "1d"];
const CHART_TYPES: { id: ChartVisualType; label: string }[] = [
  { id: "candles", label: "Candles" },
  { id: "heikin_ashi", label: "Heikin Ashi" },
  { id: "bars", label: "Bars" },
  { id: "line", label: "Line" },
  { id: "area", label: "Area" },
];
const LINK_GROUPS: LinkGroup[] = ["NONE", "A", "B", "C"];
const GROUP_BADGE_COLORS: Record<LinkGroup, string> = {
  NONE: "text-slate-400 border-slate-300 dark:border-[#1E222D]",
  A: "text-blue-500 border-blue-500/40 bg-blue-500/10",
  B: "text-emerald-500 border-emerald-500/40 bg-emerald-500/10",
  C: "text-amber-500 border-amber-500/40 bg-amber-500/10",
};

interface ChartWorkspacePanelProps {
  panelIndex: number;
  config: ChartPanelConfig;
  sync: SyncSettings;
  isMaximized: boolean;
  externalCrosshair: { group: LinkGroup; time: number | null; sourceId: string } | null;
  externalRange: { group: LinkGroup; range: LogicalRange | null; sourceId: string } | null;
  onChangeConfig: (patch: Partial<ChartPanelConfig>) => void;
  onToggleMaximize: () => void;
  onCrosshairMove: (group: LinkGroup, time: number | null) => void;
  onRangeMove: (group: LinkGroup, range: LogicalRange | null) => void;
  onSymbolChanged: (inst: Instrument, sourcePanel: ChartPanelConfig) => void;
  onTimeframeChanged: (tf: Timeframe, sourcePanel: ChartPanelConfig) => void;
}

export function ChartWorkspacePanel({
  panelIndex,
  config,
  sync,
  isMaximized,
  externalCrosshair,
  externalRange,
  onChangeConfig,
  onToggleMaximize,
  onCrosshairMove,
  onRangeMove,
  onSymbolChanged,
  onTimeframeChanged,
}: ChartWorkspacePanelProps) {
  const {
    theme,
    session,
    feed,
    ticks,
    liveCandles,
    positions,
    orders,
    openOrderTicket,
    addToast,
    refreshWatchlist,
    bumpChartSeriesUpdates,
  } = useTerminalStore();

  const [candles, setCandles] = useState<Candle[]>([]);
  const [dataRev, setDataRev] = useState(0);
  const [compareCandles, setCompareCandles] = useState<Candle[]>([]);
  const [loading, setLoading] = useState(false);

  // Symbol search dropdown
  const [searchOpen, setSearchOpen] = useState(false);
  const [searchQ, setSearchQ] = useState("");
  const [searchRes, setSearchRes] = useState<Instrument[]>([]);

  // Compare search
  const [compareOpen, setCompareOpen] = useState(false);
  const [compareQ, setCompareQ] = useState("");
  const [compareRes, setCompareRes] = useState<Instrument[]>([]);

  // Indicator drawer
  const [indOpen, setIndOpen] = useState(false);

  // Drawings & Alerts persisted in DB per symbol
  const [drawings, setDrawings] = useState<DrawingShape[]>([]);
  const [activeTool, setActiveTool] = useState<DrawingTool>("pointer");
  const [draftStart, setDraftStart] = useState<DrawingPoint | null>(null);
  const [hoverPoint, setHoverPoint] = useState<DrawingPoint | null>(null);
  const [drawTick, setDrawTick] = useState(0); // forces SVG coordinate sync on scroll/zoom
  const [showDrawTools, setShowDrawTools] = useState(false);
  const [alerts, setAlerts] = useState<ChartAlertItem[]>([]);

  // Right-click Context Menu
  const [ctxMenu, setCtxMenu] = useState<{
    x: number;
    y: number;
    price: number;
  } | null>(null);

  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const mainSeriesRef = useRef<ISeriesApi<any> | null>(null);
  const volSeriesRef = useRef<ISeriesApi<any> | null>(null);
  const compareSeriesRef = useRef<ISeriesApi<any> | null>(null);
  const indSeriesRef = useRef<{ config: ChartIndicatorConfig; series: ISeriesApi<any>[] }[]>([]);
  const syncingRef = useRef(false);
  const candlesRef = useRef<Candle[]>([]);
  const lastLiveBarRef = useRef<Candle | null>(null);
  const lastHaBarRef = useRef<Candle | null>(null);
  candlesRef.current = candles;

  // Fetch candles (historical + cache) whenever symbol/timeframe changes
  useEffect(() => {
    let cancelled = false;
    const load = async () => {
      setLoading(true);
      try {
        if (config.isStraddleSynthetic && config.straddleCeId && config.straddlePeId) {
          const b = await api.getOptionCandlesBundle({
            ceId: config.straddleCeId,
            peId: config.straddlePeId,
            timeframe: config.timeframe === "1s" ? "1m" : config.timeframe,
            days: 3,
          });
          if (!cancelled) {
            setCandles(b.combined_candles);
            setDataRev((r) => r + 1);
          }
        } else {
          const days = config.timeframe === "1d" ? 180 : config.timeframe === "1h" ? 30 : 5;
          const res = await api.getCandles(config.instrument_id, config.timeframe, days);
          if (!cancelled) {
            setCandles(res.candles);
            setDataRev((r) => r + 1);
          }
        }
      } catch {
        if (!cancelled) {
          setCandles([]);
          setDataRev((r) => r + 1);
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    };
    load();
    return () => {
      cancelled = true;
    };
  }, [
    config.instrument_id,
    config.timeframe,
    config.isStraddleSynthetic,
    config.straddleCeId,
    config.straddlePeId,
  ]);

  // Fetch compare overlay candles
  useEffect(() => {
    let cancelled = false;
    if (!config.compareInstrumentId) {
      setCompareCandles([]);
      return;
    }
    const days = config.timeframe === "1d" ? 180 : 5;
    api
      .getCandles(config.compareInstrumentId, config.timeframe === "1s" ? "1m" : config.timeframe, days)
      .then((res) => {
        if (!cancelled) setCompareCandles(res.candles);
      })
      .catch(() => {
        if (!cancelled) setCompareCandles([]);
      });
    return () => {
      cancelled = true;
    };
  }, [config.compareInstrumentId, config.timeframe]);

  // Load persisted drawings & active alerts per symbol
  useEffect(() => {
    let cancelled = false;
    api
      .getChartDrawings(config.symbol)
      .then((res) => {
        if (!cancelled) setDrawings((res.drawings as DrawingShape[]) ?? []);
      })
      .catch(() => {});
    api
      .listChartAlerts(config.symbol)
      .then((res) => {
        if (!cancelled) setAlerts((res.alerts as unknown as ChartAlertItem[]) ?? []);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [config.symbol]);

  // Search instruments for main symbol or compare symbol
  useEffect(() => {
    if (!searchOpen) return;
    const t = window.setTimeout(async () => {
      try {
        const res = await api.searchInstruments(searchQ.trim());
        setSearchRes(res.instruments);
      } catch {
        setSearchRes([]);
      }
    }, 150);
    return () => clearTimeout(t);
  }, [searchOpen, searchQ]);

  useEffect(() => {
    if (!compareOpen) return;
    const t = window.setTimeout(async () => {
      try {
        const res = await api.searchInstruments(compareQ.trim());
        setCompareRes(res.instruments);
      } catch {
        setCompareRes([]);
      }
    }, 150);
    return () => clearTimeout(t);
  }, [compareOpen, compareQ]);

  const latestTick = ticks[config.instrument_id];
  const backendLiveCandle = liveCandles[`${config.instrument_id}:${config.timeframe}`];

  // Build structural TradingView Lightweight Chart ONCE per structural config change (never on ticks!)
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
        secondsVisible: config.timeframe === "1s",
        borderColor: isDark ? "#1E222D" : "#E2E8F0",
      },
      rightPriceScale: {
        mode: config.logScale ? PriceScaleMode.Logarithmic : PriceScaleMode.Normal,
        borderColor: isDark ? "#1E222D" : "#E2E8F0",
      },
      crosshair: { mode: 0 },
      width: el.clientWidth,
      height: el.clientHeight || 260,
    });

    let mainSeries: ISeriesApi<any>;
    if (config.chartType === "line") {
      mainSeries = chart.addSeries(LineSeries, { color: "#3B82F6", lineWidth: 2 });
    } else if (config.chartType === "area") {
      mainSeries = chart.addSeries(AreaSeries, {
        lineColor: "#3B82F6",
        topColor: "rgba(59,130,246,0.35)",
        bottomColor: "rgba(59,130,246,0.02)",
      });
    } else if (config.chartType === "bars") {
      mainSeries = chart.addSeries(BarSeries, { upColor: "#10B981", downColor: "#EF4444" });
    } else {
      mainSeries = chart.addSeries(CandlestickSeries, {
        upColor: "#10B981",
        downColor: "#EF4444",
        borderVisible: false,
        wickUpColor: "#10B981",
        wickDownColor: "#EF4444",
      });
    }

    const activeInds = config.indicators.filter((i) => i.enabled !== false);
    const hasVol = activeInds.some((i) => i.type === "volume");
    const hasOsc = activeInds.some((i) => i.type === "rsi" || i.type === "macd" || i.type === "atr");

    let volS: ISeriesApi<any> | null = null;
    if (hasVol) {
      volS = chart.addSeries(HistogramSeries, {
        priceFormat: { type: "volume" },
        priceScaleId: "volume",
      });
      chart.priceScale("volume").applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
    }
    if (hasOsc) {
      mainSeries.priceScale().applyOptions({ scaleMargins: { top: 0.05, bottom: 0.25 } });
    }

    const createdInds: { config: ChartIndicatorConfig; series: ISeriesApi<any>[] }[] = [];
    for (const ind of activeInds) {
      if (ind.type === "ema") {
        createdInds.push({ config: ind, series: [chart.addSeries(LineSeries, { color: ind.color, lineWidth: 1, title: `EMA(${ind.period ?? 20})` })] });
      } else if (ind.type === "sma") {
        createdInds.push({ config: ind, series: [chart.addSeries(LineSeries, { color: ind.color, lineWidth: 1, title: `SMA(${ind.period ?? 20})` })] });
      } else if (ind.type === "vwap") {
        createdInds.push({ config: ind, series: [chart.addSeries(LineSeries, { color: ind.color, lineWidth: 2, title: "VWAP" })] });
      } else if (ind.type === "supertrend") {
        createdInds.push({ config: ind, series: [chart.addSeries(LineSeries, { color: ind.color, lineWidth: 1, title: "Supertrend" })] });
      } else if (ind.type === "bollinger") {
        createdInds.push({
          config: ind,
          series: [
            chart.addSeries(LineSeries, { color: ind.color, lineWidth: 1, title: "BB Upper" }),
            chart.addSeries(LineSeries, { color: ind.color, lineWidth: 1, title: "BB Lower" }),
          ],
        });
      } else if (ind.type === "rsi") {
        chart.priceScale("osc").applyOptions({ scaleMargins: { top: 0.78, bottom: 0.02 } });
        createdInds.push({ config: ind, series: [chart.addSeries(LineSeries, { color: ind.color, lineWidth: 1, priceScaleId: "osc", title: "RSI" })] });
      } else if (ind.type === "atr") {
        chart.priceScale("osc").applyOptions({ scaleMargins: { top: 0.78, bottom: 0.02 } });
        createdInds.push({ config: ind, series: [chart.addSeries(LineSeries, { color: ind.color, lineWidth: 1, priceScaleId: "osc", title: "ATR" })] });
      } else if (ind.type === "macd") {
        chart.priceScale("osc").applyOptions({ scaleMargins: { top: 0.78, bottom: 0.02 } });
        createdInds.push({ config: ind, series: [chart.addSeries(LineSeries, { color: ind.color, lineWidth: 1, priceScaleId: "osc", title: "MACD" })] });
      }
    }

    let cmpSeries: ISeriesApi<any> | null = null;
    if (config.compareSymbol) {
      cmpSeries = chart.addSeries(LineSeries, {
        color: "#F97316",
        lineWidth: 2,
        priceScaleId: "compare",
        title: `${config.compareSymbol} %`,
      });
      chart.priceScale("compare").applyOptions({ position: "left" } as any);
    }

    chartRef.current = chart;
    mainSeriesRef.current = mainSeries;
    volSeriesRef.current = volS;
    compareSeriesRef.current = cmpSeries;
    indSeriesRef.current = createdInds;

    chart.subscribeCrosshairMove((param) => {
      if (syncingRef.current) return;
      onCrosshairMove(config.linkGroup, typeof param.time === "number" ? param.time : null);
    });

    chart.timeScale().subscribeVisibleLogicalRangeChange((range) => {
      setDrawTick((t) => t + 1);
      if (syncingRef.current) return;
      onRangeMove(config.linkGroup, range);
    });

    const ro = new ResizeObserver((entries) => {
      for (const entry of entries) {
        chart.applyOptions({
          width: entry.contentRect.width,
          height: entry.contentRect.height,
        });
        setDrawTick((t) => t + 1);
      }
    });
    ro.observe(el);

    return () => {
      ro.disconnect();
      chart.remove();
      chartRef.current = null;
      mainSeriesRef.current = null;
      volSeriesRef.current = null;
      compareSeriesRef.current = null;
      indSeriesRef.current = [];
    };
  }, [theme, config.chartType, config.logScale, config.indicators, config.compareSymbol]);

  useEffect(() => {
    chartRef.current?.timeScale().applyOptions({ secondsVisible: config.timeframe === "1s" });
  }, [config.timeframe]);

  // Populate historical data, indicators & markers ONLY on full load / config reset (never on every tick)
  useEffect(() => {
    const chart = chartRef.current;
    const mainSeries = mainSeriesRef.current;
    if (!chart || !mainSeries) return;

    const rawSorted = [...candles].sort((a, b) => a.timestamp - b.timestamp);
    lastLiveBarRef.current = rawSorted[rawSorted.length - 1] ?? null;

    const sourceCandles =
      config.chartType === "heikin_ashi" ? toHeikinAshi(rawSorted) : rawSorted;
    lastHaBarRef.current = sourceCandles[sourceCandles.length - 1] ?? null;

    if (config.chartType === "line" || config.chartType === "area") {
      mainSeries.setData(
        sourceCandles.map((c) => ({
          time: Math.floor(c.timestamp / 1000) as UTCTimestamp,
          value: c.close,
        }))
      );
    } else {
      mainSeries.setData(
        sourceCandles.map((c) => ({
          time: Math.floor(c.timestamp / 1000) as UTCTimestamp,
          open: c.open,
          high: c.high,
          low: c.low,
          close: c.close,
        }))
      );
    }

    if (volSeriesRef.current) {
      volSeriesRef.current.setData(
        sourceCandles.map((c) => ({
          time: Math.floor(c.timestamp / 1000) as UTCTimestamp,
          value: c.volume,
          color: c.close >= c.open ? "rgba(16,185,129,0.28)" : "rgba(239,68,68,0.28)",
        }))
      );
    }

    for (const item of indSeriesRef.current) {
      const ind = item.config;
      if (ind.type === "ema") item.series[0]?.setData(calcEma(sourceCandles, ind.period ?? 20));
      else if (ind.type === "sma") item.series[0]?.setData(calcSma(sourceCandles, ind.period ?? 20));
      else if (ind.type === "vwap") item.series[0]?.setData(calcVwap(sourceCandles));
      else if (ind.type === "supertrend") item.series[0]?.setData(calcSupertrend(sourceCandles, ind.period ?? 10, ind.multiplier ?? 3));
      else if (ind.type === "bollinger") {
        const bb = calcBollinger(sourceCandles, ind.period ?? 20, ind.multiplier ?? 2);
        item.series[0]?.setData(bb.upper);
        item.series[1]?.setData(bb.lower);
      } else if (ind.type === "rsi") item.series[0]?.setData(calcRsi(sourceCandles, ind.period ?? 14));
      else if (ind.type === "atr") item.series[0]?.setData(calcAtr(sourceCandles, ind.period ?? 14));
      else if (ind.type === "macd") {
        const fast = calcEma(sourceCandles, 12);
        const slow = calcEma(sourceCandles, 26);
        item.series[0]?.setData(
          fast.map((f, idx) => ({
            time: f.time,
            value: Number((f.value - (slow[idx]?.value ?? f.value)).toFixed(2)),
          }))
        );
      }
    }

    if (compareSeriesRef.current && compareCandles.length > 0) {
      compareSeriesRef.current.setData(toNormalizedCompare(compareCandles));
    }

    const matchingPos = positions.filter(
      (p) => p.symbol === config.symbol && p.net_qty !== 0 && p.net_avg_price > 0
    );
    const createdLines: any[] = [];
    for (const pos of matchingPos) {
      createdLines.push(
        mainSeries.createPriceLine({
          price: pos.net_avg_price,
          color: pos.net_qty > 0 ? "#10B981" : "#EF4444",
          lineWidth: 2,
          lineStyle: 2,
          axisLabelVisible: true,
          title: `Entry (${pos.net_qty})`,
        })
      );
    }
    for (const al of alerts.filter((a) => a.is_active)) {
      createdLines.push(
        mainSeries.createPriceLine({
          price: al.target_price,
          color: "#F59E0B",
          lineWidth: 1,
          lineStyle: 1,
          axisLabelVisible: true,
          title: `Alert ${al.condition === "ABOVE" ? "▲" : "▼"}`,
        })
      );
    }

    if (sourceCandles.length > 0) {
      const symOrders = orders.filter(
        (o) => o.symbol === config.symbol && o.status.toUpperCase() === "COMPLETED" && o.avg_price > 0
      );
      const markers: SeriesMarker<Time>[] = symOrders
        .map((o) => ({
          time: Math.floor((o.last_modified_at || o.created_at) / 1000) as UTCTimestamp,
          position: (o.txn_type === "B" ? "belowBar" : "aboveBar") as "belowBar" | "aboveBar",
          color: o.txn_type === "B" ? "#10B981" : "#EF4444",
          shape: (o.txn_type === "B" ? "arrowUp" : "arrowDown") as "arrowUp" | "arrowDown",
          text: `${o.txn_type} ${o.qty}`,
        }))
        .sort((a, b) => Number(a.time) - Number(b.time));
      createSeriesMarkers(mainSeries, markers);
    }

    chart.timeScale().fitContent();
    return () => {
      for (const ln of createdLines) {
        try {
          mainSeries.removePriceLine(ln);
        } catch {
          // ignore if series disposed
        }
      }
    };
  }, [
    theme,
    config.chartType,
    config.logScale,
    config.indicators,
    config.compareSymbol,
    config.symbol,
    dataRev,
    candles.length > 0,
    compareCandles,
    positions,
    alerts,
    orders,
  ]);

  // Fast incremental live bar update via mainSeries.update() using IST-anchored buckets (never rebuilds chart!)
  useEffect(() => {
    const mainSeries = mainSeriesRef.current;
    if (!mainSeries || config.isStraddleSynthetic) return;

    let incoming: Candle | null = null;
    if (backendLiveCandle) {
      incoming = backendLiveCandle;
    } else if (latestTick && latestTick.last_trade_price > 0) {
      const px = latestTick.last_trade_price;
      const bucketMs = alignBucketMs(normalizeTsMs(latestTick.last_trade_time), config.timeframe);
      const prev = lastLiveBarRef.current;
      if (!prev || bucketMs > prev.timestamp) {
        const openPx = prev ? prev.close : px;
        incoming = {
          timestamp: bucketMs,
          open: openPx,
          high: Math.max(openPx, px),
          low: Math.min(openPx, px),
          close: px,
          volume: 1,
        };
      } else if (bucketMs === prev.timestamp) {
        if (prev.close === px && prev.high >= px && prev.low <= px) return;
        incoming = {
          ...prev,
          high: Math.max(prev.high, px),
          low: Math.min(prev.low, px),
          close: px,
        };
      }
    }

    if (!incoming) return;
    const prevRaw = lastLiveBarRef.current;
    if (prevRaw && incoming.timestamp < prevRaw.timestamp) return;
    lastLiveBarRef.current = incoming;

    // Update candlesRef without triggering full chart rebuild
    if (candlesRef.current.length === 0) {
      candlesRef.current = [incoming];
    } else {
      const lastIdx = candlesRef.current.length - 1;
      if (candlesRef.current[lastIdx].timestamp === incoming.timestamp) {
        candlesRef.current[lastIdx] = incoming;
      } else if (incoming.timestamp > candlesRef.current[lastIdx].timestamp) {
        candlesRef.current.push(incoming);
      }
    }

    let plotBar = incoming;
    if (config.chartType === "heikin_ashi") {
      const prevHa = lastHaBarRef.current;
      const haClose = (incoming.open + incoming.high + incoming.low + incoming.close) / 4;
      const haOpen = prevHa ? (prevHa.open + prevHa.close) / 2 : (incoming.open + incoming.close) / 2;
      plotBar = {
        ...incoming,
        open: haOpen,
        high: Math.max(incoming.high, haOpen, haClose),
        low: Math.min(incoming.low, haOpen, haClose),
        close: haClose,
      };
      lastHaBarRef.current = plotBar;
    }

    const t = Math.floor(plotBar.timestamp / 1000) as UTCTimestamp;
    if (config.chartType === "line" || config.chartType === "area") {
      mainSeries.update({ time: t, value: plotBar.close });
    } else {
      mainSeries.update({
        time: t,
        open: plotBar.open,
        high: plotBar.high,
        low: plotBar.low,
        close: plotBar.close,
      });
    }
    if (volSeriesRef.current) {
      volSeriesRef.current.update({
        time: t,
        value: plotBar.volume,
        color: plotBar.close >= plotBar.open ? "rgba(16,185,129,0.28)" : "rgba(239,68,68,0.28)",
      });
    }
    bumpChartSeriesUpdates();
  }, [
    backendLiveCandle,
    latestTick?.last_trade_price,
    latestTick?.received_at_ms,
    config.timeframe,
    config.chartType,
    config.isStraddleSynthetic,
    bumpChartSeriesUpdates,
  ]);

  // Apply external crosshair sync
  useEffect(() => {
    if (!sync.crosshair || !externalCrosshair || externalCrosshair.sourceId === config.id) return;
    if (externalCrosshair.group !== "NONE" && config.linkGroup !== externalCrosshair.group) return;
    if (externalCrosshair.group === "NONE" && config.linkGroup !== "NONE") return;
    const chart = chartRef.current;
    const series = mainSeriesRef.current;
    if (!chart || !series) return;
    syncingRef.current = true;
    try {
      if (externalCrosshair.time !== null) {
        const match = candlesRef.current.find(
          (c) => Math.floor(c.timestamp / 1000) === externalCrosshair.time
        );
        if (match) {
          chart.setCrosshairPosition(match.close, externalCrosshair.time as UTCTimestamp, series);
        }
      } else {
        chart.clearCrosshairPosition();
      }
    } catch {
      // ignore out-of-range
    } finally {
      syncingRef.current = false;
    }
  }, [externalCrosshair, sync.crosshair, config.id, config.linkGroup]);

  // Apply external time-scale range sync
  useEffect(() => {
    if (!sync.timeScale || !externalRange || externalRange.sourceId === config.id) return;
    if (externalRange.group !== "NONE" && config.linkGroup !== externalRange.group) return;
    const chart = chartRef.current;
    if (!chart || !externalRange.range) return;
    syncingRef.current = true;
    try {
      chart.timeScale().setVisibleLogicalRange(externalRange.range);
    } catch {
      // ignore
    } finally {
      syncingRef.current = false;
    }
  }, [externalRange, sync.timeScale, config.id, config.linkGroup]);

  // Drawing canvas coordinate conversions
  const toChartCoords = useCallback((clientX: number, clientY: number): DrawingPoint | null => {
    const el = containerRef.current;
    const chart = chartRef.current;
    const series = mainSeriesRef.current;
    if (!el || !chart || !series) return null;
    const rect = el.getBoundingClientRect();
    const x = clientX - rect.left;
    const y = clientY - rect.top;
    const t = chart.timeScale().coordinateToTime(x);
    const p = series.coordinateToPrice(y);
    if (p === null) return null;
    const fallbackT =
      candlesRef.current.length > 0
        ? Math.floor(candlesRef.current[candlesRef.current.length - 1].timestamp / 1000)
        : Math.floor(Date.now() / 1000);
    return { time: typeof t === "number" ? t : fallbackT, price: Number(p.toFixed(2)) };
  }, []);

  const toPixelCoords = useCallback(
    (pt: DrawingPoint): { x: number; y: number } | null => {
      const chart = chartRef.current;
      const series = mainSeriesRef.current;
      if (!chart || !series) return null;
      const x = chart.timeScale().timeToCoordinate(pt.time as UTCTimestamp);
      const y = series.priceToCoordinate(pt.price);
      if (x === null || y === null) return null;
      return { x, y };
    },
    [drawTick]
  );

  const persistDrawings = async (next: DrawingShape[]) => {
    setDrawings(next);
    try {
      await api.saveChartDrawings(config.symbol, config.instrument_id, next);
    } catch {
      // ignore offline DB write errors
    }
  };

  const handleCanvasClick = (e: React.MouseEvent<SVGSVGElement>) => {
    if (activeTool === "pointer") return;
    const pt = toChartCoords(e.clientX, e.clientY);
    if (!pt) return;

    if (activeTool === "hline" || activeTool === "text") {
      const noteText = activeTool === "text" ? window.prompt("Note label:", "Support") || "Note" : undefined;
      const shape: DrawingShape = {
        id: `${Date.now()}`,
        tool: activeTool,
        p1: pt,
        text: noteText,
        color: activeTool === "hline" ? "#F59E0B" : "#38BDF8",
      };
      persistDrawings([...drawings, shape]);
      setActiveTool("pointer");
      return;
    }

    if (!draftStart) {
      setDraftStart(pt);
    } else {
      const shape: DrawingShape = {
        id: `${Date.now()}`,
        tool: activeTool,
        p1: draftStart,
        p2: pt,
        color: activeTool === "measure" ? "#A855F7" : "#3B82F6",
      };
      persistDrawings([...drawings, shape]);
      setDraftStart(null);
      setHoverPoint(null);
      setActiveTool("pointer");
    }
  };

  const handleContextMenu = (e: React.MouseEvent<HTMLDivElement>) => {
    e.preventDefault();
    const pt = toChartCoords(e.clientX, e.clientY);
    const ltp = ticks[config.instrument_id]?.last_trade_price || candles[candles.length - 1]?.close || 0;
    setCtxMenu({
      x: e.nativeEvent.offsetX,
      y: e.nativeEvent.offsetY,
      price: pt?.price ?? ltp,
    });
  };

  const handleCreateAlert = async (targetPrice: number) => {
    const ltp = ticks[config.instrument_id]?.last_trade_price || candles[candles.length - 1]?.close || targetPrice;
    const cond = targetPrice >= ltp ? "ABOVE" : "BELOW";
    try {
      const res = await api.createChartAlert({
        instrument_id: config.instrument_id,
        symbol: config.symbol,
        exchange_segment: config.exchange_segment,
        target_price: Number(targetPrice.toFixed(2)),
        condition: cond,
      });
      setAlerts((prev) => [res.alert as unknown as ChartAlertItem, ...prev]);
      addToast({
        type: "success",
        title: "Price Alert Set",
        message: `${config.symbol} ${cond} ₹${targetPrice.toFixed(2)}`,
      });
    } catch {
      addToast({ type: "error", title: "Alert Error", message: "Could not create alert" });
    }
  };

  const toggleIndicator = (kind: IndicatorKind) => {
    const exists = config.indicators.find((i) => i.type === kind);
    if (exists) {
      onChangeConfig({ indicators: config.indicators.filter((i) => i.type !== kind) });
    } else {
      const defaults: Record<IndicatorKind, ChartIndicatorConfig> = {
        ema: { id: `ema-${Date.now()}`, type: "ema", period: 20, color: "#38BDF8" },
        sma: { id: `sma-${Date.now()}`, type: "sma", period: 50, color: "#F59E0B" },
        vwap: { id: `vwap-${Date.now()}`, type: "vwap", color: "#A855F7" },
        supertrend: { id: `st-${Date.now()}`, type: "supertrend", period: 10, multiplier: 3, color: "#EC4899" },
        bollinger: { id: `bb-${Date.now()}`, type: "bollinger", period: 20, multiplier: 2, color: "#60A5FA" },
        rsi: { id: `rsi-${Date.now()}`, type: "rsi", period: 14, color: "#22D3EE" },
        macd: { id: `macd-${Date.now()}`, type: "macd", color: "#34D399" },
        atr: { id: `atr-${Date.now()}`, type: "atr", period: 14, color: "#FB923C" },
        volume: { id: `vol-${Date.now()}`, type: "volume", color: "#64748B" },
      };
      onChangeConfig({ indicators: [...config.indicators, defaults[kind]] });
    }
  };

  const lastBar = candles[candles.length - 1];
  const liveLtp = latestTick?.last_trade_price || lastBar?.close || 0;
  const prevClose = latestTick?.prev_close_price || (candles.length > 1 ? candles[candles.length - 2].close : 0);
  const chg = liveLtp > 0 && prevClose > 0 ? liveLtp - prevClose : 0;
  const chgPct = prevClose > 0 ? (chg / prevClose) * 100 : 0;

  const marketPhase = session?.market?.phase ?? "CLOSED";
  const renderList = useMemo(
    () =>
      draftStart && hoverPoint && activeTool !== "pointer"
        ? [...drawings, { id: "preview", tool: activeTool as Exclude<DrawingTool, "pointer">, p1: draftStart, p2: hoverPoint, color: "#3B82F6" }]
        : drawings,
    [drawings, draftStart, hoverPoint, activeTool]
  );

  return (
    <div
      className="relative flex h-full flex-col overflow-hidden rounded-md border border-slate-200 bg-white dark:border-[#1E222D] dark:bg-[#131722]"
      onClick={() => setCtxMenu(null)}
    >
      {/* Compact Header & Toolbars */}
      <div className="flex flex-wrap items-center justify-between gap-1 border-b border-slate-200 px-2 py-1 text-[11px] dark:border-[#1E222D]">
        <div className="flex flex-wrap items-center gap-1.5">
          {/* Panel Number + Link Group */}
          <span className="rounded bg-slate-200 px-1 py-0.5 font-mono text-[10px] font-bold text-slate-700 dark:bg-[#1E222D] dark:text-slate-300">
            #{panelIndex + 1}
          </span>
          <button
            onClick={() => {
              const next = LINK_GROUPS[(LINK_GROUPS.indexOf(config.linkGroup) + 1) % LINK_GROUPS.length];
              onChangeConfig({ linkGroup: next });
            }}
            className={`rounded border px-1.5 py-0.5 text-[10px] font-bold ${GROUP_BADGE_COLORS[config.linkGroup]}`}
            title="Cycle Sync Link Group (None / A / B / C)"
          >
            {config.linkGroup === "NONE" ? "Unlinked" : `Grp ${config.linkGroup}`}
          </button>

          {/* Master Symbol Star */}
          <button
            onClick={() => onChangeConfig({ isMaster: !config.isMaster })}
            className={`rounded p-0.5 ${config.isMaster ? "text-amber-400" : "text-slate-400 hover:text-amber-400"}`}
            title="Toggle Master Symbol for Group Sync"
          >
            <Star className="h-3.5 w-3.5" fill={config.isMaster ? "currentColor" : "none"} />
          </button>

          {/* Symbol Picker */}
          <div className="relative">
            <button
              onClick={() => setSearchOpen((o) => !o)}
              className="flex items-center gap-1 rounded border border-slate-300 bg-slate-50 px-1.5 py-0.5 font-bold text-slate-900 hover:border-blue-500 dark:border-[#1E222D] dark:bg-[#0B0E14] dark:text-slate-100"
            >
              <Search className="h-3 w-3 text-slate-400" />
              <span className="max-w-[130px] truncate">{config.symbol}</span>
            </button>
            {searchOpen && (
              <div className="absolute left-0 top-full z-40 mt-1 w-64 rounded-md border border-slate-200 bg-white p-1.5 shadow-xl dark:border-[#1E222D] dark:bg-[#131722]">
                <input
                  autoFocus
                  value={searchQ}
                  onChange={(e) => setSearchQ(e.target.value)}
                  placeholder="Search NSE / NFO / BSE / Options..."
                  className="mb-1 w-full rounded border border-slate-300 bg-slate-50 px-2 py-1 text-xs outline-none dark:border-[#1E222D] dark:bg-[#0B0E14]"
                />
                <div className="max-h-48 overflow-y-auto divide-y divide-slate-100 dark:divide-[#1E222D]">
                  {searchRes.map((inst) => (
                    <button
                      key={inst.id}
                      onClick={() => {
                        onSymbolChanged(inst, config);
                        setSearchOpen(false);
                        setSearchQ("");
                      }}
                      className="flex w-full items-center justify-between px-2 py-1 text-left hover:bg-slate-100 dark:hover:bg-[#1E222D]"
                    >
                      <span className="font-semibold">{inst.symbol || inst.company_name}</span>
                      <span className="text-[10px] text-slate-400">{inst.segment}</span>
                    </button>
                  ))}
                </div>
              </div>
            )}
          </div>

          {/* Live Price & OHLC Header */}
          <div className="flex items-center gap-1.5 font-mono tabular-nums">
            <span
              title={formatPriceSourceTooltip(latestTick, "Sahi REST Candles")}
              className="cursor-help font-bold"
            >
              ₹{liveLtp.toFixed(2)}
            </span>
            <span className={chg >= 0 ? "text-emerald-600 dark:text-emerald-400" : "text-red-600 dark:text-red-400"}>
              {chg >= 0 ? "+" : ""}
              {chg.toFixed(1)} ({chgPct.toFixed(2)}%)
            </span>
            {lastBar && (
              <span className="hidden text-[10px] text-slate-500 xl:inline">
                O:{lastBar.open.toFixed(1)} H:{lastBar.high.toFixed(1)} L:{lastBar.low.toFixed(1)} V:{lastBar.volume.toLocaleString()}
              </span>
            )}
          </div>
        </div>

        {/* Right Controls */}
        <div className="flex flex-wrap items-center gap-1">
          <select
            value={config.timeframe}
            onChange={(e) => onTimeframeChanged(e.target.value as Timeframe, config)}
            className="rounded border border-slate-300 bg-slate-50 px-1 py-0.5 font-mono text-[10px] dark:border-[#1E222D] dark:bg-[#0B0E14]"
          >
            {TIMEFRAMES.map((tf) => (
              <option key={tf} value={tf}>
                {tf}
              </option>
            ))}
          </select>

          <select
            value={config.chartType}
            onChange={(e) => onChangeConfig({ chartType: e.target.value as ChartVisualType })}
            className="rounded border border-slate-300 bg-slate-50 px-1 py-0.5 text-[10px] dark:border-[#1E222D] dark:bg-[#0B0E14]"
          >
            {CHART_TYPES.map((ct) => (
              <option key={ct.id} value={ct.id}>
                {ct.label}
              </option>
            ))}
          </select>

          <button
            onClick={() => onChangeConfig({ logScale: !config.logScale })}
            className={`rounded border px-1.5 py-0.5 text-[10px] font-semibold ${
              config.logScale
                ? "border-blue-500/40 bg-blue-600/15 text-blue-600 dark:text-blue-400"
                : "border-slate-300 text-slate-500 dark:border-[#1E222D]"
            }`}
            title="Toggle Log Price Scale"
          >
            Log
          </button>

          {/* Indicators Popover */}
          <div className="relative">
            <button
              onClick={() => setIndOpen((o) => !o)}
              className="flex items-center gap-0.5 rounded border border-slate-300 px-1.5 py-0.5 text-[10px] hover:bg-slate-100 dark:border-[#1E222D] dark:hover:bg-[#1E222D]"
              title="Indicators"
            >
              <SlidersHorizontal className="h-3 w-3" /> Ind ({config.indicators.length})
            </button>
            {indOpen && (
              <div className="absolute right-0 top-full z-40 mt-1 w-56 rounded-md border border-slate-200 bg-white p-2 shadow-xl dark:border-[#1E222D] dark:bg-[#131722]">
                <div className="mb-1 text-[10px] font-bold uppercase text-slate-400">Toggle & Edit Indicators</div>
                {(["ema", "sma", "vwap", "supertrend", "bollinger", "rsi", "macd", "atr", "volume"] as IndicatorKind[]).map(
                  (kind) => {
                    const found = config.indicators.find((i) => i.type === kind);
                    return (
                      <div key={kind} className="flex items-center justify-between py-0.5 text-[11px]">
                        <label className="flex items-center gap-1.5 cursor-pointer">
                          <input type="checkbox" checked={Boolean(found)} onChange={() => toggleIndicator(kind)} />
                          <span className="uppercase">{kind}</span>
                        </label>
                        {found && found.period !== undefined && (
                          <input
                            type="number"
                            value={found.period}
                            onChange={(e) =>
                              onChangeConfig({
                                indicators: config.indicators.map((x) =>
                                  x.id === found.id ? { ...x, period: Math.max(2, Number(e.target.value)) } : x
                                ),
                              })
                            }
                            className="w-12 rounded border border-slate-300 bg-slate-50 px-1 py-0.5 font-mono text-[10px] dark:border-[#1E222D] dark:bg-[#0B0E14]"
                          />
                        )}
                      </div>
                    );
                  }
                )}
              </div>
            )}
          </div>

          {/* Compare Overlay */}
          <div className="relative">
            <button
              onClick={() => setCompareOpen((o) => !o)}
              className={`flex items-center gap-0.5 rounded border px-1.5 py-0.5 text-[10px] ${
                config.compareSymbol
                  ? "border-orange-500/40 bg-orange-500/15 text-orange-500"
                  : "border-slate-300 text-slate-500 dark:border-[#1E222D]"
              }`}
              title="Compare symbol (% overlay)"
            >
              <GitCompare className="h-3 w-3" /> {config.compareSymbol || "Cmp"}
            </button>
            {compareOpen && (
              <div className="absolute right-0 top-full z-40 mt-1 w-56 rounded-md border border-slate-200 bg-white p-1.5 shadow-xl dark:border-[#1E222D] dark:bg-[#131722]">
                <input
                  autoFocus
                  value={compareQ}
                  onChange={(e) => setCompareQ(e.target.value)}
                  placeholder="Compare symbol (%)"
                  className="mb-1 w-full rounded border border-slate-300 bg-slate-50 px-2 py-1 text-xs outline-none dark:border-[#1E222D] dark:bg-[#0B0E14]"
                />
                {config.compareSymbol && (
                  <button
                    onClick={() => {
                      onChangeConfig({ compareSymbol: null, compareInstrumentId: null });
                      setCompareOpen(false);
                    }}
                    className="mb-1 w-full rounded bg-red-500/15 py-0.5 text-[10px] text-red-500"
                  >
                    Remove Compare ({config.compareSymbol})
                  </button>
                )}
                <div className="max-h-36 overflow-y-auto divide-y divide-slate-100 dark:divide-[#1E222D]">
                  {compareRes.map((inst) => (
                    <button
                      key={inst.id}
                      onClick={() => {
                        onChangeConfig({
                          compareSymbol: inst.symbol || inst.company_name,
                          compareInstrumentId: inst.id,
                        });
                        setCompareOpen(false);
                      }}
                      className="flex w-full justify-between px-2 py-1 text-left text-[11px] hover:bg-slate-100 dark:hover:bg-[#1E222D]"
                    >
                      <span>{inst.symbol || inst.company_name}</span>
                      <span className="text-slate-400">{inst.segment}</span>
                    </button>
                  ))}
                </div>
              </div>
            )}
          </div>

          <button
            onClick={() => setShowDrawTools((s) => !s)}
            className={`rounded border px-1.5 py-0.5 text-[10px] ${
              showDrawTools || activeTool !== "pointer"
                ? "border-blue-500/40 bg-blue-600/15 text-blue-600 dark:text-blue-400"
                : "border-slate-300 text-slate-500 dark:border-[#1E222D]"
            }`}
            title="Drawing Tools"
          >
            <Pencil className="h-3 w-3" />
          </button>

          <button
            onClick={() => handleCreateAlert(liveLtp)}
            className="rounded border border-slate-300 p-0.5 text-slate-500 hover:text-amber-500 dark:border-[#1E222D]"
            title="Set Price Alert near LTP"
          >
            <BellPlus className="h-3 w-3" />
          </button>

          <button
            onClick={onToggleMaximize}
            className="rounded border border-slate-300 p-0.5 text-slate-500 hover:text-blue-500 dark:border-[#1E222D]"
            title={isMaximized ? "Restore Grid (Esc)" : `Maximize Panel #${panelIndex + 1} (Key ${panelIndex + 1})`}
          >
            {isMaximized ? <Minimize2 className="h-3 w-3" /> : <Maximize2 className="h-3 w-3" />}
          </button>
        </div>
      </div>

      {/* Collapsible Drawing Toolbar */}
      {showDrawTools && (
        <div className="flex flex-wrap items-center gap-1 border-b border-slate-200 bg-slate-50 px-2 py-1 text-[10px] dark:border-[#1E222D] dark:bg-[#0B0E14]">
          {(
            [
              { id: "pointer", label: "Cursor" },
              { id: "trendline", label: "Trend" },
              { id: "hline", label: "H-Line" },
              { id: "ray", label: "Ray" },
              { id: "rect", label: "Rect" },
              { id: "fib", label: "Fib" },
              { id: "text", label: "Note" },
              { id: "measure", label: "Measure" },
            ] as const
          ).map((t) => (
            <button
              key={t.id}
              onClick={() => {
                setActiveTool(t.id);
                setDraftStart(null);
              }}
              className={`rounded px-1.5 py-0.5 font-semibold ${
                activeTool === t.id ? "bg-blue-600 text-white" : "text-slate-600 hover:bg-slate-200 dark:text-slate-300 dark:hover:bg-[#1E222D]"
              }`}
            >
              {t.label}
            </button>
          ))}
          <button
            onClick={() => persistDrawings([])}
            className="ml-auto flex items-center gap-0.5 rounded px-1.5 py-0.5 text-red-500 hover:bg-red-500/10"
          >
            <Trash2 className="h-3 w-3" /> Clear ({drawings.length})
          </button>
        </div>
      )}

      {/* Chart Body + Interactive SVG Drawing Layer + Right-Click Menu */}
      <div className="relative flex-1 min-h-[160px]" onContextMenu={handleContextMenu}>
        <div ref={containerRef} className="h-full w-full" />

        {/* Interactive SVG Drawings Overlay */}
        <svg
          onClick={handleCanvasClick}
          onMouseMove={(e) => {
            if (draftStart) setHoverPoint(toChartCoords(e.clientX, e.clientY));
          }}
          className={`absolute inset-0 h-full w-full ${
            activeTool === "pointer" ? "pointer-events-none" : "cursor-crosshair"
          }`}
        >
          {renderList.map((sh) => {
            const c1 = toPixelCoords(sh.p1);
            if (!c1) return null;
            if (sh.tool === "hline") {
              return (
                <line key={sh.id} x1={0} y1={c1.y} x2="100%" y2={c1.y} stroke={sh.color || "#F59E0B"} strokeWidth={1.5} strokeDasharray="4,3" />
              );
            }
            if (sh.tool === "text") {
              return (
                <text key={sh.id} x={c1.x} y={c1.y} fill={sh.color || "#38BDF8"} fontSize="11" fontWeight="bold">
                  {sh.text || "Note"}
                </text>
              );
            }
            const c2 = sh.p2 ? toPixelCoords(sh.p2) : null;
            if (!c2) return null;
            if (sh.tool === "trendline") {
              return <line key={sh.id} x1={c1.x} y1={c1.y} x2={c2.x} y2={c2.y} stroke={sh.color || "#3B82F6"} strokeWidth={2} />;
            }
            if (sh.tool === "ray") {
              const dx = c2.x - c1.x || 1;
              const dy = c2.y - c1.y;
              const factor = dx > 0 ? 2000 / dx : -2000 / dx;
              return <line key={sh.id} x1={c1.x} y1={c1.y} x2={c1.x + dx * Math.abs(factor)} y2={c1.y + dy * Math.abs(factor)} stroke={sh.color || "#3B82F6"} strokeWidth={1.8} />;
            }
            if (sh.tool === "rect") {
              return (
                <rect
                  key={sh.id}
                  x={Math.min(c1.x, c2.x)}
                  y={Math.min(c1.y, c2.y)}
                  width={Math.abs(c2.x - c1.x)}
                  height={Math.abs(c2.y - c1.y)}
                  fill="rgba(59,130,246,0.12)"
                  stroke="#3B82F6"
                  strokeWidth={1.2}
                />
              );
            }
            if (sh.tool === "fib" && sh.p2) {
              const levels = [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1];
              return (
                <g key={sh.id}>
                  {levels.map((lv) => {
                    const y = c1.y + (c2.y - c1.y) * lv;
                    const x0 = Math.min(c1.x, c2.x);
                    const x1 = Math.max(c1.x, c2.x, x0 + 80);
                    return (
                      <g key={lv}>
                        <line x1={x0} y1={y} x2={x1} y2={y} stroke="#F59E0B" strokeWidth={1} strokeDasharray="3,2" />
                        <text x={x0 + 4} y={y - 3} fontSize="9" fill="#F59E0B">
                          {lv.toFixed(3)}
                        </text>
                      </g>
                    );
                  })}
                </g>
              );
            }
            if (sh.tool === "measure" && sh.p2) {
              const diff = sh.p2.price - sh.p1.price;
              const pct = sh.p1.price > 0 ? (diff / sh.p1.price) * 100 : 0;
              return (
                <g key={sh.id}>
                  <rect
                    x={Math.min(c1.x, c2.x)}
                    y={Math.min(c1.y, c2.y)}
                    width={Math.max(4, Math.abs(c2.x - c1.x))}
                    height={Math.max(4, Math.abs(c2.y - c1.y))}
                    fill="rgba(168,85,247,0.18)"
                    stroke="#A855F7"
                  />
                  <text x={(c1.x + c2.x) / 2} y={Math.min(c1.y, c2.y) - 4} textAnchor="middle" fontSize="10" fill="#A855F7" fontWeight="bold">
                    {diff >= 0 ? "+" : ""}
                    {diff.toFixed(2)} ({pct.toFixed(2)}%)
                  </text>
                </g>
              );
            }
            return null;
          })}
        </svg>

        {/* Status Overlays (Loading, No Data, Market Closed, Session Expired, Feed Disconnected) */}
        <div className="pointer-events-none absolute left-2 top-2 flex flex-wrap gap-1.5 text-[10px]">
          {session?.session_expired && (
            <span className="rounded bg-red-600/80 px-1.5 py-0.5 font-semibold text-white">Session Expired</span>
          )}
          {!feed.market_feed_connected && (
            <span className="rounded bg-amber-600/80 px-1.5 py-0.5 font-semibold text-white">Feed Disconnected</span>
          )}
          {marketPhase !== "OPEN" && lastBar && (
            <span className="rounded bg-slate-700/75 px-1.5 py-0.5 text-slate-100">
              Market {marketPhase} · Last {new Date(lastBar.timestamp).toLocaleTimeString()}
            </span>
          )}
        </div>

        {loading && (
          <div className="pointer-events-none absolute inset-0 flex items-center justify-center bg-white/50 text-xs dark:bg-black/25">
            Loading {config.symbol}...
          </div>
        )}
        {!loading && candles.length === 0 && (
          <div className="pointer-events-none absolute inset-0 flex items-center justify-center text-xs text-slate-500">
            {config.timeframe === "1s"
              ? `No live ticks yet for 1s chart (${config.symbol}). Switch to 5m or wait for market ticks.`
              : `No candle data available for ${config.symbol}.`}
          </div>
        )}

        {/* Right-Click Context Menu */}
        {ctxMenu && (
          <div
            style={{ left: ctxMenu.x, top: ctxMenu.y }}
            className="absolute z-50 w-48 rounded-md border border-slate-200 bg-white py-1 text-xs shadow-2xl dark:border-[#1E222D] dark:bg-[#131722]"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="border-b border-slate-200 px-3 py-1 font-mono text-[10px] text-slate-400 dark:border-[#1E222D]">
              {config.symbol} @ ₹{ctxMenu.price.toFixed(2)}
            </div>
            <button
              onClick={() => {
                openOrderTicket({
                  exchange_segment: config.exchange_segment,
                  symbol: config.symbol,
                  instrument_id: config.instrument_id,
                  txn_type: "B",
                  qty: 1,
                  price: ctxMenu.price,
                });
                setCtxMenu(null);
              }}
              className="flex w-full px-3 py-1.5 text-left font-semibold text-emerald-600 hover:bg-slate-100 dark:text-emerald-400 dark:hover:bg-[#1E222D]"
            >
              Buy {config.symbol}
            </button>
            <button
              onClick={() => {
                openOrderTicket({
                  exchange_segment: config.exchange_segment,
                  symbol: config.symbol,
                  instrument_id: config.instrument_id,
                  txn_type: "S",
                  qty: 1,
                  price: ctxMenu.price,
                });
                setCtxMenu(null);
              }}
              className="flex w-full px-3 py-1.5 text-left font-semibold text-red-600 hover:bg-slate-100 dark:text-red-400 dark:hover:bg-[#1E222D]"
            >
              Sell {config.symbol}
            </button>
            <button
              onClick={() => {
                handleCreateAlert(ctxMenu.price);
                setCtxMenu(null);
              }}
              className="flex w-full px-3 py-1.5 text-left hover:bg-slate-100 dark:hover:bg-[#1E222D]"
            >
              Set Price Alert @ ₹{ctxMenu.price.toFixed(2)}
            </button>
            <button
              onClick={async () => {
                await api.addToWatchlist({
                  instrument_id: config.instrument_id,
                  symbol: config.symbol,
                  exchange_segment: config.exchange_segment,
                });
                await refreshWatchlist();
                addToast({ type: "success", title: "Added to Watchlist", message: config.symbol });
                setCtxMenu(null);
              }}
              className="flex w-full px-3 py-1.5 text-left hover:bg-slate-100 dark:hover:bg-[#1E222D]"
            >
              Add to Watchlist
            </button>
            <button
              onClick={() => {
                navigator.clipboard?.writeText(ctxMenu.price.toFixed(2));
                setCtxMenu(null);
              }}
              className="flex w-full px-3 py-1.5 text-left hover:bg-slate-100 dark:hover:bg-[#1E222D]"
            >
              Copy Price ({ctxMenu.price.toFixed(2)})
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
