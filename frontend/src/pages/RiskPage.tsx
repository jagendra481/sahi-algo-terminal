import { useEffect, useState } from "react";
import { RotateCcw, Save, ShieldAlert } from "lucide-react";
import { api, ApiError } from "../api/client";
import { useTerminalStore } from "../store/useTerminalStore";

export function RiskPage() {
  const { addToast } = useTerminalStore();

  const [killActive, setKillActive] = useState(false);
  const [killReason, setKillReason] = useState<string | null>(null);
  const [limits, setLimits] = useState<Record<string, unknown>>({});
  const [rejections, setRejections] = useState<{ timestamp: string; rule: string; message: string }[]>([]);

  const load = async () => {
    try {
      const res = await api.getRiskStatus();
      setKillActive(res.kill_switch_active);
      setKillReason(res.kill_reason);
      setLimits(res.limits);
      setRejections(res.rejections);
    } catch {
      // ignore
    }
  };

  useEffect(() => {
    load();
  }, []);

  const handleSave = async () => {
    try {
      await api.updateRiskLimits(limits);
      addToast({ type: "success", title: "Backend Risk Limits Updated" });
      await load();
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : "Failed to save limits";
      addToast({ type: "error", title: "Risk Update Error", message: msg });
    }
  };

  const handleKill = async () => {
    await api.triggerKillSwitch("Manual Risk Console Kill Switch", true);
    addToast({ type: "error", title: "Kill Switch Triggered" });
    await load();
  };

  const handleReset = async () => {
    await api.resetKillSwitch();
    addToast({ type: "info", title: "Kill Switch Reset" });
    await load();
  };

  const numericFields: [string, string][] = [
    ["max_daily_loss_inr", "Max Daily Loss (₹)"],
    ["max_strategy_loss_inr", "Max Loss per Strategy (₹)"],
    ["max_position_value_inr", "Max Position Value (₹)"],
    ["max_open_positions", "Max Open Positions"],
    ["max_order_value_inr", "Max Order Value (₹)"],
    ["max_orders_per_minute", "Max Orders / Min"],
    ["max_qty_per_order", "Max Qty / Order"],
    ["fat_finger_pct", "Fat-Finger Price Dev (%)"],
  ];

  return (
    <div className="space-y-3 text-xs">
      <div
        className={`flex flex-wrap items-center justify-between gap-3 rounded-md border p-4 ${
          killActive
            ? "border-red-500/60 bg-red-500/15"
            : "border-slate-200 bg-white dark:border-[#1E222D] dark:bg-[#131722]"
        }`}
      >
        <div className="flex items-center gap-2.5">
          <ShieldAlert className={`h-5 w-5 ${killActive ? "text-red-400" : "text-emerald-400"}`} />
          <div>
            <div className="text-sm font-bold">
              Global Kill Switch: {killActive ? "ACTIVE (ORDERS BLOCKED)" : "ARMED / STANDBY"}
            </div>
            <div className="text-[11px] text-slate-400">
              {killReason ?? "All backend pre-trade risk safeguards enforced synchronously."}
            </div>
          </div>
        </div>
        <div className="flex gap-2">
          {killActive ? (
            <button
              onClick={handleReset}
              className="flex items-center gap-1 rounded border border-emerald-500/40 bg-emerald-600/20 px-3 py-1.5 font-semibold text-emerald-400"
            >
              <RotateCcw className="h-3.5 w-3.5" /> Reset Kill Switch
            </button>
          ) : (
            <button
              onClick={handleKill}
              className="rounded bg-red-600 px-3 py-1.5 font-bold text-white hover:bg-red-500"
            >
              TRIGGER KILL SWITCH
            </button>
          )}
        </div>
      </div>

      <div className="rounded-md border border-slate-200 bg-white p-4 dark:border-[#1E222D] dark:bg-[#131722]">
        <div className="mb-3 flex items-center justify-between">
          <h3 className="font-bold uppercase tracking-wider text-slate-400">
            Hard Backend Risk Limits
          </h3>
          <button
            onClick={handleSave}
            className="flex items-center gap-1 rounded bg-blue-600 px-3 py-1.5 font-semibold text-white hover:bg-blue-500"
          >
            <Save className="h-3.5 w-3.5" /> Save Limits
          </button>
        </div>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
          {numericFields.map(([k, label]) => (
            <div key={k}>
              <label className="mb-1 block text-[11px] text-slate-400">{label}</label>
              <input
                type="number"
                value={Number(limits[k] ?? 0)}
                onChange={(e) => setLimits({ ...limits, [k]: Number(e.target.value) })}
                className="w-full rounded border border-slate-300 bg-slate-50 px-2.5 py-1.5 font-mono dark:border-[#1E222D] dark:bg-[#0B0E14]"
              />
            </div>
          ))}
          <div>
            <label className="mb-1 block text-[11px] text-slate-600 dark:text-slate-400">Trading Start (IST)</label>
            <input
              type="text"
              value={String(limits.trading_start_ist ?? "09:15")}
              onChange={(e) => setLimits({ ...limits, trading_start_ist: e.target.value })}
              className="w-full rounded border border-slate-300 bg-slate-50 px-2.5 py-1.5 font-mono text-slate-900 dark:border-[#1E222D] dark:bg-[#0B0E14] dark:text-slate-100"
            />
          </div>
          <div>
            <label className="mb-1 block text-[11px] text-slate-600 dark:text-slate-400">Trading End (IST)</label>
            <input
              type="text"
              value={String(limits.trading_end_ist ?? "15:25")}
              onChange={(e) => setLimits({ ...limits, trading_end_ist: e.target.value })}
              className="w-full rounded border border-slate-300 bg-slate-50 px-2.5 py-1.5 font-mono text-slate-900 dark:border-[#1E222D] dark:bg-[#0B0E14] dark:text-slate-100"
            />
          </div>
          <div>
            <label className="mb-1 block text-[11px] text-slate-600 dark:text-slate-400">Auto Square-Off (IST)</label>
            <input
              type="text"
              value={String(limits.auto_squareoff_ist ?? "15:15")}
              onChange={(e) => setLimits({ ...limits, auto_squareoff_ist: e.target.value })}
              className="w-full rounded border border-slate-300 bg-slate-50 px-2.5 py-1.5 font-mono text-slate-900 dark:border-[#1E222D] dark:bg-[#0B0E14] dark:text-slate-100"
            />
          </div>
          <label className="flex items-center gap-2 pt-5">
            <input
              type="checkbox"
              checked={Boolean(limits.block_on_stale_feed)}
              onChange={(e) => setLimits({ ...limits, block_on_stale_feed: e.target.checked })}
            />
            <span>Block orders on stale feed</span>
          </label>
        </div>
      </div>

      <div className="rounded-md border border-slate-200 bg-white p-4 dark:border-[#1E222D] dark:bg-[#131722]">
        <h3 className="mb-2 font-bold uppercase tracking-wider text-slate-600 dark:text-slate-400">
          Risk Rejections Log ({rejections.length})
        </h3>
        <div className="max-h-60 overflow-y-auto divide-y divide-slate-200 font-mono text-[11px] dark:divide-[#1E222D]">
          {rejections.length === 0 ? (
            <div className="py-4 text-center text-slate-500">No risk rejections recorded.</div>
          ) : (
            rejections.map((r, i) => (
              <div key={i} className="flex gap-3 py-1.5">
                <span className="text-slate-500">{r.timestamp}</span>
                <span className="font-bold text-red-400">[{r.rule}]</span>
                <span>{r.message}</span>
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
