import { useState } from "react";
import { Edit2, Trash2 } from "lucide-react";
import { api, ApiError } from "../api/client";
import { useTerminalStore } from "../store/useTerminalStore";
import type { Order } from "../types/trading";

type SubTab = "orders" | "trades" | "holdings";

export function OrdersAndHoldingsPanel() {
  const { orders, holdings, refreshAll, addToast } = useTerminalStore();
  const [tab, setTab] = useState<SubTab>("orders");
  const [editingOrder, setEditingOrder] = useState<Order | null>(null);
  const [editPrice, setEditPrice] = useState<number>(0);
  const [editQty, setEditQty] = useState<number>(1);

  const completedOrders = orders.filter(
    (o) => o.filled_qty > 0 || o.status === "Completed" || o.status === "PartialFilled"
  );

  const handleCancel = async (orderId: string) => {
    try {
      await api.cancelOrder(orderId);
      addToast({ type: "info", title: "Order Cancelled", message: orderId });
      await refreshAll();
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : "Cancel failed";
      addToast({ type: "error", title: "Cancel failed", message: msg });
    }
  };

  const handleSaveModify = async () => {
    if (!editingOrder) return;
    try {
      await api.modifyOrder(editingOrder.order_id, {
        qty: editQty,
        price: editPrice,
      });
      addToast({ type: "success", title: "Order Modified", message: editingOrder.order_id });
      setEditingOrder(null);
      await refreshAll();
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : "Modify failed";
      addToast({ type: "error", title: "Modify failed", message: msg });
    }
  };

  return (
    <div className="flex flex-col rounded-md border border-slate-200 bg-white dark:border-[#1E222D] dark:bg-[#131722]">
      <div className="flex items-center gap-1 border-b border-slate-200 px-3 pt-2 dark:border-[#1E222D]">
        {(
          [
            { id: "orders", label: `Order Book (${orders.length})` },
            { id: "trades", label: `Executed (${completedOrders.length})` },
            { id: "holdings", label: `Holdings (${holdings.length})` },
          ] as const
        ).map((t) => (
          <button
            key={t.id}
            onClick={() => setTab(t.id)}
            className={`border-b-2 px-3 py-1.5 text-xs font-semibold transition ${
              tab === t.id
                ? "border-blue-500 text-blue-500"
                : "border-transparent text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-slate-200"
            }`}
          >
            {t.label}
          </button>
        ))}
      </div>

      <div className="max-h-72 overflow-auto">
        {tab === "orders" && (
          <table className="w-full text-left text-xs">
            <thead className="sticky top-0 bg-white text-[10px] uppercase text-slate-500 dark:bg-[#131722] dark:text-slate-400">
              <tr className="border-b border-slate-200 dark:border-[#1E222D]">
                <th className="px-3 py-2">Order ID</th>
                <th className="px-2 py-2">Symbol</th>
                <th className="px-2 py-2">Side</th>
                <th className="px-2 py-2">Type</th>
                <th className="px-2 py-2 text-right">Qty</th>
                <th className="px-2 py-2 text-right">Price</th>
                <th className="px-2 py-2">Status</th>
                <th className="px-3 py-2 text-right">Actions / Reason</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 dark:divide-[#1E222D]">
              {orders.length === 0 ? (
                <tr>
                  <td colSpan={8} className="px-3 py-8 text-center text-slate-500">
                    No orders placed today.
                  </td>
                </tr>
              ) : (
                orders.map((o) => {
                  const modifiable = o.status === "Open" || o.status === "OpenPartial";
                  return (
                    <tr key={o.order_id} className="hover:bg-slate-50 dark:hover:bg-[#1A202C]/60">
                      <td className="px-3 py-1.5 font-mono text-[11px] text-slate-400">
                        {o.order_id.slice(-10)}
                      </td>
                      <td className="px-2 py-1.5 font-medium">
                        {o.symbol}{" "}
                        <span className="text-[10px] text-slate-500">{o.exchange_segment}</span>
                      </td>
                      <td className="px-2 py-1.5">
                        <span
                          className={`rounded px-1.5 py-0.5 text-[10px] font-bold ${
                            o.txn_type === "B"
                              ? "bg-emerald-500/15 text-emerald-400"
                              : "bg-red-500/15 text-red-400"
                          }`}
                        >
                          {o.txn_type === "B" ? "BUY" : "SELL"}
                        </span>
                      </td>
                      <td className="px-2 py-1.5 font-mono text-[11px]">
                        {o.order_type}/{o.product}
                      </td>
                      <td className="px-2 py-1.5 text-right font-mono tabular-nums">
                        {o.filled_qty}/{o.qty}
                      </td>
                      <td className="px-2 py-1.5 text-right font-mono tabular-nums">
                        {(o.avg_price > 0 ? o.avg_price : o.price).toFixed(2)}
                      </td>
                      <td className="px-2 py-1.5">
                        <OrderStatusBadge status={o.status} />
                      </td>
                      <td className="px-3 py-1.5 text-right">
                        {modifiable ? (
                          <div className="inline-flex items-center gap-1">
                            <button
                              onClick={() => {
                                setEditingOrder(o);
                                setEditPrice(o.price);
                                setEditQty(o.qty);
                              }}
                              className="rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-blue-600 dark:hover:bg-[#1E222D] dark:hover:text-blue-400"
                              title="Modify order"
                            >
                              <Edit2 className="h-3 w-3" />
                            </button>
                            <button
                              onClick={() => handleCancel(o.order_id)}
                              className="rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-red-600 dark:hover:bg-[#1E222D] dark:hover:text-red-400"
                              title="Cancel order"
                            >
                              <Trash2 className="h-3 w-3" />
                            </button>
                          </div>
                        ) : (
                          <span className="text-[11px] text-red-400">
                            {o.rejection_reason ?? "—"}
                          </span>
                        )}
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        )}

        {tab === "trades" && (
          <table className="w-full text-left text-xs">
            <thead className="sticky top-0 bg-white text-[10px] uppercase text-slate-500 dark:bg-[#131722] dark:text-slate-400">
              <tr className="border-b border-slate-200 dark:border-[#1E222D]">
                <th className="px-3 py-2">Order ID</th>
                <th className="px-2 py-2">Symbol</th>
                <th className="px-2 py-2">Side</th>
                <th className="px-2 py-2 text-right">Filled Qty</th>
                <th className="px-3 py-2 text-right">Avg Price</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 dark:divide-[#1E222D]">
              {completedOrders.length === 0 ? (
                <tr>
                  <td colSpan={5} className="px-3 py-8 text-center text-slate-500">
                    No executed fills today.
                  </td>
                </tr>
              ) : (
                completedOrders.map((o) => (
                  <tr key={o.order_id}>
                    <td className="px-3 py-1.5 font-mono text-[11px] text-slate-400">
                      {o.order_id.slice(-10)}
                    </td>
                    <td className="px-2 py-1.5 font-medium">{o.symbol}</td>
                    <td className="px-2 py-1.5">{o.txn_type === "B" ? "BUY" : "SELL"}</td>
                    <td className="px-2 py-1.5 text-right font-mono tabular-nums">{o.filled_qty}</td>
                    <td className="px-3 py-1.5 text-right font-mono tabular-nums">
                      {o.avg_price.toFixed(2)}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        )}

        {tab === "holdings" && (
          <table className="w-full text-left text-xs">
            <thead className="sticky top-0 bg-white text-[10px] uppercase text-slate-500 dark:bg-[#131722] dark:text-slate-400">
              <tr className="border-b border-slate-200 dark:border-[#1E222D]">
                <th className="px-3 py-2">Symbol / ISIN</th>
                <th className="px-2 py-2 text-right">DP / T1</th>
                <th className="px-2 py-2 text-right">Auth Qty</th>
                <th className="px-2 py-2 text-right">Net Qty</th>
                <th className="px-2 py-2 text-right">Avg Price</th>
                <th className="px-2 py-2 text-right">LTP</th>
                <th className="px-3 py-2 text-right">P&L</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 dark:divide-[#1E222D]">
              {holdings.length === 0 ? (
                <tr>
                  <td colSpan={7} className="px-3 py-8 text-center text-slate-500">
                    No demat holdings found.
                  </td>
                </tr>
              ) : (
                holdings.map((h) => (
                  <tr key={h.isin}>
                    <td className="px-3 py-1.5">
                      <div className="font-medium">{h.symbol || h.isin}</div>
                      <div className="text-[10px] text-slate-500">{h.isin}</div>
                    </td>
                    <td className="px-2 py-1.5 text-right font-mono tabular-nums">
                      {h.dp_qty} / {h.t1_qty}
                    </td>
                    <td className="px-2 py-1.5 text-right font-mono tabular-nums">
                      {h.authorised_qty}
                    </td>
                    <td className="px-2 py-1.5 text-right font-mono font-semibold tabular-nums">
                      {h.net_qty}
                    </td>
                    <td className="px-2 py-1.5 text-right font-mono tabular-nums">
                      {h.net_avg_price.toFixed(2)}
                    </td>
                    <td className="px-2 py-1.5 text-right font-mono tabular-nums">
                      {h.ltp.toFixed(2)}
                    </td>
                    <td
                      className={`px-3 py-1.5 text-right font-mono font-semibold tabular-nums ${
                        h.pnl > 0 ? "text-emerald-500" : h.pnl < 0 ? "text-red-500" : ""
                      }`}
                    >
                      {h.pnl >= 0 ? "+" : ""}
                      {h.pnl.toFixed(2)}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        )}
      </div>

      {editingOrder && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4">
          <div className="w-full max-w-xs rounded-lg border border-slate-200 bg-white p-4 text-xs text-slate-900 shadow-2xl dark:border-[#1E222D] dark:bg-[#131722] dark:text-slate-100">
            <h4 className="font-bold">Modify {editingOrder.symbol}</h4>
            <div className="mt-3 space-y-2">
              <div>
                <label className="block text-[11px] text-slate-600 dark:text-slate-400">Qty</label>
                <input
                  type="number"
                  min={1}
                  value={editQty}
                  onChange={(e) => setEditQty(Number(e.target.value))}
                  className="mt-1 w-full rounded border border-slate-300 bg-slate-50 px-2 py-1.5 font-mono text-slate-900 dark:border-[#1E222D] dark:bg-[#0B0E14] dark:text-slate-100"
                />
              </div>
              <div>
                <label className="block text-[11px] text-slate-600 dark:text-slate-400">Limit Price (₹)</label>
                <input
                  type="number"
                  step="0.05"
                  value={editPrice}
                  onChange={(e) => setEditPrice(Number(e.target.value))}
                  className="mt-1 w-full rounded border border-slate-300 bg-slate-50 px-2 py-1.5 font-mono text-slate-900 dark:border-[#1E222D] dark:bg-[#0B0E14] dark:text-slate-100"
                />
              </div>
            </div>
            <div className="mt-4 flex justify-end gap-2">
              <button
                onClick={() => setEditingOrder(null)}
                className="rounded border border-slate-300 px-3 py-1 text-slate-700 hover:bg-slate-100 dark:border-[#1E222D] dark:text-slate-200 dark:hover:bg-[#1E222D]"
              >
                Cancel
              </button>
              <button
                onClick={handleSaveModify}
                className="rounded bg-blue-600 px-3 py-1 font-semibold text-white"
              >
                Save
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

function OrderStatusBadge({ status }: { status: string }) {
  const styles: Record<string, string> = {
    Completed: "bg-emerald-500/15 text-emerald-400",
    Open: "bg-blue-500/15 text-blue-400",
    OpenPartial: "bg-cyan-500/15 text-cyan-400",
    PartialFilled: "bg-amber-500/15 text-amber-400",
    Cancelled: "bg-slate-500/15 text-slate-400",
    Rejected: "bg-red-500/15 text-red-400",
  };
  return (
    <span className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${styles[status] ?? "bg-slate-500/15"}`}>
      {status}
    </span>
  );
}
