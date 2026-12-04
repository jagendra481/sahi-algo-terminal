import { useEffect, useMemo, useState, type FormEvent } from "react";
import { AlertTriangle, Calculator, Minus, Plus, RefreshCw, X } from "lucide-react";
import { api, ApiError } from "../api/client";
import { useTerminalStore } from "../store/useTerminalStore";
import type { MarginQuote } from "../types/trading";
import { isFnoSegment, lotsToQuantity, validateOrderQuantity } from "../utils/orderQty";

export function OrderTicketModal() {
  const {
    orderDraft,
    openOrderTicket,
    session,
    ticks,
    instrumentStale,
    instrumentLastRefreshAt,
    refreshAll,
    addToast,
  } = useTerminalStore();

  const [txnType, setTxnType] = useState<"B" | "S">("B");
  const [segment, setSegment] = useState<"NSE" | "NFO" | "BSE" | "BFO">("NSE");
  const [symbol, setSymbol] = useState("");
  const [orderType, setOrderType] = useState<"MKT" | "LMT" | "SL-LMT" | "SL-MKT">("MKT");
  const [product, setProduct] = useState<"C" | "I" | "M" | "F">("I");
  const [validity, setValidity] = useState<"DAY" | "IOC">("DAY");
  const [variant, setVariant] = useState<"REGULAR" | "AMO">("REGULAR");

  const [lotSize, setLotSize] = useState(1);
  const [lots, setLots] = useState(1);
  const [equityQty, setEquityQty] = useState(1);

  const [price, setPrice] = useState(0);
  const [triggerPrice, setTriggerPrice] = useState(0);
  const [marketProtection, setMarketProtection] = useState<string>("-1");
  const [attachProtectiveSl, setAttachProtectiveSl] = useState(true);
  const [slOrderType, setSlOrderType] = useState<"SL-MKT" | "SL-LMT">("SL-MKT");
  const [slPct, setSlPct] = useState(2.0);
  const [targetPct, setTargetPct] = useState(4.0);
  const [trailingSlPct, setTrailingSlPct] = useState(0);
  const [margin, setMargin] = useState<MarginQuote | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [syncingMaster, setSyncingMaster] = useState(false);

  // Sync draft state & resolve exact lot size from scrip master per contract
  useEffect(() => {
    if (!orderDraft) return;
    let cancelled = false;
    setTxnType(orderDraft.txn_type);
    setSegment(orderDraft.exchange_segment);
    setSymbol(orderDraft.symbol);
    setPrice(orderDraft.price || 0);
    setTriggerPrice(orderDraft.price || 0);
    setMargin(null);

    const draftLot = Math.max(1, Number(orderDraft.lot_size || 1));
    setLotSize(draftLot);
    if (isFnoSegment(orderDraft.exchange_segment) || draftLot > 1) {
      const initLots =
        orderDraft.qty && draftLot > 1
          ? Math.max(1, Math.round(orderDraft.qty / draftLot))
          : 1;
      setLots(initLots);
      setEquityQty(initLots * draftLot);
    } else {
      setEquityQty(Math.max(1, orderDraft.qty || 1));
      setLots(1);
    }

    if (orderDraft.product) {
      setProduct(orderDraft.product);
    } else {
      setProduct(isFnoSegment(orderDraft.exchange_segment) ? "M" : "I");
    }

    // Look up exact contract lot_size in scrip master so stale/missing lot_size is always corrected
    if (orderDraft.symbol) {
      api
        .searchInstruments(orderDraft.symbol, { segment: orderDraft.exchange_segment })
        .then((res) => {
          if (cancelled) return;
          const exact =
            res.instruments.find(
              (i) =>
                (i.symbol || "").toUpperCase() === orderDraft.symbol.toUpperCase() &&
                i.segment === orderDraft.exchange_segment
            ) ?? res.instruments[0];
          if (exact && exact.lot_size > 1) {
            setLotSize(exact.lot_size);
            setLots((curLots) => {
              const nextLots =
                orderDraft.qty && orderDraft.qty >= exact.lot_size && orderDraft.qty % exact.lot_size === 0
                  ? orderDraft.qty / exact.lot_size
                  : Math.max(1, curLots);
              setEquityQty(nextLots * exact.lot_size);
              return nextLots;
            });
          }
        })
        .catch(() => {});
    }
    return () => {
      cancelled = true;
    };
  }, [orderDraft]);

  const fnoMode = isFnoSegment(segment) || lotSize > 1;
  const computedQty = useMemo(
    () => (fnoMode ? lotsToQuantity(lots, lotSize) : Math.max(0, Math.floor(Number(equityQty) || 0))),
    [fnoMode, lots, lotSize, equityQty]
  );

  const qtyValidation = useMemo(
    () => validateOrderQuantity(computedQty, lotSize, fnoMode),
    [computedQty, lotSize, fnoMode]
  );

  const effectiveLtp =
    (orderDraft?.instrument_id ? ticks[orderDraft.instrument_id]?.last_trade_price : 0) ||
    price ||
    orderDraft?.price ||
    0;
  const estOrderValue = Number((computedQty * Math.max(0, effectiveLtp)).toFixed(2));

  const needsPrice = orderType === "LMT" || orderType === "SL-LMT";
  const needsTrigger = orderType === "SL-LMT" || orderType === "SL-MKT";

  const buildPayload = () => ({
    exchange_segment: segment,
    symbol: symbol.trim().toUpperCase(),
    txn_type: txnType,
    qty: Number(computedQty),
    order_type: orderType,
    product,
    validity,
    price: needsPrice ? Number(price) : 0,
    trigger_price: needsTrigger ? Number(triggerPrice) : undefined,
    market_protection:
      orderType === "MKT" || orderType === "SL-MKT" ? Number(marketProtection) : undefined,
    variant,
  });

  // Live-update estimated margin quote whenever quantity / price / product / side changes
  useEffect(() => {
    if (!orderDraft || !qtyValidation.valid) return;
    let cancelled = false;
    const t = window.setTimeout(() => {
      api
        .quoteOrderMargin(buildPayload())
        .then((q) => {
          if (!cancelled) setMargin(q);
        })
        .catch(() => {});
    }, 250);
    return () => {
      cancelled = true;
      clearTimeout(t);
    };
  }, [orderDraft?.symbol, segment, txnType, computedQty, orderType, product, price, qtyValidation.valid]);

  if (!orderDraft) return null;

  const isBuy = txnType === "B";

  const handleCheckMargin = async () => {
    if (!qtyValidation.valid) {
      addToast({ type: "error", title: "Invalid Quantity", message: qtyValidation.error ?? "" });
      return;
    }
    try {
      const q = await api.quoteOrderMargin(buildPayload());
      setMargin(q);
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : "Margin quote failed";
      addToast({ type: "error", title: "Margin error", message: msg });
    }
  };

  const handleSyncMaster = async () => {
    setSyncingMaster(true);
    try {
      const res = await api.refreshInstruments();
      addToast({
        type: "success",
        title: "Scrip Master Synced",
        message: `Updated ${res.count.toLocaleString()} instruments.`,
      });
      await refreshAll();
    } catch (err) {
      addToast({
        type: "error",
        title: "Sync Failed",
        message: err instanceof ApiError ? err.message : "Unable to sync scrip master",
      });
    } finally {
      setSyncingMaster(false);
    }
  };

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!qtyValidation.valid) {
      addToast({
        type: "error",
        title: "Invalid Order Quantity",
        message: qtyValidation.error ?? "Check quantity.",
      });
      return;
    }
    setSubmitting(true);
    try {
      const res = await api.placeOrder({
        ...buildPayload(),
        reference_ltp: effectiveLtp,
        protective: attachProtectiveSl
          ? {
              enabled: true,
              sl_order_type: slOrderType,
              sl_pct: Number(slPct) || 2.0,
              target_pct: Number(targetPct) > 0 ? Number(targetPct) : 0,
              trailing_sl_pct: Number(trailingSlPct) > 0 ? Number(trailingSlPct) : 0,
            }
          : undefined,
      });
      addToast({
        type: "success",
        title: `${res.execution_mode} Order Placed`,
        message: `${txnType === "B" ? "BUY" : "SELL"} ${computedQty} ${symbol} (${res.order_ids.join(", ")})`,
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
            <span className="truncate max-w-[180px]">{symbol}</span>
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

        <form noValidate onSubmit={handleSubmit} className="space-y-3 p-4 text-xs">
          {instrumentStale && (
            <div className="flex items-center justify-between gap-2 rounded border border-amber-500/40 bg-amber-500/10 px-2.5 py-1.5 text-[11px] text-amber-700 dark:text-amber-300">
              <span className="flex items-center gap-1.5">
                <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
                Scrip master is &gt;24h old ({instrumentLastRefreshAt ? new Date(instrumentLastRefreshAt).toLocaleDateString() : "stale"}). Sync for today&apos;s lot sizes.
              </span>
              <button
                type="button"
                onClick={handleSyncMaster}
                disabled={syncingMaster}
                className="flex items-center gap-1 rounded bg-amber-600 px-2 py-0.5 text-[10px] font-semibold text-white hover:bg-amber-500"
              >
                <RefreshCw className={`h-3 w-3 ${syncingMaster ? "animate-spin" : ""}`} /> Sync
              </button>
            </div>
          )}

          <div className="grid grid-cols-2 gap-2">
            <div>
              <label className="mb-1 block text-[11px] text-slate-600 dark:text-slate-400">Product</label>
              <select
                value={product}
                onChange={(e) => setProduct(e.target.value as "C" | "I" | "M" | "F")}
                className="w-full rounded border border-slate-300 bg-slate-50 px-2.5 py-1.5 text-slate-900 dark:border-[#1E222D] dark:bg-[#0B0E14] dark:text-slate-100"
              >
                <option value="I">Intraday (I)</option>
                {(segment === "NSE" || segment === "BSE") && (
                  <option value="C">Delivery (C)</option>
                )}
                {(segment === "NFO" || segment === "BFO") && (
                  <option value="M">Carry-Forward F&amp;O (M)</option>
                )}
                {segment === "NSE" && <option value="F">MTF (F)</option>}
              </select>
            </div>
            <div>
              <label className="mb-1 block text-[11px] text-slate-600 dark:text-slate-400">Order Type</label>
              <select
                value={orderType}
                onChange={(e) =>
                  setOrderType(e.target.value as "MKT" | "LMT" | "SL-LMT" | "SL-MKT")
                }
                className="w-full rounded border border-slate-300 bg-slate-50 px-2.5 py-1.5 text-slate-900 dark:border-[#1E222D] dark:bg-[#0B0E14] dark:text-slate-100"
              >
                <option value="MKT">Market (MKT)</option>
                <option value="LMT">Limit (LMT)</option>
                <option value="SL-LMT">SL-Limit (SL-LMT)</option>
                <option value="SL-MKT">SL-Market (SL-MKT)</option>
              </select>
            </div>
          </div>

          {/* Quantity / Lots + Price + Trigger */}
          <div className="grid grid-cols-3 gap-2">
            <div>
              <label className="mb-1 block text-[11px] text-slate-600 dark:text-slate-400">
                {fnoMode ? `Lots (Lot=${lotSize})` : "Qty"}
              </label>
              <div className="flex items-center overflow-hidden rounded border border-slate-300 bg-slate-50 dark:border-[#1E222D] dark:bg-[#0B0E14]">
                <button
                  type="button"
                  onClick={() =>
                    fnoMode
                      ? setLots((l) => Math.max(1, l - 1))
                      : setEquityQty((q) => Math.max(1, q - 1))
                  }
                  className="px-2 py-1.5 text-slate-600 hover:bg-slate-200 dark:text-slate-300 dark:hover:bg-[#1E222D]"
                  title="Decrease"
                >
                  <Minus className="h-3 w-3" />
                </button>
                <input
                  type="number"
                  min={1}
                  step={1}
                  value={fnoMode ? lots : equityQty}
                  onChange={(e) => {
                    const v = Math.floor(Number(e.target.value));
                    if (fnoMode) {
                      setLots(Number.isFinite(v) ? v : 1);
                    } else {
                      setEquityQty(Number.isFinite(v) ? v : 1);
                    }
                  }}
                  className="w-full bg-transparent px-1 py-1.5 text-center font-mono text-slate-900 outline-none tabular-nums dark:text-slate-100"
                />
                <button
                  type="button"
                  onClick={() =>
                    fnoMode ? setLots((l) => l + 1) : setEquityQty((q) => q + 1)
                  }
                  className="px-2 py-1.5 text-slate-600 hover:bg-slate-200 dark:text-slate-300 dark:hover:bg-[#1E222D]"
                  title="Increase"
                >
                  <Plus className="h-3 w-3" />
                </button>
              </div>
              {fnoMode && (
                <div className="mt-0.5 font-mono text-[10px] font-semibold text-blue-600 dark:text-blue-400">
                  {lots} lot = {computedQty} qty
                </div>
              )}
            </div>

            <div>
              <label className="mb-1 block text-[11px] text-slate-600 dark:text-slate-400">Price (₹)</label>
              <input
                type="number"
                step="0.05"
                disabled={!needsPrice}
                value={needsPrice ? price : 0}
                onChange={(e) => setPrice(Number(e.target.value))}
                className="w-full rounded border border-slate-300 bg-slate-50 px-2.5 py-1.5 font-mono text-slate-900 tabular-nums disabled:opacity-40 dark:border-[#1E222D] dark:bg-[#0B0E14] dark:text-slate-100"
              />
            </div>

            <div>
              <label className="mb-1 block text-[11px] text-slate-600 dark:text-slate-400">Trigger (₹)</label>
              <input
                type="number"
                step="0.05"
                disabled={!needsTrigger}
                value={needsTrigger ? triggerPrice : 0}
                onChange={(e) => setTriggerPrice(Number(e.target.value))}
                className="w-full rounded border border-slate-300 bg-slate-50 px-2.5 py-1.5 font-mono text-slate-900 tabular-nums disabled:opacity-40 dark:border-[#1E222D] dark:bg-[#0B0E14] dark:text-slate-100"
              />
            </div>
          </div>

          {!qtyValidation.valid && (
            <div className="rounded border border-red-500/40 bg-red-500/10 px-2.5 py-1.5 text-[11px] font-semibold text-red-600 dark:text-red-400">
              {qtyValidation.error}
            </div>
          )}

          <div className="grid grid-cols-3 gap-2">
            <div>
              <label className="mb-1 block text-[11px] text-slate-600 dark:text-slate-400">Validity</label>
              <select
                value={validity}
                onChange={(e) => setValidity(e.target.value as "DAY" | "IOC")}
                className="w-full rounded border border-slate-300 bg-slate-50 px-2.5 py-1.5 text-slate-900 dark:border-[#1E222D] dark:bg-[#0B0E14] dark:text-slate-100"
              >
                <option value="DAY">DAY</option>
                <option value="IOC">IOC</option>
              </select>
            </div>
            <div>
              <label className="mb-1 block text-[11px] text-slate-600 dark:text-slate-400">Variant</label>
              <select
                value={variant}
                onChange={(e) => setVariant(e.target.value as "REGULAR" | "AMO")}
                className="w-full rounded border border-slate-300 bg-slate-50 px-2.5 py-1.5 text-slate-900 dark:border-[#1E222D] dark:bg-[#0B0E14] dark:text-slate-100"
              >
                <option value="REGULAR">REGULAR</option>
                <option value="AMO">AMO</option>
              </select>
            </div>
            <div>
              <label className="mb-1 block text-[11px] text-slate-600 dark:text-slate-400">Mkt Prot %</label>
              <input
                type="text"
                disabled={needsPrice}
                value={marketProtection}
                onChange={(e) => setMarketProtection(e.target.value)}
                title="-1 = Sahi Auto Protection"
                className="w-full rounded border border-slate-300 bg-slate-50 px-2.5 py-1.5 font-mono text-slate-900 disabled:opacity-40 dark:border-[#1E222D] dark:bg-[#0B0E14] dark:text-slate-100"
              />
            </div>
          </div>

          {/* Broker-Side Protective SL / OCO Target Controls */}
          <div className="space-y-1.5 rounded border border-slate-200 bg-slate-50 px-3 py-2 text-[11px] dark:border-[#1E222D] dark:bg-[#0B0E14]">
            <div className="flex items-center justify-between">
              <label className="flex items-center gap-1.5 font-semibold text-slate-700 dark:text-slate-200">
                <input
                  type="checkbox"
                  checked={attachProtectiveSl}
                  onChange={(e) => setAttachProtectiveSl(e.target.checked)}
                />
                Auto Broker SL + OCO Target
              </label>
              {attachProtectiveSl && (
                <select
                  value={slOrderType}
                  onChange={(e) => setSlOrderType(e.target.value as "SL-MKT" | "SL-LMT")}
                  className="rounded border border-slate-300 bg-white px-1.5 py-0.5 text-[10px] font-semibold dark:border-[#1E222D] dark:bg-[#131722]"
                >
                  <option value="SL-MKT">SL-MKT (-1 Auto Prot)</option>
                  <option value="SL-LMT">SL-LMT (Buffered)</option>
                </select>
              )}
            </div>
            {attachProtectiveSl && (
              <div className="grid grid-cols-3 gap-2">
                <div>
                  <label className="block text-[10px] text-slate-500">SL %</label>
                  <input
                    type="number"
                    step="0.25"
                    min="0.25"
                    value={slPct}
                    onChange={(e) => setSlPct(Number(e.target.value))}
                    className="w-full rounded border border-slate-300 bg-white px-2 py-1 font-mono text-[11px] dark:border-[#1E222D] dark:bg-[#131722]"
                  />
                </div>
                <div>
                  <label className="block text-[10px] text-slate-500">Target % (0=off)</label>
                  <input
                    type="number"
                    step="0.5"
                    min="0"
                    value={targetPct}
                    onChange={(e) => setTargetPct(Number(e.target.value))}
                    className="w-full rounded border border-slate-300 bg-white px-2 py-1 font-mono text-[11px] dark:border-[#1E222D] dark:bg-[#131722]"
                  />
                </div>
                <div>
                  <label className="block text-[10px] text-slate-500">Trail % (0=off)</label>
                  <input
                    type="number"
                    step="0.25"
                    min="0"
                    value={trailingSlPct}
                    onChange={(e) => setTrailingSlPct(Number(e.target.value))}
                    className="w-full rounded border border-slate-300 bg-white px-2 py-1 font-mono text-[11px] dark:border-[#1E222D] dark:bg-[#131722]"
                  />
                </div>
              </div>
            )}
          </div>

          {/* Estimated Order Value & Margin Breakdown Panel */}
          <div className="space-y-1.5 rounded border border-slate-200 bg-slate-50 px-3 py-2 text-[11px] dark:border-[#1E222D] dark:bg-[#0B0E14]">
            <div className="flex items-center justify-between">
              <span className="flex items-center gap-1.5 font-semibold text-slate-700 dark:text-slate-300">
                Margin Breakdown
                <span
                  className={`rounded px-1.5 py-0.5 text-[9px] font-bold ${
                    (margin?.account_mode ?? session?.execution_mode ?? "PAPER") === "PAPER"
                      ? "bg-blue-500/15 text-blue-600 dark:text-blue-400"
                      : "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400"
                  }`}
                >
                  {margin?.account_mode ?? session?.execution_mode ?? "PAPER"}
                </span>
                {margin?.is_estimated && (
                  <span className="rounded bg-amber-500/15 px-1.5 py-0.5 text-[9px] font-semibold text-amber-600 dark:text-amber-400">
                    estimated
                  </span>
                )}
              </span>
              {margin ? (
                <span
                  className={
                    margin.affordable
                      ? "font-bold text-emerald-600 dark:text-emerald-400"
                      : "font-bold text-red-600 dark:text-red-400"
                  }
                >
                  {margin.affordable ? "OK" : "INSUFFICIENT"}
                </span>
              ) : (
                <span className="text-slate-400">Est. Value: ₹{estOrderValue.toLocaleString()}</span>
              )}
            </div>

            {margin ? (
              <>
                <div className="grid grid-cols-2 gap-x-3 gap-y-0.5 text-[11px]">
                  <div className="flex justify-between">
                    <span className="text-slate-500">Price used:</span>
                    <span className="font-mono font-semibold tabular-nums">
                      ₹{(margin.price_used && margin.price_used > 0 ? margin.price_used : effectiveLtp).toLocaleString()}
                    </span>
                  </div>
                  <div className="flex justify-between">
                    <span className="text-slate-500">Qty:</span>
                    <span className="font-mono font-semibold tabular-nums">{margin.qty || computedQty}</span>
                  </div>
                  <div className="flex justify-between">
                    <span className="text-slate-500">Est. Charges:</span>
                    <span className="font-mono tabular-nums">₹{(margin.charges ?? 0).toLocaleString()}</span>
                  </div>
                  <div className="flex justify-between">
                    <span className="text-slate-500">
                      Req{margin.is_estimated ? " (est.)" : ""}:
                    </span>
                    <span className="font-mono font-bold tabular-nums">
                      ₹{(margin.total_required ?? margin.required_margin).toLocaleString()}
                    </span>
                  </div>
                </div>
                <div className="flex items-center justify-between border-t border-slate-200 pt-1 dark:border-[#1E222D]">
                  <span className="text-slate-500">
                    Avail ({margin.account_mode ?? session?.execution_mode ?? "PAPER"}):
                  </span>
                  <strong className="font-mono text-slate-900 tabular-nums dark:text-slate-100">
                    ₹{margin.available_margin.toLocaleString()}
                  </strong>
                </div>
                {margin.margin_note && (
                  <div className="text-[10px] text-slate-500">{margin.margin_note}</div>
                )}
              </>
            ) : (
              <div className="flex justify-between text-slate-500">
                <span>Price: ₹{effectiveLtp.toLocaleString()}</span>
                <span>Qty: {computedQty}</span>
              </div>
            )}
          </div>

          <div className="flex items-center justify-between gap-2 pt-1">
            <button
              type="button"
              onClick={handleCheckMargin}
              className="flex items-center gap-1 rounded border border-slate-300 px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-100 dark:border-[#1E222D] dark:text-slate-200 dark:hover:bg-[#1E222D]"
            >
              <Calculator className="h-3.5 w-3.5" />
              Check Margin
            </button>
            <button
              type="submit"
              disabled={submitting || !qtyValidation.valid}
              className={`flex-1 rounded px-4 py-2 text-xs font-bold text-white disabled:opacity-50 ${
                isBuy ? "bg-emerald-600 hover:bg-emerald-500" : "bg-red-600 hover:bg-red-500"
              }`}
            >
              {submitting ? "Submitting..." : `${isBuy ? "BUY" : "SELL"} ${computedQty} ${symbol}`}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
