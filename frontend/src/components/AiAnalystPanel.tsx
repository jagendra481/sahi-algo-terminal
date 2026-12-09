import { useEffect, useState } from "react";
import {
  AlertTriangle,
  Bot,
  Camera,
  Clock,
  FileText,
  RefreshCw,
  Send,
  TrendingUp,
  X,
} from "lucide-react";
import { api, ApiError } from "../api/client";
import { useTerminalStore } from "../store/useTerminalStore";

export function AiAnalystPanel() {
  const {
    activeSymbol,
    activeTimeframe,
    aiSuggestions,
    upsertAiSuggestion,
    dismissAiSuggestionLocal,
    chartCaptureFn,
    refreshApprovalsAndStates,
    addToast,
  } = useTerminalStore();

  const [tab, setTab] = useState<"analysis" | "performance" | "audit">("analysis");
  const [includeImage, setIncludeImage] = useState(false);
  const [analyzing, setAnalyzing] = useState(false);
  const [sending, setSending] = useState(false);
  const [perf, setPerf] = useState<Awaited<ReturnType<typeof api.getAiPerformance>> | null>(null);
  const [auditLogs, setAuditLogs] = useState<Record<string, unknown>[]>([]);

  const current = aiSuggestions[activeSymbol.symbol] ?? null;

  useEffect(() => {
    api
      .getLatestAi(activeSymbol.symbol, activeSymbol.exchange_segment, activeTimeframe)
      .then((res) => {
        if (res.suggestion) upsertAiSuggestion(res.suggestion);
      })
      .catch(() => {});
  }, [activeSymbol.symbol, activeSymbol.exchange_segment, activeTimeframe, upsertAiSuggestion]);

  const loadPerfAndAudit = async () => {
    try {
      const [p, a] = await Promise.all([api.getAiPerformance(), api.getAiAuditLogs(25)]);
      setPerf(p);
      setAuditLogs(a.logs);
    } catch {
      // ignore
    }
  };

  useEffect(() => {
    if (tab !== "analysis") {
      loadPerfAndAudit();
    }
  }, [tab]);

  const handleAnalyze = async () => {
    setAnalyzing(true);
    try {
      const img = includeImage && chartCaptureFn ? chartCaptureFn() : null;
      const res = await api.analyzeAi({
        instrument_id: activeSymbol.instrument_id,
        symbol: activeSymbol.symbol,
        exchange_segment: activeSymbol.exchange_segment,
        timeframe: activeTimeframe,
        include_chart_image: includeImage,
        chart_image_base64: img,
        force_refresh: true,
      });
      upsertAiSuggestion(res);
      if (!res.available) {
        addToast({
          type: "warning",
          title: "AI Unavailable",
          message: res.detail || res.error || "Unable to reach AI provider.",
        });
      }
    } catch (err) {
      addToast({
        type: "error",
        title: "AI Analysis Error",
        message: err instanceof ApiError ? err.message : "Failed to analyze",
      });
    } finally {
      setAnalyzing(false);
    }
  };

  const handleSendToApproval = async () => {
    if (!current?.suggestion_id) return;
    setSending(true);
    try {
      const res = await api.sendAiToApproval(current.suggestion_id, 1);
      addToast({
        type: "success",
        title: "Sent to Trade Approval",
        message: `Created approval card ${res.approval.approval_id} (Risk Engine verified).`,
      });
      await refreshApprovalsAndStates();
    } catch (err) {
      addToast({
        type: "error",
        title: "Cannot Queue AI Trade",
        message: err instanceof ApiError ? err.message : "Rejected by sanity/risk checks",
      });
    } finally {
      setSending(false);
    }
  };

  const handleDismiss = async () => {
    if (!current) return;
    if (current.suggestion_id) {
      await api.dismissAi(current.suggestion_id).catch(() => {});
    }
    dismissAiSuggestionLocal(activeSymbol.symbol);
  };

  const actionable =
    Boolean(current?.available) &&
    (current?.action === "BUY" || current?.action === "SELL") &&
    Boolean(current?.sanity_passed);

  return (
    <div className="flex h-full flex-col rounded-md border border-slate-200 bg-white dark:border-[#1E222D] dark:bg-[#131722]">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 px-3 py-2 dark:border-[#1E222D]">
        <div className="flex items-center gap-1.5">
          <Bot className="h-4 w-4 text-purple-500" />
          <span className="text-xs font-bold">AI Analyst</span>
          <span className="rounded bg-purple-500/15 px-1.5 py-0.5 text-[9px] font-bold text-purple-400">
            SUGGESTIONS ONLY
          </span>
        </div>

        <div className="flex items-center gap-1 text-[10px]">
          {(
            [
              { id: "analysis", label: "Setup" },
              { id: "performance", label: "Perf" },
              { id: "audit", label: "Audit" },
            ] as const
          ).map((t) => (
            <button
              key={t.id}
              type="button"
              onClick={() => setTab(t.id)}
              className={`rounded px-1.5 py-0.5 font-semibold ${
                tab === t.id
                  ? "bg-purple-600 text-white"
                  : "text-slate-500 hover:bg-slate-100 dark:text-slate-400 dark:hover:bg-[#1E222D]"
              }`}
            >
              {t.label}
            </button>
          ))}
        </div>
      </div>

      {tab === "analysis" && (
        <div className="flex flex-1 flex-col justify-between space-y-2.5 p-3 text-xs">
          <div className="space-y-2.5">
            {/* Trigger & Vision Toggle */}
            <div className="flex flex-wrap items-center justify-between gap-2">
              <label
                className="flex cursor-pointer items-center gap-1.5 text-[11px] text-slate-600 dark:text-slate-300"
                title="Optionally capture a screenshot of the current chart in addition to structured JSON"
              >
                <input
                  type="checkbox"
                  checked={includeImage}
                  onChange={(e) => setIncludeImage(e.target.checked)}
                />
                <Camera className="h-3 w-3 text-slate-400" />
                Include chart image
              </label>
              <button
                type="button"
                disabled={analyzing}
                onClick={handleAnalyze}
                className="flex items-center gap-1 rounded bg-purple-600 px-2.5 py-1 text-[11px] font-bold text-white hover:bg-purple-500 disabled:opacity-50"
              >
                <RefreshCw className={`h-3 w-3 ${analyzing ? "animate-spin" : ""}`} />
                {analyzing ? "Analyzing..." : "Analyze now"}
              </button>
            </div>

            {!current ? (
              <div className="rounded border border-slate-200 bg-slate-50 p-3 text-[11px] text-slate-500 dark:border-[#1E222D] dark:bg-[#0B0E14]">
                Click <strong>Analyze now</strong> for {activeSymbol.symbol} ({activeTimeframe}) to evaluate structured OHLCV, EMA/RSI/VWAP/ADX/ATR, PDH/PDL, ORB, S/R, and market regime via AI Analyst.
              </div>
            ) : !current.available ? (
              <div className="space-y-1.5 rounded border border-amber-500/40 bg-amber-500/10 p-2.5 text-[11px] text-amber-600 dark:text-amber-300">
                <div className="flex items-center justify-between gap-1.5 font-bold">
                  <span className="flex items-center gap-1.5">
                    <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
                    {current.error || "AI unavailable"}
                    {current.status ? ` (${current.status})` : ""}
                  </span>
                  {current.model && <span className="font-mono text-[10px] opacity-80">{current.model}</span>}
                </div>
                {current.detail && <div className="opacity-95 break-words">{current.detail}</div>}
                {current.error_detail?.error && (
                  <details className="pt-0.5">
                    <summary className="cursor-pointer text-[10px] font-semibold">
                      Provider error &amp; sanitized request details
                    </summary>
                    <pre className="mt-1 max-h-40 overflow-auto rounded bg-black/25 p-1.5 font-mono text-[9px] whitespace-pre-wrap">
                      {JSON.stringify(current.error_detail, null, 2)}
                    </pre>
                  </details>
                )}
              </div>
            ) : (
              <div className="space-y-2">
                {/* Action, Confidence & Freshness */}
                <div className="flex items-center justify-between">
                  <span
                    className={`rounded px-2 py-0.5 text-xs font-bold ${
                      current.action === "BUY"
                        ? "bg-emerald-500/20 text-emerald-500"
                        : current.action === "SELL"
                        ? "bg-red-500/20 text-red-500"
                        : current.action === "EXIT"
                        ? "bg-orange-500/20 text-orange-400"
                        : "bg-slate-500/20 text-slate-400"
                    }`}
                  >
                    {current.action} · {current.confidence ?? 0}% Conf
                  </span>
                  <span className="flex items-center gap-1 font-mono text-[10px] text-slate-500">
                    <Clock className="h-3 w-3" />
                    {current.created_at ? new Date(current.created_at).toLocaleTimeString() : "now"}
                    {current.tick_age_seconds != null && ` (${current.tick_age_seconds}s tick)`}
                  </span>
                </div>

                {/* Levels Grid (synced with dashed lines on chart) */}
                <div className="grid grid-cols-2 gap-1.5 rounded border border-slate-200 bg-slate-50 p-2 font-mono text-[11px] dark:border-[#1E222D] dark:bg-[#0B0E14]">
                  <div>
                    <div className="text-[9px] uppercase text-slate-500">Entry Zone</div>
                    <div className="font-bold">
                      ₹{Number(current.entry_low || current.entry_price || 0).toFixed(2)} – ₹
                      {Number(current.entry_high || current.entry_price || 0).toFixed(2)}
                    </div>
                  </div>
                  <div>
                    <div className="text-[9px] uppercase text-slate-500">Stop-Loss</div>
                    <div className="font-bold text-red-500">
                      ₹{Number(current.stop_loss || 0).toFixed(2)}
                    </div>
                  </div>
                  <div>
                    <div className="text-[9px] uppercase text-slate-500">Target(s)</div>
                    <div className="font-bold text-emerald-500">
                      {(current.targets || []).length > 0
                        ? (current.targets || []).map((t) => `₹${Number(t).toFixed(2)}`).join(", ")
                        : "—"}
                    </div>
                  </div>
                  <div>
                    <div className="text-[9px] uppercase text-slate-500">Risk : Reward</div>
                    <div className="font-bold">
                      {current.risk_reward ? `1 : ${Number(current.risk_reward).toFixed(2)}` : "—"}
                    </div>
                  </div>
                </div>

                {/* Sanity Check Gate */}
                {!current.sanity_passed && (
                  <div className="rounded border border-red-500/40 bg-red-500/10 p-2 text-[11px] text-red-400">
                    <strong>Sanity Check Flagged:</strong> {(current.sanity_flags || []).join("; ")}
                  </div>
                )}

                {/* Key Reasons & Invalidation */}
                <div className="space-y-1 rounded border border-slate-200 bg-slate-50 p-2 text-[11px] dark:border-[#1E222D] dark:bg-[#0B0E14]">
                  <div className="font-semibold text-slate-700 dark:text-slate-200">
                    Regime: <span className="font-normal">{current.regime_comment}</span>
                  </div>
                  <ul className="list-disc space-y-0.5 pl-4 text-slate-600 dark:text-slate-300">
                    {(current.key_reasons || []).map((r, i) => (
                      <li key={i}>{r}</li>
                    ))}
                  </ul>
                  <div className="border-t border-slate-200 pt-1 text-[10px] text-amber-500 dark:border-[#1E222D]">
                    Invalidation: {current.invalidation}
                  </div>
                </div>
              </div>
            )}
          </div>

          {current?.available && (
            <div className="flex items-center gap-2 pt-1">
              <button
                type="button"
                disabled={!actionable || sending}
                onClick={handleSendToApproval}
                className="flex flex-1 items-center justify-center gap-1 rounded bg-emerald-600 py-1.5 text-[11px] font-bold text-white hover:bg-emerald-500 disabled:opacity-40"
                title="Queues a standard Approve-Each-Trade card after Risk Engine verification (never auto-executes)"
              >
                <Send className="h-3 w-3" />
                {sending ? "Sending..." : "Send to approval"}
              </button>
              <button
                type="button"
                onClick={handleDismiss}
                className="flex items-center gap-1 rounded border border-slate-300 px-2.5 py-1.5 text-[11px] font-semibold hover:bg-slate-100 dark:border-[#1E222D] dark:hover:bg-[#1E222D]"
              >
                <X className="h-3 w-3" />
                Dismiss
              </button>
            </div>
          )}
        </div>
      )}

      {tab === "performance" && (
        <div className="flex-1 space-y-2 overflow-y-auto p-3 text-[11px]">
          <div className="flex items-center justify-between">
            <span className="flex items-center gap-1 font-bold text-slate-700 dark:text-slate-200">
              <TrendingUp className="h-3.5 w-3.5 text-emerald-500" />
              AI Outcome Tracker (R-Multiples)
            </span>
            <button onClick={loadPerfAndAudit} className="text-[10px] text-blue-500 hover:underline">
              Refresh
            </button>
          </div>
          {perf && (
            <>
              <div className="grid grid-cols-3 gap-1.5 font-mono">
                <div className="rounded border border-slate-200 bg-slate-50 p-2 dark:border-[#1E222D] dark:bg-[#0B0E14]">
                  <div className="text-[9px] text-slate-500">Win Rate</div>
                  <div className="font-bold text-emerald-500">{perf.overall.win_rate_pct}%</div>
                </div>
                <div className="rounded border border-slate-200 bg-slate-50 p-2 dark:border-[#1E222D] dark:bg-[#0B0E14]">
                  <div className="text-[9px] text-slate-500">Avg R</div>
                  <div className="font-bold">{perf.overall.avg_r}R</div>
                </div>
                <div className="rounded border border-slate-200 bg-slate-50 p-2 dark:border-[#1E222D] dark:bg-[#0B0E14]">
                  <div className="text-[9px] text-slate-500">Evaluated</div>
                  <div className="font-bold">
                    {perf.overall.evaluated}/{perf.overall.total}
                  </div>
                </div>
              </div>

              <div className="rounded border border-slate-200 bg-slate-50 p-2 dark:border-[#1E222D] dark:bg-[#0B0E14]">
                <div className="mb-1 text-[10px] font-bold uppercase text-slate-500">
                  Strategy Alone vs AI Filtered
                </div>
                <div className="flex justify-between font-mono">
                  <span>
                    Alone: Win {perf.strategy_comparison.strategy_alone.win_rate_pct}% (
                    {perf.strategy_comparison.strategy_alone.avg_r}R)
                  </span>
                  <span className="text-purple-400">
                    AI Filtered: Win {perf.strategy_comparison.strategy_filtered_by_ai.win_rate_pct}% (
                    {perf.strategy_comparison.strategy_filtered_by_ai.avg_r}R)
                  </span>
                </div>
              </div>

              {Object.keys(perf.by_timeframe).length > 0 && (
                <div className="space-y-1">
                  <div className="text-[10px] font-bold uppercase text-slate-500">By Timeframe</div>
                  {Object.entries(perf.by_timeframe).map(([tf, stats]) => (
                    <div key={tf} className="flex justify-between font-mono text-[10px]">
                      <span>{tf}</span>
                      <span>
                        Win {stats.win_rate_pct}% · Avg {stats.avg_r}R ({stats.total})
                      </span>
                    </div>
                  ))}
                </div>
              )}

              {Object.keys(perf.by_strategy).length > 0 && (
                <div className="space-y-1">
                  <div className="text-[10px] font-bold uppercase text-slate-500">By Strategy</div>
                  {Object.entries(perf.by_strategy).map(([name, stats]) => (
                    <div key={name} className="flex justify-between font-mono text-[10px]">
                      <span className="truncate max-w-[140px]">{name}</span>
                      <span>
                        Win {stats.win_rate_pct}% · Avg {stats.avg_r}R ({stats.total})
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </>
          )}
        </div>
      )}

      {tab === "audit" && (
        <div className="flex-1 space-y-1.5 overflow-y-auto p-3 text-[10px] font-mono">
          <div className="flex items-center justify-between font-sans text-[11px]">
            <span className="flex items-center gap-1 font-bold">
              <FileText className="h-3.5 w-3.5 text-blue-500" />
              Prompt &amp; Cost Audit Log
            </span>
            <button onClick={loadPerfAndAudit} className="text-[10px] text-blue-500 hover:underline">
              Refresh
            </button>
          </div>
          {auditLogs.length === 0 ? (
            <div className="text-slate-500">No AI API calls recorded yet.</div>
          ) : (
            auditLogs.slice(0, 15).map((log, i) => (
              <div
                key={i}
                className="rounded border border-slate-200 bg-slate-50 p-1.5 dark:border-[#1E222D] dark:bg-[#0B0E14]"
              >
                <div className="flex justify-between font-bold">
                  <span>
                    {String(log.symbol)} ({String(log.trigger_type)} · {String(log.model)})
                  </span>
                  <span className={log.status === "OK" ? "text-emerald-500" : "text-amber-500"}>
                    {String(log.status)} · ${Number(log.cost_usd || 0).toFixed(4)} ·{" "}
                    {Number(log.latency_ms || 0).toFixed(0)}ms
                  </span>
                </div>
                {Boolean(log.error_message) && (
                  <div className="mt-0.5 break-words text-amber-500">{String(log.error_message)}</div>
                )}
                {log.status !== "OK" && Boolean(log.response_preview) && (
                  <details className="mt-1">
                    <summary className="cursor-pointer text-[9px] text-slate-400">
                      Response body / sanitized request
                    </summary>
                    <pre className="mt-1 max-h-36 overflow-auto rounded bg-black/25 p-1 text-[9px] whitespace-pre-wrap text-slate-300">
                      {String(log.response_preview)}
                      {log.prompt_preview ? `\n\n--- Sanitized Request ---\n${String(log.prompt_preview)}` : ""}
                    </pre>
                  </details>
                )}
              </div>
            ))
          )}
        </div>
      )}
    </div>
  );
}
