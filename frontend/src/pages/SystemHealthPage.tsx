import { useCallback, useEffect, useState } from "react";
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  Lock,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Unlock,
  Wifi,
  XCircle,
} from "lucide-react";
import { api, ApiError } from "../api/client";
import { useTerminalStore } from "../store/useTerminalStore";

type HealthPayload = Awaited<ReturnType<typeof api.getSystemHealth>>;

function formatDuration(secs: number | null | undefined): string {
  if (secs == null) return "—";
  const h = Math.floor(secs / 3600);
  const m = Math.floor((secs % 3600) / 60);
  const s = secs % 60;
  return `${h}h ${String(m).padStart(2, "0")}m ${String(s).padStart(2, "0")}s`;
}

export function SystemHealthPage() {
  const { setFeed, setActiveTab, refreshAll, addToast, pipelineStats } = useTerminalStore();
  const [data, setData] = useState<HealthPayload | null>(null);
  const [loading, setLoading] = useState(true);
  const [reconnecting, setReconnecting] = useState(false);
  const [verifyingAction, setVerifyingAction] = useState<string | null>(null);
  const [unlockPhrase, setUnlockPhrase] = useState("");
  const [unlocking, setUnlocking] = useState(false);
  const [testingSl, setTestingSl] = useState(false);
  const [slTestResult, setSlTestResult] = useState<Record<string, unknown>[] | null>(null);

  const loadHealth = useCallback(async () => {
    try {
      const res = await api.getSystemHealth();
      setData(res);
      if (res.market_feed) {
        setFeed(res.market_feed);
      }
    } catch {
      // ignore transient errors while polling
    } finally {
      setLoading(false);
    }
  }, [setFeed]);

  useEffect(() => {
    loadHealth();
    const timer = window.setInterval(loadHealth, 3000);
    return () => clearInterval(timer);
  }, [loadHealth]);

  const handleReconnectFeed = async () => {
    setReconnecting(true);
    try {
      const res = await api.reconnectFeed();
      addToast({
        type: res.ok ? "success" : "warning",
        title: res.ok ? "Market Feed Reconnected" : "Feed Reconnect Attempted",
        message: res.feed?.status_reason,
      });
      await loadHealth();
    } catch (err) {
      addToast({
        type: "error",
        title: "Reconnect Failed",
        message: err instanceof ApiError ? err.message : "Failed to reconnect feed",
      });
    } finally {
      setReconnecting(false);
    }
  };

  const handleVerifyChecklist = async (
    action: "static_ip" | "kill_switch" | "reconciliation" | "one_lot_plan"
  ) => {
    setVerifyingAction(action);
    try {
      await api.verifyChecklistItem(action);
      addToast({ type: "success", title: `Verified: ${action.replace("_", " ")}` });
      await loadHealth();
      await refreshAll();
    } catch (err) {
      addToast({
        type: "error",
        title: "Checklist Verification Failed",
        message: err instanceof ApiError ? err.message : "Check failed",
      });
    } finally {
      setVerifyingAction(null);
    }
  };

  const handleUnlockLive = async () => {
    setUnlocking(true);
    try {
      await api.unlockLiveMode(unlockPhrase);
      setUnlockPhrase("");
      addToast({
        type: "warning",
        title: "LIVE Mode Gate Unlocked",
        message: "You can now switch to LIVE trading cleanly when ready.",
      });
      await Promise.all([loadHealth(), refreshAll()]);
    } catch (err) {
      addToast({
        type: "error",
        title: "LIVE Unlock Blocked",
        message: err instanceof ApiError ? err.message : "Unlock failed",
      });
    } finally {
      setUnlocking(false);
    }
  };

  const handleLockLive = async () => {
    try {
      await api.lockLiveMode();
      addToast({ type: "info", title: "LIVE Mode Locked", message: "Operating safely in PAPER mode." });
      await Promise.all([loadHealth(), refreshAll()]);
    } catch {
      // ignore
    }
  };

  const handleTestPaperLifecycle = async () => {
    setTestingSl(true);
    try {
      const res = await api.runPaperLifecycleTest();
      setSlTestResult(res.steps);
      addToast({
        type: "success",
        title: "PAPER SL / OCO Lifecycle Verified",
        message: "Partial fill -> SL resize -> Trailing SL modify -> Target OCO cancel passed.",
      });
      await refreshAll();
    } catch (err) {
      addToast({
        type: "error",
        title: "PAPER SL Test Failed",
        message: err instanceof ApiError ? err.message : "Test failed",
      });
    } finally {
      setTestingSl(false);
    }
  };

  const mf = data?.market_feed;
  const subCount = mf?.subscribed_count ?? 0;
  const subLimit = mf?.subscription_limit ?? 1000;
  const subPct = Math.min(100, Math.round((subCount / Math.max(1, subLimit)) * 100));
  const perInstEntries = Object.entries(mf?.per_instrument ?? {});

  return (
    <div className="space-y-3 text-xs">
      {/* Top Status Banner */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-slate-200 bg-white p-3.5 dark:border-[#1E222D] dark:bg-[#131722]">
        <div className="flex items-center gap-3">
          <div
            className={`flex items-center gap-2 rounded-md border px-3 py-1.5 font-bold ${
              data?.overall_status === "HEALTHY"
                ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-500"
                : data?.overall_status === "CRITICAL"
                ? "border-red-500/40 bg-red-500/15 text-red-500"
                : "border-amber-500/40 bg-amber-500/15 text-amber-500"
            }`}
          >
            <Activity className="h-4 w-4" />
            <span>SYSTEM: {loading ? "CHECKING..." : data?.overall_status ?? "UNKNOWN"}</span>
          </div>
          <div>
            <div className="flex flex-wrap items-center gap-2 font-semibold text-slate-900 dark:text-slate-100">
              <span>
                Mode:{" "}
                <span
                  className={
                    data?.mode.execution_mode === "LIVE" ? "text-red-500" : "text-emerald-500"
                  }
                >
                  {data?.mode.execution_mode ?? "PAPER"}
                </span>
              </span>
              <span>·</span>
              <span>
                LIVE Gate:{" "}
                <span className={data?.mode.live_unlocked ? "text-amber-500" : "text-blue-500"}>
                  {data?.mode.live_unlocked ? "UNLOCKED" : "LOCKED"}
                </span>
              </span>
              <span
                title={
                  data?.data_source
                    ? `${data.data_source.primary_stream}\n${data.data_source.history_snapshot}\n${data.data_source.chart_library}`
                    : "Sahi API Only"
                }
                className="cursor-help rounded border border-emerald-500/40 bg-emerald-500/10 px-2 py-0.5 text-[10px] font-bold text-emerald-500"
              >
                Data Source: {data?.data_source?.badge ?? "100% Sahi API (WS + REST)"}
              </span>
            </div>
            <div className="text-[11px] text-slate-500">
              Market: {data?.market?.phase ?? "—"} ({data?.market?.ist_time ?? "—"}) · Auto-refreshing every 3s
            </div>
          </div>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={handleReconnectFeed}
            disabled={reconnecting}
            className="flex items-center gap-1.5 rounded bg-blue-600 px-3 py-1.5 font-semibold text-white hover:bg-blue-500 disabled:opacity-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${reconnecting ? "animate-spin" : ""}`} />
            Reconnect Feed
          </button>
          <button
            type="button"
            onClick={() => loadHealth()}
            className="flex items-center gap-1 rounded border border-slate-300 px-3 py-1.5 hover:bg-slate-50 dark:border-[#1E222D] dark:hover:bg-[#1E222D]"
          >
            Refresh
          </button>
        </div>
      </div>

      {/* Primary Telemetry Grid */}
      <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-4">
        {/* REST Status & Token */}
        <div className="rounded-md border border-slate-200 bg-white p-3.5 dark:border-[#1E222D] dark:bg-[#131722]">
          <div className="flex items-center justify-between text-[11px] font-bold uppercase text-slate-500">
            <span>REST API & Token</span>
            <span
              className={`rounded px-1.5 py-0.5 text-[10px] ${
                data?.rest.authenticated
                  ? "bg-emerald-500/15 text-emerald-500"
                  : "bg-red-500/15 text-red-500"
              }`}
            >
              {data?.rest.authenticated ? "CONNECTED" : "DISCONNECTED"}
            </span>
          </div>
          <div className="mt-2.5 space-y-1.5 font-mono text-[11px]">
            <div className="flex justify-between">
              <span className="text-slate-500">Key / Type:</span>
              <span>{data?.rest.key_id ?? "—"} ({data?.rest.key_type ?? "REGULAR"})</span>
            </div>
            <div className="flex justify-between">
              <span className="text-slate-500">Token Expiry:</span>
              <span>{formatDuration(data?.rest.expires_in_seconds)}</span>
            </div>
            <div className="flex justify-between">
              <span className="text-slate-500">REST Latency:</span>
              <span>{data?.rest.latency_ms != null ? `${data.rest.latency_ms} ms` : "—"}</span>
            </div>
            <div className="flex justify-between">
              <span className="text-slate-500">Static IP Status:</span>
              <span className={data?.rest.static_ip_error ? "text-red-500" : "text-emerald-500"}>
                {data?.rest.static_ip_error ? "IP ERROR" : "OK"}
              </span>
            </div>
          </div>
        </div>

        {/* Market Feed State */}
        <div className="rounded-md border border-slate-200 bg-white p-3.5 dark:border-[#1E222D] dark:bg-[#131722]">
          <div className="flex items-center justify-between text-[11px] font-bold uppercase text-slate-500">
            <span>Market Data Feed</span>
            <span
              className={`rounded px-1.5 py-0.5 text-[10px] ${
                mf?.state === "CONNECTED" && !mf?.feed_stale
                  ? "bg-emerald-500/15 text-emerald-500"
                  : mf?.state === "DISCONNECTED"
                  ? "bg-red-500/15 text-red-500"
                  : "bg-amber-500/15 text-amber-500"
              }`}
            >
              {mf?.state ?? "UNKNOWN"}
            </span>
          </div>
          <div className="mt-2.5 space-y-1.5 font-mono text-[11px]">
            <div className="flex justify-between">
              <span className="text-slate-500">Last Tick Time:</span>
              <span>{mf?.last_tick_at ? new Date(mf.last_tick_at).toLocaleTimeString() : "never"}</span>
            </div>
            <div className="flex justify-between">
              <span className="text-slate-500">Tick Rate:</span>
              <span>{(mf?.tick_rate_per_sec ?? 0).toFixed(2)} ticks/sec</span>
            </div>
            <div className="flex justify-between">
              <span className="text-slate-500">Reconnects / Code:</span>
              <span>{mf?.reconnect_attempts ?? 0} / {mf?.last_close_code ?? "—"}</span>
            </div>
            <div className="truncate text-[10px] text-slate-400" title={mf?.status_reason ?? ""}>
              Reason: {mf?.status_reason ?? "—"}
            </div>
          </div>
        </div>

        {/* Order Feed & Subscriptions */}
        <div className="rounded-md border border-slate-200 bg-white p-3.5 dark:border-[#1E222D] dark:bg-[#131722]">
          <div className="flex items-center justify-between text-[11px] font-bold uppercase text-slate-500">
            <span>Order Feed & WS Subs</span>
            <span
              className={`rounded px-1.5 py-0.5 text-[10px] ${
                data?.order_feed.connected
                  ? "bg-emerald-500/15 text-emerald-500"
                  : "bg-slate-500/15 text-slate-400"
              }`}
            >
              ORD {data?.order_feed.connected ? "UP" : "DOWN"}
            </span>
          </div>
          <div className="mt-2.5 space-y-2 text-[11px]">
            <div>
              <div className="flex justify-between font-mono">
                <span className="text-slate-500">Active Subs vs Limit:</span>
                <span className="font-bold">{subCount} / {subLimit} ({subPct}%)</span>
              </div>
              <div className="mt-1 h-1.5 w-full overflow-hidden rounded-full bg-slate-200 dark:bg-[#0B0E14]">
                <div
                  className={`h-full ${subPct > 85 ? "bg-red-500" : subPct > 60 ? "bg-amber-500" : "bg-blue-500"}`}
                  style={{ width: `${subPct}%` }}
                />
              </div>
            </div>
            <div className="flex justify-between font-mono">
              <span className="text-slate-500">REST Fallback Poll:</span>
              <span>{mf?.rest_fallback_active ? "ACTIVE" : "Idle"}</span>
            </div>
            <div className="flex justify-between font-mono">
              <span className="text-slate-500">Scrip Master:</span>
              <span className={data?.instruments.is_stale ? "text-amber-500" : "text-emerald-500"}>
                {(data?.instruments.count ?? 0).toLocaleString()} ({data?.instruments.is_stale ? "STALE" : "Fresh"})
              </span>
            </div>
          </div>
        </div>

        {/* Execution Mode & Kill Switch */}
        <div className="rounded-md border border-slate-200 bg-white p-3.5 dark:border-[#1E222D] dark:bg-[#131722]">
          <div className="flex items-center justify-between text-[11px] font-bold uppercase text-slate-500">
            <span>Safety & Server Performance</span>
            <span
              className={`rounded px-1.5 py-0.5 text-[10px] ${
                data?.risk.kill_switch_active
                  ? "bg-red-500/20 text-red-500"
                  : "bg-emerald-500/15 text-emerald-500"
              }`}
            >
              {data?.risk.kill_switch_active ? "KILL ACTIVE" : "RISK ARMED"}
            </span>
          </div>
          <div className="mt-2.5 space-y-1.5 font-mono text-[11px]">
            <div className="flex justify-between">
              <span className="text-slate-500">CPU / RAM RSS:</span>
              <span>
                {data?.server_perf?.cpu_cores ?? "—"} cores /{" "}
                {data?.server_perf?.rss_mb != null ? `${data.server_perf.rss_mb} MB` : "—"}
              </span>
            </div>
            <div className="flex justify-between">
              <span className="text-slate-500">Loop Lag / Clients:</span>
              <span>
                {data?.server_perf?.event_loop_lag_ms ?? 0} ms /{" "}
                {data?.server_perf?.ws_connected_clients ?? 0} WS
              </span>
            </div>
            <div className="flex justify-between">
              <span className="text-slate-500">Queue Peak / Drops:</span>
              <span className={(data?.server_perf?.ws_dropped_frames ?? 0) > 0 ? "text-amber-500 font-bold" : ""}>
                {data?.server_perf?.ws_max_queue_size ?? 0} / {data?.server_perf?.ws_dropped_frames ?? 0}
              </span>
            </div>
            <div className="pt-0.5 flex items-center justify-between">
              <button
                type="button"
                onClick={() => setActiveTab("risk")}
                className="text-[10px] font-sans font-semibold text-blue-500 hover:underline"
              >
                Open Risk Controls →
              </button>
              <span className="text-[10px] text-slate-500">
                Errors: {data?.recent_errors.length ?? 0}
              </span>
            </div>
          </div>
        </div>
      </div>

      {/* End-to-End Live Chart Pipeline Debug Counters */}
      <div className="rounded-md border border-slate-200 bg-white p-3.5 dark:border-[#1E222D] dark:bg-[#131722]">
        <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
          <h3 className="flex items-center gap-1.5 text-[11px] font-bold uppercase tracking-wider text-slate-600 dark:text-slate-300">
            <Activity className="h-3.5 w-3.5 text-emerald-500" />
            Live Tick → Chart Debug Pipeline Counters
          </h3>
          <span className="text-[10px] text-slate-500">
            Last UI chart.update():{" "}
            {pipelineStats.lastChartUpdateAt
              ? new Date(pipelineStats.lastChartUpdateAt).toLocaleTimeString()
              : "none yet"}
          </span>
        </div>
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6 font-mono text-[11px]">
          <div className="rounded border border-slate-200 bg-slate-50 px-2.5 py-2 dark:border-[#1E222D] dark:bg-[#0B0E14]">
            <div className="text-[10px] text-slate-500">1. Sahi Ticks In</div>
            <div className="text-sm font-bold text-slate-900 dark:text-slate-100">
              {(data?.pipeline?.sahi_ticks_in ?? 0).toLocaleString()}
            </div>
          </div>
          <div className="rounded border border-slate-200 bg-slate-50 px-2.5 py-2 dark:border-[#1E222D] dark:bg-[#0B0E14]">
            <div className="text-[10px] text-slate-500">2. Server Cache</div>
            <div className="text-sm font-bold text-slate-900 dark:text-slate-100">
              {(data?.pipeline?.md_cache_updates ?? 0).toLocaleString()}
            </div>
          </div>
          <div className="rounded border border-slate-200 bg-slate-50 px-2.5 py-2 dark:border-[#1E222D] dark:bg-[#0B0E14]">
            <div className="text-[10px] text-slate-500">3. Candle Builder</div>
            <div className="text-sm font-bold text-slate-900 dark:text-slate-100">
              {(data?.pipeline?.candle_bar_updates ?? 0).toLocaleString()}
            </div>
          </div>
          <div className="rounded border border-slate-200 bg-slate-50 px-2.5 py-2 dark:border-[#1E222D] dark:bg-[#0B0E14]">
            <div className="text-[10px] text-slate-500">4. WS Batches Out</div>
            <div className="text-sm font-bold text-blue-500">
              {(data?.pipeline?.ws_batches_sent ?? 0).toLocaleString()}
            </div>
          </div>
          <div className="rounded border border-slate-200 bg-slate-50 px-2.5 py-2 dark:border-[#1E222D] dark:bg-[#0B0E14]">
            <div className="text-[10px] text-slate-500">5. Browser WS RX</div>
            <div className="text-sm font-bold text-emerald-500">
              {pipelineStats.wsTicksRx.toLocaleString()} / {pipelineStats.wsCandlesRx.toLocaleString()}c
            </div>
          </div>
          <div className="rounded border border-slate-200 bg-slate-50 px-2.5 py-2 dark:border-[#1E222D] dark:bg-[#0B0E14]">
            <div className="text-[10px] text-slate-500">6. chart.update()</div>
            <div className="text-sm font-bold text-emerald-500">
              {pipelineStats.chartSeriesUpdates.toLocaleString()}
            </div>
          </div>
        </div>
      </div>

      {/* Go-Live Checklist + Last 20 Errors */}
      <div className="grid grid-cols-1 gap-3 xl:grid-cols-12">
        {/* Go-Live Checklist */}
        <div className="space-y-3 rounded-md border border-slate-200 bg-white p-4 xl:col-span-7 dark:border-[#1E222D] dark:bg-[#131722]">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="flex items-center gap-2 font-bold uppercase tracking-wider text-slate-700 dark:text-slate-200">
              {data?.mode.live_unlocked ? (
                <Unlock className="h-4 w-4 text-amber-500" />
              ) : (
                <Lock className="h-4 w-4 text-blue-500" />
              )}
              Go-Live Safety Checklist (Derived from Code & Runtime)
            </h3>
            {data?.mode.live_unlocked && (
              <button
                type="button"
                onClick={handleLockLive}
                className="flex items-center gap-1 rounded bg-slate-800 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-slate-700"
              >
                <Lock className="h-3 w-3" /> Lock LIVE Mode
              </button>
            )}
          </div>

          <div className="divide-y divide-slate-200 rounded border border-slate-200 dark:divide-[#1E222D] dark:border-[#1E222D]">
            {(data?.go_live_checklist.items ?? []).map((item) => (
              <div key={item.id} className="flex flex-wrap items-center justify-between gap-2 px-3 py-2">
                <div className="flex items-start gap-2">
                  {item.passed ? (
                    <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-500" />
                  ) : (
                    <XCircle className="mt-0.5 h-4 w-4 shrink-0 text-red-500" />
                  )}
                  <div>
                    <div className="font-semibold text-slate-900 dark:text-slate-100">
                      {item.label}
                    </div>
                    <div className="text-[11px] text-slate-500">{item.detail}</div>
                  </div>
                </div>
                {item.actionable && item.action && (
                  <button
                    type="button"
                    disabled={verifyingAction === item.action}
                    onClick={() => handleVerifyChecklist(item.action!)}
                    className="rounded border border-slate-300 px-2.5 py-1 text-[11px] font-medium hover:bg-slate-100 disabled:opacity-50 dark:border-[#1E222D] dark:hover:bg-[#1E222D]"
                  >
                    {verifyingAction === item.action ? "Running..." : item.passed ? "Re-verify" : "Verify Now"}
                  </button>
                )}
              </div>
            ))}
          </div>

          {/* 1-Lot Test Plan */}
          <div className="rounded border border-slate-200 bg-slate-50 p-3 dark:border-[#1E222D] dark:bg-[#0B0E14]">
            <h4 className="mb-2 flex items-center gap-1.5 font-bold uppercase text-slate-600 dark:text-slate-300">
              <ShieldCheck className="h-3.5 w-3.5 text-blue-500" />
              1-Lot LIVE Test Plan (Before Scaling Size)
            </h4>
            <ol className="space-y-1 text-[11px] text-slate-600 dark:text-slate-400">
              {(data?.go_live_checklist.one_lot_test_plan ?? []).map((s) => (
                <li key={s.step}>
                  <strong className="text-slate-800 dark:text-slate-200">
                    {s.step}. {s.title}:
                  </strong>{" "}
                  {s.detail}
                </li>
              ))}
            </ol>
          </div>

          {/* Safe Zero-Money PAPER Protective SL Lifecycle Test */}
          <div className="rounded border border-slate-200 bg-slate-50 p-3 dark:border-[#1E222D] dark:bg-[#0B0E14]">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h4 className="font-bold uppercase text-slate-700 dark:text-slate-200">
                  PAPER Broker-SL &amp; OCO Sandbox Test
                </h4>
                <p className="text-[11px] text-slate-500">
                  Tests partial entry fill, automatic SL sizing, trailing SL modification, and Target OCO cancel in PAPER mode with zero real money.
                </p>
              </div>
              <button
                type="button"
                onClick={handleTestPaperLifecycle}
                disabled={testingSl || data?.mode.execution_mode !== "PAPER"}
                className="rounded bg-blue-600 px-3 py-1.5 text-[11px] font-semibold text-white hover:bg-blue-500 disabled:opacity-50"
              >
                {testingSl ? "Simulating..." : "Run PAPER SL / OCO Test"}
              </button>
            </div>
            {slTestResult && (
              <pre className="mt-2 max-h-40 overflow-auto rounded border border-slate-200 bg-white p-2 font-mono text-[10px] text-slate-700 dark:border-[#1E222D] dark:bg-[#131722] dark:text-slate-300">
                {JSON.stringify(slTestResult, null, 2)}
              </pre>
            )}
          </div>

          {/* Explicit Unlock Control */}
          {!data?.mode.live_unlocked && (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded border border-amber-500/30 bg-amber-500/5 p-3">
              <div className="text-[11px] text-amber-600 dark:text-amber-300">
                {data?.go_live_checklist.all_passed
                  ? "All checklist gates passed. Type UNLOCK LIVE to unlock switching."
                  : "LIVE mode stays locked until every checklist blocker above passes verification."}
              </div>
              <div className="flex items-center gap-2">
                <input
                  type="text"
                  placeholder="Type UNLOCK LIVE"
                  value={unlockPhrase}
                  onChange={(e) => setUnlockPhrase(e.target.value)}
                  disabled={!data?.go_live_checklist.all_passed}
                  className="w-36 rounded border border-slate-300 bg-white px-2 py-1 font-mono text-[11px] disabled:opacity-40 dark:border-[#1E222D] dark:bg-[#0B0E14]"
                />
                <button
                  type="button"
                  disabled={!data?.go_live_checklist.all_passed || unlocking || unlockPhrase.trim().toUpperCase() !== "UNLOCK LIVE"}
                  onClick={handleUnlockLive}
                  className="rounded bg-red-600 px-3 py-1 text-[11px] font-semibold text-white hover:bg-red-500 disabled:cursor-not-allowed disabled:opacity-40"
                >
                  {unlocking ? "Unlocking..." : "Unlock LIVE"}
                </button>
              </div>
            </div>
          )}
        </div>

        {/* Last 20 Errors + Active Feed Subscriptions */}
        <div className="space-y-3 xl:col-span-5">
          <div className="rounded-md border border-slate-200 bg-white p-3.5 dark:border-[#1E222D] dark:bg-[#131722]">
            <h3 className="mb-2 flex items-center gap-1.5 font-bold uppercase tracking-wider text-slate-600 dark:text-slate-300">
              <AlertTriangle className="h-3.5 w-3.5 text-red-500" />
              Last 20 System Errors
            </h3>
            <div className="max-h-72 overflow-y-auto divide-y divide-slate-200 font-mono text-[11px] dark:divide-[#1E222D]">
              {(data?.recent_errors ?? []).length === 0 ? (
                <div className="py-6 text-center font-sans text-slate-500">
                  No errors recorded in this session.
                </div>
              ) : (
                data!.recent_errors.map((err, i) => (
                  <div key={`${err.timestamp}-${i}`} className="py-1.5">
                    <div className="flex items-center justify-between text-[10px] text-slate-400">
                      <span className="font-bold text-red-500">[{err.data.category}]</span>
                      <span>{new Date(err.timestamp).toLocaleTimeString()}</span>
                    </div>
                    <div className="text-slate-800 dark:text-slate-200">{err.data.message}</div>
                  </div>
                ))
              )}
            </div>
          </div>

          <div className="rounded-md border border-slate-200 bg-white p-3.5 dark:border-[#1E222D] dark:bg-[#131722]">
            <h3 className="mb-2 flex items-center justify-between font-bold uppercase tracking-wider text-slate-600 dark:text-slate-300">
              <span className="flex items-center gap-1.5">
                <Wifi className="h-3.5 w-3.5 text-blue-500" />
                Per-Instrument Last Ticks ({perInstEntries.length})
              </span>
              {mf?.last_ws_error && (
                <span className="text-[10px] font-normal text-amber-500 truncate max-w-[180px]" title={mf.last_ws_error}>
                  {mf.last_ws_error}
                </span>
              )}
            </h3>
            <div className="max-h-52 overflow-y-auto divide-y divide-slate-200 font-mono text-[11px] dark:divide-[#1E222D]">
              {perInstEntries.length === 0 ? (
                <div className="py-5 text-center font-sans text-slate-500">
                  No instrument ticks received yet.
                </div>
              ) : (
                perInstEntries.slice(0, 40).map(([iid, row]) => (
                  <div key={iid} className="flex items-center justify-between gap-2 py-1">
                    <span>#{iid} ({row.mode})</span>
                    <span className="rounded bg-emerald-500/10 px-1 py-0.5 text-[9px] text-emerald-500">
                      {row.source ?? "sahi_ws"}
                    </span>
                    <span>₹{row.ltp != null ? row.ltp.toFixed(2) : "—"}</span>
                    <span className="text-[10px] text-slate-400">
                      {new Date(row.last_tick_at).toLocaleTimeString()}
                    </span>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      </div>

      {/* Sahi Rate Limits Snapshot */}
      <div className="rounded-md border border-slate-200 bg-white p-3.5 dark:border-[#1E222D] dark:bg-[#131722]">
        <div className="mb-2 flex items-center gap-1.5 text-[11px] font-bold uppercase tracking-wider text-slate-600 dark:text-slate-300">
          <ShieldAlert className="h-3.5 w-3.5 text-blue-500" />
          Sahi Rate-Limiter Telemetry (Active Budget Usage)
        </div>
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-7 font-mono text-[10px]">
          {Object.entries(data?.rate_limits ?? {}).map(([group, info]) => (
            <div
              key={group}
              className="rounded border border-slate-200 bg-slate-50 px-2 py-1.5 dark:border-[#1E222D] dark:bg-[#0B0E14]"
            >
              <div className="font-bold text-slate-700 dark:text-slate-300">{group}</div>
              <div className="text-slate-500">
                1s:{info.per_sec} · 1m:{info.per_min} · 1d:{info.per_day}
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
