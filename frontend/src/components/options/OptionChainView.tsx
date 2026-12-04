import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  AlertTriangle,
  BarChart2,
  Crosshair,
  Plus,
  RefreshCw,
  Search,
  SlidersHorizontal,
} from "lucide-react";
import { api, ApiError } from "../../api/client";
import { useTerminalStore } from "../../store/useTerminalStore";
import type {
  OptionChain,
  OptionExpiryMeta,
  OptionLeg,
  OptionStrikeRow,
  OptionUnderlyingPreset,
  PayoffLegDraft,
} from "../../types/trading";
import { formatPriceSourceTooltip } from "../../utils/chartTime";

const ROW_HEIGHT = 38;
const VIEWPORT_HEIGHT = 500;
const VISIBLE_WS_RADIUS = 15; // ATM +/- 15 strikes (~62 option contracts + spot + fut)

interface OptionChainViewProps {
  chain: OptionChain | null;
  loading: boolean;
  presets: OptionUnderlyingPreset[];
  selectedUnderlying: OptionUnderlyingPreset;
  expiries: OptionExpiryMeta[];
  selectedExpiry: string;
  onSelectUnderlying: (u: OptionUnderlyingPreset) => void;
  onSelectExpiry: (exp: string) => void;
  onRefresh: () => void;
  onOpenContractChart: (args: {
    side: "CE" | "PE";
    strike: number;
    instrumentId: number;
    symbol: string;
    pairedInstrumentId?: number;
  }) => void;
  onAddLegToPayoff: (leg: PayoffLegDraft) => void;
}

export function OptionChainView({
  chain,
  loading,
  presets,
  selectedUnderlying,
  expiries,
  selectedExpiry,
  onSelectUnderlying,
  onSelectExpiry,
  onRefresh,
  onOpenContractChart,
  onAddLegToPayoff,
}: OptionChainViewProps) {
  const { ticks, prevPrices, openOrderTicket, addToast, feed } = useTerminalStore();

  const [showGreeks, setShowGreeks] = useState(true);
  const [strikeRadius, setStrikeRadius] = useState<number>(20); // 0 = all strikes
  const [rPct, setRPct] = useState<number>(6.75);
  const [qPct, setQPct] = useState<number>(0.0);
  const [showPricingCfg, setShowPricingCfg] = useState(false);

  // Stock F&O search
  const [stockSearch, setStockSearch] = useState("");
  const [stockResults, setStockResults] = useState<OptionUnderlyingPreset[]>([]);
  const [showStockDrop, setShowStockDrop] = useState(false);

  // Virtual scroll state
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const [scrollTop, setScrollTop] = useState(0);
  const [wsNotice, setWsNotice] = useState<{ limitReached: boolean; count: number; max: number } | null>(null);
  const centeredKeyRef = useRef<string>("");

  // Search F&O stocks when typing
  useEffect(() => {
    let cancelled = false;
    if (!stockSearch.trim()) {
      setStockResults([]);
      return;
    }
    const t = window.setTimeout(async () => {
      try {
        const res = await api.getOptionUnderlyings(stockSearch.trim());
        if (!cancelled) {
          setStockResults(res.stocks.slice(0, 15));
        }
      } catch {
        // ignore search errors
      }
    }, 200);
    return () => {
      cancelled = true;
      clearTimeout(t);
    };
  }, [stockSearch]);

  // Filter rows by strikeRadius around ATM (or All)
  const displayRows: OptionStrikeRow[] = useMemo(() => {
    const all = chain?.strikes ?? [];
    if (all.length === 0 || strikeRadius === 0) return all;
    const atm = chain?.atm_strike ?? chain?.last_price ?? 0;
    if (!atm) return all;
    let bestIdx = 0;
    let bestDist = Infinity;
    all.forEach((r, idx) => {
      const d = Math.abs(r.strike - atm);
      if (d < bestDist) {
        bestDist = d;
        bestIdx = idx;
      }
    });
    const lo = Math.max(0, bestIdx - strikeRadius);
    const hi = Math.min(all.length, bestIdx + strikeRadius + 1);
    return all.slice(lo, hi);
  }, [chain?.strikes, chain?.atm_strike, chain?.last_price, strikeRadius]);

  const atmStrike = chain?.atm_strike ?? 0;

  // Auto-center scroll on ATM when underlying/expiry changes
  const centerOnAtm = useCallback(() => {
    const el = scrollRef.current;
    if (!el || displayRows.length === 0) return;
    const idx = displayRows.findIndex((r) => r.strike === atmStrike);
    const targetIdx = idx >= 0 ? idx : Math.floor(displayRows.length / 2);
    const targetTop = Math.max(0, targetIdx * ROW_HEIGHT - VIEWPORT_HEIGHT / 2 + ROW_HEIGHT / 2);
    el.scrollTop = targetTop;
    setScrollTop(targetTop);
  }, [displayRows, atmStrike]);

  useEffect(() => {
    const key = `${selectedUnderlying.underlying_symbol}:${selectedExpiry}:${displayRows.length}`;
    if (displayRows.length > 0 && centeredKeyRef.current !== key) {
      centeredKeyRef.current = key;
      window.requestAnimationFrame(centerOnAtm);
    }
  }, [selectedUnderlying.underlying_symbol, selectedExpiry, displayRows.length, centerOnAtm]);

  // Subscribe ONLY visible ATM +/- 15 strikes (plus spot + futures) and unsubscribe when leaving page
  useEffect(() => {
    const all = chain?.strikes ?? [];
    if (all.length === 0) return;
    const atm = chain?.atm_strike ?? chain?.last_price ?? 0;
    let atmIdx = Math.floor(all.length / 2);
    if (atm > 0) {
      let bestDist = Infinity;
      all.forEach((r, idx) => {
        const d = Math.abs(r.strike - atm);
        if (d < bestDist) {
          bestDist = d;
          atmIdx = idx;
        }
      });
    }
    const lo = Math.max(0, atmIdx - VISIBLE_WS_RADIUS);
    const hi = Math.min(all.length, atmIdx + VISIBLE_WS_RADIUS + 1);
    const ids: number[] = [];
    if (selectedUnderlying.instrument_id > 0) ids.push(selectedUnderlying.instrument_id);
    if (chain?.futures?.instrument_id) ids.push(chain.futures.instrument_id);
    for (const r of all.slice(lo, hi)) {
      if (r.ce?.instrument_id) ids.push(r.ce.instrument_id);
      if (r.pe?.instrument_id) ids.push(r.pe.instrument_id);
    }
    let cancelled = false;
    api
      .subscribeOptionWindow(ids, "DEPTH")
      .then((res) => {
        if (!cancelled) {
          setWsNotice({
            limitReached: res.limit_reached,
            count: res.total_subscribed,
            max: res.ws_limit,
          });
        }
      })
      .catch(() => {
        // non-fatal when unauthenticated
      });
    return () => {
      cancelled = true;
    };
  }, [chain?.strikes, chain?.atm_strike, chain?.last_price, chain?.futures?.instrument_id, selectedUnderlying.instrument_id]);

  // Overlay live WebSocket ticks onto an OptionLeg
  const mergeLiveLeg = (leg: OptionLeg | null): OptionLeg & { flashClass: string } | null => {
    if (!leg) return null;
    const live = ticks[leg.instrument_id];
    const prev = prevPrices[leg.instrument_id];
    const ltp = live?.last_trade_price && live.last_trade_price > 0 ? live.last_trade_price : leg.last_trade_price;
    const prevClose = live?.prev_close_price && live.prev_close_price > 0 ? live.prev_close_price : leg.prev_close_price;
    const priceChange = ltp > 0 && prevClose > 0 ? Number((ltp - prevClose).toFixed(2)) : (leg.price_change ?? 0);
    const oi = live?.open_interest !== undefined && live.open_interest !== null ? live.open_interest : leg.open_interest;
    const prevOi = live?.prev_open_interest !== undefined && live.prev_open_interest !== null ? live.prev_open_interest : leg.prev_open_interest;
    const oiChg = oi !== null && prevOi !== null ? oi - prevOi : (leg.oi_change ?? 0);
    const oiChgPct = prevOi && prevOi > 0 ? Number(((oiChg / prevOi) * 100).toFixed(2)) : (leg.oi_change_pct ?? 0);
    const topBidP = live?.best_buys?.[0]?.price ?? leg.top_bid_price;
    const topSellP = live?.best_sells?.[0]?.price ?? leg.top_ask_price;

    let flashClass = "";
    if (live && prev !== undefined && live.last_trade_price !== prev) {
      flashClass = live.last_trade_price > prev ? "tick-up" : "tick-down";
    }

    return {
      ...leg,
      last_trade_price: ltp,
      prev_close_price: prevClose,
      price_change: priceChange,
      volume_today: live?.volume_today && live.volume_today > 0 ? live.volume_today : leg.volume_today,
      open_interest: oi,
      oi_change: oiChg,
      oi_change_pct: oiChgPct,
      top_bid_price: topBidP,
      top_ask_price: topSellP,
      flashClass,
    };
  };

  const tradeLeg = (leg: OptionLeg, side: "B" | "S") => {
    const liveLtp = ticks[leg.instrument_id]?.last_trade_price || leg.last_trade_price;
    const lot = leg.lot_size || selectedUnderlying.lot_size || 1;
    openOrderTicket({
      exchange_segment: (leg.exchange_segment as "NFO" | "BFO") || selectedUnderlying.opt_segment || "NFO",
      symbol: leg.symbol || `${selectedUnderlying.underlying_symbol}_OPT_${leg.instrument_id}`,
      instrument_id: leg.instrument_id,
      txn_type: side,
      qty: lot,
      lot_size: lot,
      price: liveLtp,
      product: "M",
    });
  };

  const handleSaveBsConfig = async () => {
    try {
      await api.updateOptionsConfig({
        risk_free_rate: rPct / 100,
        dividend_yield: qPct / 100,
      });
      addToast({ type: "success", title: "Pricing Model Updated", message: `r=${rPct}%, q=${qPct}%` });
      setShowPricingCfg(false);
      onRefresh();
    } catch (err) {
      addToast({
        type: "error",
        title: "Config Update Failed",
        message: err instanceof ApiError ? err.message : "Unable to save rates",
      });
    }
  };

  // Virtualization slice
  const totalHeight = displayRows.length * ROW_HEIGHT;
  const startIdx = Math.max(0, Math.floor(scrollTop / ROW_HEIGHT) - 6);
  const endIdx = Math.min(displayRows.length, Math.ceil((scrollTop + VIEWPORT_HEIGHT) / ROW_HEIGHT) + 8);
  const visibleRows = displayRows.slice(startIdx, endIdx);
  const offsetY = startIdx * ROW_HEIGHT;

  const spotLive =
    (selectedUnderlying.instrument_id > 0 ? ticks[selectedUnderlying.instrument_id]?.last_trade_price : 0) ||
    chain?.last_price ||
    0;
  const futLive =
    (chain?.futures?.instrument_id ? ticks[chain.futures.instrument_id]?.last_trade_price : 0) ||
    chain?.futures?.last_price ||
    0;

  const maxOi = Math.max(
    1,
    ...displayRows.flatMap((r) => [r.ce?.open_interest ?? 0, r.pe?.open_interest ?? 0])
  );

  const marketPhase = chain?.market?.phase ?? "CLOSED";
  const greeksSrcLabel =
    displayRows.find((r) => r.ce?.greeks_source && r.ce.greeks_source !== "unavailable")?.ce?.greeks_source ??
    displayRows.find((r) => r.pe?.greeks_source && r.pe.greeks_source !== "unavailable")?.pe?.greeks_source ??
    "black_scholes";

  return (
    <div className="space-y-2.5">
      {/* Underlying & Expiry Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-slate-200 bg-white px-3 py-2 dark:border-[#1E222D] dark:bg-[#131722]">
        <div className="flex flex-wrap items-center gap-1.5">
          {presets.map((p) => {
            const active = selectedUnderlying.underlying_symbol === p.underlying_symbol;
            return (
              <button
                key={p.underlying_symbol}
                onClick={() => onSelectUnderlying(p)}
                className={`rounded px-2.5 py-1 text-xs font-semibold transition ${
                  active
                    ? "bg-blue-600 text-white"
                    : "border border-slate-300 text-slate-700 hover:bg-slate-100 dark:border-[#1E222D] dark:text-slate-300 dark:hover:bg-[#1E222D]"
                }`}
              >
                {p.label}
              </button>
            );
          })}

          {/* Searchable F&O Stock Selector */}
          <div className="relative">
            <div className="flex items-center rounded border border-slate-300 bg-slate-50 px-2 py-1 dark:border-[#1E222D] dark:bg-[#0B0E14]">
              <Search className="mr-1.5 h-3.5 w-3.5 text-slate-400" />
              <input
                type="text"
                value={stockSearch}
                onFocus={() => setShowStockDrop(true)}
                onBlur={() => window.setTimeout(() => setShowStockDrop(false), 180)}
                onChange={(e) => {
                  setStockSearch(e.target.value);
                  setShowStockDrop(true);
                }}
                placeholder="F&O Stock (e.g. RELIANCE)"
                className="w-36 bg-transparent text-xs text-slate-900 outline-none placeholder:text-slate-400 dark:text-slate-100"
              />
            </div>
            {showStockDrop && stockResults.length > 0 && (
              <div className="absolute left-0 top-full z-30 mt-1 max-h-56 w-56 overflow-y-auto rounded-md border border-slate-200 bg-white py-1 shadow-xl dark:border-[#1E222D] dark:bg-[#131722]">
                {stockResults.map((st) => (
                  <button
                    key={st.underlying_symbol}
                    onMouseDown={() => {
                      onSelectUnderlying(st);
                      setStockSearch(st.underlying_symbol);
                      setShowStockDrop(false);
                    }}
                    className="flex w-full items-center justify-between px-3 py-1.5 text-left text-xs text-slate-700 hover:bg-slate-100 dark:text-slate-200 dark:hover:bg-[#1E222D]"
                  >
                    <span className="font-semibold">{st.underlying_symbol}</span>
                    <span className="text-[10px] text-slate-400">Lot {st.lot_size}</span>
                  </button>
                ))}
              </div>
            )}
          </div>

          {/* Expiry Selector */}
          <select
            value={selectedExpiry}
            onChange={(e) => onSelectExpiry(e.target.value)}
            className="rounded border border-slate-300 bg-slate-50 px-2.5 py-1 text-xs font-medium text-slate-900 dark:border-[#1E222D] dark:bg-[#0B0E14] dark:text-slate-100"
          >
            {expiries.length === 0 ? (
              <option value="">No expiries</option>
            ) : (
              expiries.map((exp) => (
                <option key={exp.expiry} value={exp.expiry}>
                  {exp.expiry} ({exp.dte}d · {exp.kind === "MONTHLY" ? "Monthly" : "Weekly"})
                </option>
              ))
            )}
          </select>

          <select
            value={strikeRadius}
            onChange={(e) => setStrikeRadius(Number(e.target.value))}
            className="rounded border border-slate-300 bg-slate-50 px-2 py-1 text-xs text-slate-800 dark:border-[#1E222D] dark:bg-[#0B0E14] dark:text-slate-200"
            title="Visible Strike Window"
          >
            <option value={10}>ATM ± 10</option>
            <option value={15}>ATM ± 15</option>
            <option value={20}>ATM ± 20</option>
            <option value={35}>ATM ± 35</option>
            <option value={0}>All Strikes ({chain?.strikes.length ?? 0})</option>
          </select>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          <button
            onClick={() => setShowGreeks((g) => !g)}
            className={`rounded border px-2 py-1 text-[11px] font-semibold ${
              showGreeks
                ? "border-blue-500/40 bg-blue-600/15 text-blue-600 dark:text-blue-400"
                : "border-slate-300 text-slate-600 dark:border-[#1E222D] dark:text-slate-400"
            }`}
          >
            Greeks ({greeksSrcLabel === "sahi" ? "Sahi" : "BS"})
          </button>

          <button
            onClick={() => setShowPricingCfg((v) => !v)}
            className="flex items-center gap-1 rounded border border-slate-300 px-2 py-1 text-[11px] text-slate-700 hover:bg-slate-100 dark:border-[#1E222D] dark:text-slate-300 dark:hover:bg-[#1E222D]"
            title="Black-Scholes Risk-free Rate & Dividend Yield"
          >
            <SlidersHorizontal className="h-3 w-3" /> r={rPct}%
          </button>

          <button
            onClick={centerOnAtm}
            className="flex items-center gap-1 rounded border border-slate-300 px-2 py-1 text-[11px] text-slate-700 hover:bg-slate-100 dark:border-[#1E222D] dark:text-slate-300 dark:hover:bg-[#1E222D]"
            title="Scroll to ATM Strike"
          >
            <Crosshair className="h-3 w-3" /> Center ATM
          </button>

          <button
            onClick={onRefresh}
            disabled={loading}
            className="flex items-center gap-1 rounded bg-blue-600 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-blue-500 disabled:opacity-50"
          >
            <RefreshCw className={`h-3 w-3 ${loading ? "animate-spin" : ""}`} />
            Refresh
          </button>
        </div>
      </div>

      {/* Black-Scholes Configuration Drawer */}
      {showPricingCfg && (
        <div className="flex flex-wrap items-center gap-3 rounded-md border border-blue-500/30 bg-blue-500/5 px-3 py-2 text-xs">
          <span className="font-semibold">Black-Scholes Settings:</span>
          <label className="flex items-center gap-1.5">
            <span>Risk-free Rate (%):</span>
            <input
              type="number"
              step="0.05"
              value={rPct}
              onChange={(e) => setRPct(Number(e.target.value))}
              className="w-20 rounded border border-slate-300 bg-white px-2 py-1 font-mono dark:border-[#1E222D] dark:bg-[#0B0E14]"
            />
          </label>
          <label className="flex items-center gap-1.5">
            <span>Dividend Yield (%):</span>
            <input
              type="number"
              step="0.05"
              value={qPct}
              onChange={(e) => setQPct(Number(e.target.value))}
              className="w-20 rounded border border-slate-300 bg-white px-2 py-1 font-mono dark:border-[#1E222D] dark:bg-[#0B0E14]"
            />
          </label>
          <button
            onClick={handleSaveBsConfig}
            className="rounded bg-blue-600 px-2.5 py-1 font-semibold text-white hover:bg-blue-500"
          >
            Apply
          </button>
        </div>
      )}

      {/* Key Metrics & Summary Header */}
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-8">
        <div className="rounded-md border border-slate-200 bg-white px-2.5 py-1.5 dark:border-[#1E222D] dark:bg-[#131722]">
          <div className="text-[10px] uppercase text-slate-500">Spot ({selectedUnderlying.underlying_symbol})</div>
          <div className="font-mono text-sm font-bold text-blue-600 tabular-nums dark:text-blue-400">
            {spotLive > 0 ? `₹${spotLive.toFixed(2)}` : "—"}
          </div>
        </div>
        <div className="rounded-md border border-slate-200 bg-white px-2.5 py-1.5 dark:border-[#1E222D] dark:bg-[#131722]">
          <div className="text-[10px] uppercase text-slate-500">Futures</div>
          <div className="font-mono text-sm font-bold tabular-nums">
            {futLive > 0 ? `₹${futLive.toFixed(2)}` : "—"}
          </div>
        </div>
        <div className="rounded-md border border-slate-200 bg-white px-2.5 py-1.5 dark:border-[#1E222D] dark:bg-[#131722]">
          <div className="text-[10px] uppercase text-slate-500">ATM Strike</div>
          <div className="font-mono text-sm font-bold text-indigo-600 tabular-nums dark:text-indigo-400">
            {atmStrike > 0 ? atmStrike.toFixed(0) : "—"}
          </div>
        </div>
        <div className="rounded-md border border-slate-200 bg-white px-2.5 py-1.5 dark:border-[#1E222D] dark:bg-[#131722]">
          <div className="text-[10px] uppercase text-slate-500">PCR (OI)</div>
          <div
            className={`font-mono text-sm font-bold tabular-nums ${
              (chain?.pcr_oi ?? 0) >= 1
                ? "text-emerald-600 dark:text-emerald-400"
                : "text-amber-600 dark:text-amber-400"
            }`}
          >
            {chain?.pcr_oi !== undefined ? chain.pcr_oi.toFixed(2) : "—"}
          </div>
        </div>
        <div className="rounded-md border border-slate-200 bg-white px-2.5 py-1.5 dark:border-[#1E222D] dark:bg-[#131722]">
          <div className="text-[10px] uppercase text-slate-500">Max Pain</div>
          <div className="font-mono text-sm font-bold tabular-nums">
            {chain?.max_pain ? chain.max_pain.toFixed(0) : "—"}
          </div>
        </div>
        <div className="rounded-md border border-slate-200 bg-white px-2.5 py-1.5 dark:border-[#1E222D] dark:bg-[#131722]">
          <div className="text-[10px] uppercase text-slate-500">Total CE OI</div>
          <div className="font-mono text-xs font-bold text-emerald-600 tabular-nums dark:text-emerald-400">
            {(chain?.total_ce_oi ?? 0).toLocaleString()}
          </div>
        </div>
        <div className="rounded-md border border-slate-200 bg-white px-2.5 py-1.5 dark:border-[#1E222D] dark:bg-[#131722]">
          <div className="text-[10px] uppercase text-slate-500">Total PE OI</div>
          <div className="font-mono text-xs font-bold text-red-600 tabular-nums dark:text-red-400">
            {(chain?.total_pe_oi ?? 0).toLocaleString()}
          </div>
        </div>
        <div className="rounded-md border border-slate-200 bg-white px-2.5 py-1.5 dark:border-[#1E222D] dark:bg-[#131722]">
          <div className="text-[10px] uppercase text-slate-500">ATM IV · DTE</div>
          <div className="font-mono text-xs font-bold tabular-nums">
            {chain?.atm_iv !== null && chain?.atm_iv !== undefined ? `${chain.atm_iv.toFixed(1)}%` : "—"} · {chain?.dte ?? 0}d
          </div>
        </div>
      </div>

      {/* Market Closed / Feed / WS Limit Banners */}
      <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
        <div className="flex flex-wrap items-center gap-2">
          {marketPhase !== "OPEN" && (
            <span className="inline-flex items-center gap-1 rounded border border-amber-500/30 bg-amber-500/10 px-2 py-0.5 text-amber-700 dark:text-amber-300">
              <AlertTriangle className="h-3 w-3" />
              Market {marketPhase} — showing last known snapshot ({chain?.last_known_data_at ? new Date(chain.last_known_data_at).toLocaleTimeString() : "cached"})
            </span>
          )}
          {!feed.market_feed_connected && (
            <span className="inline-flex items-center gap-1 rounded border border-red-500/30 bg-red-500/10 px-2 py-0.5 text-red-700 dark:text-red-300">
              <Activity className="h-3 w-3" />
              Sahi WebSocket Feed disconnected — prices reflect latest REST/cache snapshot
            </span>
          )}
          {wsNotice?.limitReached && (
            <span className="inline-flex items-center gap-1 rounded border border-red-500/40 bg-red-500/15 px-2 py-0.5 font-semibold text-red-700 dark:text-red-300">
              Instrument subscription limit reached ({wsNotice.count}/{wsNotice.max}). Narrow strike window.
            </span>
          )}
          {chain?.api_warning && (
            <span className="inline-flex items-center gap-1 rounded border border-amber-500/30 bg-amber-500/10 px-2 py-0.5 text-amber-700 dark:text-amber-300">
              {chain.api_warning} (using Scrip Master fallback)
            </span>
          )}
        </div>
        <div className="text-slate-500">
          Source: <span className="font-mono font-semibold">{chain?.source ?? "—"}</span> · WS Subscribed:{" "}
          <span className="font-mono">{wsNotice?.count ?? chain?.ws_subscribed_count ?? 0}/{chain?.ws_limit ?? 1000}</span>
        </div>
      </div>

      {/* Virtualized Option Chain Table */}
      {displayRows.length === 0 ? (
        <div className="rounded-md border border-slate-200 bg-white p-10 text-center text-xs text-slate-500 dark:border-[#1E222D] dark:bg-[#131722]">
          {loading
            ? "Loading option chain and computing Black-Scholes Greeks..."
            : "No option contracts found for this underlying/expiry. Refresh scrip master in Top Bar or select another expiry."}
        </div>
      ) : (
        <div className="overflow-x-auto rounded-md border border-slate-200 bg-white dark:border-[#1E222D] dark:bg-[#131722]">
          {/* Sticky Header */}
          <div className="min-w-[1180px]">
            <div className="grid grid-cols-[1fr_92px_1fr] border-b border-slate-200 bg-slate-50 text-[10px] font-bold uppercase text-slate-600 dark:border-[#1E222D] dark:bg-[#0B0E14] dark:text-slate-400">
              <div className="border-r border-slate-200 py-1 text-center text-emerald-700 dark:border-[#1E222D] dark:text-emerald-400">
                CALLS (CE)
              </div>
              <div className="bg-slate-200/70 py-1 text-center text-slate-900 dark:bg-[#1E222D] dark:text-slate-100">
                STRIKE
              </div>
              <div className="border-l border-slate-200 py-1 text-center text-red-700 dark:border-[#1E222D] dark:text-red-400">
                PUTS (PE)
              </div>
            </div>

            <div
              className={`grid items-center border-b border-slate-200 bg-slate-50 px-1 py-1.5 text-[10px] font-semibold uppercase text-slate-500 dark:border-[#1E222D] dark:bg-[#0B0E14] ${
                showGreeks
                  ? "grid-cols-[74px_62px_52px_62px_42px_84px_48px_58px_46px_44px_44px_76px_88px_76px_44px_44px_46px_58px_48px_84px_42px_62px_52px_62px_74px]"
                  : "grid-cols-[80px_68px_54px_66px_46px_94px_54px_66px_80px_88px_80px_66px_54px_94px_46px_66px_54px_68px_80px]"
              }`}
            >
              {/* CE Headers */}
              <span className="text-right pr-1">OI</span>
              <span className="text-right pr-1">OI Chg</span>
              <span className="text-right pr-1">Chg%</span>
              <span className="text-right pr-1">Vol</span>
              <span className="text-right pr-1">IV%</span>
              <span className="text-center">Bid / Ask</span>
              <span className="text-right pr-1">Chg</span>
              <span className="text-right pr-1">LTP</span>
              {showGreeks && (
                <>
                  <span className="text-right pr-1">Δ</span>
                  <span className="text-right pr-1">Θ</span>
                  <span className="text-right pr-1">V</span>
                </>
              )}
              <span className="text-center">Trade</span>
              {/* Center Strike */}
              <span className="text-center font-bold text-slate-800 dark:text-slate-200">Strike</span>
              {/* PE Headers */}
              <span className="text-center">Trade</span>
              {showGreeks && (
                <>
                  <span className="text-left pl-1">V</span>
                  <span className="text-left pl-1">Θ</span>
                  <span className="text-left pl-1">Δ</span>
                </>
              )}
              <span className="text-left pl-1">LTP</span>
              <span className="text-left pl-1">Chg</span>
              <span className="text-center">Bid / Ask</span>
              <span className="text-left pl-1">IV%</span>
              <span className="text-left pl-1">Vol</span>
              <span className="text-left pl-1">Chg%</span>
              <span className="text-left pl-1">OI Chg</span>
              <span className="text-left pl-1">OI</span>
            </div>

            {/* Virtualized Scroll Viewport */}
            <div
              ref={scrollRef}
              onScroll={(e) => setScrollTop(e.currentTarget.scrollTop)}
              style={{ height: Math.min(VIEWPORT_HEIGHT, Math.max(ROW_HEIGHT * 4, totalHeight)) }}
              className="relative overflow-y-auto font-mono text-[11px] tabular-nums"
            >
              <div style={{ height: totalHeight, position: "relative" }}>
                <div style={{ transform: `translateY(${offsetY}px)` }}>
                  {visibleRows.map((row) => {
                    const ce = mergeLiveLeg(row.ce);
                    const pe = mergeLiveLeg(row.pe);
                    const isAtm = atmStrike > 0 && row.strike === atmStrike;
                    const ceItm = spotLive > 0 && row.strike < spotLive;
                    const peItm = spotLive > 0 && row.strike > spotLive;
                    const ceOiPct = ((ce?.open_interest ?? 0) / maxOi) * 100;
                    const peOiPct = ((pe?.open_interest ?? 0) / maxOi) * 100;

                    return (
                      <div
                        key={row.strike}
                        style={{ height: ROW_HEIGHT }}
                        className={`grid items-center border-b border-slate-100 px-1 dark:border-[#1E222D]/60 ${
                          showGreeks
                            ? "grid-cols-[74px_62px_52px_62px_42px_84px_48px_58px_46px_44px_44px_76px_88px_76px_44px_44px_46px_58px_48px_84px_42px_62px_52px_62px_74px]"
                            : "grid-cols-[80px_68px_54px_66px_46px_94px_54px_66px_80px_88px_80px_66px_54px_94px_46px_66px_54px_68px_80px]"
                        } ${
                          isAtm
                            ? "bg-blue-600/15 ring-1 ring-inset ring-blue-500/40"
                            : "hover:bg-slate-50 dark:hover:bg-[#1A202C]/40"
                        }`}
                      >
                        {/* CALL SIDE */}
                        <div
                          className={`relative flex h-full items-center justify-end pr-1 ${
                            ceItm ? "bg-amber-500/5" : ""
                          }`}
                        >
                          <div
                            className="absolute inset-y-1 right-0 bg-emerald-500/15"
                            style={{ width: `${ceOiPct}%` }}
                          />
                          <span className="relative">{ce?.open_interest?.toLocaleString() ?? "—"}</span>
                        </div>
                        <span
                          className={`pr-1 text-right ${ceItm ? "bg-amber-500/5" : ""} ${
                            (ce?.oi_change ?? 0) >= 0
                              ? "text-emerald-600 dark:text-emerald-400"
                              : "text-red-600 dark:text-red-400"
                          }`}
                        >
                          {ce ? (ce.oi_change ?? 0).toLocaleString() : "—"}
                        </span>
                        <span className={`pr-1 text-right text-[10px] ${ceItm ? "bg-amber-500/5" : ""}`}>
                          {ce?.oi_change_pct !== undefined ? `${ce.oi_change_pct.toFixed(1)}%` : "—"}
                        </span>
                        <span className={`pr-1 text-right text-slate-500 ${ceItm ? "bg-amber-500/5" : ""}`}>
                          {ce ? ce.volume_today.toLocaleString() : "—"}
                        </span>
                        <span className={`pr-1 text-right text-slate-500 ${ceItm ? "bg-amber-500/5" : ""}`}>
                          {ce?.implied_volatility !== null && ce?.implied_volatility !== undefined
                            ? ce.implied_volatility.toFixed(1)
                            : "—"}
                        </span>
                        <span className={`truncate text-center text-[10px] text-slate-500 ${ceItm ? "bg-amber-500/5" : ""}`}>
                          {ce?.top_bid_price || ce?.top_ask_price
                            ? `${ce.top_bid_price?.toFixed(1) ?? "-"}/${ce.top_ask_price?.toFixed(1) ?? "-"}`
                            : "—"}
                        </span>
                        <span
                          className={`pr-1 text-right text-[10px] ${ceItm ? "bg-amber-500/5" : ""} ${
                            (ce?.price_change ?? 0) >= 0
                              ? "text-emerald-600 dark:text-emerald-400"
                              : "text-red-600 dark:text-red-400"
                          }`}
                        >
                          {ce?.price_change !== undefined ? ce.price_change.toFixed(1) : "—"}
                        </span>
                        <button
                          type="button"
                          disabled={!ce}
                          onClick={() => ce && tradeLeg(ce, "B")}
                          className={`h-full pr-1 text-right font-bold text-emerald-700 hover:underline dark:text-emerald-400 ${
                            ceItm ? "bg-amber-500/5" : ""
                          } ${ce?.flashClass ?? ""}`}
                          title={ce ? `Click to trade Call\n${formatPriceSourceTooltip(ticks[ce.instrument_id], "Sahi Option Chain")}` : "Click to trade Call"}
                        >
                          {ce ? ce.last_trade_price.toFixed(2) : "—"}
                        </button>
                        {showGreeks && (
                          <>
                            <span className="pr-1 text-right text-[10px] text-slate-500">
                              {ce?.greeks?.delta?.toFixed(2) ?? "—"}
                            </span>
                            <span className="pr-1 text-right text-[10px] text-slate-500">
                              {ce?.greeks?.theta?.toFixed(1) ?? "—"}
                            </span>
                            <span className="pr-1 text-right text-[10px] text-slate-500">
                              {ce?.greeks?.vega?.toFixed(1) ?? "—"}
                            </span>
                          </>
                        )}
                        <div className="flex items-center justify-center gap-0.5">
                          {ce && (
                            <>
                              <button
                                onClick={() => tradeLeg(ce, "B")}
                                className="rounded bg-emerald-600 px-1 py-0.5 text-[9px] font-bold text-white"
                                title="Buy CE"
                              >
                                B
                              </button>
                              <button
                                onClick={() => tradeLeg(ce, "S")}
                                className="rounded bg-red-600 px-1 py-0.5 text-[9px] font-bold text-white"
                                title="Sell CE"
                              >
                                S
                              </button>
                              <button
                                onClick={() =>
                                  onOpenContractChart({
                                    side: "CE",
                                    strike: row.strike,
                                    instrumentId: ce.instrument_id,
                                    symbol: ce.symbol || `${selectedUnderlying.underlying_symbol} ${row.strike} CE`,
                                    pairedInstrumentId: pe?.instrument_id,
                                  })
                                }
                                className="rounded p-0.5 text-slate-500 hover:bg-slate-200 hover:text-blue-600 dark:hover:bg-[#1E222D] dark:hover:text-blue-400"
                                title="Open CE Chart"
                              >
                                <BarChart2 className="h-3 w-3" />
                              </button>
                              <button
                                onClick={() =>
                                  onAddLegToPayoff({
                                    id: `${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
                                    txn_type: "B",
                                    option_type: "CE",
                                    strike: row.strike,
                                    expiry_date: selectedExpiry,
                                    lots: 1,
                                    lot_size: ce.lot_size || selectedUnderlying.lot_size || 1,
                                    qty: ce.lot_size || selectedUnderlying.lot_size || 1,
                                    premium: ce.last_trade_price,
                                    iv: ce.implied_volatility ?? chain?.atm_iv ?? 16,
                                    symbol: ce.symbol || `${selectedUnderlying.underlying_symbol}_${row.strike}_CE`,
                                    exchange_segment: (ce.exchange_segment as "NFO" | "BFO") || selectedUnderlying.opt_segment,
                                    instrument_id: ce.instrument_id,
                                  })
                                }
                                className="rounded p-0.5 text-slate-500 hover:bg-slate-200 hover:text-emerald-600 dark:hover:bg-[#1E222D]"
                                title="Add CE to Payoff Builder"
                              >
                                <Plus className="h-3 w-3" />
                              </button>
                            </>
                          )}
                        </div>

                        {/* STRIKE COLUMN */}
                        <div className="flex h-full items-center justify-center bg-slate-100 font-bold text-slate-900 dark:bg-[#1E222D]/70 dark:text-slate-100">
                          {row.strike.toFixed(0)}
                        </div>

                        {/* PUT SIDE */}
                        <div className="flex items-center justify-center gap-0.5">
                          {pe && (
                            <>
                              <button
                                onClick={() => tradeLeg(pe, "B")}
                                className="rounded bg-emerald-600 px-1 py-0.5 text-[9px] font-bold text-white"
                                title="Buy PE"
                              >
                                B
                              </button>
                              <button
                                onClick={() => tradeLeg(pe, "S")}
                                className="rounded bg-red-600 px-1 py-0.5 text-[9px] font-bold text-white"
                                title="Sell PE"
                              >
                                S
                              </button>
                              <button
                                onClick={() =>
                                  onOpenContractChart({
                                    side: "PE",
                                    strike: row.strike,
                                    instrumentId: pe.instrument_id,
                                    symbol: pe.symbol || `${selectedUnderlying.underlying_symbol} ${row.strike} PE`,
                                    pairedInstrumentId: ce?.instrument_id,
                                  })
                                }
                                className="rounded p-0.5 text-slate-500 hover:bg-slate-200 hover:text-blue-600 dark:hover:bg-[#1E222D] dark:hover:text-blue-400"
                                title="Open PE Chart"
                              >
                                <BarChart2 className="h-3 w-3" />
                              </button>
                              <button
                                onClick={() =>
                                  onAddLegToPayoff({
                                    id: `${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
                                    txn_type: "B",
                                    option_type: "PE",
                                    strike: row.strike,
                                    expiry_date: selectedExpiry,
                                    lots: 1,
                                    lot_size: pe.lot_size || selectedUnderlying.lot_size || 1,
                                    qty: pe.lot_size || selectedUnderlying.lot_size || 1,
                                    premium: pe.last_trade_price,
                                    iv: pe.implied_volatility ?? chain?.atm_iv ?? 16,
                                    symbol: pe.symbol || `${selectedUnderlying.underlying_symbol}_${row.strike}_PE`,
                                    exchange_segment: (pe.exchange_segment as "NFO" | "BFO") || selectedUnderlying.opt_segment,
                                    instrument_id: pe.instrument_id,
                                  })
                                }
                                className="rounded p-0.5 text-slate-500 hover:bg-slate-200 hover:text-emerald-600 dark:hover:bg-[#1E222D]"
                                title="Add PE to Payoff Builder"
                              >
                                <Plus className="h-3 w-3" />
                              </button>
                            </>
                          )}
                        </div>
                        {showGreeks && (
                          <>
                            <span className="pl-1 text-left text-[10px] text-slate-500">
                              {pe?.greeks?.vega?.toFixed(1) ?? "—"}
                            </span>
                            <span className="pl-1 text-left text-[10px] text-slate-500">
                              {pe?.greeks?.theta?.toFixed(1) ?? "—"}
                            </span>
                            <span className="pl-1 text-left text-[10px] text-slate-500">
                              {pe?.greeks?.delta?.toFixed(2) ?? "—"}
                            </span>
                          </>
                        )}
                        <button
                          type="button"
                          disabled={!pe}
                          onClick={() => pe && tradeLeg(pe, "B")}
                          className={`h-full pl-1 text-left font-bold text-red-700 hover:underline dark:text-red-400 ${
                            peItm ? "bg-amber-500/5" : ""
                          } ${pe?.flashClass ?? ""}`}
                          title={pe ? `Click to trade Put\n${formatPriceSourceTooltip(ticks[pe.instrument_id], "Sahi Option Chain")}` : "Click to trade Put"}
                        >
                          {pe ? pe.last_trade_price.toFixed(2) : "—"}
                        </button>
                        <span
                          className={`pl-1 text-left text-[10px] ${peItm ? "bg-amber-500/5" : ""} ${
                            (pe?.price_change ?? 0) >= 0
                              ? "text-emerald-600 dark:text-emerald-400"
                              : "text-red-600 dark:text-red-400"
                          }`}
                        >
                          {pe?.price_change !== undefined ? pe.price_change.toFixed(1) : "—"}
                        </span>
                        <span className={`truncate text-center text-[10px] text-slate-500 ${peItm ? "bg-amber-500/5" : ""}`}>
                          {pe?.top_bid_price || pe?.top_ask_price
                            ? `${pe.top_bid_price?.toFixed(1) ?? "-"}/${pe.top_ask_price?.toFixed(1) ?? "-"}`
                            : "—"}
                        </span>
                        <span className={`pl-1 text-left text-slate-500 ${peItm ? "bg-amber-500/5" : ""}`}>
                          {pe?.implied_volatility !== null && pe?.implied_volatility !== undefined
                            ? pe.implied_volatility.toFixed(1)
                            : "—"}
                        </span>
                        <span className={`pl-1 text-left text-slate-500 ${peItm ? "bg-amber-500/5" : ""}`}>
                          {pe ? pe.volume_today.toLocaleString() : "—"}
                        </span>
                        <span className={`pl-1 text-left text-[10px] ${peItm ? "bg-amber-500/5" : ""}`}>
                          {pe?.oi_change_pct !== undefined ? `${pe.oi_change_pct.toFixed(1)}%` : "—"}
                        </span>
                        <span
                          className={`pl-1 text-left ${peItm ? "bg-amber-500/5" : ""} ${
                            (pe?.oi_change ?? 0) >= 0
                              ? "text-emerald-600 dark:text-emerald-400"
                              : "text-red-600 dark:text-red-400"
                          }`}
                        >
                          {pe ? (pe.oi_change ?? 0).toLocaleString() : "—"}
                        </span>
                        <div
                          className={`relative flex h-full items-center justify-start pl-1 ${
                            peItm ? "bg-amber-500/5" : ""
                          }`}
                        >
                          <div
                            className="absolute inset-y-1 left-0 bg-red-500/15"
                            style={{ width: `${peOiPct}%` }}
                          />
                          <span className="relative">{pe?.open_interest?.toLocaleString() ?? "—"}</span>
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
