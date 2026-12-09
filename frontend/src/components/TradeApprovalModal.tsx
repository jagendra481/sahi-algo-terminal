import { useEffect, useState } from "react";
import { AlertTriangle, Check, Clock, Edit3, ShieldAlert, Volume2, VolumeX, X } from "lucide-react";
import { api, ApiError } from "../api/client";
import { useTerminalStore } from "../store/useTerminalStore";
import type { PendingTradeApproval } from "../types/trading";

function ApprovalCard({ item }: { item: PendingTradeApproval }) {
  const { upsertApproval, refreshAll, refreshApprovalsAndStates, addToast } = useTerminalStore();

  const [nowMs, setNowMs] = useState(Date.now());
  const [editing, setEditing] = useState(false);
  const [qty, setQty] = useState(item.qty);
  const [slPrice, setSlPrice] = useState(item.sl_trigger_price);
  const [targetPrice, setTargetPrice] = useState(item.target_price);
  const [submitting, setSubmitting] = useState(false);
  const [driftWarning, setDriftWarning] = useState<string | null>(null);

  useEffect(() => {
    const id = window.setInterval(() => setNowMs(Date.now()), 1000);
    return () => clearInterval(id);
  }, []);

  useEffect(() => {
    setQty(item.qty);
    setSlPrice(item.sl_trigger_price);
    setTargetPrice(item.target_price);
  }, [item.qty, item.sl_trigger_price, item.target_price]);

  const secsLeft = Math.max(0, Math.ceil((item.expires_at_ms - nowMs) / 1000));
  const isBuy = item.txn_type === "B";
  const riskInr = slPrice > 0 ? Math.abs(item.entry_price - slPrice) * qty : item.risk_inr;
  const rr =
    riskInr > 0 && targetPrice > 0
      ? Number(
          (
            (Math.max(0, isBuy ? targetPrice - item.entry_price : item.entry_price - targetPrice) *
              qty) /
            riskInr
          ).toFixed(2)
        )
      : item.risk_reward;

  const handleApprove = async (confirmDrift = false) => {
    setSubmitting(true);
    try {
      const res = await api.approveSignal(item.approval_id, {
        qty,
        sl_trigger_price: slPrice,
        target_price: targetPrice,
        confirm_price_drift: confirmDrift,
      });
      upsertApproval(res.approval);
      setDriftWarning(null);
      addToast({
        type: "success",
        title: `Signal Approved (${res.approval.execution_mode})`,
        message: `${item.txn_type} ${qty} ${item.symbol} -> ${res.order_ids.join(", ")}`,
      });
      await Promise.all([refreshAll(), refreshApprovalsAndStates()]);
    } catch (err) {
      if (err instanceof ApiError && err.code === "PRICE_DRIFT_CONFIRM_REQUIRED") {
        setDriftWarning(err.message);
        return;
      }
      addToast({
        type: "error",
        title: err instanceof ApiError ? err.code : "Approval Failed",
        message: err instanceof ApiError ? err.message : "Could not approve trade",
      });
      await refreshApprovalsAndStates();
    } finally {
      setSubmitting(false);
    }
  };

  const handleReject = async () => {
    setSubmitting(true);
    try {
      const res = await api.rejectSignal(item.approval_id, "Rejected from confirmation card");
      upsertApproval(res.approval);
      addToast({ type: "info", title: "Trade Signal Rejected", message: `${item.symbol}` });
      await refreshApprovalsAndStates();
    } catch (err) {
      addToast({
        type: "error",
        title: "Reject Failed",
        message: err instanceof ApiError ? err.message : "Unable to reject signal",
      });
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="w-[370px] rounded-lg border border-amber-500/50 bg-white shadow-2xl dark:border-amber-500/40 dark:bg-[#131722]">
      <div
        className={`flex items-center justify-between rounded-t-lg px-3 py-2 text-xs font-bold text-white ${
          isBuy ? "bg-emerald-600" : "bg-red-600"
        }`}
      >
        <div className="flex items-center gap-2">
          <span>APPROVE {isBuy ? "BUY" : "SELL"}</span>
          <span className="rounded bg-black/25 px-1.5 py-0.5 text-[10px]">
            {item.execution_mode}
          </span>
        </div>
        <span className="flex items-center gap-1 font-mono text-[11px]">
          <Clock className="h-3.5 w-3.5" />
          {secsLeft}s
        </span>
      </div>

      <div className="space-y-2 p-3 text-xs">
        <div className="flex items-center justify-between">
          <div>
            <div className="font-bold text-slate-900 dark:text-slate-100">
              {item.symbol} <span className="text-[10px] text-slate-500">({item.exchange_segment})</span>
            </div>
            <div className="text-[11px] text-slate-500">{item.strategy_name}</div>
          </div>
          <div className="text-right font-mono">
            <div className="font-bold text-slate-900 dark:text-slate-100">
              {item.lots} lot{item.lots > 1 ? "s" : ""} · {qty} qty
            </div>
            <div className="text-[10px] text-slate-500">Lot size: {item.lot_size}</div>
          </div>
        </div>

        <div className="grid grid-cols-3 gap-1.5 rounded border border-slate-200 bg-slate-50 p-2 font-mono text-[11px] dark:border-[#1E222D] dark:bg-[#0B0E14]">
          <div>
            <div className="text-[9px] uppercase text-slate-500">Entry</div>
            <div className="font-bold">₹{item.entry_price.toFixed(2)}</div>
          </div>
          <div>
            <div className="text-[9px] uppercase text-slate-500">SL Trigger</div>
            <div className="font-bold text-red-500">₹{slPrice.toFixed(2)}</div>
          </div>
          <div>
            <div className="text-[9px] uppercase text-slate-500">Target</div>
            <div className="font-bold text-emerald-500">
              {targetPrice > 0 ? `₹${targetPrice.toFixed(2)}` : "Off"}
            </div>
          </div>
        </div>

        <div className="grid grid-cols-3 gap-1.5 font-mono text-[11px]">
          <div className="rounded border border-slate-200 px-2 py-1 dark:border-[#1E222D]">
            <div className="text-[9px] text-slate-500">Risk (₹)</div>
            <div className="font-bold text-amber-500">₹{riskInr.toLocaleString()}</div>
          </div>
          <div className="rounded border border-slate-200 px-2 py-1 dark:border-[#1E222D]">
            <div className="text-[9px] text-slate-500">R : R</div>
            <div className="font-bold">{rr != null ? `1 : ${rr}` : "—"}</div>
          </div>
          <div className="rounded border border-slate-200 px-2 py-1 dark:border-[#1E222D]">
            <div className="text-[9px] text-slate-500">Margin Req</div>
            <div className="font-bold">₹{item.margin_required.toLocaleString()}</div>
          </div>
        </div>

        <div className="rounded border border-slate-200 bg-slate-50 px-2 py-1.5 text-[11px] dark:border-[#1E222D] dark:bg-[#0B0E14]">
          <span className="font-semibold text-slate-600 dark:text-slate-300">Reasons: </span>
          <span className="text-slate-700 dark:text-slate-200">{item.reasons.join(" · ")}</span>
        </div>

        {(item.ai_opinion || item.ai_opinion_reason) && (
          <div className="flex items-start gap-2 rounded border border-slate-200 bg-slate-50 px-2 py-1.5 text-[11px] dark:border-[#1E222D] dark:bg-[#0B0E14]">
            <span
              className={`shrink-0 rounded px-1.5 py-0.5 text-[9px] font-bold ${
                item.ai_opinion === "AGREE"
                  ? "bg-emerald-500/20 text-emerald-500"
                  : item.ai_opinion === "DISAGREE"
                  ? "bg-red-500/20 text-red-500"
                  : "bg-amber-500/20 text-amber-500"
              }`}
            >
              AI: {item.ai_opinion ?? "UNAVAILABLE"}
            </span>
            <span className="text-slate-600 dark:text-slate-300">
              {item.ai_opinion_reason || "AI unavailable"}
            </span>
          </div>
        )}

        {editing && (
          <div className="grid grid-cols-3 gap-2 rounded border border-blue-500/30 bg-blue-500/5 p-2">
            <div>
              <label className="block text-[10px] text-slate-500">Qty</label>
              <input
                type="number"
                min={item.lot_size}
                step={item.lot_size}
                value={qty}
                onChange={(e) => setQty(Math.max(item.lot_size, Number(e.target.value)))}
                className="w-full rounded border border-slate-300 bg-white px-1.5 py-1 font-mono text-[11px] dark:border-[#1E222D] dark:bg-[#0B0E14]"
              />
            </div>
            <div>
              <label className="block text-[10px] text-slate-500">SL Trigger</label>
              <input
                type="number"
                step="0.05"
                value={slPrice}
                onChange={(e) => setSlPrice(Number(e.target.value))}
                className="w-full rounded border border-slate-300 bg-white px-1.5 py-1 font-mono text-[11px] dark:border-[#1E222D] dark:bg-[#0B0E14]"
              />
            </div>
            <div>
              <label className="block text-[10px] text-slate-500">Target</label>
              <input
                type="number"
                step="0.05"
                value={targetPrice}
                onChange={(e) => setTargetPrice(Number(e.target.value))}
                className="w-full rounded border border-slate-300 bg-white px-1.5 py-1 font-mono text-[11px] dark:border-[#1E222D] dark:bg-[#0B0E14]"
              />
            </div>
          </div>
        )}

        {driftWarning && (
          <div className="space-y-1.5 rounded border border-amber-500/50 bg-amber-500/15 p-2 text-[11px] text-amber-600 dark:text-amber-300">
            <div className="flex items-start gap-1.5">
              <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              <span>{driftWarning}</span>
            </div>
            <button
              type="button"
              disabled={submitting}
              onClick={() => handleApprove(true)}
              className="w-full rounded bg-amber-600 py-1 font-bold text-white hover:bg-amber-500"
            >
              Confirm Execute at Latest Price
            </button>
          </div>
        )}

        <div className="flex items-center gap-1.5 pt-1">
          <button
            type="button"
            disabled={submitting || secsLeft <= 0}
            onClick={() => handleApprove(false)}
            className="flex flex-1 items-center justify-center gap-1 rounded bg-emerald-600 py-1.5 font-bold text-white hover:bg-emerald-500 disabled:opacity-50"
          >
            <Check className="h-3.5 w-3.5" />
            Approve
          </button>
          <button
            type="button"
            onClick={() => setEditing(!editing)}
            className="flex items-center gap-1 rounded border border-slate-300 px-2.5 py-1.5 font-semibold hover:bg-slate-100 dark:border-[#1E222D] dark:hover:bg-[#1E222D]"
          >
            <Edit3 className="h-3.5 w-3.5" />
            Modify
          </button>
          <button
            type="button"
            disabled={submitting}
            onClick={handleReject}
            className="flex items-center gap-1 rounded border border-red-500/40 bg-red-500/10 px-2.5 py-1.5 font-semibold text-red-500 hover:bg-red-500/20"
          >
            <X className="h-3.5 w-3.5" />
            Reject
          </button>
        </div>
      </div>
    </div>
  );
}

export function TradeApprovalModal() {
  const { pendingApprovals, executionConfig, setExecutionConfig } = useTerminalStore();
  const activePending = pendingApprovals.filter((a) => a.status === "PENDING");

  if (activePending.length === 0) return null;

  const toggleSound = async () => {
    try {
      const res = await api.setExecutionMode({ sound_enabled: !executionConfig.sound_enabled });
      setExecutionConfig(res);
    } catch {
      // ignore
    }
  };

  return (
    <div className="fixed bottom-4 right-4 z-50 flex flex-col gap-2">
      <div className="flex items-center justify-between rounded bg-slate-900/90 px-3 py-1 text-[11px] font-semibold text-amber-300 shadow">
        <span className="flex items-center gap-1.5">
          <ShieldAlert className="h-3.5 w-3.5" />
          Pending Trade Approvals ({activePending.length})
        </span>
        <button
          type="button"
          onClick={toggleSound}
          title={executionConfig.sound_enabled ? "Mute approval chime" : "Enable approval chime"}
          className="rounded p-0.5 hover:bg-white/10"
        >
          {executionConfig.sound_enabled ? (
            <Volume2 className="h-3.5 w-3.5" />
          ) : (
            <VolumeX className="h-3.5 w-3.5" />
          )}
        </button>
      </div>
      {activePending.slice(0, 3).map((apr) => (
        <ApprovalCard key={apr.approval_id} item={apr} />
      ))}
    </div>
  );
}
