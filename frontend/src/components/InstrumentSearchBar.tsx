import { useEffect, useState } from "react";
import { BarChart2, Database, Plus, RefreshCw, Search } from "lucide-react";
import { api, ApiError } from "../api/client";
import { useTerminalStore } from "../store/useTerminalStore";
import type { Instrument } from "../types/trading";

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
  const [results, setResults] = useState<Instrument[]>([]);
  const [searching, setSearching] = useState(false);
  const [refreshingMaster, setRefreshingMaster] = useState(false);

  useEffect(() => {
    const timer = window.setTimeout(async () => {
      if (!query.trim()) {
        setResults([]);
        return;
      }
      setSearching(true);
      try {
        const res = await api.searchInstruments(query.trim(), segment || undefined);
        setResults(res.instruments);
      } catch {
        setResults([]);
      } finally {
        setSearching(false);
      }
    }, 220);
    return () => clearTimeout(timer);
  }, [query, segment]);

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
    <div className="rounded-md border border-slate-200 bg-white p-2.5 dark:border-[#1E222D] dark:bg-[#131722]">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-1 items-center gap-2 min-w-[240px]">
          <div className="relative flex-1">
            <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-slate-400" />
            <input
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search Scrip Master (RELIANCE, NIFTY, BANKNIFTY, ISIN...)"
              className="w-full rounded border border-slate-300 bg-slate-50 py-1.5 pl-8 pr-3 text-xs outline-none focus:border-blue-500 dark:border-[#1E222D] dark:bg-[#0B0E14]"
            />
          </div>
          <select
            value={segment}
            onChange={(e) => setSegment(e.target.value)}
            className="rounded border border-slate-300 bg-slate-50 px-2 py-1.5 text-xs outline-none dark:border-[#1E222D] dark:bg-[#0B0E14]"
          >
            <option value="">All Segments</option>
            <option value="NSE">NSE</option>
            <option value="NFO">NFO</option>
            <option value="BSE">BSE</option>
            <option value="BFO">BFO</option>
          </select>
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

      {query.trim() && (
        <div className="mt-2 max-h-56 overflow-y-auto rounded border border-slate-200 dark:border-[#1E222D]">
          {searching ? (
            <div className="p-3 text-center text-xs text-slate-500">Searching instruments...</div>
          ) : results.length === 0 ? (
            <div className="p-3 text-center text-xs text-slate-500">
              No matching instruments found.
            </div>
          ) : (
            <table className="w-full text-left text-xs">
              <thead className="border-b border-slate-200 bg-slate-50 text-[10px] uppercase text-slate-500 dark:border-[#1E222D] dark:bg-[#0B0E14]">
                <tr>
                  <th className="px-2.5 py-1.5">Symbol / Name</th>
                  <th className="px-2 py-1.5">Seg / Type</th>
                  <th className="px-2 py-1.5 text-right">ID</th>
                  <th className="px-2 py-1.5 text-right">Lot / Tick</th>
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
                        <div className="font-medium">{sym}</div>
                        {r.symbol && r.company_name && (
                          <div className="text-[10px] text-slate-500">{r.company_name}</div>
                        )}
                      </td>
                      <td className="px-2 py-1.5 font-mono text-[11px]">
                        {r.segment} · {r.instrument_type}
                      </td>
                      <td className="px-2 py-1.5 text-right font-mono text-[11px] text-slate-400">
                        {r.id}
                      </td>
                      <td className="px-2 py-1.5 text-right font-mono text-[11px] tabular-nums">
                        {r.lot_size} / {r.tick_size}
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
                            className="inline-flex items-center gap-0.5 rounded bg-blue-600/15 px-1.5 py-0.5 text-[10px] font-semibold text-blue-400 hover:bg-blue-600/25"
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
