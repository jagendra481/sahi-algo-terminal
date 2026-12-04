import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { LogicalRange } from "lightweight-charts";
import {
  AlertTriangle,
  Columns2,
  FolderOpen,
  Layers,
  Link2,
  Save,
  Trash2,
} from "lucide-react";
import { api } from "../api/client";
import { ChartWorkspacePanel } from "../components/multichart/ChartWorkspacePanel";
import type {
  ChartPanelConfig,
  LinkGroup,
  MultiChartLayoutType,
  SyncSettings,
} from "../components/multichart/chartMath";
import { useTerminalStore } from "../store/useTerminalStore";
import type { Instrument, Tick, Timeframe } from "../types/trading";

const INITIAL_PANELS: ChartPanelConfig[] = [
  {
    id: "p1",
    instrument_id: 10854,
    symbol: "NIFTY 50",
    exchange_segment: "NSE",
    timeframe: "5m",
    chartType: "candles",
    logScale: false,
    linkGroup: "A",
    isMaster: true,
    compareSymbol: null,
    compareInstrumentId: null,
    indicators: [
      { id: "p1-ema9", type: "ema", period: 9, color: "#38BDF8" },
      { id: "p1-ema21", type: "ema", period: 21, color: "#F59E0B" },
    ],
  },
  {
    id: "p2",
    instrument_id: 10855,
    symbol: "NIFTY BANK",
    exchange_segment: "NSE",
    timeframe: "5m",
    chartType: "candles",
    logScale: false,
    linkGroup: "A",
    isMaster: false,
    compareSymbol: null,
    compareInstrumentId: null,
    indicators: [{ id: "p2-vwap", type: "vwap", color: "#A855F7" }],
  },
  {
    id: "p3",
    instrument_id: 12027,
    symbol: "RELIANCE",
    exchange_segment: "NSE",
    timeframe: "15m",
    chartType: "candles",
    logScale: false,
    linkGroup: "B",
    isMaster: false,
    compareSymbol: null,
    compareInstrumentId: null,
    indicators: [{ id: "p3-st", type: "supertrend", period: 10, multiplier: 3, color: "#EC4899" }],
  },
  {
    id: "p4",
    instrument_id: 10856,
    symbol: "NIFTY FIN SERVICE",
    exchange_segment: "NSE",
    timeframe: "15m",
    chartType: "candles",
    logScale: false,
    linkGroup: "B",
    isMaster: false,
    compareSymbol: null,
    compareInstrumentId: null,
    indicators: [{ id: "p4-rsi", type: "rsi", period: 14, color: "#22D3EE" }],
  },
];

const LAYOUT_OPTIONS: { id: MultiChartLayoutType; label: string; count: number }[] = [
  { id: "2x2", label: "2×2 Grid", count: 4 },
  { id: "1plus3", label: "1 Large + 3", count: 4 },
  { id: "4col", label: "4 Cols", count: 4 },
  { id: "4row", label: "4 Rows", count: 4 },
  { id: "1x1", label: "1 Chart", count: 1 },
  { id: "1x2", label: "2 Charts", count: 2 },
  { id: "1x3", label: "3 Charts", count: 3 },
];

export function MultiChartPage() {
  const { ticks, addToast } = useTerminalStore();

  const [layoutType, setLayoutType] = useState<MultiChartLayoutType>("2x2");
  const [panels, setPanels] = useState<ChartPanelConfig[]>(INITIAL_PANELS);
  const [sync, setSync] = useState<SyncSettings>({
    crosshair: true,
    timeScale: false,
    symbol: false,
    timeframe: false,
  });

  // Resizable split ratios & maximize + mobile responsive tab
  const [splitX, setSplitX] = useState(50);
  const [splitY, setSplitY] = useState(50);
  const [maximizedIdx, setMaximizedIdx] = useState<number | null>(null);
  const [mobileIdx, setMobileIdx] = useState(0);

  // Sync signals across panels
  const [extCrosshair, setExtCrosshair] = useState<{
    group: LinkGroup;
    time: number | null;
    sourceId: string;
  } | null>(null);
  const [extRange, setExtRange] = useState<{
    group: LinkGroup;
    range: LogicalRange | null;
    sourceId: string;
  } | null>(null);

  // Market summary ticker bar & WS quota state
  const [marketBar, setMarketBar] = useState<
    { label: string; instrument_id: number; segment: string; tick: Tick | null }[]
  >([]);
  const [wsQuota, setWsQuota] = useState<{
    unique: number;
    total: number;
    limit: number;
    limitReached: boolean;
  } | null>(null);

  // Layouts & Options 4X mode state
  const [savedLayouts, setSavedLayouts] = useState<Record<string, unknown>[]>([]);
  const [presets, setPresets] = useState<Record<string, unknown>[]>([]);
  const [layoutName, setLayoutName] = useState("My Workspace");
  const [layoutMenuOpen, setLayoutMenuOpen] = useState(false);
  const [autoSwitchAtm, setAutoSwitchAtm] = useState(false);
  const [options4PackUnderlying, setOptions4PackUnderlying] = useState<{
    id: number;
    symbol: string;
  } | null>(null);

  const gridRef = useRef<HTMLDivElement | null>(null);

  // Initial load: saved layouts, presets, and market bar tickers
  useEffect(() => {
    let cancelled = false;
    Promise.all([
      api.listChartLayouts().catch(() => ({ layouts: [] })),
      api.getChartPresets().catch(() => ({ presets: [] })),
      api.getChartMarketBar().catch(() => ({ items: [] })),
    ]).then(([lRes, pRes, mRes]) => {
      if (cancelled) return;
      setSavedLayouts(lRes.layouts);
      setPresets(pRes.presets);
      setMarketBar(mRes.items);
      const active = lRes.layouts.find((l) => Boolean(l.is_active)) ?? lRes.layouts[0];
      if (active) {
        if (active.layout_type) setLayoutType(active.layout_type as MultiChartLayoutType);
        if (Array.isArray(active.panels) && active.panels.length >= 4) {
          setPanels(active.panels as ChartPanelConfig[]);
        }
        if (active.sync) setSync((prev) => ({ ...prev, ...(active.sync as Partial<SyncSettings>) }));
        const sr = (active.split_ratios ?? {}) as { x?: number; y?: number };
        if (sr.x) setSplitX(sr.x);
        if (sr.y) setSplitY(sr.y);
        if (active.name) setLayoutName(String(active.name));
      }
    });

    return () => {
      cancelled = true;
      api.unsubscribeAllCharts().catch(() => {});
    };
  }, []);

  // Keyboard shortcuts: 1-4 toggle maximize panel, Escape restores grid
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement | null)?.tagName;
      if (tag === "INPUT" || tag === "SELECT" || tag === "TEXTAREA") return;
      if (e.key === "Escape") {
        setMaximizedIdx(null);
      } else if (["1", "2", "3", "4"].includes(e.key)) {
        const idx = Number(e.key) - 1;
        setMaximizedIdx((cur) => (cur === idx ? null : idx));
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const visibleCount = useMemo(() => {
    if (maximizedIdx !== null) return 1;
    return LAYOUT_OPTIONS.find((o) => o.id === layoutType)?.count ?? 4;
  }, [layoutType, maximizedIdx]);

  // Deduplicated WebSocket subscription sync across visible panels, compares & market bar
  useEffect(() => {
    const ids = new Set<number>();
    for (const mb of marketBar) {
      if (mb.instrument_id > 0) ids.add(mb.instrument_id);
    }
    for (const p of panels.slice(0, LAYOUT_OPTIONS.find((o) => o.id === layoutType)?.count ?? 4)) {
      if (p.instrument_id > 0) ids.add(p.instrument_id);
      if (p.compareInstrumentId && p.compareInstrumentId > 0) ids.add(p.compareInstrumentId);
      if (p.straddleCeId) ids.add(p.straddleCeId);
      if (p.straddlePeId) ids.add(p.straddlePeId);
    }
    const dedupList = Array.from(ids);
    if (dedupList.length === 0) return;

    let cancelled = false;
    api
      .syncChartSubscriptions(dedupList)
      .then((res) => {
        if (!cancelled) {
          setWsQuota({
            unique: res.unique_chart_subscribed,
            total: res.total_subscribed,
            limit: res.ws_limit,
            limitReached: res.limit_reached,
          });
        }
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [panels, marketBar, layoutType]);

  // Auto-switch ATM strike in Options 4-pack mode if enabled
  const loadOptions4Pack = useCallback(
    async (underlyingSym = "NIFTY", underlyingId = 10854) => {
      try {
        const ch = await api.getEnrichedOptionChain(underlyingId, underlyingSym);
        const atm = ch.atm_strike ?? ch.last_price ?? 0;
        const row = ch.strikes.find((r) => r.strike === atm) ?? ch.strikes[0];
        if (!row) {
          addToast({ type: "warning", title: "No Option Chain Strikes", message: `Load scrip master for ${underlyingSym}` });
          return;
        }
        const spotId = ch.underlying_id || underlyingId;
        setOptions4PackUnderlying({ id: spotId, symbol: underlyingSym });
        setLayoutType("2x2");
        setMaximizedIdx(null);
        setSync((s) => ({ ...s, crosshair: true, timeScale: true }));
        setPanels((prev) => [
          {
            ...prev[0],
            instrument_id: spotId,
            symbol: underlyingSym,
            exchange_segment: underlyingSym === "SENSEX" ? "BSE" : "NSE",
            timeframe: "5m",
            isStraddleSynthetic: false,
            linkGroup: "A",
          },
          {
            ...prev[1],
            instrument_id: row.ce?.instrument_id ?? spotId,
            symbol: row.ce?.symbol || `${underlyingSym} ${row.strike} CE`,
            exchange_segment: underlyingSym === "SENSEX" ? "BFO" : "NFO",
            timeframe: "5m",
            isStraddleSynthetic: false,
            linkGroup: "A",
          },
          {
            ...prev[2],
            instrument_id: row.pe?.instrument_id ?? spotId,
            symbol: row.pe?.symbol || `${underlyingSym} ${row.strike} PE`,
            exchange_segment: underlyingSym === "SENSEX" ? "BFO" : "NFO",
            timeframe: "5m",
            isStraddleSynthetic: false,
            linkGroup: "A",
          },
          {
            ...prev[3],
            instrument_id: row.ce?.instrument_id ?? spotId,
            symbol: `${underlyingSym} ${row.strike} STRADDLE`,
            exchange_segment: underlyingSym === "SENSEX" ? "BFO" : "NFO",
            timeframe: "5m",
            isStraddleSynthetic: true,
            straddleCeId: row.ce?.instrument_id,
            straddlePeId: row.pe?.instrument_id,
            indicators: [{ id: "strad-vwap", type: "vwap", color: "#A855F7" }],
            linkGroup: "A",
          },
        ]);
      } catch {
        addToast({ type: "error", title: "Options 4-Pack Error", message: "Could not load option chain" });
      }
    },
    [addToast]
  );

  // Watch spot tick for autoSwitchAtm when enabled
  useEffect(() => {
    if (!autoSwitchAtm || !options4PackUnderlying) return;
    const spotPx = ticks[options4PackUnderlying.id]?.last_trade_price;
    if (!spotPx || spotPx <= 0) return;
    const timer = window.setTimeout(() => {
      loadOptions4Pack(options4PackUnderlying.symbol, options4PackUnderlying.id);
    }, 5000);
    return () => clearTimeout(timer);
  }, [autoSwitchAtm, options4PackUnderlying, ticks[options4PackUnderlying?.id ?? 0]?.last_trade_price]);

  const applyMultiTimeframeMode = () => {
    const base = panels[0];
    setLayoutType("2x2");
    setMaximizedIdx(null);
    setSync({ crosshair: true, timeScale: false, symbol: true, timeframe: false });
    const tfs: Timeframe[] = ["1m", "5m", "15m", "1d"];
    setPanels((prev) =>
      prev.map((p, idx) => ({
        ...p,
        instrument_id: base.instrument_id,
        symbol: base.symbol,
        exchange_segment: base.exchange_segment,
        isStraddleSynthetic: false,
        timeframe: tfs[idx] ?? "5m",
        linkGroup: "A",
        isMaster: idx === 0,
      }))
    );
  };

  const handleSaveLayout = async () => {
    try {
      const res = await api.saveChartLayout({
        name: layoutName.trim() || "Workspace",
        layout_type: layoutType,
        panels,
        sync: { ...sync },
        split_ratios: { x: splitX, y: splitY },
        set_active: true,
      });
      setSavedLayouts((prev) => {
        const rest = prev.filter((l) => l.name !== res.layout.name);
        return [res.layout, ...rest];
      });
      addToast({ type: "success", title: "Layout Saved", message: layoutName });
    } catch {
      addToast({ type: "error", title: "Save Failed", message: "Could not save layout" });
    }
  };

  const handleSymbolChanged = (inst: Instrument, source: ChartPanelConfig) => {
    const nextSym = inst.symbol || inst.company_name;
    const nextSeg = (inst.segment as "NSE" | "NFO" | "BSE" | "BFO") || "NSE";
    const propagate =
      sync.symbol || source.isMaster;

    setPanels((prev) =>
      prev.map((p) => {
        if (p.id === source.id) {
          return {
            ...p,
            instrument_id: inst.id,
            symbol: nextSym,
            exchange_segment: nextSeg,
            isStraddleSynthetic: false,
          };
        }
        if (
          propagate &&
          source.linkGroup !== "NONE" &&
          p.linkGroup === source.linkGroup
        ) {
          return {
            ...p,
            instrument_id: inst.id,
            symbol: nextSym,
            exchange_segment: nextSeg,
            isStraddleSynthetic: false,
          };
        }
        return p;
      })
    );
  };

  const handleTimeframeChanged = (tf: Timeframe, source: ChartPanelConfig) => {
    setPanels((prev) =>
      prev.map((p) => {
        if (p.id === source.id) return { ...p, timeframe: tf };
        if (sync.timeframe && source.linkGroup !== "NONE" && p.linkGroup === source.linkGroup) {
          return { ...p, timeframe: tf };
        }
        return p;
      })
    );
  };

  // Drag-resize divider handlers
  const startDrag = (axis: "x" | "y") => (e: React.MouseEvent) => {
    e.preventDefault();
    const container = gridRef.current;
    if (!container) return;
    const rect = container.getBoundingClientRect();
    const onMove = (ev: MouseEvent) => {
      if (axis === "x") {
        const pct = Math.max(25, Math.min(75, ((ev.clientX - rect.left) / rect.width) * 100));
        setSplitX(Number(pct.toFixed(1)));
      } else {
        const pct = Math.max(25, Math.min(75, ((ev.clientY - rect.top) / rect.height) * 100));
        setSplitY(Number(pct.toFixed(1)));
      }
    };
    const onUp = () => {
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
    };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  };

  const activePanels =
    maximizedIdx !== null ? [panels[maximizedIdx]] : panels.slice(0, visibleCount);

  return (
    <div className="flex h-[calc(100vh-4.6rem)] flex-col gap-2">
      {/* Mini Market Ticker Bar + Layout & Sync Controls */}
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-slate-200 bg-white px-2.5 py-1.5 text-xs dark:border-[#1E222D] dark:bg-[#131722]">
        {/* Market Summary Strip */}
        <div className="flex flex-wrap items-center gap-3">
          {marketBar.map((item) => {
            const live = ticks[item.instrument_id] ?? item.tick;
            const ltp = live?.last_trade_price ?? 0;
            const pc = live?.prev_close_price ?? 0;
            const chgPct = ltp > 0 && pc > 0 ? ((ltp - pc) / pc) * 100 : 0;
            return (
              <div key={item.label} className="flex items-center gap-1 font-mono text-[11px] tabular-nums">
                <span className="font-bold text-slate-600 dark:text-slate-300">{item.label}</span>
                <span>{ltp > 0 ? ltp.toFixed(2) : "—"}</span>
                {pc > 0 && (
                  <span className={chgPct >= 0 ? "text-emerald-600 dark:text-emerald-400" : "text-red-600 dark:text-red-400"}>
                    ({chgPct >= 0 ? "+" : ""}
                    {chgPct.toFixed(2)}%)
                  </span>
                )}
              </div>
            );
          })}
        </div>

        {/* Layout, Presets, Special Views & Sync Bar */}
        <div className="flex flex-wrap items-center gap-1.5">
          <select
            value={layoutType}
            onChange={(e) => {
              setLayoutType(e.target.value as MultiChartLayoutType);
              setMaximizedIdx(null);
            }}
            className="rounded border border-slate-300 bg-slate-50 px-2 py-1 text-[11px] font-semibold dark:border-[#1E222D] dark:bg-[#0B0E14]"
          >
            {LAYOUT_OPTIONS.map((opt) => (
              <option key={opt.id} value={opt.id}>
                {opt.label}
              </option>
            ))}
          </select>

          <button
            onClick={applyMultiTimeframeMode}
            className="flex items-center gap-1 rounded border border-slate-300 px-2 py-1 text-[11px] font-medium hover:border-blue-500 dark:border-[#1E222D]"
            title="Show Panel #1 symbol across 1m, 5m, 15m, 1D"
          >
            <Columns2 className="h-3 w-3 text-blue-500" /> Multi-TF
          </button>

          <button
            onClick={() => loadOptions4Pack("NIFTY", 10854)}
            className="flex items-center gap-1 rounded border border-slate-300 px-2 py-1 text-[11px] font-medium hover:border-blue-500 dark:border-[#1E222D]"
            title="Spot + ATM CE + ATM PE + Straddle + VWAP"
          >
            <Layers className="h-3 w-3 text-purple-500" /> Options 4X
          </button>

          {options4PackUnderlying && (
            <label className="flex items-center gap-1 text-[10px] text-slate-500">
              <input
                type="checkbox"
                checked={autoSwitchAtm}
                onChange={(e) => setAutoSwitchAtm(e.target.checked)}
              />
              Auto-ATM
            </label>
          )}

          {/* Sync Flags */}
          <div className="flex items-center gap-1 rounded border border-slate-200 px-1.5 py-0.5 text-[10px] dark:border-[#1E222D]">
            <Link2 className="h-3 w-3 text-slate-400" />
            {(
              [
                ["crosshair", "Xhair"],
                ["timeScale", "Scroll"],
                ["symbol", "Sym"],
                ["timeframe", "TF"],
              ] as const
            ).map(([k, lbl]) => (
              <button
                key={k}
                onClick={() => setSync((s) => ({ ...s, [k]: !s[k] }))}
                className={`rounded px-1.5 py-0.5 font-semibold ${
                  sync[k] ? "bg-blue-600 text-white" : "text-slate-500 hover:bg-slate-100 dark:hover:bg-[#1E222D]"
                }`}
              >
                {lbl}
              </button>
            ))}
          </div>

          {/* Save / Load Layouts */}
          <div className="relative">
            <button
              onClick={() => setLayoutMenuOpen((o) => !o)}
              className="flex items-center gap-1 rounded border border-slate-300 px-2 py-1 text-[11px] hover:bg-slate-100 dark:border-[#1E222D] dark:hover:bg-[#1E222D]"
            >
              <FolderOpen className="h-3 w-3" /> Layouts
            </button>
            {layoutMenuOpen && (
              <div className="absolute right-0 top-full z-50 mt-1 w-72 space-y-2 rounded-md border border-slate-200 bg-white p-2.5 shadow-2xl dark:border-[#1E222D] dark:bg-[#131722]">
                <div className="flex gap-1">
                  <input
                    value={layoutName}
                    onChange={(e) => setLayoutName(e.target.value)}
                    placeholder="Layout name"
                    className="flex-1 rounded border border-slate-300 bg-slate-50 px-2 py-1 text-xs dark:border-[#1E222D] dark:bg-[#0B0E14]"
                  />
                  <button
                    onClick={handleSaveLayout}
                    className="flex items-center gap-1 rounded bg-blue-600 px-2 py-1 font-semibold text-white"
                  >
                    <Save className="h-3 w-3" /> Save
                  </button>
                </div>

                <div>
                  <div className="mb-1 text-[10px] font-bold uppercase text-slate-400">Presets</div>
                  {presets.map((p) => (
                    <button
                      key={String(p.id)}
                      onClick={() => {
                        if (p.specialMode === "options_4pack") {
                          loadOptions4Pack("NIFTY", 10854);
                        } else {
                          setLayoutType((p.layout_type as MultiChartLayoutType) || "2x2");
                          setPanels(p.panels as ChartPanelConfig[]);
                          if (p.sync) setSync((s) => ({ ...s, ...(p.sync as Partial<SyncSettings>) }));
                        }
                        setLayoutMenuOpen(false);
                      }}
                      className="block w-full rounded px-2 py-1 text-left text-[11px] hover:bg-slate-100 dark:hover:bg-[#1E222D]"
                    >
                      {String(p.name)}
                    </button>
                  ))}
                </div>

                {savedLayouts.length > 0 && (
                  <div>
                    <div className="mb-1 text-[10px] font-bold uppercase text-slate-400">Saved Layouts</div>
                    {savedLayouts.map((l) => (
                      <div key={String(l.id)} className="flex items-center justify-between py-0.5">
                        <button
                          onClick={() => {
                            setLayoutType((l.layout_type as MultiChartLayoutType) || "2x2");
                            setPanels(l.panels as ChartPanelConfig[]);
                            if (l.sync) setSync((s) => ({ ...s, ...(l.sync as Partial<SyncSettings>) }));
                            setLayoutName(String(l.name));
                            setLayoutMenuOpen(false);
                          }}
                          className="flex-1 truncate px-1 text-left text-[11px] hover:text-blue-500"
                        >
                          {String(l.name)}
                        </button>
                        <button
                          onClick={async () => {
                            await api.deleteChartLayout(Number(l.id));
                            setSavedLayouts((prev) => prev.filter((x) => x.id !== l.id));
                          }}
                          className="p-1 text-slate-400 hover:text-red-500"
                        >
                          <Trash2 className="h-3 w-3" />
                        </button>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>

          <span className="font-mono text-[10px] text-slate-400" title="Unique Multi-Chart WS subscriptions / Sahi 1000 max">
            WS {wsQuota?.unique ?? 0}u ({wsQuota?.total ?? 0}/{wsQuota?.limit ?? 1000})
          </span>
        </div>
      </div>

      {wsQuota?.limitReached && (
        <div className="flex items-center gap-2 rounded border border-red-500/40 bg-red-500/10 px-3 py-1 text-xs text-red-600 dark:text-red-400">
          <AlertTriangle className="h-4 w-4" />
          Sahi WebSocket subscription limit reached ({wsQuota.total}/{wsQuota.limit}). Close extra watchlists/charts.
        </div>
      )}

      {/* Mobile Tab Selector (< md) */}
      <div className="flex gap-1 md:hidden">
        {panels.slice(0, visibleCount).map((p, idx) => (
          <button
            key={p.id}
            onClick={() => setMobileIdx(idx)}
            className={`flex-1 rounded py-1 text-xs font-semibold ${
              mobileIdx === idx
                ? "bg-blue-600 text-white"
                : "border border-slate-300 text-slate-600 dark:border-[#1E222D] dark:text-slate-300"
            }`}
          >
            #{idx + 1} {p.symbol}
          </button>
        ))}
      </div>

      {/* Desktop Resizable Multi-Chart Grid (>= md) & Mobile Active Panel */}
      <div ref={gridRef} className="relative flex-1 overflow-hidden">
        {/* Small screens: single selected panel */}
        <div className="h-full md:hidden">
          <ChartWorkspacePanel
            panelIndex={mobileIdx}
            config={panels[mobileIdx] ?? panels[0]}
            sync={sync}
            isMaximized={false}
            externalCrosshair={extCrosshair}
            externalRange={extRange}
            onChangeConfig={(patch) =>
              setPanels((prev) => prev.map((x, i) => (i === mobileIdx ? { ...x, ...patch } : x)))
            }
            onToggleMaximize={() => {}}
            onCrosshairMove={(g, t) => setExtCrosshair({ group: g, time: t, sourceId: panels[mobileIdx]?.id })}
            onRangeMove={(g, r) => setExtRange({ group: g, range: r, sourceId: panels[mobileIdx]?.id })}
            onSymbolChanged={handleSymbolChanged}
            onTimeframeChanged={handleTimeframeChanged}
          />
        </div>

        {/* Desktop Layouts */}
        <div className="hidden h-full md:block">
          {maximizedIdx !== null || layoutType === "1x1" ? (
            <ChartWorkspacePanel
              panelIndex={maximizedIdx ?? 0}
              config={activePanels[0]}
              sync={sync}
              isMaximized={maximizedIdx !== null}
              externalCrosshair={extCrosshair}
              externalRange={extRange}
              onChangeConfig={(patch) => {
                const targetId = activePanels[0].id;
                setPanels((prev) => prev.map((x) => (x.id === targetId ? { ...x, ...patch } : x)));
              }}
              onToggleMaximize={() => setMaximizedIdx((c) => (c !== null ? null : 0))}
              onCrosshairMove={(g, t) => setExtCrosshair({ group: g, time: t, sourceId: activePanels[0].id })}
              onRangeMove={(g, r) => setExtRange({ group: g, range: r, sourceId: activePanels[0].id })}
              onSymbolChanged={handleSymbolChanged}
              onTimeframeChanged={handleTimeframeChanged}
            />
          ) : layoutType === "2x2" ? (
            <div
              className="relative grid h-full gap-1.5"
              style={{
                gridTemplateColumns: `${splitX}% 1fr`,
                gridTemplateRows: `${splitY}% 1fr`,
              }}
            >
              {panels.slice(0, 4).map((p, idx) => (
                <ChartWorkspacePanel
                  key={p.id}
                  panelIndex={idx}
                  config={p}
                  sync={sync}
                  isMaximized={false}
                  externalCrosshair={extCrosshair}
                  externalRange={extRange}
                  onChangeConfig={(patch) =>
                    setPanels((prev) => prev.map((x) => (x.id === p.id ? { ...x, ...patch } : x)))
                  }
                  onToggleMaximize={() => setMaximizedIdx(idx)}
                  onCrosshairMove={(g, t) => setExtCrosshair({ group: g, time: t, sourceId: p.id })}
                  onRangeMove={(g, r) => setExtRange({ group: g, range: r, sourceId: p.id })}
                  onSymbolChanged={handleSymbolChanged}
                  onTimeframeChanged={handleTimeframeChanged}
                />
              ))}
              {/* Drag Dividers */}
              <div
                onMouseDown={startDrag("x")}
                style={{ left: `calc(${splitX}% - 3px)` }}
                className="absolute inset-y-0 z-20 w-1.5 cursor-col-resize bg-transparent hover:bg-blue-500/40"
                title="Drag to resize columns"
              />
              <div
                onMouseDown={startDrag("y")}
                style={{ top: `calc(${splitY}% - 3px)` }}
                className="absolute inset-x-0 z-20 h-1.5 cursor-row-resize bg-transparent hover:bg-blue-500/40"
                title="Drag to resize rows"
              />
            </div>
          ) : layoutType === "1plus3" ? (
            <div
              className="relative grid h-full gap-1.5"
              style={{ gridTemplateColumns: `${splitX}% 1fr` }}
            >
              <ChartWorkspacePanel
                panelIndex={0}
                config={panels[0]}
                sync={sync}
                isMaximized={false}
                externalCrosshair={extCrosshair}
                externalRange={extRange}
                onChangeConfig={(patch) =>
                  setPanels((prev) => prev.map((x, i) => (i === 0 ? { ...x, ...patch } : x)))
                }
                onToggleMaximize={() => setMaximizedIdx(0)}
                onCrosshairMove={(g, t) => setExtCrosshair({ group: g, time: t, sourceId: panels[0].id })}
                onRangeMove={(g, r) => setExtRange({ group: g, range: r, sourceId: panels[0].id })}
                onSymbolChanged={handleSymbolChanged}
                onTimeframeChanged={handleTimeframeChanged}
              />
              <div className="grid grid-rows-3 gap-1.5">
                {panels.slice(1, 4).map((p, i) => (
                  <ChartWorkspacePanel
                    key={p.id}
                    panelIndex={i + 1}
                    config={p}
                    sync={sync}
                    isMaximized={false}
                    externalCrosshair={extCrosshair}
                    externalRange={extRange}
                    onChangeConfig={(patch) =>
                      setPanels((prev) => prev.map((x) => (x.id === p.id ? { ...x, ...patch } : x)))
                    }
                    onToggleMaximize={() => setMaximizedIdx(i + 1)}
                    onCrosshairMove={(g, t) => setExtCrosshair({ group: g, time: t, sourceId: p.id })}
                    onRangeMove={(g, r) => setExtRange({ group: g, range: r, sourceId: p.id })}
                    onSymbolChanged={handleSymbolChanged}
                    onTimeframeChanged={handleTimeframeChanged}
                  />
                ))}
              </div>
              <div
                onMouseDown={startDrag("x")}
                style={{ left: `calc(${splitX}% - 3px)` }}
                className="absolute inset-y-0 z-20 w-1.5 cursor-col-resize bg-transparent hover:bg-blue-500/40"
              />
            </div>
          ) : (
            <div
              className={`grid h-full gap-1.5 ${
                layoutType === "4col"
                  ? "grid-cols-4"
                  : layoutType === "4row"
                    ? "grid-rows-4"
                    : layoutType === "1x2"
                      ? "grid-cols-2"
                      : "grid-cols-3"
              }`}
            >
              {activePanels.map((p, idx) => (
                <ChartWorkspacePanel
                  key={p.id}
                  panelIndex={idx}
                  config={p}
                  sync={sync}
                  isMaximized={false}
                  externalCrosshair={extCrosshair}
                  externalRange={extRange}
                  onChangeConfig={(patch) =>
                    setPanels((prev) => prev.map((x) => (x.id === p.id ? { ...x, ...patch } : x)))
                  }
                  onToggleMaximize={() => setMaximizedIdx(idx)}
                  onCrosshairMove={(g, t) => setExtCrosshair({ group: g, time: t, sourceId: p.id })}
                  onRangeMove={(g, r) => setExtRange({ group: g, range: r, sourceId: p.id })}
                  onSymbolChanged={handleSymbolChanged}
                  onTimeframeChanged={handleTimeframeChanged}
                />
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
