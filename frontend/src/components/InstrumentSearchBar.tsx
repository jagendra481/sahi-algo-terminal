import { useEffect, useState } from "react";
import { BarChart2, Database, Plus, RefreshCw, Search } from "lucide-react";
import { api, ApiError } from "../api/client";
import { useTerminalStore } from "../store/useTerminalStore";
import type { Instrument } from "../types/trading";

const QUICK_CHIPS = [
  { id: "", label: "All" },
  { id: "INDEX_OPTIONS", label: "Index Options" },
  { id: "STOCK_OPTIONS", label: "Stock Options" },
  { id: "FUTURES", label: "Futures" },
  { id: "EQUITY", label: "Equity" },
] as const;

const EXAMPLE_HINTS = ["NIFTY 26000 CE", "BANKNIFTY 55000 PE", "NIFTY FUT", "RELIANCE"];

export function InstrumentSearchBar() {
  const {
    instrumentCount,
    ticks,
    addToast,
    refreshAll,
    refreshWatchlist,
    setActiveSymbol,
    openOrderTicket,
  } = useTerminalStore();

  const [query, setQuery] = useState("");
  const [segment, setSegment] = useState<string>("");
  const [category, setCategory] = useState<string>("");
  const [expiry, setExpiry] = useState<string>("");
  const [optionType, setOptionType] = useState<"" | "CE" | "PE">("");
  const [availableExpiries, setAvailableExpiries] = useState<string[]>([]);
  const [results, setResults] = useState<Instrument[]>([]);
  const [totalMatches, setTotalMatches] = useState<number>(0);
  const [searching, setSearching] = useState(false);
  const [refreshingMaster, setRefreshingMaster] = useState(false);

  const hasActiveFilter = Boolean(query.trim() || category || expiry || optionType || segment);

  useEffect(() => {
    const timer = window.setTimeout(async () => {
      if (!hasActiveFilter) {
        setResults([]);
        setAvailableExpiries([]);
        setTotalMatches(0);
        return;
      }
      setSearching(true);
      try {
        const res = await api.searchInstruments(query.trim(), {
          segment: segment || undefined,
          category: category || undefined,
          expiry: expiry || undefined,
          option_type: optionType || undefined,
        });
        setResults(res.instruments);
        setAvailableExpiries(res.expiries ?? []);
        setTotalMatches(res.total_matches ?? res.instruments.length);
      } catch {
        setResults([]);
      } finally {
        setSearching(false);
      }
    }, 200);
    return () => clearTimeout(timer);
  }, [query, segment, category, expiry, optionType, hasActiveFilter]);

  const handleAddWatchlist = async (inst: Instrument) => {
    const sym = inst.symbol || inst.company_name;
    try {
      await api.addToWatchlist({
        instrument_id: inst.id,
        symbol: sym,
        exchange_segment: inst.segment,
      });
      await refreshWatchlist();
      addToast({ type: "success", title: `Added ${sym} to Watchlist` });
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : "Failed to add";
      addToast({ type: "error", title: "Watchlist error", message: msg });
    }
  };

  const handleOpenChart = async (inst: Instrument) => {
    const sym = inst.symbol || inst.company_name;
    setActiveSymbol({
      instrument_id: inst.id,
      symbol: sym,
      exchange_segment: inst.segment as "NSE" | "NFO" | "BSE" | "BFO",
      lot_size: inst.lot_size || 1,
    });
    try {
      await api.subscribeInstruments([inst.id], "QUOTE");
    } catch {
      // ignore if offline
    }
    setQuery("");
  };

  const handleRefreshMaster = async () => {
    setRefreshingMaster(true);
    try {
      const res = await api.refreshInstruments();
      addToast({
        type: "success",
        title: "Scrip Master Updated",
        message: `Indexed ${res.count.toLocaleString()} instruments.`,
      });
      await refreshAll();
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : "Failed to download scrip master";
      addToast({ type: "error", title: "Scrip Master Error", message: msg });
    } finally {
      setRefreshingMaster(false);
    }
  };

  return (
    <div className="space-y-2 rounded-md border border-slate-200 bg-white p-2.5 dark:border-[#1E222D] dark:bg-[#131722]">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-1 flex-wrap items-center gap-1.5 min-w-[260px]">
          <div className="relative flex-1 min-w-[200px]">
            <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-slate-400" />
            <input
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder='Search (e.g. "nifty 26000 ce", "banknifty 55000 pe", "nifty fut", "RELIANCE")'
              className="w-full rounded border border-slate-300 bg-slate-50 py-1.5 pl-8 pr-3 text-xs text-slate-900 outline-none placeholder:text-slate-400 focus:border-blue-500 dark:border-[#1E222D] dark:bg-[#0B0E14] dark:text-slate-100"
            />
          </div>

          {/* Segment Selector */}
          <select
            value={segment}
            onChange={(e) => setSegment(e.target.value)}
            className="rounded border border-slate-300 bg-slate-50 px-2 py-1.5 text-xs text-slate-800 outline-none dark:border-[#1E222D] dark:bg-[#0B0E14] dark:text-slate-200"
          >
            <option value="">All Segs</option>
            <option value="NSE">NSE</option>
            <option value="NFO">NFO</option>
            <option value="BSE">BSE</option>
            <option value="BFO">BFO</option>
          </select>

          {/* Expiry Dropdown */}
          <select
            value={expiry}
            onChange={(e) => setExpiry(e.target.value)}
            className="rounded border border-slate-300 bg-slate-50 px-2 py-1.5 text-xs text-slate-800 outline-none dark:border-[#1E222D] dark:bg-[#0B0E14] dark:text-slate-200"
            title="Filter by Expiry Date"
          >
            <option value="">All Expiries</option>
            {availableExpiries.map((exp) => (
              <option key={exp} value={exp}>
                {exp}
              </option>
            ))}
          </select>

          {/* CE / PE Toggle */}
          <div className="flex overflow-hidden rounded border border-slate-300 dark:border-[#1E222D]">
            {(["", "CE", "PE"] as const).map((opt) => (
              <button
                key={opt || "ALL"}
                type="button"
                onClick={() => setOptionType(opt)}
                className={`px-2 py-1.5 text-[11px] font-semibold ${
                  optionType === opt
                    ? "bg-blue-600 text-white"
                    : "bg-slate-50 text-slate-600 hover:bg-slate-100 dark:bg-[#0B0E14] dark:text-slate-300 dark:hover:bg-[#1E222D]"
                }`}
              >
                {opt || "CE/PE"}
              </button>
            ))}
          </div>
        </div>

        <div className="flex items-center gap-2 text-[11px] text-slate-500 dark:text-slate-400">
          <span className="flex items-center gap-1 tabular-nums">
            <Database className="h-3.5 w-3.5" />
            {instrumentCount.toLocaleString()} instruments
          </span>
          <button
            onClick={handleRefreshMaster}
            disabled={refreshingMaster}
            className="flex items-center gap-1 rounded border border-slate-300 px-2 py-1 text-[11px] font-medium hover:bg-slate-100 dark:border-[#1E222D] dark:hover:bg-[#1E222D]"
          >
            <RefreshCw className={`h-3 w-3 ${refreshingMaster ? "animate-spin" : ""}`} />
            Sync Master
          </button>
        </div>
      </div>

      {/* Quick Category Chips */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5">
          {QUICK_CHIPS.map((chip) => {
            const active = category === chip.id;
            return (
              <button
                key={chip.id || "all"}
                type="button"
                onClick={() => setCategory(chip.id)}
                className={`rounded-full px-2.5 py-0.5 text-[11px] font-semibold transition ${
                  active
                    ? "bg-blue-600 text-white"
                    : "border border-slate-300 bg-slate-50 text-slate-600 hover:bg-slate-100 dark:border-[#1E222D] dark:bg-[#0B0E14] dark:text-slate-300 dark:hover:bg-[#1E222D]"
                }`}
              >
                {chip.label}
              </button>
            );
          })}
        </div>
        {hasActiveFilter && !searching && (
          <span className="text-[11px] text-slate-400 tabular-nums">
            Showing {results.length} of {totalMatches.toLocaleString()} matches
          </span>
        )}
      </div>

      {hasActiveFilter && (
        <div className="max-h-64 overflow-y-auto rounded border border-slate-200 dark:border-[#1E222D]">
          {searching ? (
            <div className="p-3 text-center text-xs text-slate-500">Searching instruments...</div>
          ) : results.length === 0 ? (
            <div className="space-y-1.5 p-3 text-center text-xs text-slate-500">
              <div>No matching instruments found. Try:</div>
              <div className="flex flex-wrap justify-center gap-1.5">
                {EXAMPLE_HINTS.map((hint) => (
                  <button
                    key={hint}
                    type="button"
                    onClick={() => {
                      setQuery(hint);
                      setCategory("");
                      setExpiry("");
                      setOptionType("");
                      setSegment("");
                    }}
                    className="rounded border border-slate-300 bg-slate-50 px-2 py-0.5 font-mono text-[11px] text-blue-600 hover:border-blue-500 dark:border-[#1E222D] dark:bg-[#0B0E14] dark:text-blue-400"
                  >
                    {hint}
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <table className="w-full text-left text-xs">
              <thead className="border-b border-slate-200 bg-slate-50 text-[10px] uppercase text-slate-500 dark:border-[#1E222D] dark:bg-[#0B0E14]">
                <tr>
                  <th className="px-2.5 py-1.5">Symbol / Underlying</th>
                  <th className="px-2 py-1.5">Expiry</th>
                  <th className="px-2 py-1.5 text-right">Strike</th>
                  <th className="px-2 py-1.5 text-center">Type</th>
                  <th className="px-2 py-1.5">Seg</th>
                  <th className="px-2 py-1.5 text-right">Lot</th>
                  <th className="px-2 py-1.5 text-right">LTP</th>
                  <th className="px-2.5 py-1.5 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-[#1E222D]">
                {results.map((r) => {
                  const live = ticks[r.id];
                  const sym = r.symbol || r.company_name;
                  return (
                    <tr key={r.id} className="hover:bg-slate-50 dark:hover:bg-[#1A202C]/50">
                      <td className="px-2.5 py-1.5">
                        <div className="font-semibold">{sym}</div>
                        {(r.underlying_symbol || r.company_name) && (
                          <div className="text-[10px] text-slate-500">
                            {r.underlying_symbol || r.company_name}
                          </div>
                        )}
                      </td>
                      <td className="px-2 py-1.5 font-mono text-[11px] text-slate-500">
                        {r.expiry_date || "—"}
                      </td>
                      <td className="px-2 py-1.5 text-right font-mono text-[11px] font-semibold tabular-nums">
                        {r.strike_price > 0 ? r.strike_price.toFixed(0) : "—"}
                      </td>
                      <td className="px-2 py-1.5 text-center font-mono text-[10px]">
                        {r.option_type ? (
                          <span
                            className={`rounded px-1.5 py-0.5 font-bold ${
                              r.option_type === "CE"
                                ? "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400"
                                : "bg-red-500/15 text-red-600 dark:text-red-400"
                            }`}
                          >
                            {r.option_type}
                          </span>
                        ) : (
                          <span className="text-slate-500">{r.instrument_type}</span>
                        )}
                      </td>
                      <td className="px-2 py-1.5 font-mono text-[11px]">{r.segment}</td>
                      <td className="px-2 py-1.5 text-right font-mono text-[11px] tabular-nums">
                        {r.lot_size}
                      </td>
                      <td className="px-2 py-1.5 text-right font-mono tabular-nums">
                        {live ? live.last_trade_price.toFixed(2) : "—"}
                      </td>
                      <td className="px-2.5 py-1.5 text-right">
                        <div className="inline-flex items-center gap-1">
                          {r.symbol && (
                            <>
                              <button
                                onClick={() =>
                                  openOrderTicket({
                                    exchange_segment: r.segment as "NSE" | "NFO" | "BSE" | "BFO",
                                    symbol: r.symbol,
                                    instrument_id: r.id,
                                    txn_type: "B",
                                    qty: r.lot_size || 1,
                                    lot_size: r.lot_size || 1,
                                    price: live?.last_trade_price ?? 0,
                                  })
                                }
                                className="rounded bg-emerald-600 px-1.5 py-0.5 text-[10px] font-bold text-white"
                              >
                                B
                              </button>
                              <button
                                onClick={() =>
                                  openOrderTicket({
                                    exchange_segment: r.segment as "NSE" | "NFO" | "BSE" | "BFO",
                                    symbol: r.symbol,
                                    instrument_id: r.id,
                                    txn_type: "S",
                                    qty: r.lot_size || 1,
                                    lot_size: r.lot_size || 1,
                                    price: live?.last_trade_price ?? 0,
                                  })
                                }
                                className="rounded bg-red-600 px-1.5 py-0.5 text-[10px] font-bold text-white"
                              >
                                S
                              </button>
                            </>
                          )}
                          <button
                            onClick={() => handleOpenChart(r)}
                            className="inline-flex items-center gap-0.5 rounded bg-slate-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-slate-700 hover:bg-slate-500/25 dark:text-slate-300"
                          >
                            <BarChart2 className="h-3 w-3" />
                            Chart
                          </button>
                          <button
                            onClick={() => handleAddWatchlist(r)}
                            className="inline-flex items-center gap-0.5 rounded bg-blue-600/15 px-1.5 py-0.5 text-[10px] font-semibold text-blue-600 hover:bg-blue-600/25 dark:text-blue-400"
                          >
                            <Plus className="h-3 w-3" />
                            Watch
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>
      )}
    </div>
  );
}
