import { useEffect, useState } from "react";
import { AlertTriangle, FlaskConical, Play, SlidersHorizontal } from "lucide-react";
import { api, ApiError } from "../api/client";
import { useTerminalStore } from "../store/useTerminalStore";
import type { StrategyRecord, Timeframe } from "../types/trading";

export function BacktestPage() {
  const { activeSymbol, addToast } = useTerminalStore();

  const [strategies, setStrategies] = useState<StrategyRecord[]>([]);
  const [strategyId, setStrategyId] = useState<number | "">("");
  const [timeframe, setTimeframe] = useState<Timeframe>("5m");
  const [days, setDays] = useState(30);
  const [capital, setCapital] = useState(500000);
  const [slippageBps, setSlippageBps] = useState(2);
  const [gridJson, setGridJson] = useState('{"period": [7, 10, 14], "multiplier": [2.0, 3.0]}');

  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<{
    metrics: Record<string, unknown>;
    trades: Record<string, unknown>[];
    equity_curve: { timestamp: number; equity: number; drawdown_pct: number }[];
    comparison?: {
      enabled: boolean;
      with_filters: Record<string, unknown>;
      without_filters: Record<string, unknown>;
      filter_block_counts: Record<string, number>;
      bars_blocked: number;
      trades_blocked_by_filter: number;
      net_return_diff_pct: number;
      sharpe_diff: number;
      drawdown_diff_pct: number;
    };
  } | null>(null);

  const [optResult, setOptResult] = useState<{
    evaluated: number;
    metric: string;
    results: Record<string, unknown>[];
    overfitting_warnings: string[];
  } | null>(null);
  const [limitationBanner, setLimitationBanner] = useState<string | null>(null);

  useEffect(() => {
    api
      .getStrategies()
      .then((res) => {
        setStrategies(res.strategies);
        if (res.strategies.length > 0) setStrategyId(res.strategies[0].id);
      })
      .catch(() => {});
  }, []);

  const handleRun = async () => {
    setRunning(true);
    setOptResult(null);
    setLimitationBanner(null);
    try {
      const res = await api.runBacktest({
        strategy_id: strategyId || undefined,
        instrument_id: activeSymbol.instrument_id,
        symbol: activeSymbol.symbol,
        exchange_segment: activeSymbol.exchange_segment,
        timeframe,
        days,
        initial_capital: capital,
        slippage_bps: slippageBps,
      });
      setResult(res);
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : "Backtest failed";
      if (err instanceof ApiError && err.code === "HISTORICAL_OPTION_DATA_UNAVAILABLE") {
        setLimitationBanner(msg);
      }
      addToast({ type: "error", title: "Backtest Error", message: msg });
    } finally {
      setRunning(false);
    }
  };

  const handleOptimize = async () => {
    setRunning(true);
    try {
      const res = await api.optimizeBacktest({
        strategy_id: strategyId || undefined,
        instrument_id: activeSymbol.instrument_id,
        symbol: activeSymbol.symbol,
        exchange_segment: activeSymbol.exchange_segment,
        timeframe,
        days,
        initial_capital: capital,
        slippage_bps: slippageBps,
        param_grid: JSON.parse(gridJson),
      });
      setOptResult(res);
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : err instanceof Error ? err.message : "Optimization failed";
      addToast({ type: "error", title: "Optimizer Error", message: msg });
    } finally {
      setRunning(false);
    }
  };

  const m = result?.metrics ?? {};

  const renderEquitySvg = () => {
    const curve = result?.equity_curve ?? [];
    if (curve.length < 2) return null;
    const minEq = Math.min(...curve.map((c) => c.equity));
    const maxEq = Math.max(...curve.map((c) => c.equity));
    const span = Math.max(1, maxEq - minEq);
    const pts = curve
      .map((c, idx) => {
        const x = (idx / (curve.length - 1)) * 600;
        const y = 140 - ((c.equity - minEq) / span) * 120;
        return `${x.toFixed(1)},${y.toFixed(1)}`;
      })
      .join(" ");
    return (
      <svg viewBox="0 0 600 150" className="h-40 w-full rounded border border-slate-200 bg-slate-50 p-2 dark:border-transparent dark:bg-[#0B0E14]">
        <polyline fill="none" stroke="#10B981" strokeWidth="2" points={pts} />
      </svg>
    );
  };

  const monthly = (m.monthly_returns as { year: number; month: number; return_pct: number }[] | undefined) ?? [];

  return (
    <div className="space-y-3 text-xs">
      <div className="flex flex-wrap items-end gap-2 rounded-md border border-slate-200 bg-white p-3 dark:border-[#1E222D] dark:bg-[#131722]">
        <div>
          <label className="mb-1 block text-[11px] text-slate-400">Strategy</label>
          <select
            value={strategyId}
            onChange={(e) => setStrategyId(e.target.value ? Number(e.target.value) : "")}
            className="rounded border border-slate-300 bg-slate-50 px-2.5 py-1.5 dark:border-[#1E222D] dark:bg-[#0B0E14]"
          >
            {strategies.length === 0 ? (
              <option value="">Create a strategy first</option>
            ) : (
              strategies.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name} ({s.kind})
                </option>
              ))
            )}
          </select>
        </div>
        <div>
          <label className="mb-1 block text-[11px] text-slate-600 dark:text-slate-400">Symbol</label>
          <div className="rounded border border-slate-300 bg-slate-50 px-3 py-1.5 font-semibold text-slate-900 dark:border-[#1E222D] dark:bg-[#0B0E14] dark:text-slate-100">
            {activeSymbol.symbol}
          </div>
        </div>
        <div>
          <label className="mb-1 block text-[11px] text-slate-600 dark:text-slate-400">Timeframe</label>
          <select
            value={timeframe}
            onChange={(e) => setTimeframe(e.target.value as Timeframe)}
            className="rounded border border-slate-300 bg-slate-50 px-2 py-1.5 text-slate-900 dark:border-[#1E222D] dark:bg-[#0B0E14] dark:text-slate-100"
          >
            {["1m", "3m", "5m", "15m", "30m", "1h", "1d"].map((tf) => (
              <option key={tf} value={tf}>
                {tf}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label className="mb-1 block text-[11px] text-slate-600 dark:text-slate-400">Lookback Days</label>
          <input
            type="number"
            min={1}
            max={365}
            value={days}
            onChange={(e) => setDays(Number(e.target.value))}
            className="w-20 rounded border border-slate-300 bg-slate-50 px-2 py-1.5 font-mono text-slate-900 dark:border-[#1E222D] dark:bg-[#0B0E14] dark:text-slate-100"
          />
        </div>
        <div>
          <label className="mb-1 block text-[11px] text-slate-600 dark:text-slate-400">Capital (₹)</label>
          <input
            type="number"
            value={capital}
            onChange={(e) => setCapital(Number(e.target.value))}
            className="w-28 rounded border border-slate-300 bg-slate-50 px-2 py-1.5 font-mono text-slate-900 dark:border-[#1E222D] dark:bg-[#0B0E14] dark:text-slate-100"
          />
        </div>
        <div>
          <label className="mb-1 block text-[11px] text-slate-600 dark:text-slate-400">Slippage (bps)</label>
          <input
            type="number"
            value={slippageBps}
            onChange={(e) => setSlippageBps(Number(e.target.value))}
            className="w-20 rounded border border-slate-300 bg-slate-50 px-2 py-1.5 font-mono text-slate-900 dark:border-[#1E222D] dark:bg-[#0B0E14] dark:text-slate-100"
          />
        </div>
        <button
          onClick={handleRun}
          disabled={running || !strategyId}
          className="flex items-center gap-1.5 rounded bg-blue-600 px-3 py-1.5 font-semibold text-white hover:bg-blue-500 disabled:opacity-40"
        >
          <Play className="h-3.5 w-3.5" />
          Run Backtest
        </button>
      </div>

      {/* Grid Optimizer Controls */}
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-slate-200 bg-white p-3 dark:border-[#1E222D] dark:bg-[#131722]">
        <div className="flex flex-1 items-center gap-2">
          <SlidersHorizontal className="h-4 w-4 text-blue-400" />
          <span className="font-semibold">Grid Search Param Grid:</span>
          <input
            type="text"
            value={gridJson}
            onChange={(e) => setGridJson(e.target.value)}
            className="flex-1 rounded border border-slate-300 bg-slate-50 px-2.5 py-1 font-mono text-[11px] text-slate-900 dark:border-[#1E222D] dark:bg-[#0B0E14] dark:text-slate-100"
          />
        </div>
        <button
          onClick={handleOptimize}
          disabled={running || !strategyId}
          className="flex items-center gap-1 rounded border border-blue-500/40 bg-blue-500/15 px-3 py-1.5 font-semibold text-blue-600 hover:bg-blue-500/25 disabled:opacity-40 dark:text-blue-400"
        >
          <FlaskConical className="h-3.5 w-3.5" />
          Optimize Grid
        </button>
      </div>

      {(limitationBanner || activeSymbol.exchange_segment === "NFO" || activeSymbol.exchange_segment === "BFO") && (
        <div className="flex items-start gap-2 rounded-md border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-700 dark:text-amber-300">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
          <span>
            {limitationBanner ||
              "Note on Option Backtesting: Sahi API serves candles only for active (unexpired) contracts currently listed in the daily scrip master. Expired historical option chains/candles are not provided by Sahi API."}
          </span>
        </div>
      )}

      {optResult && (
        <div className="space-y-2 rounded-md border border-slate-200 bg-white p-3 dark:border-[#1E222D] dark:bg-[#131722]">
          {optResult.overfitting_warnings.map((w, i) => (
            <div key={i} className="flex items-center gap-2 rounded bg-amber-500/15 px-3 py-1.5 text-amber-600 dark:text-amber-400">
              <AlertTriangle className="h-4 w-4 shrink-0" />
              <span>{w}</span>
            </div>
          ))}
          <div className="overflow-x-auto">
            <table className="w-full text-left font-mono text-[11px]">
              <thead className="border-b border-slate-200 text-[10px] uppercase text-slate-500 dark:border-[#1E222D] dark:text-slate-400">
                <tr>
                  <th className="py-1.5">Params</th>
                  <th className="text-right">Sharpe</th>
                  <th className="text-right">Return %</th>
                  <th className="text-right">Max DD %</th>
                  <th className="text-right">Win Rate %</th>
                  <th className="text-right">Trades</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200 dark:divide-[#1E222D]">
                {optResult.results.slice(0, 15).map((r, i) => (
                  <tr key={i}>
                    <td className="py-1">{JSON.stringify(r.params)}</td>
                    <td className="text-right">{String(r.sharpe_ratio)}</td>
                    <td className="text-right">{String(r.total_return_pct)}%</td>
                    <td className="text-right text-red-600 dark:text-red-400">{String(r.max_drawdown_pct)}%</td>
                    <td className="text-right">{String(r.win_rate_pct)}%</td>
                    <td className="text-right">{String(r.total_trades)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {result && (
        <div className="space-y-3">
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 xl:grid-cols-6">
            {[
              ["Total Return", `${m.total_return_pct}%`],
              ["Net P&L", `₹${Number(m.net_pnl ?? 0).toLocaleString()}`],
              ["CAGR", `${m.cagr_pct}%`],
              ["Win Rate", `${m.win_rate_pct}%`],
              ["Profit Factor", String(m.profit_factor)],
              ["Expectancy", `₹${m.expectancy}`],
              ["Max Drawdown", `${m.max_drawdown_pct}%`],
              ["Sharpe Ratio", String(m.sharpe_ratio)],
              ["Sortino Ratio", String(m.sortino_ratio)],
              ["Avg Win", `₹${m.avg_win}`],
              ["Avg Loss", `₹${m.avg_loss}`],
              ["Total Trades", String(m.total_trades)],
            ].map(([label, val]) => (
              <div key={label} className="rounded border border-slate-200 bg-white p-2.5 dark:border-[#1E222D] dark:bg-[#131722]">
                <div className="text-[10px] uppercase text-slate-500 dark:text-slate-400">{label}</div>
                <div className="mt-1 font-mono text-sm font-bold">{val}</div>
              </div>
            ))}
          </div>

          {result.comparison && (
            <div className="rounded border border-blue-500/30 bg-white p-3 dark:bg-[#131722]">
              <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                <h4 className="text-[11px] font-bold uppercase text-blue-500">
                  Regime &amp; NO_TRADE Filter Impact (With Filters vs Without Filters)
                </h4>
                <span className="font-mono text-[11px] text-slate-500">
                  Blocked {result.comparison.trades_blocked_by_filter} trades ({result.comparison.bars_blocked} bars)
                </span>
              </div>
              <div className="grid grid-cols-1 gap-2 md:grid-cols-3 font-mono text-[11px]">
                <div className="rounded border border-slate-200 bg-slate-50 p-2 dark:border-[#1E222D] dark:bg-[#0B0E14]">
                  <div className="text-[10px] uppercase text-slate-500">With Filters</div>
                  <div>Return: <strong>{String(result.comparison.with_filters.total_return_pct)}%</strong></div>
                  <div>Sharpe: <strong>{String(result.comparison.with_filters.sharpe_ratio)}</strong> · DD: {String(result.comparison.with_filters.max_drawdown_pct)}%</div>
                  <div>Trades: {String(result.comparison.with_filters.total_trades)} · Win: {String(result.comparison.with_filters.win_rate_pct)}%</div>
                </div>
                <div className="rounded border border-slate-200 bg-slate-50 p-2 dark:border-[#1E222D] dark:bg-[#0B0E14]">
                  <div className="text-[10px] uppercase text-slate-500">Without Filters (Raw Baseline)</div>
                  <div>Return: <strong>{String(result.comparison.without_filters.total_return_pct)}%</strong></div>
                  <div>Sharpe: <strong>{String(result.comparison.without_filters.sharpe_ratio)}</strong> · DD: {String(result.comparison.without_filters.max_drawdown_pct)}%</div>
                  <div>Trades: {String(result.comparison.without_filters.total_trades)} · Win: {String(result.comparison.without_filters.win_rate_pct)}%</div>
                </div>
                <div className="rounded border border-slate-200 bg-slate-50 p-2 dark:border-[#1E222D] dark:bg-[#0B0E14]">
                  <div className="text-[10px] uppercase text-slate-500">Delta (Filter Benefit)</div>
                  <div className={result.comparison.net_return_diff_pct >= 0 ? "text-emerald-500 font-bold" : "text-amber-500 font-bold"}>
                    Return Diff: {result.comparison.net_return_diff_pct >= 0 ? "+" : ""}{result.comparison.net_return_diff_pct}%
                  </div>
                  <div>Sharpe Diff: {result.comparison.sharpe_diff >= 0 ? "+" : ""}{result.comparison.sharpe_diff}</div>
                  <div>DD Diff: {result.comparison.drawdown_diff_pct >= 0 ? "+" : ""}{result.comparison.drawdown_diff_pct}%</div>
                </div>
              </div>
            </div>
          )}

          <div className="grid grid-cols-1 gap-3 lg:grid-cols-12">
            <div className="rounded border border-slate-200 bg-white p-3 dark:border-[#1E222D] dark:bg-[#131722] lg:col-span-8">
              <h4 className="mb-2 text-[11px] font-semibold uppercase text-slate-600 dark:text-slate-400">Equity Curve</h4>
              {renderEquitySvg()}
            </div>
            <div className="rounded border border-slate-200 bg-white p-3 dark:border-[#1E222D] dark:bg-[#131722] lg:col-span-4">
              <h4 className="mb-2 text-[11px] font-semibold uppercase text-slate-600 dark:text-slate-400">Monthly Returns Heatmap</h4>
              <div className="grid grid-cols-3 gap-1.5">
                {monthly.map((mr) => (
                  <div
                    key={`${mr.year}-${mr.month}`}
                    className={`rounded p-2 text-center font-mono text-[11px] ${
                      mr.return_pct >= 0
                        ? "bg-emerald-500/20 text-emerald-700 dark:text-emerald-400"
                        : "bg-red-500/20 text-red-700 dark:text-red-400"
                    }`}
                  >
                    <div>
                      {mr.year}-{String(mr.month).padStart(2, "0")}
                    </div>
                    <div className="font-bold">{mr.return_pct}%</div>
                  </div>
                ))}
              </div>
            </div>
          </div>

          <div className="max-h-64 overflow-auto rounded border border-slate-200 bg-white p-3 dark:border-[#1E222D] dark:bg-[#131722]">
            <h4 className="mb-2 text-[11px] font-semibold uppercase text-slate-600 dark:text-slate-400">
              Simulated Trade List ({result.trades.length})
            </h4>
            <table className="w-full text-left font-mono text-[11px]">
              <thead className="border-b border-slate-200 text-[10px] uppercase text-slate-500 dark:border-[#1E222D] dark:text-slate-400">
                <tr>
                  <th className="py-1">Side</th>
                  <th className="text-right">Qty</th>
                  <th className="text-right">Entry</th>
                  <th className="text-right">Exit</th>
                  <th className="text-right">Charges</th>
                  <th className="text-right">Net P&L</th>
                  <th>Reason</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200 dark:divide-[#1E222D]">
                {result.trades.map((t, idx) => (
                  <tr key={idx}>
                    <td className="py-1">{String(t.side)}</td>
                    <td className="text-right">{String(t.qty)}</td>
                    <td className="text-right">{Number(t.entry_price).toFixed(2)}</td>
                    <td className="text-right">{Number(t.exit_price).toFixed(2)}</td>
                    <td className="text-right text-slate-500 dark:text-slate-400">{Number(t.charges).toFixed(2)}</td>
                    <td
                      className={`text-right font-bold ${
                        Number(t.net_pnl) >= 0 ? "text-emerald-600 dark:text-emerald-400" : "text-red-600 dark:text-red-400"
                      }`}
                    >
                      {Number(t.net_pnl).toFixed(2)}
                    </td>
                    <td className="text-slate-600 dark:text-slate-400">{String(t.reason)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}
