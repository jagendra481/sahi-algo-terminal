import { useCallback, useEffect, useState } from "react";
import { BarChart2, Cpu, Layers, PieChart, TrendingUp } from "lucide-react";
import { api, ApiError } from "../api/client";
import { OptionChainView } from "../components/options/OptionChainView";
import { OptionChartsView } from "../components/options/OptionChartsView";
import { OptionStructureView } from "../components/options/OptionStructureView";
import { PayoffBuilderView } from "../components/options/PayoffBuilderView";
import { useTerminalStore } from "../store/useTerminalStore";
import type {
  OptionChain,
  OptionExpiryMeta,
  OptionUnderlyingPreset,
  PayoffLegDraft,
} from "../types/trading";

type OptionsSubTab = "chain" | "charts" | "structure" | "payoff";

const FALLBACK_PRESETS: OptionUnderlyingPreset[] = [
  { underlying_symbol: "NIFTY", label: "NIFTY", instrument_id: 10854, segment: "NSE", opt_segment: "NFO", lot_size: 75, is_index: true },
  { underlying_symbol: "BANKNIFTY", label: "BANKNIFTY", instrument_id: 10855, segment: "NSE", opt_segment: "NFO", lot_size: 30, is_index: true },
  { underlying_symbol: "FINNIFTY", label: "FINNIFTY", instrument_id: 10856, segment: "NSE", opt_segment: "NFO", lot_size: 65, is_index: true },
  { underlying_symbol: "MIDCPNIFTY", label: "MIDCPNIFTY", instrument_id: 0, segment: "NSE", opt_segment: "NFO", lot_size: 120, is_index: true },
  { underlying_symbol: "SENSEX", label: "SENSEX", instrument_id: 0, segment: "BSE", opt_segment: "BFO", lot_size: 20, is_index: true },
];

export function OptionChainPage() {
  const { addToast, setActiveTab } = useTerminalStore();

  const [subTab, setSubTab] = useState<OptionsSubTab>("chain");
  const [presets, setPresets] = useState<OptionUnderlyingPreset[]>(FALLBACK_PRESETS);
  const [selectedUnderlying, setSelectedUnderlying] = useState<OptionUnderlyingPreset>(FALLBACK_PRESETS[0]);
  const [expiries, setExpiries] = useState<OptionExpiryMeta[]>([]);
  const [selectedExpiry, setSelectedExpiry] = useState<string>("");
  const [chain, setChain] = useState<OptionChain | null>(null);
  const [loading, setLoading] = useState(false);

  const [chartTarget, setChartTarget] = useState<{
    side: "CE" | "PE";
    strike: number;
    instrumentId: number;
    symbol: string;
    pairedInstrumentId?: number;
  } | null>(null);

  const [payoffLegs, setPayoffLegs] = useState<PayoffLegDraft[]>([]);

  // Resolve index presets + lot sizes on mount & clean up WS subscriptions when leaving Options view
  useEffect(() => {
    let cancelled = false;
    api
      .getOptionUnderlyings()
      .then((res) => {
        if (!cancelled && res.presets.length > 0) {
          setPresets(res.presets);
          setSelectedUnderlying(res.presets[0]);
        }
      })
      .catch(() => {
        // fallback presets remain usable
      });

    return () => {
      cancelled = true;
      api.unsubscribeOptionWindow().catch(() => {});
    };
  }, []);

  const loadExpiriesAndChain = useCallback(
    async (u: OptionUnderlyingPreset, expiryOverride?: string) => {
      setLoading(true);
      try {
        const expRes = await api.getOptionsExpiries(u.instrument_id, u.underlying_symbol);
        setExpiries(expRes.items);
        const targetExp = expiryOverride || expRes.expiries[0] || "";
        setSelectedExpiry(targetExp);
        const ch = await api.getEnrichedOptionChain(
          u.instrument_id,
          u.underlying_symbol,
          targetExp || undefined
        );
        setChain(ch);
        if (!targetExp && ch.expiry) setSelectedExpiry(ch.expiry);
      } catch (err) {
        const msg = err instanceof ApiError ? err.message : "Failed to load option chain";
        addToast({ type: "error", title: "Options Load Error", message: msg });
      } finally {
        setLoading(false);
      }
    },
    [addToast]
  );

  useEffect(() => {
    loadExpiriesAndChain(selectedUnderlying);
  }, [selectedUnderlying.underlying_symbol, selectedUnderlying.instrument_id]);

  const handleSelectUnderlying = (u: OptionUnderlyingPreset) => {
    setSelectedUnderlying(u);
    setSelectedExpiry("");
    setChartTarget(null);
  };

  const handleSelectExpiry = (exp: string) => {
    setSelectedExpiry(exp);
    loadExpiriesAndChain(selectedUnderlying, exp);
  };

  return (
    <div className="space-y-3">
      {/* Options Sub-Navigation Header */}
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-slate-200 bg-white px-3 py-2 dark:border-[#1E222D] dark:bg-[#131722]">
        <div className="flex flex-wrap items-center gap-1">
          {(
            [
              { id: "chain", label: "Live Option Chain", icon: Layers },
              { id: "charts", label: "Contract & Straddle Charts", icon: BarChart2 },
              { id: "structure", label: "OI & IV Structure", icon: PieChart },
              { id: "payoff", label: `Payoff Builder (${payoffLegs.length})`, icon: TrendingUp },
            ] as const
          ).map((t) => {
            const Icon = t.icon;
            const active = subTab === t.id;
            return (
              <button
                key={t.id}
                onClick={() => setSubTab(t.id)}
                className={`flex items-center gap-1.5 rounded px-3 py-1.5 text-xs font-semibold transition ${
                  active
                    ? "bg-blue-600 text-white"
                    : "text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-[#1E222D]"
                }`}
              >
                <Icon className="h-3.5 w-3.5" />
                {t.label}
              </button>
            );
          })}
        </div>

        <button
          onClick={() => setActiveTab("strategies")}
          className="flex items-center gap-1.5 rounded border border-slate-300 px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-100 dark:border-[#1E222D] dark:text-slate-300 dark:hover:bg-[#1E222D]"
          title="Open Strategy Engine to run or build automated Option Strategies"
        >
          <Cpu className="h-3.5 w-3.5 text-blue-500" /> Option Strategies
        </button>
      </div>

      {subTab === "chain" && (
        <OptionChainView
          chain={chain}
          loading={loading}
          presets={presets}
          selectedUnderlying={selectedUnderlying}
          expiries={expiries}
          selectedExpiry={selectedExpiry}
          onSelectUnderlying={handleSelectUnderlying}
          onSelectExpiry={handleSelectExpiry}
          onRefresh={() => loadExpiriesAndChain(selectedUnderlying, selectedExpiry || undefined)}
          onOpenContractChart={(args) => {
            setChartTarget(args);
            setSubTab("charts");
          }}
          onAddLegToPayoff={(leg) => {
            setPayoffLegs((prev) => [...prev, leg]);
            addToast({
              type: "info",
              title: "Added Leg to Payoff Builder",
              message: `${leg.txn_type === "B" ? "BUY" : "SELL"} ${leg.symbol} (${leg.lots} lot)`,
            });
          }}
        />
      )}

      {subTab === "charts" && (
        <OptionChartsView
          chain={chain}
          underlyingId={selectedUnderlying.instrument_id}
          underlyingSymbol={selectedUnderlying.underlying_symbol}
          initialContract={chartTarget}
        />
      )}

      {subTab === "structure" && (
        <OptionStructureView
          underlyingId={selectedUnderlying.instrument_id}
          underlyingSymbol={selectedUnderlying.underlying_symbol}
          expiry={selectedExpiry}
        />
      )}

      {subTab === "payoff" && (
        <PayoffBuilderView
          chain={chain}
          selectedUnderlying={selectedUnderlying}
          expiries={expiries}
          selectedExpiry={selectedExpiry}
          legs={payoffLegs}
          onChangeLegs={setPayoffLegs}
        />
      )}
    </div>
  );
}
