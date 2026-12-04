import { useState } from "react";
import { BarChart2, Plus, Trash2 } from "lucide-react";
import { api, ApiError } from "../api/client";
import { useTerminalStore } from "../store/useTerminalStore";
import type { Tick, WatchlistEntry } from "../types/trading";
import { formatPriceSourceTooltip } from "../utils/chartTime";

export function WatchlistPanel() {
  const {
    watchlist,
    ticks,
    prevPrices,
    activeSymbol,
    setActiveSymbol,
    openOrderTicket,
    refreshWatchlist,
    addToast,
  } = useTerminalStore();

  const [hoveredItem, setHoveredItem] = useState<WatchlistEntry | null>(null);

  const handleRemove = async (instrumentId: number) => {
    try {
      await api.removeFromWatchlist(instrumentId);
      await refreshWatchlist();
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : "Failed to remove item";
      addToast({ type: "error", title: "Watchlist error", message: msg });
    }
  };

  const renderDepthTooltip = (item: WatchlistEntry, tick: Tick | undefined) => {
    if (!tick || (!tick.best_buys?.length && !tick.best_sells?.length)) {
      return (
        <div className="p-2 text-[11px] text-slate-400">
          Market depth not available yet (subscribe in market hours or click Sync).
        </div>
      );
    }
    const buys = tick.best_buys ?? [];
    const sells = tick.best_sells ?? [];
    const rows = Math.max(buys.length, sells.length, 5);
    return (
      <div className="p-2 text-[11px]">
        <div className="mb-1 flex justify-between font-semibold text-slate-700 dark:text-slate-300">
          <span>Bid (Total: {tick.total_buy_qty ?? 0})</span>
          <span>Ask (Total: {tick.total_sell_qty ?? 0})</span>
        </div>
        <div className="grid grid-cols-2 gap-2 font-mono tabular-nums">
          <div className="space-y-0.5">
            {Array.from({ length: Math.min(5, rows) }).map((_, i) => (
              <div key={i} className="flex justify-between text-emerald-600 dark:text-emerald-400">
                <span>{buys[i] ? buys[i].qty : "—"}</span>
                <span>{buys[i] ? buys[i].price.toFixed(2) : "—"}</span>
              </div>
            ))}
          </div>
          <div className="space-y-0.5">
            {Array.from({ length: Math.min(5, rows) }).map((_, i) => (
              <div key={i} className="flex justify-between text-red-600 dark:text-red-400">
                <span>{sells[i] ? sells[i].price.toFixed(2) : "—"}</span>
                <span>{sells[i] ? sells[i].qty : "—"}</span>
              </div>
            ))}
          </div>
        </div>
        <div className="mt-1 border-t border-slate-200 pt-1 text-[10px] text-slate-500 dark:border-[#1E222D] dark:text-slate-400">
          {item.symbol} · Vol: {(tick.volume_today ?? 0).toLocaleString()}
        </div>
      </div>
    );
  };

  return (
    <div className="relative flex flex-col rounded-md border border-slate-200 bg-white dark:border-[#1E222D] dark:bg-[#131722]">
      <div className="flex items-center justify-between border-b border-slate-200 px-3 py-2 dark:border-[#1E222D]">
        <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-600 dark:text-slate-300">
          Watchlist
        </h3>
        <span className="text-[10px] text-slate-400">Hover row for L2 Depth</span>
      </div>

      <div className="max-h-80 overflow-y-auto divide-y divide-slate-100 dark:divide-[#1E222D]">
        {watchlist.length === 0 ? (
          <div className="p-6 text-center text-xs text-slate-500">
            Watchlist empty. Search any symbol above and click <Plus className="inline h-3 w-3" /> Watch.
          </div>
        ) : (
          watchlist.map((item) => {
            const tick = ticks[item.instrument_id] ?? item.tick ?? undefined;
            const ltp = tick?.last_trade_price ?? 0;
            const prevClose = tick?.prev_close_price ?? 0;
            const chgPct = prevClose > 0 && ltp > 0 ? ((ltp - prevClose) / prevClose) * 100 : 0;
            const prevLtp = prevPrices[item.instrument_id] ?? ltp;
            const flash = ltp > prevLtp ? "tick-up" : ltp < prevLtp ? "tick-down" : "";
            const isSelected = activeSymbol.instrument_id === item.instrument_id;

            return (
              <div
                key={item.instrument_id}
                onMouseEnter={() => setHoveredItem(item)}
                onMouseLeave={() => setHoveredItem(null)}
                onClick={() =>
                  setActiveSymbol({
                    instrument_id: item.instrument_id,
                    symbol: item.symbol,
                    exchange_segment: item.exchange_segment as "NSE" | "NFO" | "BSE" | "BFO",
                  })
                }
                className={`group flex cursor-pointer items-center justify-between px-3 py-2 text-xs transition hover:bg-slate-50 dark:hover:bg-[#1A202C]/70 ${
                  isSelected ? "bg-blue-600/10" : ""
                }`}
              >
                <div className="min-w-0">
                  <div className="flex items-center gap-1.5 font-medium">
                    <span className="truncate">{item.symbol}</span>
                    <span className="text-[10px] text-slate-500">{item.exchange_segment}</span>
                  </div>
                  <div className="text-[10px] text-slate-500 tabular-nums">
                    Vol: {tick?.volume_today ? tick.volume_today.toLocaleString() : "—"}
                  </div>
                </div>

                <div className="flex items-center gap-2">
                  <div
                    title={formatPriceSourceTooltip(tick, "Sahi REST / Cache")}
                    className={`cursor-help text-right font-mono tabular-nums ${flash}`}
                  >
                    <div className="font-semibold">{ltp > 0 ? ltp.toFixed(2) : "—"}</div>
                    <div
                      className={`text-[10px] ${
                        chgPct >= 0 ? "text-emerald-500" : "text-red-500"
                      }`}
                    >
                      {chgPct >= 0 ? "+" : ""}
                      {chgPct.toFixed(2)}%
                    </div>
                  </div>

                  <div
                    className="hidden items-center gap-1 group-hover:flex"
                    onClick={(e) => e.stopPropagation()}
                  >
                    <button
                      onClick={() =>
                        openOrderTicket({
                          exchange_segment: item.exchange_segment as "NSE" | "NFO" | "BSE" | "BFO",
                          symbol: item.symbol,
                          instrument_id: item.instrument_id,
                          txn_type: "B",
                          qty: 1,
                          price: ltp,
                        })
                      }
                      className="rounded bg-emerald-600 px-1.5 py-0.5 text-[10px] font-bold text-white hover:bg-emerald-500"
                    >
                      B
                    </button>
                    <button
                      onClick={() =>
                        openOrderTicket({
                          exchange_segment: item.exchange_segment as "NSE" | "NFO" | "BSE" | "BFO",
                          symbol: item.symbol,
                          instrument_id: item.instrument_id,
                          txn_type: "S",
                          qty: 1,
                          price: ltp,
                        })
                      }
                      className="rounded bg-red-600 px-1.5 py-0.5 text-[10px] font-bold text-white hover:bg-red-500"
                    >
                      S
                    </button>
                    <button
                      onClick={() =>
                        setActiveSymbol({
                          instrument_id: item.instrument_id,
                          symbol: item.symbol,
                          exchange_segment: item.exchange_segment as "NSE" | "NFO" | "BSE" | "BFO",
                        })
                      }
                      className="rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-blue-600 dark:hover:bg-[#1E222D] dark:hover:text-blue-400"
                      title="Open Chart"
                    >
                      <BarChart2 className="h-3 w-3" />
                    </button>
                    <button
                      onClick={() => handleRemove(item.instrument_id)}
                      className="rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-red-600 dark:hover:bg-[#1E222D] dark:hover:text-red-400"
                      title="Remove"
                    >
                      <Trash2 className="h-3 w-3" />
                    </button>
                  </div>
                </div>
              </div>
            );
          })
        )}
      </div>

      {hoveredItem && (
        <div className="border-t border-slate-200 bg-slate-50 text-slate-900 dark:border-[#1E222D] dark:bg-slate-950/95 dark:text-slate-100">
          {renderDepthTooltip(hoveredItem, ticks[hoveredItem.instrument_id] ?? hoveredItem.tick ?? undefined)}
        </div>
      )}
    </div>
  );
}
