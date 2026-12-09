import { useEffect, useState } from "react";
import {
  AlertTriangle,
  Clock,
  LogIn,
  LogOut,
  Moon,
  RefreshCw,
  ShieldAlert,
  Sun,
  Wifi,
} from "lucide-react";
import { api, ApiError } from "../api/client";
import { useTerminalStore } from "../store/useTerminalStore";

function formatCountdown(seconds: number | null): string {
  if (seconds === null) return "--:--:--";
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = seconds % 60;
  return [h, m, s].map((v) => String(v).padStart(2, "0")).join(":");
}

export function TopBar() {
  const {
    theme,
    setTheme,
    session,
    feed,
    setFeed,
    executionConfig,
    setExecutionConfig,
    pendingApprovals,
    setActiveTab,
    setShowLoginModal,
    refreshAll,
    addToast,
    loading,
  } = useTerminalStore();

  const [confirmAutoModal, setConfirmAutoModal] = useState(false);
  const pendingCount = pendingApprovals.filter((a) => a.status === "PENDING").length;

  const handlePlacementModeChange = async (mode: "OFF" | "APPROVE" | "AUTO") => {
    if (mode === "AUTO" && !executionConfig.auto_explicitly_enabled) {
      setConfirmAutoModal(true);
      return;
    }
    try {
      const cfg = await api.setExecutionMode({ placement_mode: mode, confirm_auto: mode === "AUTO" });
      setExecutionConfig(cfg);
      addToast({ type: "info", title: `Strategy Execution: ${mode}` });
    } catch (err) {
      addToast({
        type: "error",
        title: "Execution Mode Error",
        message: err instanceof ApiError ? err.message : "Failed to update mode",
      });
    }
  };

  const [countdown, setCountdown] = useState<number | null>(
    session?.expires_in_seconds ?? null
  );
  const [confirmLiveModal, setConfirmLiveModal] = useState(false);
  const [liveAck, setLiveAck] = useState(false);
  const [confirmKillModal, setConfirmKillModal] = useState(false);
  const [reconnectingFeed, setReconnectingFeed] = useState(false);

  const handleReconnectFeed = async () => {
    setReconnectingFeed(true);
    try {
      const res = await api.reconnectFeed();
      if (res.feed) setFeed(res.feed);
      addToast({
        type: res.ok ? "success" : "warning",
        title: res.ok ? "Market Feed Reconnected" : "Feed Reconnect Initiated",
        message: res.feed?.status_reason ?? undefined,
      });
      await refreshAll();
    } catch (err) {
      addToast({
        type: "error",
        title: "Feed Reconnect Failed",
        message: err instanceof ApiError ? err.message : "Unable to reconnect feed",
      });
    } finally {
      setReconnectingFeed(false);
    }
  };

  const mktFeedTooltip = [
    `State: ${feed.state ?? (feed.market_feed_connected ? "CONNECTED" : "DISCONNECTED")}`,
    `Reason: ${feed.status_reason ?? (feed.feed_stale ? "No fresh ticks received" : "OK")}`,
    `Subscriptions: ${feed.subscribed_count} / ${feed.subscription_limit ?? 1000}`,
    `Last tick: ${feed.last_tick_at ? new Date(feed.last_tick_at).toLocaleTimeString() : "never"}`,
    `WS error: ${feed.last_ws_error ?? "none"}${feed.last_close_code != null ? ` (code ${feed.last_close_code})` : ""}`,
    `Reconnect attempts: ${feed.reconnect_attempts ?? 0}`,
  ].join("\n");

  useEffect(() => {
    setCountdown(session?.expires_in_seconds ?? null);
  }, [session?.expires_in_seconds]);

  useEffect(() => {
    const id = window.setInterval(() => {
      setCountdown((prev) => (prev !== null && prev > 0 ? prev - 1 : prev));
    }, 1000);
    return () => clearInterval(id);
  }, []);

  const isLive = session?.execution_mode === "LIVE";
  const liveUnlocked = Boolean(session?.live_unlocked);
  const phase = session?.market?.phase ?? "CLOSED";

  const handleModeToggle = async () => {
    if (isLive) {
      try {
        await api.switchMode("PAPER", false);
        addToast({ type: "info", title: "Switched to PAPER mode" });
        await refreshAll();
      } catch (err) {
        const msg = err instanceof ApiError ? err.message : "Failed to switch mode";
        addToast({ type: "error", title: "Mode switch failed", message: msg });
      }
    } else if (!liveUnlocked) {
      addToast({
        type: "warning",
        title: "LIVE Mode is Locked",
        message: "Complete the Go-Live checklist and explicitly unlock LIVE mode in System Health.",
      });
      setActiveTab("health");
    } else {
      setLiveAck(false);
      setConfirmLiveModal(true);
    }
  };

  const confirmGoLive = async () => {
    try {
      await api.switchMode("LIVE", true);
      setConfirmLiveModal(false);
      addToast({
        type: "warning",
        title: "LIVE TRADING ACTIVE",
        message: "Orders will now be routed to Sahi & the exchange.",
      });
      await refreshAll();
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : "Cannot switch to LIVE";
      addToast({ type: "error", title: "LIVE switch blocked", message: msg });
    }
  };

  const handleLogout = async () => {
    await api.logout();
    addToast({ type: "info", title: "Session closed", message: "Reverted to PAPER mode." });
    await refreshAll();
  };

  return (
    <>
      <header className="flex h-12 shrink-0 items-center justify-between border-b border-slate-200 bg-white px-4 text-xs dark:border-[#1E222D] dark:bg-[#131722]">
        {/* Left: Status Pills */}
        <div className="flex items-center gap-3">
          <div className="flex items-center gap-1.5 font-semibold tracking-tight text-slate-900 dark:text-slate-100">
            <span className="inline-block h-2 w-2 rounded-full bg-emerald-500" />
            <span>SahiQuant</span>
            <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-medium text-slate-500 dark:bg-[#1E222D] dark:text-slate-400">
              NSE/BSE/NFO
            </span>
          </div>

          <div className="hidden items-center gap-2 md:flex">
            <StatusPill
              label="REST"
              ok={Boolean(session?.authenticated)}
              tooltip={session?.authenticated ? "Sahi REST session active" : "Not signed in to Sahi"}
            />
            <StatusPill
              label="MKT FEED"
              ok={feed.market_feed_connected}
              stale={feed.feed_stale}
              tooltip={mktFeedTooltip}
            />
            {(feed.feed_stale || !feed.market_feed_connected) && session?.authenticated && (
              <button
                type="button"
                onClick={handleReconnectFeed}
                disabled={reconnectingFeed}
                title={mktFeedTooltip}
                className="inline-flex items-center gap-1 rounded border border-amber-500/40 bg-amber-500/10 px-2 py-0.5 text-[10px] font-semibold text-amber-500 hover:bg-amber-500/20 disabled:opacity-50"
              >
                <RefreshCw className={`h-2.5 w-2.5 ${reconnectingFeed ? "animate-spin" : ""}`} />
                Reconnect feed
              </button>
            )}
            <StatusPill
              label="ORD FEED"
              ok={feed.order_feed_connected}
              tooltip={feed.order_feed_connected ? "Order-update stream connected" : "Order stream disconnected"}
            />
          </div>

          {/* Market Hours Badge */}
          <span
            className={`rounded px-2 py-0.5 text-[11px] font-semibold ${
              phase === "OPEN"
                ? "bg-emerald-500/15 text-emerald-500"
                : phase === "MAINTENANCE"
                ? "bg-amber-500/15 text-amber-400"
                : "bg-slate-500/15 text-slate-400"
            }`}
          >
            MKT: {phase} {session?.market?.ist_time ? `(${session.market.ist_time})` : ""}
          </span>

          {feed.rest_latency_ms !== null && (
            <span className="hidden items-center gap-1 text-slate-500 tabular-nums lg:inline-flex dark:text-slate-400">
              <Wifi className="h-3 w-3" />
              {feed.rest_latency_ms} ms
            </span>
          )}
        </div>

        {/* Right: Token Expiry, Mode, Refresh, Auth, Theme */}
        <div className="flex items-center gap-2.5">
          {session?.session_expired && (
            <button
              onClick={() => setShowLoginModal(true)}
              className="flex items-center gap-1 rounded bg-red-500/15 px-2.5 py-1 font-semibold text-red-400 hover:bg-red-500/25"
            >
              <AlertTriangle className="h-3.5 w-3.5" />
              SESSION EXPIRED — RE-LOGIN
            </button>
          )}

          {session?.authenticated && !session.session_expired && (
            <div
              className="hidden items-center gap-1.5 rounded border border-slate-200 px-2 py-1 text-slate-600 tabular-nums sm:flex dark:border-[#1E222D] dark:text-slate-300"
              title="Sahi tokens expire daily at 06:00 IST"
            >
              <Clock className="h-3 w-3 text-slate-400" />
              <span>EXP {formatCountdown(countdown)}</span>
            </div>
          )}

          {/* Strategy Execution Placement Mode: OFF / APPROVE / AUTO */}
          <div
            className="flex items-center gap-0.5 rounded border border-slate-300 bg-slate-100 p-0.5 text-[10px] font-bold dark:border-[#1E222D] dark:bg-[#0B0E14]"
            title="Strategy order placement mode (default: Approve each trade)"
          >
            {(
              [
                { id: "OFF", label: "OFF" },
                { id: "APPROVE", label: `APPROVE${pendingCount > 0 ? ` (${pendingCount})` : ""}` },
                { id: "AUTO", label: "AUTO" },
              ] as const
            ).map((opt) => {
              const active = executionConfig.placement_mode === opt.id;
              return (
                <button
                  key={opt.id}
                  type="button"
                  onClick={() => handlePlacementModeChange(opt.id)}
                  className={`rounded px-1.5 py-0.5 transition ${
                    active
                      ? opt.id === "AUTO"
                        ? "bg-amber-600 text-white"
                        : opt.id === "APPROVE"
                        ? "bg-blue-600 text-white"
                        : "bg-slate-700 text-white"
                      : "text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-slate-200"
                  }`}
                >
                  {opt.label}
                </button>
              );
            })}
          </div>

          <button
            onClick={() => setConfirmKillModal(true)}
            className="rounded border border-red-500/60 bg-red-600 px-2.5 py-1 text-[11px] font-bold tracking-wider text-white hover:bg-red-500"
            title="Global Kill Switch: stops all strategies, cancels open orders, squares off positions"
          >
            KILL SWITCH
          </button>

          <button
            onClick={handleModeToggle}
            className={`rounded px-2.5 py-1 text-[11px] font-bold tracking-wider transition ${
              isLive
                ? "border border-red-500/50 bg-red-500/20 text-red-400 hover:bg-red-500/30"
                : "border border-emerald-500/40 bg-emerald-500/15 text-emerald-400 hover:bg-emerald-500/25"
            }`}
            title={
              isLive
                ? "Click to revert to PAPER mode"
                : liveUnlocked
                ? "LIVE gate unlocked — click to confirm LIVE trading"
                : "LIVE mode is LOCKED — click to inspect Go-Live Checklist"
            }
          >
            {isLive ? "LIVE TRADING" : liveUnlocked ? "PAPER MODE" : "PAPER · LIVE LOCKED"}
          </button>

          <button
            onClick={() => refreshAll()}
            disabled={loading}
            className="rounded p-1.5 text-slate-500 hover:bg-slate-100 hover:text-slate-800 dark:text-slate-400 dark:hover:bg-[#1E222D] dark:hover:text-slate-100"
            title="Refresh terminal state"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
          </button>

          <button
            onClick={() => setTheme(theme === "dark" ? "light" : "dark")}
            className="rounded p-1.5 text-slate-500 hover:bg-slate-100 hover:text-slate-800 dark:text-slate-400 dark:hover:bg-[#1E222D] dark:hover:text-slate-100"
            title="Toggle Dark / Light theme"
          >
            {theme === "dark" ? <Sun className="h-3.5 w-3.5" /> : <Moon className="h-3.5 w-3.5" />}
          </button>

          {session?.authenticated ? (
            <button
              onClick={handleLogout}
              className="flex items-center gap-1 rounded border border-slate-200 px-2.5 py-1 font-medium text-slate-600 hover:bg-slate-100 dark:border-[#1E222D] dark:text-slate-300 dark:hover:bg-[#1E222D]"
            >
              <LogOut className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">{session.user_id || "Logout"}</span>
            </button>
          ) : (
            <button
              onClick={() => setShowLoginModal(true)}
              className="flex items-center gap-1 rounded bg-blue-600 px-2.5 py-1 font-semibold text-white hover:bg-blue-500"
            >
              <LogIn className="h-3.5 w-3.5" />
              <span>Connect Sahi</span>
            </button>
          )}
        </div>
      </header>

      {/* Static IP Warning Banner */}
      {session?.static_ip_error && (
        <div className="flex items-center justify-between bg-red-500/15 px-4 py-1.5 text-xs text-red-400 border-b border-red-500/30">
          <div className="flex items-center gap-2">
            <ShieldAlert className="h-4 w-4 shrink-0" />
            <span>
              <strong>Static IP Required for Orders:</strong> {session.static_ip_error}
            </span>
          </div>
          <span className="text-[11px] opacity-80">Register your public egress IP in Sahi API Dashboard</span>
        </div>
      )}

      {/* LIVE Trading Confirmation Modal */}
      {confirmLiveModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4">
          <div className="w-full max-w-md rounded-lg border border-red-500/40 bg-white p-5 text-slate-900 shadow-2xl dark:bg-[#131722] dark:text-slate-100">
            <div className="flex items-center gap-2 text-red-600 dark:text-red-400">
              <AlertTriangle className="h-5 w-5" />
              <h3 className="text-base font-bold">Confirm Switch to LIVE Trading</h3>
            </div>
            <p className="mt-3 text-xs leading-relaxed text-slate-600 dark:text-slate-300">
              Enabling <strong>LIVE</strong> mode routes real orders to your Sahi brokerage account and exchanges using real capital. Ensure your static IP is registered and backend risk limits are verified.
            </p>
            <label className="mt-4 flex cursor-pointer items-start gap-2 rounded border border-slate-200 bg-slate-50 p-3 text-xs text-slate-700 dark:border-[#1E222D] dark:bg-[#0B0E14] dark:text-slate-300">
              <input
                type="checkbox"
                checked={liveAck}
                onChange={(e) => setLiveAck(e.target.checked)}
                className="mt-0.5 accent-red-500"
              />
              <span>I understand that LIVE mode places real exchange orders and I accept full responsibility.</span>
            </label>
            <div className="mt-5 flex justify-end gap-2">
              <button
                onClick={() => setConfirmLiveModal(false)}
                className="rounded border border-slate-300 px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-100 dark:border-[#1E222D] dark:text-slate-300 dark:hover:bg-[#1E222D]"
              >
                Stay in PAPER
              </button>
              <button
                disabled={!liveAck}
                onClick={confirmGoLive}
                className="rounded bg-red-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-red-500 disabled:cursor-not-allowed disabled:opacity-40"
              >
                Enable LIVE Mode
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Global Kill Switch Confirmation */}
      {confirmAutoModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4">
          <div className="w-full max-w-sm rounded-lg border border-amber-500/50 bg-white p-5 text-slate-900 shadow-2xl dark:bg-[#131722] dark:text-slate-100">
            <div className="flex items-center gap-2 text-amber-500">
              <AlertTriangle className="h-5 w-5" />
              <h3 className="text-sm font-bold">Enable AUTO Strategy Execution?</h3>
            </div>
            <p className="mt-2 text-xs text-slate-600 dark:text-slate-300">
              In <strong>AUTO</strong> mode, strategy entry signals submit immediately without showing a confirmation card (all backend risk checks and broker-side SL placement remain active).
            </p>
            <div className="mt-4 flex justify-end gap-2">
              <button
                onClick={() => setConfirmAutoModal(false)}
                className="rounded border border-slate-300 px-3 py-1.5 text-xs dark:border-[#1E222D]"
              >
                Keep Approve Each
              </button>
              <button
                onClick={async () => {
                  try {
                    const cfg = await api.setExecutionMode({ placement_mode: "AUTO", confirm_auto: true });
                    setExecutionConfig(cfg);
                    setConfirmAutoModal(false);
                    addToast({ type: "warning", title: "AUTO Strategy Execution Enabled" });
                  } catch (err) {
                    addToast({
                      type: "error",
                      title: "Failed",
                      message: err instanceof ApiError ? err.message : "Error",
                    });
                  }
                }}
                className="rounded bg-amber-600 px-3 py-1.5 text-xs font-bold text-white hover:bg-amber-500"
              >
                Enable AUTO
              </button>
            </div>
          </div>
        </div>
      )}

      {confirmKillModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4">
          <div className="w-full max-w-sm rounded-lg border border-red-500/50 bg-white p-5 text-slate-900 shadow-2xl dark:bg-[#131722] dark:text-slate-100">
            <div className="flex items-center gap-2 text-red-600 dark:text-red-400">
              <ShieldAlert className="h-5 w-5" />
              <h3 className="text-sm font-bold">Activate Global Kill Switch?</h3>
            </div>
            <p className="mt-2 text-xs text-slate-600 dark:text-slate-300">
              This will immediately stop all running strategies, cancel all pending orders, square off open positions, and block new entries until reset.
            </p>
            <div className="mt-4 flex justify-end gap-2">
              <button
                onClick={() => setConfirmKillModal(false)}
                className="rounded border border-slate-300 px-3 py-1.5 text-xs text-slate-700 hover:bg-slate-100 dark:border-[#1E222D] dark:text-slate-200 dark:hover:bg-[#1E222D]"
              >
                Cancel
              </button>
              <button
                onClick={async () => {
                  try {
                    const res = await api.triggerKillSwitch("Manual Global Kill Switch", true);
                    setConfirmKillModal(false);
                    addToast({
                      type: "error",
                      title: "KILL SWITCH TRIGGERED",
                      message: `Stopped ${res.stopped_strategies.length} strategies; squared off ${res.squared_off_orders.length} positions.`,
                    });
                    await refreshAll();
                  } catch (err) {
                    const msg = err instanceof ApiError ? err.message : "Kill switch failed";
                    addToast({ type: "error", title: "Kill Switch Error", message: msg });
                  }
                }}
                className="rounded bg-red-600 px-3 py-1.5 text-xs font-bold text-white hover:bg-red-500"
              >
                TRIGGER KILL SWITCH
              </button>
            </div>
          </div>
        </div>
      )}
    </>
  );
}

function StatusPill({
  label,
  ok,
  stale,
  tooltip,
}: {
  label: string;
  ok: boolean;
  stale?: boolean;
  tooltip?: string;
}) {
  const color = stale
    ? "bg-amber-500/15 text-amber-400 border-amber-500/30"
    : ok
    ? "bg-emerald-500/15 text-emerald-400 border-emerald-500/30"
    : "bg-slate-500/10 text-slate-400 border-slate-500/20";
  const dot = stale ? "bg-amber-400" : ok ? "bg-emerald-400" : "bg-slate-500";
  return (
    <span
      title={tooltip}
      className={`inline-flex cursor-help items-center gap-1.5 rounded border px-2 py-0.5 text-[10px] font-semibold ${color}`}
    >
      <span className={`h-1.5 w-1.5 rounded-full ${dot}`} />
      {label}
    </span>
  );
}
