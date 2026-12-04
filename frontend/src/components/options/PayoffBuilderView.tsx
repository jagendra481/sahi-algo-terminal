import { useEffect, useMemo, useState } from "react";
import { AlertTriangle, Plus, Send, ShieldCheck, Trash2 } from "lucide-react";
import { api, ApiError } from "../../api/client";
import { useTerminalStore } from "../../store/useTerminalStore";
import type {
  OptionChain,
  OptionExpiryMeta,
  OptionUnderlyingPreset,
  PayoffLegDraft,
  PayoffResponse,
} from "../../types/trading";

const PRESET_TEMPLATES = [
  { id: "straddle", label: "Short Straddle" },
  { id: "strangle", label: "Short Strangle" },
  { id: "bull_call", label: "Bull Call Spread" },
  { id: "bear_put", label: "Bear Put Spread" },
  { id: "iron_condor", label: "Iron Condor" },
  { id: "iron_butterfly", label: "Iron Butterfly" },
  { id: "calendar", label: "Calendar Spread" },
  { id: "covered_call", label: "Covered Call" },
  { id: "protective_put", label: "Protective Put" },
] as const;

interface PayoffBuilderViewProps {
  chain: OptionChain | null;
  selectedUnderlying: OptionUnderlyingPreset;
  expiries: OptionExpiryMeta[];
  selectedExpiry: string;
  legs: PayoffLegDraft[];
  onChangeLegs: (legs: PayoffLegDraft[]) => void;
}

export function PayoffBuilderView({
  chain,
  selectedUnderlying,
  expiries,
  selectedExpiry,
  legs,
  onChangeLegs,
}: PayoffBuilderViewProps) {
  const { session, addToast, refreshAll } = useTerminalStore();

  const [daysOffset, setDaysOffset] = useState(0);
  const [spotRangePct, setSpotRangePct] = useState(10);
  const [payoff, setPayoff] = useState<PayoffResponse | null>(null);
  const [margin, setMargin] = useState<{
    required_margin: number;
    available_margin: number;
    affordable: boolean;
    source: string;
  } | null>(null);
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);
  const [placing, setPlacing] = useState(false);
  const [confirmLiveModal, setConfirmLiveModal] = useState(false);

  const strikeRows = chain?.strikes ?? [];
  const spot = chain?.last_price && chain.last_price > 0 ? chain.last_price : chain?.atm_strike ?? 24000;
  const maxDte = Math.max(1, chain?.dte ?? 7);

  // Build leg from strike offset around ATM index
  const makeLegFromOffset = (
    txnType: "B" | "S",
    optType: "CE" | "PE" | "FUT",
    strikeOffsetSteps: number,
    expiryOverride?: string
  ): PayoffLegDraft => {
    const exp = expiryOverride || selectedExpiry || expiries[0]?.expiry || "";
    const defaultLot = selectedUnderlying.lot_size || 1;
    if (optType === "FUT") {
      const futSym = chain?.futures?.symbol || `${selectedUnderlying.underlying_symbol}_FUT`;
      const futPx = chain?.futures?.last_price || spot;
      return {
        id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
        txn_type: txnType,
        option_type: "FUT",
        strike: Math.round(futPx),
        expiry_date: chain?.futures?.expiry || exp,
        lots: 1,
        lot_size: defaultLot,
        qty: defaultLot,
        premium: futPx,
        iv: chain?.atm_iv ?? 16,
        symbol: futSym,
        exchange_segment: selectedUnderlying.opt_segment || "NFO",
        instrument_id: chain?.futures?.instrument_id,
      };
    }

    if (strikeRows.length === 0) {
      const k = Math.round((spot + strikeOffsetSteps * 100) / 50) * 50;
      return {
        id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
        txn_type: txnType,
        option_type: optType,
        strike: k,
        expiry_date: exp,
        lots: 1,
        lot_size: defaultLot,
        qty: defaultLot,
        premium: 100,
        iv: 16,
        symbol: `${selectedUnderlying.underlying_symbol}_${k}_${optType}`,
        exchange_segment: selectedUnderlying.opt_segment || "NFO",
      };
    }

    const atm = chain?.atm_strike ?? spot;
    let atmIdx = strikeRows.findIndex((r) => r.strike === atm);
    if (atmIdx < 0) {
      atmIdx = strikeRows.reduce(
        (best, r, idx) =>
          Math.abs(r.strike - atm) < Math.abs(strikeRows[best].strike - atm) ? idx : best,
        0
      );
    }
    const targetIdx = Math.max(0, Math.min(strikeRows.length - 1, atmIdx + strikeOffsetSteps));
    const row = strikeRows[targetIdx];
    const legData = optType === "CE" ? row.ce : row.pe;
    const lot = legData?.lot_size || defaultLot;
    return {
      id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
      txn_type: txnType,
      option_type: optType,
      strike: row.strike,
      expiry_date: exp,
      lots: 1,
      lot_size: lot,
      qty: lot,
      premium: legData?.last_trade_price && legData.last_trade_price > 0 ? legData.last_trade_price : 50,
      iv: legData?.implied_volatility ?? chain?.atm_iv ?? 16,
      symbol: legData?.symbol || `${selectedUnderlying.underlying_symbol}_${row.strike}_${optType}`,
      exchange_segment: (legData?.exchange_segment as "NFO" | "BFO") || selectedUnderlying.opt_segment || "NFO",
      instrument_id: legData?.instrument_id,
    };
  };

  const applyTemplate = (tplId: (typeof PRESET_TEMPLATES)[number]["id"]) => {
    const nextExp = expiries[1]?.expiry || selectedExpiry;
    let built: PayoffLegDraft[] = [];
    switch (tplId) {
      case "straddle":
        built = [makeLegFromOffset("S", "CE", 0), makeLegFromOffset("S", "PE", 0)];
        break;
      case "strangle":
        built = [makeLegFromOffset("S", "CE", 2), makeLegFromOffset("S", "PE", -2)];
        break;
      case "bull_call":
        built = [makeLegFromOffset("B", "CE", 0), makeLegFromOffset("S", "CE", 2)];
        break;
      case "bear_put":
        built = [makeLegFromOffset("B", "PE", 0), makeLegFromOffset("S", "PE", -2)];
        break;
      case "iron_condor":
        built = [
          makeLegFromOffset("B", "PE", -4),
          makeLegFromOffset("S", "PE", -2),
          makeLegFromOffset("S", "CE", 2),
          makeLegFromOffset("B", "CE", 4),
        ];
        break;
      case "iron_butterfly":
        built = [
          makeLegFromOffset("B", "PE", -3),
          makeLegFromOffset("S", "PE", 0),
          makeLegFromOffset("S", "CE", 0),
          makeLegFromOffset("B", "CE", 3),
        ];
        break;
      case "calendar":
        built = [
          makeLegFromOffset("S", "CE", 0, selectedExpiry),
          makeLegFromOffset("B", "CE", 0, nextExp),
        ];
        break;
      case "covered_call":
        built = [makeLegFromOffset("B", "FUT", 0), makeLegFromOffset("S", "CE", 2)];
        break;
      case "protective_put":
        built = [makeLegFromOffset("B", "FUT", 0), makeLegFromOffset("B", "PE", -2)];
        break;
    }
    onChangeLegs(built);
  };

  // Recalculate payoff + margin whenever legs / simulation params change
  useEffect(() => {
    let cancelled = false;
    if (legs.length === 0) {
      setPayoff(null);
      setMargin(null);
      return;
    }
    const timer = window.setTimeout(async () => {
      try {
        const [pRes, mRes] = await Promise.all([
          api.calculatePayoff({
            legs: legs.map((l) => ({
              txn_type: l.txn_type,
              option_type: l.option_type,
              strike: l.strike,
              premium: l.premium,
              qty: l.qty,
              iv: l.iv,
              expiry_date: l.expiry_date,
            })),
            spot,
            days_offset: daysOffset,
            spot_range_pct: spotRangePct / 100,
          }),
          api.quoteOptionBasketMargin(
            legs.map((l) => ({
              exchange_segment: l.exchange_segment,
              symbol: l.symbol,
              txn_type: l.txn_type,
              qty: l.qty,
              order_type: "MKT",
              product: "M",
              price: l.premium,
              strike: l.strike,
            }))
          ),
        ]);
        if (!cancelled) {
          setPayoff(pRes);
          setMargin(mRes);
        }
      } catch {
        // ignore transient calculation error
      }
    }, 150);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [legs, spot, daysOffset, spotRangePct]);

  const updateLeg = (id: string, patch: Partial<PayoffLegDraft>) => {
    onChangeLegs(
      legs.map((l) => {
        if (l.id !== id) return l;
        const next = { ...l, ...patch };
        // Re-sync contract details if strike or option_type changed and chain has match
        if ((patch.strike !== undefined || patch.option_type !== undefined) && next.option_type !== "FUT") {
          const row = strikeRows.find((r) => r.strike === next.strike);
          const legInfo = next.option_type === "CE" ? row?.ce : row?.pe;
          if (legInfo) {
            next.symbol = legInfo.symbol || next.symbol;
            next.premium = legInfo.last_trade_price || next.premium;
            next.iv = legInfo.implied_volatility ?? next.iv;
            next.lot_size = legInfo.lot_size || next.lot_size;
            next.instrument_id = legInfo.instrument_id;
          }
        }
        next.qty = Math.max(1, next.lots) * Math.max(1, next.lot_size);
        return next;
      })
    );
  };

  const executeBasket = async (confirmLive: boolean) => {
    setPlacing(true);
    try {
      const res = await api.placeOptionBasket({
        legs: legs.map((l) => ({
          exchange_segment: l.exchange_segment,
          symbol: l.symbol,
          txn_type: l.txn_type,
          qty: l.qty,
          order_type: "MKT",
          product: "M",
          price: l.premium,
          reference_ltp: l.premium,
          strike: l.strike,
        })),
        confirm_live: confirmLive,
      });
      setConfirmLiveModal(false);
      addToast({
        type: "success",
        title: `Basket Placed (${res.execution_mode})`,
        message: `${res.legs_placed.length} legs routed safely (BUY legs first).`,
      });
      await refreshAll();
    } catch (err) {
      addToast({
        type: "error",
        title: "Basket Execution Failed",
        message: err instanceof ApiError ? err.message : "Failed to place basket",
      });
    } finally {
      setPlacing(false);
    }
  };

  const handlePlaceAll = () => {
    if (legs.length === 0) return;
    if (session?.execution_mode === "LIVE") {
      setConfirmLiveModal(true);
    } else {
      executeBasket(false);
    }
  };

  // SVG payoff chart scaling
  const grid = payoff?.grid ?? [];
  const chartMeta = useMemo(() => {
    if (grid.length < 2) return null;
    const allY = grid.flatMap((g) => [g.expiry_pnl, g.t0_pnl, 0]);
    const minY = Math.min(...allY);
    const maxY = Math.max(...allY);
    const spanY = Math.max(100, maxY - minY);
    const minX = grid[0].spot;
    const maxX = grid[grid.length - 1].spot;
    const spanX = Math.max(1, maxX - minX);
    const toX = (s: number) => 35 + ((s - minX) / spanX) * 580;
    const toY = (v: number) => 175 - ((v - minY) / spanY) * 145;
    return { minY, maxY, minX, maxX, toX, toY, zeroY: toY(0), spotX: toX(spot) };
  }, [grid, spot]);

  const orderedPreview = useMemo(
    () => [...legs].sort((a, b) => (a.txn_type === "B" ? 0 : 1) - (b.txn_type === "B" ? 0 : 1)),
    [legs]
  );

  return (
    <div className="space-y-3 text-xs">
      {/* Preset Strategy Templates */}
      <div className="rounded-md border border-slate-200 bg-white p-3 dark:border-[#1E222D] dark:bg-[#131722]">
        <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
          <span className="font-bold uppercase tracking-wider text-slate-600 dark:text-slate-400">
            Preset Option Strategies ({selectedUnderlying.underlying_symbol} · Spot ₹{spot.toFixed(2)})
          </span>
          <div className="flex items-center gap-2">
            <button
              onClick={() => onChangeLegs([...legs, makeLegFromOffset("B", "CE", 0)])}
              className="flex items-center gap-1 rounded bg-blue-600 px-2.5 py-1 font-semibold text-white hover:bg-blue-500"
            >
              <Plus className="h-3 w-3" /> Add Leg
            </button>
            <button
              onClick={() => onChangeLegs([])}
              disabled={legs.length === 0}
              className="rounded border border-slate-300 px-2.5 py-1 text-slate-600 hover:bg-slate-100 disabled:opacity-40 dark:border-[#1E222D] dark:text-slate-300 dark:hover:bg-[#1E222D]"
            >
              Clear
            </button>
          </div>
        </div>
        <div className="flex flex-wrap gap-1.5">
          {PRESET_TEMPLATES.map((tpl) => (
            <button
              key={tpl.id}
              onClick={() => applyTemplate(tpl.id)}
              className="rounded border border-slate-300 bg-slate-50 px-2.5 py-1 font-medium text-slate-700 hover:border-blue-500 hover:text-blue-600 dark:border-[#1E222D] dark:bg-[#0B0E14] dark:text-slate-200 dark:hover:text-blue-400"
            >
              {tpl.label}
            </button>
          ))}
        </div>
      </div>

      {/* Main Layout: Payoff Chart & Metrics + Leg Builder */}
      <div className="grid grid-cols-1 gap-3 xl:grid-cols-12">
        {/* Left: Interactive Payoff Diagram & Summary Metrics */}
        <div className="space-y-3 rounded-md border border-slate-200 bg-white p-3 xl:col-span-7 dark:border-[#1E222D] dark:bg-[#131722]">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h4 className="font-bold uppercase text-slate-600 dark:text-slate-400">
              Strategy Payoff Curve (Expiry vs T+{daysOffset})
            </h4>
            <div className="flex items-center gap-3 text-[11px]">
              <label className="flex items-center gap-1.5">
                <span className="text-slate-500">Target Day (+{daysOffset}d):</span>
                <input
                  type="range"
                  min={0}
                  max={maxDte}
                  step={1}
                  value={daysOffset}
                  onChange={(e) => setDaysOffset(Number(e.target.value))}
                  className="w-24 accent-blue-600"
                />
              </label>
              <label className="flex items-center gap-1.5">
                <span className="text-slate-500">Range ±{spotRangePct}%:</span>
                <input
                  type="range"
                  min={4}
                  max={25}
                  step={1}
                  value={spotRangePct}
                  onChange={(e) => setSpotRangePct(Number(e.target.value))}
                  className="w-20 accent-blue-600"
                />
              </label>
            </div>
          </div>

          {!chartMeta ? (
            <div className="py-16 text-center text-slate-500">
              Select a preset strategy above or click <strong>+ Add Leg</strong> / <strong>+</strong> from Option Chain.
            </div>
          ) : (
            <div className="space-y-2">
              <svg
                viewBox="0 0 640 205"
                className="h-56 w-full rounded border border-slate-200 bg-slate-50 p-1 dark:border-[#1E222D] dark:bg-[#0B0E14]"
                onMouseLeave={() => setHoverIdx(null)}
              >
                {/* Zero Profit Line */}
                <line x1={35} y1={chartMeta.zeroY} x2={615} y2={chartMeta.zeroY} stroke="#64748B" strokeWidth="1" strokeDasharray="4,3" />
                {/* Current Spot Marker */}
                <line x1={chartMeta.spotX} y1={15} x2={chartMeta.spotX} y2={185} stroke="#3B82F6" strokeWidth="1" strokeDasharray="3,2" />

                {/* T+N Theoretical Curve */}
                <polyline
                  fill="none"
                  stroke="#38BDF8"
                  strokeWidth="1.8"
                  strokeDasharray="5,3"
                  points={grid
                    .map((g) => `${chartMeta.toX(g.spot).toFixed(1)},${chartMeta.toY(g.t0_pnl).toFixed(1)}`)
                    .join(" ")}
                />

                {/* At Expiry Payoff Curve */}
                <polyline
                  fill="none"
                  stroke="#10B981"
                  strokeWidth="2.4"
                  points={grid
                    .map((g) => `${chartMeta.toX(g.spot).toFixed(1)},${chartMeta.toY(g.expiry_pnl).toFixed(1)}`)
                    .join(" ")}
                />

                {/* Breakeven Dots */}
                {payoff?.breakevens.map((be) => (
                  <g key={be}>
                    <circle cx={chartMeta.toX(be)} cy={chartMeta.zeroY} r={4} fill="#F59E0B" />
                    <text x={chartMeta.toX(be)} y={chartMeta.zeroY - 8} textAnchor="middle" fontSize="9" fill="#F59E0B">
                      BE {be}
                    </text>
                  </g>
                ))}

                {/* Interactive hover slices */}
                {grid.map((g, idx) => (
                  <rect
                    key={g.spot}
                    x={chartMeta.toX(g.spot) - 4}
                    y={15}
                    width={8}
                    height={170}
                    fill="transparent"
                    onMouseEnter={() => setHoverIdx(idx)}
                  />
                ))}

                {hoverIdx !== null && grid[hoverIdx] && (
                  <line
                    x1={chartMeta.toX(grid[hoverIdx].spot)}
                    y1={15}
                    x2={chartMeta.toX(grid[hoverIdx].spot)}
                    y2={185}
                    stroke="#94A3B8"
                    strokeWidth="1"
                  />
                )}

                <text x={36} y={14} fontSize="9" fill="#94A3B8">Max ₹{chartMeta.maxY.toFixed(0)}</text>
                <text x={36} y={194} fontSize="9" fill="#94A3B8">Min ₹{chartMeta.minY.toFixed(0)}</text>
                <text x={chartMeta.spotX} y={194} textAnchor="middle" fontSize="9" fill="#3B82F6">
                  Spot {spot.toFixed(0)}
                </text>
              </svg>

              <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
                <div className="flex gap-4 text-slate-500">
                  <span className="flex items-center gap-1"><span className="inline-block h-0.5 w-3 bg-emerald-500" /> Expiry Payoff</span>
                  <span className="flex items-center gap-1"><span className="inline-block h-0.5 w-3 border-t-2 border-dashed border-sky-400" /> T+{daysOffset} Curve</span>
                  <span className="flex items-center gap-1"><span className="inline-block h-2 w-2 rounded-full bg-amber-500" /> Breakeven</span>
                </div>
                {hoverIdx !== null && grid[hoverIdx] && (
                  <div className="font-mono font-semibold">
                    Spot ₹{grid[hoverIdx].spot.toFixed(0)} · Expiry P&L{" "}
                    <span className={grid[hoverIdx].expiry_pnl >= 0 ? "text-emerald-600 dark:text-emerald-400" : "text-red-600 dark:text-red-400"}>
                      ₹{grid[hoverIdx].expiry_pnl.toFixed(0)}
                    </span>{" "}
                    · T+{daysOffset}{" "}
                    <span className={grid[hoverIdx].t0_pnl >= 0 ? "text-emerald-600 dark:text-emerald-400" : "text-red-600 dark:text-red-400"}>
                      ₹{grid[hoverIdx].t0_pnl.toFixed(0)}
                    </span>
                  </div>
                )}
              </div>
            </div>
          )}

          {/* Payoff & Portfolio Greeks Metrics */}
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
            <div className="rounded border border-slate-200 bg-slate-50 p-2 dark:border-[#1E222D] dark:bg-[#0B0E14]">
              <div className="text-[10px] uppercase text-slate-500">Max Profit</div>
              <div className="font-mono font-bold text-emerald-600 dark:text-emerald-400">
                {payoff ? (payoff.max_profit === null ? "Unlimited" : `₹${payoff.max_profit.toLocaleString()}`) : "—"}
              </div>
            </div>
            <div className="rounded border border-slate-200 bg-slate-50 p-2 dark:border-[#1E222D] dark:bg-[#0B0E14]">
              <div className="text-[10px] uppercase text-slate-500">Max Loss</div>
              <div className="font-mono font-bold text-red-600 dark:text-red-400">
                {payoff ? (payoff.max_loss === null ? "Unlimited" : `₹${payoff.max_loss.toLocaleString()}`) : "—"}
              </div>
            </div>
            <div className="rounded border border-slate-200 bg-slate-50 p-2 dark:border-[#1E222D] dark:bg-[#0B0E14]">
              <div className="text-[10px] uppercase text-slate-500">Net Premium</div>
              <div className="font-mono font-bold">
                {payoff
                  ? `${payoff.net_premium >= 0 ? "Cr" : "Dr"} ₹${Math.abs(payoff.net_premium).toLocaleString()}`
                  : "—"}
              </div>
            </div>
            <div className="rounded border border-slate-200 bg-slate-50 p-2 dark:border-[#1E222D] dark:bg-[#0B0E14]">
              <div className="text-[10px] uppercase text-slate-500">Breakevens</div>
              <div className="truncate font-mono font-bold">
                {payoff?.breakevens.length ? payoff.breakevens.join(", ") : "—"}
              </div>
            </div>
            <div className="rounded border border-slate-200 bg-slate-50 p-2 dark:border-[#1E222D] dark:bg-[#0B0E14]">
              <div className="text-[10px] uppercase text-slate-500">Margin ({margin?.source === "sahi_basket_margin" ? "Sahi" : "Est."})</div>
              <div className="font-mono font-bold text-blue-600 dark:text-blue-400">
                {margin ? `₹${margin.required_margin.toLocaleString()}` : "—"}
              </div>
            </div>
          </div>

          {payoff && (
            <div className="flex flex-wrap gap-4 rounded border border-slate-200 bg-slate-50 px-3 py-1.5 font-mono text-[11px] dark:border-[#1E222D] dark:bg-[#0B0E14]">
              <span>Portfolio Greeks:</span>
              <span>Δ {payoff.total_greeks.delta.toFixed(2)}</span>
              <span>Γ {payoff.total_greeks.gamma.toFixed(4)}</span>
              <span>Θ {payoff.total_greeks.theta.toFixed(1)}/day</span>
              <span>V {payoff.total_greeks.vega.toFixed(1)}</span>
            </div>
          )}
        </div>

        {/* Right: Editable Legs & Basket Order Execution */}
        <div className="flex flex-col justify-between space-y-3 rounded-md border border-slate-200 bg-white p-3 xl:col-span-5 dark:border-[#1E222D] dark:bg-[#131722]">
          <div className="space-y-2">
            <h4 className="font-bold uppercase text-slate-600 dark:text-slate-400">
              Strategy Legs ({legs.length})
            </h4>
            {legs.length === 0 ? (
              <div className="py-10 text-center text-slate-500">No legs added yet.</div>
            ) : (
              <div className="max-h-72 space-y-1.5 overflow-y-auto pr-1">
                {legs.map((leg) => (
                  <div
                    key={leg.id}
                    className="grid grid-cols-[54px_62px_88px_64px_70px_28px] items-center gap-1.5 rounded border border-slate-200 bg-slate-50 p-1.5 dark:border-[#1E222D] dark:bg-[#0B0E14]"
                  >
                    <button
                      onClick={() => updateLeg(leg.id, { txn_type: leg.txn_type === "B" ? "S" : "B" })}
                      className={`rounded py-1 font-bold text-white ${
                        leg.txn_type === "B" ? "bg-emerald-600" : "bg-red-600"
                      }`}
                    >
                      {leg.txn_type === "B" ? "BUY" : "SELL"}
                    </button>

                    <select
                      value={leg.option_type}
                      onChange={(e) => updateLeg(leg.id, { option_type: e.target.value as "CE" | "PE" | "FUT" })}
                      className="rounded border border-slate-300 bg-white px-1 py-1 font-semibold dark:border-[#1E222D] dark:bg-[#131722]"
                    >
                      <option value="CE">CE</option>
                      <option value="PE">PE</option>
                      <option value="FUT">FUT</option>
                    </select>

                    {leg.option_type === "FUT" || strikeRows.length === 0 ? (
                      <input
                        type="number"
                        value={leg.strike}
                        onChange={(e) => updateLeg(leg.id, { strike: Number(e.target.value) })}
                        className="rounded border border-slate-300 bg-white px-1.5 py-1 font-mono dark:border-[#1E222D] dark:bg-[#131722]"
                      />
                    ) : (
                      <select
                        value={leg.strike}
                        onChange={(e) => updateLeg(leg.id, { strike: Number(e.target.value) })}
                        className="rounded border border-slate-300 bg-white px-1 py-1 font-mono dark:border-[#1E222D] dark:bg-[#131722]"
                      >
                        {strikeRows.map((r) => (
                          <option key={r.strike} value={r.strike}>
                            {r.strike.toFixed(0)}
                          </option>
                        ))}
                      </select>
                    )}

                    <input
                      type="number"
                      min={1}
                      value={leg.lots}
                      onChange={(e) => updateLeg(leg.id, { lots: Math.max(1, Number(e.target.value)) })}
                      title={`Lots (${leg.lot_size}/lot = ${leg.qty} qty)`}
                      className="rounded border border-slate-300 bg-white px-1.5 py-1 font-mono dark:border-[#1E222D] dark:bg-[#131722]"
                    />

                    <input
                      type="number"
                      step="0.05"
                      value={leg.premium}
                      onChange={(e) => updateLeg(leg.id, { premium: Number(e.target.value) })}
                      title="Option Premium ₹"
                      className="rounded border border-slate-300 bg-white px-1.5 py-1 font-mono dark:border-[#1E222D] dark:bg-[#131722]"
                    />

                    <button
                      onClick={() => onChangeLegs(legs.filter((x) => x.id !== leg.id))}
                      className="flex items-center justify-center rounded p-1 text-slate-400 hover:bg-red-500/15 hover:text-red-500"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* Safe Basket Placement Bar */}
          <div className="space-y-2 border-t border-slate-200 pt-3 dark:border-[#1E222D]">
            <div className="flex items-center justify-between text-[11px] text-slate-500">
              <span className="flex items-center gap-1">
                <ShieldCheck className="h-3.5 w-3.5 text-emerald-500" />
                Order sequence: BUY legs first (margin hedge), then SELL legs
              </span>
              <span className="font-mono font-bold">
                Mode: {session?.execution_mode ?? "PAPER"}
              </span>
            </div>
            <button
              onClick={handlePlaceAll}
              disabled={placing || legs.length === 0}
              className={`flex w-full items-center justify-center gap-1.5 rounded py-2 font-bold text-white disabled:opacity-40 ${
                session?.execution_mode === "LIVE"
                  ? "bg-red-600 hover:bg-red-500"
                  : "bg-blue-600 hover:bg-blue-500"
              }`}
            >
              <Send className="h-3.5 w-3.5" />
              Place All {legs.length} Legs ({session?.execution_mode ?? "PAPER"})
            </button>
          </div>
        </div>
      </div>

      {/* Live Execution Confirmation Modal */}
      {confirmLiveModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4">
          <div className="w-full max-w-md rounded-lg border border-red-500/40 bg-white p-5 text-slate-900 shadow-2xl dark:bg-[#131722] dark:text-slate-100">
            <div className="flex items-center gap-2 text-red-600 dark:text-red-400">
              <AlertTriangle className="h-5 w-5" />
              <h3 className="text-sm font-bold">Confirm LIVE Basket Execution</h3>
            </div>
            <p className="mt-2 text-xs text-slate-600 dark:text-slate-300">
              You are about to send {orderedPreview.length} real option orders to Sahi (BUY legs first for margin benefit):
            </p>
            <div className="mt-2 max-h-40 space-y-1 overflow-y-auto rounded border border-slate-200 bg-slate-50 p-2 font-mono text-[11px] dark:border-[#1E222D] dark:bg-[#0B0E14]">
              {orderedPreview.map((l, i) => (
                <div key={l.id} className="flex justify-between">
                  <span>{i + 1}. {l.txn_type === "B" ? "BUY" : "SELL"} {l.symbol}</span>
                  <span>Qty {l.qty}</span>
                </div>
              ))}
            </div>
            <div className="mt-4 flex justify-end gap-2">
              <button
                onClick={() => setConfirmLiveModal(false)}
                className="rounded border border-slate-300 px-3 py-1.5 text-xs dark:border-[#1E222D]"
              >
                Cancel
              </button>
              <button
                onClick={() => executeBasket(true)}
                disabled={placing}
                className="rounded bg-red-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-red-500"
              >
                Confirm & Place All
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
