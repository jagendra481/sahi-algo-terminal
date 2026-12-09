import { useEffect, useState } from "react";
import Editor from "@monaco-editor/react";
import {
  CheckCircle2,
  Copy,
  Pause,
  Play,
  Plus,
  Save,
  ShieldCheck,
  Square,
  X,
} from "lucide-react";
import { api, ApiError } from "../api/client";
import { defaultCondition, VisualRuleBuilder } from "../components/VisualRuleBuilder";
import { useTerminalStore } from "../store/useTerminalStore";
import type {
  Instrument,
  RuleNode,
  StrategyRecord,
  StrategySignalRecord,
  StrategyTemplate,
  StrategyVersionRecord,
  Timeframe,
} from "../types/trading";

const DEFAULT_PYTHON_SKELETON = `class MyCustomStrategy(BaseStrategy):
    def on_init(self, ctx):
        ctx.log("Strategy initialized")

    def on_candle(self, ctx, symbol, candle):
        df = ctx.get_candles(symbol)
        if len(df) < 25:
            return
        ema9 = ctx.indicators.ema(df["close"], 9)
        ema21 = ctx.indicators.ema(df["close"], 21)
        rsi14 = ctx.indicators.rsi(df["close"], 14)
        pos = ctx.position(symbol)
        if ema9.iloc[-2] <= ema21.iloc[-2] and ema9.iloc[-1] > ema21.iloc[-1] and rsi14.iloc[-1] > 55:
            if pos == 0:
                ctx.buy(symbol, 10, reason="ema_rsi_cross")
        elif ema9.iloc[-1] < ema21.iloc[-1] and pos > 0:
            ctx.exit_position(symbol, reason="ema_cross_exit")
`;

export function StrategiesPage() {
  const { theme, addToast } = useTerminalStore();

  const [strategies, setStrategies] = useState<StrategyRecord[]>([]);
  const [templates, setTemplates] = useState<StrategyTemplate[]>([]);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [showTemplates, setShowTemplates] = useState(false);

  // Form state
  const [name, setName] = useState("EMA 9/21 + RSI Momentum");
  const [description, setDescription] = useState("");
  const [kind, setKind] = useState<"VISUAL" | "PYTHON">("VISUAL");
  const [timeframe, setTimeframe] = useState<Timeframe>("5m");
  const [direction, setDirection] = useState<"LONG" | "SHORT" | "BOTH">("BOTH");
  const [entryOrderType, setEntryOrderType] = useState<"MKT" | "LMT" | "SL-LMT" | "SL-MKT">("MKT");
  const [product, setProduct] = useState<"C" | "I" | "M" | "F">("I");
  const [symbols, setSymbols] = useState<
    { instrument_id: number; symbol: string; exchange_segment: string }[]
  >([{ instrument_id: 12027, symbol: "RELIANCE", exchange_segment: "NSE" }]);
  const [ruleSlot, setRuleSlot] = useState<"entry_long" | "exit_long" | "entry_short" | "exit_short">(
    "entry_long"
  );
  const [rules, setRules] = useState<Record<string, RuleNode>>({
    entry_long: { type: "group", logic: "AND", children: [defaultCondition()] },
  });
  const [pythonCode, setPythonCode] = useState(DEFAULT_PYTHON_SKELETON);
  const [paramsText, setParamsText] = useState("{}");
  const [sizingText, setSizingText] = useState('{"mode": "fixed_qty", "qty": 10}');
  const [exitText, setExitText] = useState('{"sl_pct": 1.0, "target_pct": 2.0, "eod_squareoff": "15:15"}');

  // Search symbol helper
  const [symQuery, setSymQuery] = useState("");
  const [symResults, setSymResults] = useState<Instrument[]>([]);
  const [subView, setSubView] = useState<"editor" | "signals" | "versions">("editor");
  const [signals, setSignals] = useState<StrategySignalRecord[]>([]);
  const [versions, setVersions] = useState<StrategyVersionRecord[]>([]);
  const [sandboxStatus, setSandboxStatus] = useState<string | null>(null);

  const loadAll = async () => {
    try {
      const [sRes, tRes] = await Promise.all([api.getStrategies(), api.getTemplates()]);
      setStrategies(sRes.strategies);
      setTemplates(tRes.templates);
      if (sRes.strategies.length > 0 && selectedId === null) {
        selectStrategy(sRes.strategies[0]);
      }
    } catch {
      // ignore
    }
  };

  useEffect(() => {
    loadAll();
  }, []);

  useEffect(() => {
    const t = window.setTimeout(async () => {
      if (!symQuery.trim()) {
        setSymResults([]);
        return;
      }
      try {
        const res = await api.searchInstruments(symQuery.trim());
        setSymResults(res.instruments.slice(0, 8));
      } catch {
        setSymResults([]);
      }
    }, 200);
    return () => clearTimeout(t);
  }, [symQuery]);

  const selectStrategy = async (s: StrategyRecord) => {
    setSelectedId(s.id);
    setName(s.name);
    setDescription(s.description);
    setKind(s.kind);
    setTimeframe(s.timeframe);
    setDirection(s.direction);
    setEntryOrderType(s.entry_order_type);
    setProduct(s.product);
    setSymbols(s.symbols);
    setRules(
      Object.keys(s.rules || {}).length > 0
        ? s.rules
        : { entry_long: { type: "group", logic: "AND", children: [defaultCondition()] } }
    );
    setPythonCode(s.python_code || DEFAULT_PYTHON_SKELETON);
    setParamsText(JSON.stringify(s.params || {}, null, 2));
    setSizingText(JSON.stringify(s.sizing || { mode: "fixed_qty", qty: 1 }, null, 2));
    setExitText(JSON.stringify(s.exit_config || {}, null, 2));
    setSandboxStatus(null);
    try {
      const [sigRes, verRes] = await Promise.all([
        api.getStrategySignals(s.id),
        api.getStrategyVersions(s.id),
      ]);
      setSignals(sigRes.signals);
      setVersions(verRes.versions);
    } catch {
      setSignals([]);
      setVersions([]);
    }
  };

  const handleSave = async () => {
    try {
      const payload = {
        name,
        description,
        kind,
        timeframe,
        symbols,
        direction,
        entry_order_type: entryOrderType,
        product,
        params: JSON.parse(paramsText || "{}"),
        rules,
        python_code: pythonCode,
        sizing: JSON.parse(sizingText || '{"mode":"fixed_qty","qty":1}'),
        exit_config: JSON.parse(exitText || "{}"),
      };
      if (selectedId) {
        const res = await api.updateStrategy(selectedId, payload);
        addToast({ type: "success", title: `Saved ${res.strategy.name} (v${res.strategy.active_version})` });
        await loadAll();
        selectStrategy(res.strategy);
      } else {
        const res = await api.createStrategy(payload);
        addToast({ type: "success", title: `Created ${res.strategy.name}` });
        await loadAll();
        selectStrategy(res.strategy);
      }
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : err instanceof Error ? err.message : "Save failed";
      addToast({ type: "error", title: "Save failed", message: msg });
    }
  };

  const handleCloneTemplate = async (tpl: StrategyTemplate) => {
    try {
      const res = await api.cloneTemplate(tpl.id);
      setShowTemplates(false);
      await loadAll();
      selectStrategy(res.strategy);
      addToast({ type: "success", title: `Cloned '${tpl.name}'` });
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : "Clone failed";
      addToast({ type: "error", title: "Clone failed", message: msg });
    }
  };

  const handleLifecycle = async (id: number, action: "start" | "pause" | "stop" | "square-off") => {
    try {
      if (action === "start") await api.startStrategy(id);
      if (action === "pause") await api.pauseStrategy(id);
      if (action === "stop") await api.stopStrategy(id);
      if (action === "square-off") await api.squareOffStrategy(id);
      addToast({ type: "info", title: `Strategy #${id}: ${action.toUpperCase()}` });
      await loadAll();
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : "Action failed";
      addToast({ type: "error", title: "Strategy Action Error", message: msg });
    }
  };

  const handleValidateSandbox = async () => {
    const res = await api.validateCode(pythonCode);
    setSandboxStatus(res.valid ? "Sandbox AST Check Passed" : `Blocked: ${res.error}`);
  };

  const activeRuleNode =
    rules[ruleSlot] ?? { type: "group", logic: "AND", children: [defaultCondition()] };

  return (
    <div className="grid grid-cols-1 gap-3 xl:grid-cols-12">
      {/* Left: Saved Strategies */}
      <div className="flex flex-col rounded-md border border-slate-200 bg-white xl:col-span-4 dark:border-[#1E222D] dark:bg-[#131722]">
        <div className="flex items-center justify-between border-b border-slate-200 px-3 py-2 dark:border-[#1E222D]">
          <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-300">
            Strategies ({strategies.length})
          </h3>
          <div className="flex gap-1">
            <button
              onClick={() => {
                setSelectedId(null);
                setName("New Strategy");
                setKind("VISUAL");
              }}
              className="flex items-center gap-1 rounded bg-blue-600 px-2 py-1 text-[11px] font-semibold text-white hover:bg-blue-500"
            >
              <Plus className="h-3 w-3" /> New
            </button>
            <button
              onClick={() => setShowTemplates(true)}
              className="flex items-center gap-1 rounded border border-slate-300 px-2 py-1 text-[11px] font-semibold hover:bg-slate-100 dark:border-[#1E222D] dark:hover:bg-[#1E222D]"
            >
              <Copy className="h-3 w-3" /> Templates
            </button>
          </div>
        </div>

        <div className="divide-y divide-slate-100 overflow-y-auto max-h-[75vh] dark:divide-[#1E222D]">
          {strategies.length === 0 ? (
            <div className="p-6 text-center text-xs text-slate-500">
              No strategies yet. Click <strong>Templates</strong> to clone one of 15 built-in strategies, or <strong>New</strong> to build from scratch.
            </div>
          ) : (
            strategies.map((s) => (
              <div
                key={s.id}
                onClick={() => selectStrategy(s)}
                className={`cursor-pointer p-3 text-xs transition hover:bg-slate-50 dark:hover:bg-[#1A202C]/60 ${
                  selectedId === s.id ? "bg-blue-600/10" : ""
                }`}
              >
                <div className="flex items-center justify-between">
                  <span className="font-semibold">{s.name}</span>
                  <span
                    className={`rounded px-1.5 py-0.5 text-[10px] font-bold ${
                      s.status === "RUNNING"
                        ? "bg-emerald-500/20 text-emerald-400"
                        : s.status === "PAUSED"
                        ? "bg-amber-500/20 text-amber-400"
                        : "bg-slate-500/20 text-slate-400"
                    }`}
                  >
                    {s.status}
                  </span>
                </div>
                <div className="mt-1 flex items-center justify-between text-[11px] text-slate-400">
                  <span>
                    {s.kind} · {s.timeframe} · v{s.active_version}
                  </span>
                  <span
                    className={`font-mono font-semibold ${
                      s.realised_pnl >= 0 ? "text-emerald-400" : "text-red-400"
                    }`}
                  >
                    ₹{s.realised_pnl.toFixed(2)}
                  </span>
                </div>
                <div className="mt-2 flex gap-1" onClick={(e) => e.stopPropagation()}>
                  <button
                    onClick={() => handleLifecycle(s.id, "start")}
                    className="flex items-center gap-1 rounded bg-emerald-600/20 px-2 py-0.5 text-[10px] font-semibold text-emerald-400 hover:bg-emerald-600/30"
                  >
                    <Play className="h-3 w-3" /> Start
                  </button>
                  <button
                    onClick={() => handleLifecycle(s.id, "pause")}
                    className="flex items-center gap-1 rounded bg-amber-600/20 px-2 py-0.5 text-[10px] font-semibold text-amber-400 hover:bg-amber-600/30"
                  >
                    <Pause className="h-3 w-3" /> Pause
                  </button>
                  <button
                    onClick={() => handleLifecycle(s.id, "stop")}
                    className="flex items-center gap-1 rounded bg-slate-500/20 px-2 py-0.5 text-[10px] font-semibold text-slate-700 hover:bg-slate-500/30 dark:text-slate-300"
                  >
                    <Square className="h-3 w-3" /> Stop
                  </button>
                  <button
                    onClick={() => handleLifecycle(s.id, "square-off")}
                    className="ml-auto rounded bg-red-600/20 px-2 py-0.5 text-[10px] font-semibold text-red-600 hover:bg-red-600/30 dark:text-red-400"
                  >
                    Exit All
                  </button>
                </div>
              </div>
            ))
          )}
        </div>
      </div>

      {/* Right: Strategy Builder */}
      <div className="flex flex-col space-y-3 rounded-md border border-slate-200 bg-white p-3 xl:col-span-8 dark:border-[#1E222D] dark:bg-[#131722]">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 pb-2 dark:border-[#1E222D]">
          <div className="flex items-center gap-1">
            {(["editor", "signals", "versions"] as const).map((t) => (
              <button
                key={t}
                onClick={() => setSubView(t)}
                className={`rounded px-2.5 py-1 text-xs font-semibold capitalize ${
                  subView === t ? "bg-blue-600 text-white" : "text-slate-600 hover:bg-slate-100 dark:text-slate-400 dark:hover:bg-[#1E222D]"
                }`}
              >
                {t}
              </button>
            ))}
          </div>
          <button
            onClick={handleSave}
            className="flex items-center gap-1.5 rounded bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500"
          >
            <Save className="h-3.5 w-3.5" />
            {selectedId ? "Save New Version" : "Create Strategy"}
          </button>
        </div>

        {subView === "editor" && (
          <div className="space-y-3 text-xs">
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-4">
              <div className="sm:col-span-2">
                <label className="mb-1 block text-[11px] text-slate-400">Strategy Name</label>
                <input
                  type="text"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  className="w-full rounded border border-slate-300 bg-slate-50 px-2.5 py-1.5 dark:border-[#1E222D] dark:bg-[#0B0E14]"
                />
              </div>
              <div>
                <label className="mb-1 block text-[11px] text-slate-400">Builder Mode</label>
                <select
                  value={kind}
                  onChange={(e) => setKind(e.target.value as "VISUAL" | "PYTHON")}
                  className="w-full rounded border border-slate-300 bg-slate-50 px-2 py-1.5 dark:border-[#1E222D] dark:bg-[#0B0E14]"
                >
                  <option value="VISUAL">No-Code Visual Rules</option>
                  <option value="PYTHON">Python Code (Monaco)</option>
                </select>
              </div>
              <div>
                <label className="mb-1 block text-[11px] text-slate-400">Timeframe</label>
                <select
                  value={timeframe}
                  onChange={(e) => setTimeframe(e.target.value as Timeframe)}
                  className="w-full rounded border border-slate-300 bg-slate-50 px-2 py-1.5 dark:border-[#1E222D] dark:bg-[#0B0E14]"
                >
                  {["1s", "1m", "3m", "5m", "15m", "30m", "1h", "1d"].map((tf) => (
                    <option key={tf} value={tf}>
                      {tf}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            {/* Symbols selector */}
            <div className="rounded border border-slate-200 p-2 dark:border-[#1E222D]">
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-[11px] text-slate-400">Symbols:</span>
                {symbols.map((sym) => (
                  <span
                    key={sym.symbol}
                    className="inline-flex items-center gap-1 rounded bg-blue-600/15 px-2 py-0.5 text-[11px] font-semibold text-blue-400"
                  >
                    {sym.symbol} ({sym.exchange_segment})
                    <button
                      type="button"
                      onClick={() => setSymbols(symbols.filter((x) => x.symbol !== sym.symbol))}
                    >
                      <X className="h-3 w-3" />
                    </button>
                  </span>
                ))}
                <input
                  type="text"
                  value={symQuery}
                  onChange={(e) => setSymQuery(e.target.value)}
                  placeholder="+ Add symbol..."
                  className="rounded border border-slate-300 bg-slate-50 px-2 py-0.5 text-[11px] outline-none dark:border-[#1E222D] dark:bg-[#0B0E14]"
                />
              </div>
              {symResults.length > 0 && (
                <div className="mt-1.5 flex flex-wrap gap-1">
                  {symResults.map((inst) => (
                    <button
                      type="button"
                      key={inst.id}
                      onClick={() => {
                        const sym = inst.symbol || inst.company_name;
                        if (!symbols.some((x) => x.symbol === sym)) {
                          setSymbols([
                            ...symbols,
                            {
                              instrument_id: inst.id,
                              symbol: sym,
                              exchange_segment: inst.segment,
                            },
                          ]);
                        }
                        setSymQuery("");
                      }}
                      className="rounded border border-slate-300 bg-slate-50 px-2 py-0.5 text-[10px] text-slate-800 hover:border-blue-500 dark:border-[#1E222D] dark:bg-[#0B0E14] dark:text-slate-200"
                    >
                      {inst.symbol || inst.company_name} ({inst.segment})
                    </button>
                  ))}
                </div>
              )}
            </div>

            {kind === "VISUAL" ? (
              <div className="space-y-2">
                <div className="flex items-center gap-1">
                  {(
                    [
                      { id: "entry_long", label: "Entry Long" },
                      { id: "exit_long", label: "Exit Long" },
                      { id: "entry_short", label: "Entry Short" },
                      { id: "exit_short", label: "Exit Short" },
                    ] as const
                  ).map((slot) => (
                    <button
                      key={slot.id}
                      type="button"
                      onClick={() => setRuleSlot(slot.id)}
                      className={`rounded px-2.5 py-1 text-[11px] font-semibold ${
                        ruleSlot === slot.id
                          ? "border border-blue-500/40 bg-blue-600/20 text-blue-600 dark:text-blue-400"
                          : "text-slate-600 hover:bg-slate-100 dark:text-slate-400 dark:hover:bg-[#1E222D]"
                      }`}
                    >
                      {slot.label}
                    </button>
                  ))}
                </div>
                <VisualRuleBuilder
                  node={activeRuleNode}
                  onChange={(updated) => setRules({ ...rules, [ruleSlot]: updated })}
                />
              </div>
            ) : (
              <div className="space-y-2">
                <div className="flex items-center justify-between">
                  <span className="text-[11px] text-slate-400">
                    Subclass <code className="text-blue-400">BaseStrategy</code> (sandboxed AST + timeout guard)
                  </span>
                  <div className="flex items-center gap-2">
                    {sandboxStatus && (
                      <span
                        className={`flex items-center gap-1 text-[11px] ${
                          sandboxStatus.startsWith("Sandbox") ? "text-emerald-400" : "text-red-400"
                        }`}
                      >
                        <CheckCircle2 className="h-3.5 w-3.5" />
                        {sandboxStatus}
                      </span>
                    )}
                    <button
                      type="button"
                      onClick={handleValidateSandbox}
                      className="flex items-center gap-1 rounded border border-blue-500/40 bg-blue-500/10 px-2.5 py-1 text-[11px] font-semibold text-blue-400"
                    >
                      <ShieldCheck className="h-3.5 w-3.5" />
                      Validate Sandbox
                    </button>
                  </div>
                </div>
                <div className="overflow-hidden rounded border border-slate-300 dark:border-[#1E222D]">
                  <Editor
                    height="280px"
                    defaultLanguage="python"
                    theme={theme === "dark" ? "vs-dark" : "light"}
                    value={pythonCode}
                    onChange={(val) => setPythonCode(val ?? "")}
                    options={{ minimap: { enabled: false }, fontSize: 12 }}
                  />
                </div>
              </div>
            )}

            <div className="grid grid-cols-1 gap-2 md:grid-cols-3">
              <div>
                <label className="mb-1 block text-[11px] text-slate-400">Parameters (JSON)</label>
                <textarea
                  rows={4}
                  value={paramsText}
                  onChange={(e) => setParamsText(e.target.value)}
                  className="w-full rounded border border-slate-300 bg-slate-50 p-2 font-mono text-[11px] dark:border-[#1E222D] dark:bg-[#0B0E14]"
                />
              </div>
              <div>
                <label className="mb-1 block text-[11px] text-slate-400">Position Sizing (JSON)</label>
                <textarea
                  rows={4}
                  value={sizingText}
                  onChange={(e) => setSizingText(e.target.value)}
                  className="w-full rounded border border-slate-300 bg-slate-50 p-2 font-mono text-[11px] dark:border-[#1E222D] dark:bg-[#0B0E14]"
                />
              </div>
              <div>
                <label className="mb-1 block text-[11px] text-slate-400">Exit Config (SL/TP/TSL/EOD)</label>
                <textarea
                  rows={4}
                  value={exitText}
                  onChange={(e) => setExitText(e.target.value)}
                  className="w-full rounded border border-slate-300 bg-slate-50 p-2 font-mono text-[11px] dark:border-[#1E222D] dark:bg-[#0B0E14]"
                />
              </div>
            </div>

            {/* Market Regime & NO_TRADE Filter Thresholds */}
            {(() => {
              let parsedParams: Record<string, unknown> = {};
              try {
                parsedParams = JSON.parse(paramsText || "{}");
              } catch {
                parsedParams = {};
              }
              const rf = (parsedParams.regime_filter as Record<string, unknown>) || {};
              const updateRf = (patch: Record<string, unknown>) => {
                const next = {
                  ...parsedParams,
                  regime_filter: {
                    enabled: true,
                    adx_trend_min: 20,
                    adx_sideways_max: 18,
                    atr_pct_min: 0.05,
                    atr_pct_max: 2.5,
                    vwap_cross_max: 4,
                    allowed_regimes: ["TRENDING"],
                    ...rf,
                    ...patch,
                  },
                };
                setParamsText(JSON.stringify(next, null, 2));
              };
              return (
                <div className="rounded border border-slate-200 bg-slate-50 p-2.5 text-[11px] dark:border-[#1E222D] dark:bg-[#0B0E14]">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <label className="flex items-center gap-1.5 font-semibold text-slate-700 dark:text-slate-200">
                      <input
                        type="checkbox"
                        checked={Boolean(rf.enabled)}
                        onChange={(e) => updateRf({ enabled: e.target.checked })}
                      />
                      Market-Regime &amp; NO_TRADE Filter (ADX + ATR + VWAP)
                    </label>
                    <label className="flex items-center gap-1.5 text-slate-500">
                      <input
                        type="checkbox"
                        checked={Boolean(rf.event_day_block)}
                        onChange={(e) => updateRf({ event_day_block: e.target.checked })}
                      />
                      High-Impact Event Day (NO TRADE)
                    </label>
                  </div>
                  {Boolean(rf.enabled) && (
                    <div className="mt-2 grid grid-cols-2 gap-2 sm:grid-cols-5">
                      <div>
                        <label className="block text-[10px] text-slate-500">ADX Sideways &lt;</label>
                        <input
                          type="number"
                          value={Number(rf.adx_sideways_max ?? 18)}
                          onChange={(e) => updateRf({ adx_sideways_max: Number(e.target.value) })}
                          className="w-full rounded border border-slate-300 bg-white px-2 py-1 font-mono dark:border-[#1E222D] dark:bg-[#131722]"
                        />
                      </div>
                      <div>
                        <label className="block text-[10px] text-slate-500">ADX Trend &ge;</label>
                        <input
                          type="number"
                          value={Number(rf.adx_trend_min ?? 20)}
                          onChange={(e) => updateRf({ adx_trend_min: Number(e.target.value) })}
                          className="w-full rounded border border-slate-300 bg-white px-2 py-1 font-mono dark:border-[#1E222D] dark:bg-[#131722]"
                        />
                      </div>
                      <div>
                        <label className="block text-[10px] text-slate-500">Max ATR %</label>
                        <input
                          type="number"
                          step="0.1"
                          value={Number(rf.atr_pct_max ?? 2.5)}
                          onChange={(e) => updateRf({ atr_pct_max: Number(e.target.value) })}
                          className="w-full rounded border border-slate-300 bg-white px-2 py-1 font-mono dark:border-[#1E222D] dark:bg-[#131722]"
                        />
                      </div>
                      <div>
                        <label className="block text-[10px] text-slate-500">Max VWAP Crosses</label>
                        <input
                          type="number"
                          value={Number(rf.vwap_cross_max ?? 4)}
                          onChange={(e) => updateRf({ vwap_cross_max: Number(e.target.value) })}
                          className="w-full rounded border border-slate-300 bg-white px-2 py-1 font-mono dark:border-[#1E222D] dark:bg-[#131722]"
                        />
                      </div>
                      <div>
                        <label className="block text-[10px] text-slate-500">Min DTE Days</label>
                        <input
                          type="number"
                          value={Number(rf.min_dte_days ?? 0)}
                          onChange={(e) => updateRf({ min_dte_days: Number(e.target.value) })}
                          className="w-full rounded border border-slate-300 bg-white px-2 py-1 font-mono dark:border-[#1E222D] dark:bg-[#131722]"
                        />
                      </div>
                    </div>
                  )}
                </div>
              );
            })()}
          </div>
        )}

        {subView === "signals" && (
          <div className="max-h-96 overflow-auto text-xs">
            <table className="w-full text-left">
              <thead className="border-b border-slate-200 text-[10px] uppercase text-slate-500 dark:border-[#1E222D] dark:text-slate-400">
                <tr>
                  <th className="py-2">Symbol</th>
                  <th>Decision</th>
                  <th className="text-right">Qty</th>
                  <th className="text-right">Price</th>
                  <th>Status</th>
                  <th>Reason</th>
                  <th>Orders</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200 dark:divide-[#1E222D]">
                {signals.length === 0 ? (
                  <tr>
                    <td colSpan={7} className="py-6 text-center text-slate-500">
                      No signals emitted yet.
                    </td>
                  </tr>
                ) : (
                  signals.map((sig) => (
                    <tr key={sig.signal_id}>
                      <td className="py-1.5 font-medium">{sig.symbol}</td>
                      <td className={sig.status === "NO_TRADE" ? "text-amber-500 font-bold" : sig.txn_type === "B" ? "text-emerald-600 dark:text-emerald-400" : "text-red-600 dark:text-red-400"}>
                        {sig.status === "NO_TRADE" ? "NO TRADE" : sig.txn_type}
                      </td>
                      <td className="text-right font-mono">{sig.qty}</td>
                      <td className="text-right font-mono">₹{sig.price.toFixed(2)}</td>
                      <td>
                        <span className="rounded bg-slate-500/15 px-1.5 py-0.5 text-[10px] font-semibold">
                          {sig.status}
                        </span>
                      </td>
                      <td className="text-slate-600 dark:text-slate-400">{sig.reason}</td>
                      <td className="font-mono text-[10px] text-slate-500 dark:text-slate-400">{sig.order_ids.join(", ")}</td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        )}

        {subView === "versions" && (
          <div className="space-y-2 text-xs">
            {versions.length === 0 ? (
              <div className="py-6 text-center text-slate-500">No saved versions yet.</div>
            ) : (
              versions.map((v) => (
                <div key={v.version} className="rounded border border-slate-200 bg-slate-50 p-2.5 dark:border-[#1E222D] dark:bg-[#0B0E14]">
                  <div className="flex justify-between font-semibold">
                    <span>Version v{v.version}</span>
                    <span className="text-[11px] text-slate-500 dark:text-slate-400">{v.created_at}</span>
                  </div>
                  <div className="mt-1 text-[11px] text-slate-600 dark:text-slate-400">{v.note}</div>
                </div>
              ))
            )}
          </div>
        )}
      </div>

      {/* Template Gallery Modal */}
      {showTemplates && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4">
          <div className="flex max-h-[85vh] w-full max-w-4xl flex-col rounded-lg border border-slate-200 bg-white text-slate-900 shadow-2xl dark:border-[#1E222D] dark:bg-[#131722] dark:text-slate-100">
            <div className="flex items-center justify-between border-b border-slate-200 px-4 py-3 dark:border-[#1E222D]">
              <h3 className="text-sm font-bold">Ready-Made Strategy Templates ({templates.length})</h3>
              <button onClick={() => setShowTemplates(false)}>
                <X className="h-4 w-4" />
              </button>
            </div>
            <div className="grid grid-cols-1 gap-3 overflow-y-auto p-4 md:grid-cols-2 lg:grid-cols-3">
              {templates.map((tpl) => (
                <div
                  key={tpl.id}
                  className="flex flex-col justify-between rounded border border-slate-200 bg-slate-50 p-3 text-xs dark:border-[#1E222D] dark:bg-[#0B0E14]"
                >
                  <div>
                    <div className="flex items-center justify-between gap-2">
                      <span className="rounded bg-blue-600/20 px-1.5 py-0.5 text-[10px] font-semibold text-blue-600 dark:text-blue-400">
                        {tpl.category}
                      </span>
                      <span className="font-mono text-[10px] text-slate-500 dark:text-slate-400">
                        {tpl.kind} · {tpl.timeframe}
                      </span>
                    </div>
                    <h4 className="mt-2 font-bold text-slate-900 dark:text-slate-100">{tpl.name}</h4>
                    <p className="mt-1 text-[11px] text-slate-600 dark:text-slate-400">{tpl.description}</p>
                  </div>
                  <button
                    onClick={() => handleCloneTemplate(tpl)}
                    className="mt-3 flex w-full items-center justify-center gap-1 rounded bg-blue-600 py-1.5 text-[11px] font-semibold text-white hover:bg-blue-500"
                  >
                    <Copy className="h-3 w-3" /> Clone & Edit
                  </button>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
