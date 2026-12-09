import { Activity, Ban, CheckCircle2, Clock } from "lucide-react";
import { useTerminalStore } from "../store/useTerminalStore";

export function StrategySignalsPanel() {
  const { strategyStates, recentSignals, pendingApprovals, executionConfig, setActiveTab } =
    useTerminalStore();

  const pendingCount = pendingApprovals.filter((a) => a.status === "PENDING").length;

  return (
    <div className="rounded-md border border-slate-200 bg-white p-3 text-xs dark:border-[#1E222D] dark:bg-[#131722]">
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Activity className="h-4 w-4 text-blue-500" />
          <h3 className="font-bold uppercase tracking-wider text-slate-700 dark:text-slate-200">
            Strategy Decisions, NO TRADE State &amp; Signals
          </h3>
          <span className="rounded bg-blue-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-blue-500">
            Exec: {executionConfig.placement_mode}
          </span>
          {pendingCount > 0 && (
            <span className="rounded bg-amber-500/20 px-1.5 py-0.5 text-[10px] font-bold text-amber-500">
              {pendingCount} Pending Approval
            </span>
          )}
        </div>
        <button
          type="button"
          onClick={() => setActiveTab("strategies")}
          className="text-[11px] font-semibold text-blue-500 hover:underline"
        >
          Manage Strategies →
        </button>
      </div>

      {/* Per-Strategy Current Decision + Market Regime + Filter Blocks */}
      {strategyStates.length === 0 ? (
        <div className="rounded border border-slate-200 bg-slate-50 px-3 py-2 text-[11px] text-slate-500 dark:border-[#1E222D] dark:bg-[#0B0E14]">
          No running strategies right now. Start a strategy to view live BUY / SELL / NO TRADE regime decisions.
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-2 md:grid-cols-2">
          {strategyStates.map((st) => {
            const isNoTrade = st.decision === "NO_TRADE";
            const isBuy = st.decision === "BUY";
            const isSell = st.decision === "SELL";
            const blockEntries = Object.entries(st.filter_block_counts || {});

            return (
              <div
                key={st.strategy_id}
                className="rounded border border-slate-200 bg-slate-50 p-2.5 dark:border-[#1E222D] dark:bg-[#0B0E14]"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-bold text-slate-900 dark:text-slate-100">
                    {st.strategy_name}
                  </span>
                  <div className="flex items-center gap-1.5">
                    <span className="rounded bg-slate-200 px-1.5 py-0.5 font-mono text-[10px] text-slate-700 dark:bg-[#1E222D] dark:text-slate-300">
                      {st.regime} · ADX {st.adx.toFixed(0)} · ATR {st.atr_pct.toFixed(2)}%
                    </span>
                    <span
                      className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] font-bold ${
                        isNoTrade
                          ? "bg-amber-500/20 text-amber-600 dark:text-amber-400"
                          : isBuy
                          ? "bg-emerald-500/20 text-emerald-500"
                          : isSell
                          ? "bg-red-500/20 text-red-500"
                          : "bg-slate-500/20 text-slate-400"
                      }`}
                    >
                      {isNoTrade ? (
                        <Ban className="h-3 w-3" />
                      ) : isBuy || isSell ? (
                        <CheckCircle2 className="h-3 w-3" />
                      ) : (
                        <Clock className="h-3 w-3" />
                      )}
                      {st.decision}
                    </span>
                  </div>
                </div>
                <div className="mt-1 text-[11px] text-slate-600 dark:text-slate-300">
                  {st.state_reason || "Evaluating market candles..."}
                </div>
                {blockEntries.length > 0 && (
                  <div className="mt-1.5 flex flex-wrap gap-1.5">
                    {blockEntries.map(([fk, cnt]) => (
                      <span
                        key={fk}
                        className="rounded border border-amber-500/30 bg-amber-500/10 px-1.5 py-0.5 font-mono text-[10px] text-amber-600 dark:text-amber-300"
                      >
                        {fk}: {cnt} blocked
                      </span>
                    ))}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}

      {/* Recent Signals Trail */}
      {recentSignals.length > 0 && (
        <div className="mt-2.5 max-h-36 overflow-auto rounded border border-slate-200 dark:border-[#1E222D]">
          <table className="w-full text-left font-mono text-[11px]">
            <thead className="border-b border-slate-200 bg-slate-50 text-[10px] uppercase text-slate-500 dark:border-[#1E222D] dark:bg-[#0B0E14]">
              <tr>
                <th className="px-2 py-1">Symbol</th>
                <th>Decision</th>
                <th className="text-right">Qty</th>
                <th className="text-right">Price</th>
                <th>Status</th>
                <th className="px-2">Reason</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200 dark:divide-[#1E222D]">
              {recentSignals.slice(0, 12).map((s) => (
                <tr key={s.signal_id}>
                  <td className="px-2 py-1 font-semibold">{s.symbol}</td>
                  <td
                    className={
                      s.status === "NO_TRADE"
                        ? "text-amber-500 font-bold"
                        : s.txn_type === "B"
                        ? "text-emerald-500 font-bold"
                        : "text-red-500 font-bold"
                    }
                  >
                    {s.status === "NO_TRADE" ? "NO TRADE" : s.txn_type}
                  </td>
                  <td className="text-right">{s.qty}</td>
                  <td className="text-right">₹{Number(s.price).toFixed(2)}</td>
                  <td>
                    <span className="rounded bg-slate-500/15 px-1.5 py-0.5 text-[10px]">
                      {s.status}
                    </span>
                  </td>
                  <td className="px-2 text-slate-600 dark:text-slate-400">{s.reason}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
