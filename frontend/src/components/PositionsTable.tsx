import { useState } from "react";
import { AlertTriangle, XCircle } from "lucide-react";
import { api, ApiError } from "../api/client";
import { useTerminalStore } from "../store/useTerminalStore";
import { formatPriceSourceTooltip } from "../utils/chartTime";
import type { Position } from "../types/trading";

export function PositionsTable() {
  const { positions, ticks, prevPrices, refreshAll, addToast } = useTerminalStore();
  const [confirmAll, setConfirmAll] = useState(false);
  const [busyKey, setBusyKey] = useState<string | null>(null);

  const openPositions = positions.filter((p) => p.net_qty !== 0);

  const handleSquareOff = async (pos: Position) => {
    const key = `${pos.exchange_segment}:${pos.symbol}:${pos.product}`;
    setBusyKey(key);
    try {
      await api.squareOffOne({
        exchange_segment: pos.exchange_segment,
        symbol: pos.symbol,
        product: pos.product,
        net_qty: pos.net_qty,
      });
      addToast({ type: "success", title: `Square-off sent for ${pos.symbol}` });
      await refreshAll();
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : "Square-off failed";
      addToast({ type: "error", title: "Square-off error", message: msg });
    } finally {
      setBusyKey(null);
    }
  };

  const handleSquareOffAll = async () => {
    try {
      await api.squareOffAll(true);
      setConfirmAll(false);
      addToast({ type: "warning", title: "Square-off ALL executed" });
      await refreshAll();
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : "Square-off all failed";
      addToast({ type: "error", title: "Square-off ALL failed", message: msg });
    }
  };

  return (
    <div className="flex flex-col rounded-md border border-slate-200 bg-white dark:border-[#1E222D] dark:bg-[#131722]">
      <div className="flex items-center justify-between border-b border-slate-200 px-3 py-2 dark:border-[#1E222D]">
        <div className="flex items-center gap-2">
          <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-600 dark:text-slate-300">
            Live Positions
          </h3>
          <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-semibold tabular-nums dark:bg-[#1E222D]">
            {openPositions.length} open
          </span>
        </div>
        {openPositions.length > 0 && (
          <button
            onClick={() => setConfirmAll(true)}
            className="flex items-center gap-1 rounded border border-red-500/40 bg-red-500/15 px-2.5 py-1 text-[11px] font-semibold text-red-400 hover:bg-red-500/25"
          >
            <XCircle className="h-3.5 w-3.5" />
            Square-off ALL
          </button>
        )}
      </div>

      <div className="overflow-x-auto">
        <table className="w-full text-left text-xs">
          <thead className="border-b border-slate-200 text-[10px] uppercase text-slate-500 dark:border-[#1E222D] dark:text-slate-400">
            <tr>
              <th className="px-3 py-2">Symbol</th>
              <th className="px-2 py-2">Prod</th>
              <th className="px-2 py-2 text-right">Net Qty</th>
              <th className="px-2 py-2 text-right">Avg Price</th>
              <th className="px-2 py-2 text-right">LTP</th>
              <th className="px-2 py-2 text-right">P&L</th>
              <th className="px-2 py-2 text-right">Chg %</th>
              <th className="px-3 py-2 text-right">Action</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100 dark:divide-[#1E222D]">
            {positions.length === 0 ? (
              <tr>
                <td colSpan={8} className="px-3 py-8 text-center text-xs text-slate-500">
                  No open or closed positions for today.
                </td>
              </tr>
            ) : (
              positions.map((pos) => {
                const pnl = pos.realised_pnl + pos.unrealised_pnl;
                const chgPct =
                  pos.net_avg_price > 0 && pos.ltp > 0
                    ? ((pos.ltp - pos.net_avg_price) / pos.net_avg_price) * 100 * (pos.net_qty >= 0 ? 1 : -1)
                    : 0;
                const prev = prevPrices[pos.instrument_id] ?? pos.ltp;
                const flashClass = pos.ltp > prev ? "tick-up" : pos.ltp < prev ? "tick-down" : "";
                const key = `${pos.exchange_segment}:${pos.symbol}:${pos.product}`;
                return (
                  <tr key={key} className="hover:bg-slate-50 dark:hover:bg-[#1A202C]/60">
                    <td className="px-3 py-2 font-medium">
                      <div>{pos.symbol}</div>
                      <div className="text-[10px] text-slate-500">{pos.exchange_segment}</div>
                    </td>
                    <td className="px-2 py-2 font-mono text-[11px]">{pos.product}</td>
                    <td
                      className={`px-2 py-2 text-right font-mono font-semibold tabular-nums ${
                        pos.net_qty > 0
                          ? "text-emerald-500"
                          : pos.net_qty < 0
                          ? "text-red-500"
                          : "text-slate-400"
                      }`}
                    >
                      {pos.net_qty}
                    </td>
                    <td className="px-2 py-2 text-right font-mono tabular-nums">
                      {pos.net_avg_price.toFixed(2)}
                    </td>
                    <td
                      title={formatPriceSourceTooltip(ticks[pos.instrument_id], "Sahi REST LTP")}
                      className={`cursor-help px-2 py-2 text-right font-mono tabular-nums ${flashClass}`}
                    >
                      {pos.ltp.toFixed(2)}
                    </td>
                    <td
                      className={`px-2 py-2 text-right font-mono font-semibold tabular-nums ${
                        pnl > 0 ? "text-emerald-500" : pnl < 0 ? "text-red-500" : ""
                      }`}
                    >
                      {pnl >= 0 ? "+" : ""}
                      {pnl.toFixed(2)}
                    </td>
                    <td
                      className={`px-2 py-2 text-right font-mono tabular-nums ${
                        chgPct > 0 ? "text-emerald-500" : chgPct < 0 ? "text-red-500" : ""
                      }`}
                    >
                      {chgPct >= 0 ? "+" : ""}
                      {chgPct.toFixed(2)}%
                    </td>
                    <td className="px-3 py-2 text-right">
                      {pos.net_qty !== 0 ? (
                        <button
                          onClick={() => handleSquareOff(pos)}
                          disabled={busyKey === key}
                          className="rounded border border-red-500/40 px-2 py-0.5 text-[11px] font-medium text-red-400 hover:bg-red-500/15 disabled:opacity-50"
                        >
                          {busyKey === key ? "..." : "Exit"}
                        </button>
                      ) : (
                        <span className="text-[10px] text-slate-500">Closed</span>
                      )}
                    </td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>

      {confirmAll && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4">
          <div className="w-full max-w-sm rounded-lg border border-red-500/40 bg-white p-5 text-slate-900 shadow-2xl dark:bg-[#131722] dark:text-slate-100">
            <div className="flex items-center gap-2 text-red-600 dark:text-red-400">
              <AlertTriangle className="h-5 w-5" />
              <h4 className="text-sm font-bold">Square-off ALL Positions?</h4>
            </div>
            <p className="mt-2 text-xs text-slate-600 dark:text-slate-300">
              This will immediately submit market exit orders for all {openPositions.length} open position(s).
            </p>
            <div className="mt-4 flex justify-end gap-2">
              <button
                onClick={() => setConfirmAll(false)}
                className="rounded border border-slate-300 px-3 py-1.5 text-xs text-slate-700 hover:bg-slate-100 dark:border-[#1E222D] dark:text-slate-200 dark:hover:bg-[#1E222D]"
              >
                Cancel
              </button>
              <button
                onClick={handleSquareOffAll}
                className="rounded bg-red-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-red-500"
              >
                Confirm Square-off ALL
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
