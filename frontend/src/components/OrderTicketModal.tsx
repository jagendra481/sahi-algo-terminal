import { useEffect, useState, type FormEvent } from "react";
import { Calculator, X } from "lucide-react";
import { api, ApiError } from "../api/client";
import { useTerminalStore } from "../store/useTerminalStore";
import type { MarginQuote } from "../types/trading";

export function OrderTicketModal() {
  const { orderDraft, openOrderTicket, session, refreshAll, addToast } = useTerminalStore();

  const [txnType, setTxnType] = useState<"B" | "S">("B");
  const [segment, setSegment] = useState<"NSE" | "NFO" | "BSE" | "BFO">("NSE");
  const [symbol, setSymbol] = useState("");
  const [orderType, setOrderType] = useState<"MKT" | "LMT" | "SL-LMT" | "SL-MKT">("MKT");
  const [product, setProduct] = useState<"C" | "I" | "M" | "F">("I");
  const [validity, setValidity] = useState<"DAY" | "IOC">("DAY");
  const [variant, setVariant] = useState<"REGULAR" | "AMO">("REGULAR");
  const [qty, setQty] = useState(1);
  const [price, setPrice] = useState(0);
  const [triggerPrice, setTriggerPrice] = useState(0);
  const [marketProtection, setMarketProtection] = useState<string>("-1");
  const [margin, setMargin] = useState<MarginQuote | null>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (!orderDraft) return;
    setTxnType(orderDraft.txn_type);
    setSegment(orderDraft.exchange_segment);
    setSymbol(orderDraft.symbol);
    setQty(orderDraft.qty || orderDraft.lot_size || 1);
    setPrice(orderDraft.price || 0);
    setTriggerPrice(orderDraft.price || 0);
    if (orderDraft.product) {
      setProduct(orderDraft.product);
    } else {
      setProduct(orderDraft.exchange_segment === "NFO" || orderDraft.exchange_segment === "BFO" ? "M" : "I");
    }
    setMargin(null);
  }, [orderDraft]);

  if (!orderDraft) return null;

  const isBuy = txnType === "B";
  const needsPrice = orderType === "LMT" || orderType === "SL-LMT";
  const needsTrigger = orderType === "SL-LMT" || orderType === "SL-MKT";

  const buildPayload = () => ({
    exchange_segment: segment,
    symbol: symbol.trim().toUpperCase(),
    txn_type: txnType,
    qty: Number(qty),
    order_type: orderType,
    product,
    validity,
    price: needsPrice ? Number(price) : 0,
    trigger_price: needsTrigger ? Number(triggerPrice) : undefined,
    market_protection:
      orderType === "MKT" || orderType === "SL-MKT" ? Number(marketProtection) : undefined,
    variant,
  });

  const handleCheckMargin = async () => {
    try {
      const q = await api.quoteOrderMargin(buildPayload());
      setMargin(q);
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : "Margin quote failed";
      addToast({ type: "error", title: "Margin error", message: msg });
    }
  };

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setSubmitting(true);
    try {
      const res = await api.placeOrder({
        ...buildPayload(),
        reference_ltp: orderDraft.price || price,
      });
      addToast({
        type: "success",
        title: `${res.execution_mode} Order Placed`,
        message: `${txnType === "B" ? "BUY" : "SELL"} ${qty} ${symbol} (${res.order_ids.join(", ")})`,
      });
      openOrderTicket(null);
      await refreshAll();
    } catch (err) {
      const msg =
        err instanceof ApiError ? `${err.code}: ${err.message}` : "Order placement failed";
      addToast({ type: "error", title: "Order Rejected", message: msg });
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4">
      <div className="w-full max-w-md overflow-hidden rounded-lg border border-slate-200 bg-white shadow-2xl dark:border-[#1E222D] dark:bg-[#131722]">
        <div
          className={`flex items-center justify-between px-4 py-3 text-white ${
            isBuy ? "bg-emerald-600" : "bg-red-600"
          }`}
        >
          <div className="flex items-center gap-2 text-sm font-bold">
            <span>{isBuy ? "BUY" : "SELL"}</span>
            <span>{symbol}</span>
            <span className="rounded bg-black/25 px-1.5 py-0.5 text-[10px]">
              {segment} · {session?.execution_mode ?? "PAPER"}
            </span>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => setTxnType(isBuy ? "S" : "B")}
              className="rounded bg-white/20 px-2 py-0.5 text-[11px] font-semibold hover:bg-white/30"
            >
              Flip
            </button>
            <button type="button" onClick={() => openOrderTicket(null)}>
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        <form onSubmit={handleSubmit} className="space-y-3 p-4 text-xs">
          <div className="grid grid-cols-2 gap-2">
            <div>
              <label className="mb-1 block text-[11px] text-slate-400">Product</label>
              <select
                value={product}
                onChange={(e) => setProduct(e.target.value as "C" | "I" | "M" | "F")}
                className="w-full rounded border border-slate-300 bg-slate-50 px-2.5 py-1.5 dark:border-[#1E222D] dark:bg-[#0B0E14]"
              >
                <option value="I">Intraday (I)</option>
                {(segment === "NSE" || segment === "BSE") && (
                  <option value="C">Delivery (C)</option>
                )}
                {(segment === "NFO" || segment === "BFO") && (
                  <option value="M">Carry-Forward F&O (M)</option>
                )}
                {segment === "NSE" && <option value="F">MTF (F)</option>}
              </select>
            </div>
            <div>
              <label className="mb-1 block text-[11px] text-slate-400">Order Type</label>
              <select
                value={orderType}
                onChange={(e) =>
                  setOrderType(e.target.value as "MKT" | "LMT" | "SL-LMT" | "SL-MKT")
                }
                className="w-full rounded border border-slate-300 bg-slate-50 px-2.5 py-1.5 dark:border-[#1E222D] dark:bg-[#0B0E14]"
              >
                <option value="MKT">Market (MKT)</option>
                <option value="LMT">Limit (LMT)</option>
                <option value="SL-LMT">SL-Limit (SL-LMT)</option>
                <option value="SL-MKT">SL-Market (SL-MKT)</option>
              </select>
            </div>
          </div>

          <div className="grid grid-cols-3 gap-2">
            <div>
              <label className="mb-1 block text-[11px] text-slate-400">
                Qty {orderDraft.lot_size && orderDraft.lot_size > 1 ? `(Lot ${orderDraft.lot_size})` : ""}
              </label>
              <input
                type="number"
                min={1}
                step={orderDraft.lot_size || 1}
                value={qty}
                onChange={(e) => setQty(Number(e.target.value))}
                className="w-full rounded border border-slate-300 bg-slate-50 px-2.5 py-1.5 font-mono tabular-nums dark:border-[#1E222D] dark:bg-[#0B0E14]"
              />
            </div>

            <div>
              <label className="mb-1 block text-[11px] text-slate-400">Price (₹)</label>
              <input
                type="number"
                step="0.05"
                disabled={!needsPrice}
                value={needsPrice ? price : 0}
                onChange={(e) => setPrice(Number(e.target.value))}
                className="w-full rounded border border-slate-300 bg-slate-50 px-2.5 py-1.5 font-mono tabular-nums disabled:opacity-40 dark:border-[#1E222D] dark:bg-[#0B0E14]"
              />
            </div>

            <div>
              <label className="mb-1 block text-[11px] text-slate-400">Trigger (₹)</label>
              <input
                type="number"
                step="0.05"
                disabled={!needsTrigger}
                value={needsTrigger ? triggerPrice : 0}
                onChange={(e) => setTriggerPrice(Number(e.target.value))}
                className="w-full rounded border border-slate-300 bg-slate-50 px-2.5 py-1.5 font-mono tabular-nums disabled:opacity-40 dark:border-[#1E222D] dark:bg-[#0B0E14]"
              />
            </div>
          </div>

          <div className="grid grid-cols-3 gap-2">
            <div>
              <label className="mb-1 block text-[11px] text-slate-400">Validity</label>
              <select
                value={validity}
                onChange={(e) => setValidity(e.target.value as "DAY" | "IOC")}
                className="w-full rounded border border-slate-300 bg-slate-50 px-2.5 py-1.5 dark:border-[#1E222D] dark:bg-[#0B0E14]"
              >
                <option value="DAY">DAY</option>
                <option value="IOC">IOC</option>
              </select>
            </div>
            <div>
              <label className="mb-1 block text-[11px] text-slate-400">Variant</label>
              <select
                value={variant}
                onChange={(e) => setVariant(e.target.value as "REGULAR" | "AMO")}
                className="w-full rounded border border-slate-300 bg-slate-50 px-2.5 py-1.5 dark:border-[#1E222D] dark:bg-[#0B0E14]"
              >
                <option value="REGULAR">REGULAR</option>
                <option value="AMO">AMO</option>
              </select>
            </div>
            <div>
              <label className="mb-1 block text-[11px] text-slate-400">Mkt Prot %</label>
              <input
                type="text"
                disabled={needsPrice}
                value={marketProtection}
                onChange={(e) => setMarketProtection(e.target.value)}
                title="-1 = Sahi Auto Protection"
                className="w-full rounded border border-slate-300 bg-slate-50 px-2.5 py-1.5 font-mono disabled:opacity-40 dark:border-[#1E222D] dark:bg-[#0B0E14]"
              />
            </div>
          </div>

          {margin && (
            <div className="flex items-center justify-between rounded border border-slate-200 bg-slate-50 px-3 py-2 text-[11px] dark:border-[#1E222D] dark:bg-[#0B0E14]">
              <span>
                Req: <strong className="font-mono">₹{margin.required_margin.toLocaleString()}</strong>
              </span>
              <span>
                Avail: <strong className="font-mono">₹{margin.available_margin.toLocaleString()}</strong>
              </span>
              <span className={margin.affordable ? "text-emerald-400 font-bold" : "text-red-400 font-bold"}>
                {margin.affordable ? "OK" : "INSUFFICIENT"}
              </span>
            </div>
          )}

          <div className="flex items-center justify-between gap-2 pt-2">
            <button
              type="button"
              onClick={handleCheckMargin}
              className="flex items-center gap-1 rounded border border-slate-300 px-3 py-2 text-xs font-medium hover:bg-slate-100 dark:border-[#1E222D] dark:hover:bg-[#1E222D]"
            >
              <Calculator className="h-3.5 w-3.5" />
              Check Margin
            </button>
            <button
              type="submit"
              disabled={submitting}
              className={`flex-1 rounded px-4 py-2 text-xs font-bold text-white disabled:opacity-50 ${
                isBuy ? "bg-emerald-600 hover:bg-emerald-500" : "bg-red-600 hover:bg-red-500"
              }`}
            >
              {submitting ? "Submitting..." : `${isBuy ? "BUY" : "SELL"} ${symbol}`}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
