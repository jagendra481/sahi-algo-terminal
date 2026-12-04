import { useEffect, useState } from "react";
import { RefreshCw } from "lucide-react";
import { api, ApiError } from "../api/client";
import { useTerminalStore } from "../store/useTerminalStore";
import type { OptionChain } from "../types/trading";

const PRESET_UNDERLYINGS = [
  { label: "NIFTY 50", query: "Nifty 50", id: 10854 },
  { label: "BANKNIFTY", query: "Nifty Bank", id: 10855 },
  { label: "FINNIFTY", query: "Nifty Fin Service", id: 10856 },
];

export function OptionChainPage() {
  const { openOrderTicket, addToast, session } = useTerminalStore();

  const [underlyingId, setUnderlyingId] = useState<number>(10854);
  const [underlyingSymbol, setUnderlyingSymbol] = useState("NIFTY");
  const [expiries, setExpiries] = useState<string[]>([]);
  const [selectedExpiry, setSelectedExpiry] = useState<string>("");
  const [chain, setChain] = useState<OptionChain | null>(null);
  const [loading, setLoading] = useState(false);

  const loadExpiriesAndChain = async (uid: number, expiry?: string) => {
    setLoading(true);
    try {
      const expRes = await api.getOptionExpiries(uid);
      setExpiries(expRes.expiries);
      const targetExp = expiry || expRes.expiries[0] || "";
      setSelectedExpiry(targetExp);
      if (targetExp) {
        const ch = await api.getOptionChain(uid, targetExp);
        setChain(ch);
      } else {
        setChain(null);
      }
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : "Failed to load option chain";
      addToast({ type: "error", title: "Option Chain Error", message: msg });
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (session?.authenticated) {
      loadExpiriesAndChain(underlyingId);
    }
  }, [underlyingId, session?.authenticated]);

  const handlePreset = async (label: string, query: string, fallbackId: number) => {
    setUnderlyingSymbol(label.replace(" 50", ""));
    try {
      const res = await api.searchInstruments(query);
      const idx = res.instruments.find((i) => i.instrument_type === "IDX") ?? res.instruments[0];
      setUnderlyingId(idx ? idx.id : fallbackId);
    } catch {
      setUnderlyingId(fallbackId);
    }
  };

  const tradeOptionLeg = async (instrumentId: number, side: "B" | "S", ltp: number) => {
    try {
      const res = await api.searchInstruments("");
      const found = res.instruments.find((i) => i.id === instrumentId);
      openOrderTicket({
        exchange_segment: (found?.segment as "NFO" | "BFO") || "NFO",
        symbol: found?.symbol || `${underlyingSymbol}_OPT_${instrumentId}`,
        instrument_id: instrumentId,
        txn_type: side,
        qty: found?.lot_size || 65,
        lot_size: found?.lot_size || 65,
        price: ltp,
        product: "M",
      });
    } catch {
      openOrderTicket({
        exchange_segment: "NFO",
        symbol: `${underlyingSymbol}_OPT_${instrumentId}`,
        instrument_id: instrumentId,
        txn_type: side,
        qty: 65,
        lot_size: 65,
        price: ltp,
        product: "M",
      });
    }
  };

  const spot = chain?.last_price ?? 0;
  const maxOi = Math.max(
    1,
    ...(chain?.strikes.flatMap((r) => [r.ce?.open_interest ?? 0, r.pe?.open_interest ?? 0]) ?? [1])
  );

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-slate-200 bg-white px-3 py-2 dark:border-[#1E222D] dark:bg-[#131722]">
        <div className="flex flex-wrap items-center gap-2">
          {PRESET_UNDERLYINGS.map((p) => (
            <button
              key={p.label}
              onClick={() => handlePreset(p.label, p.query, p.id)}
              className={`rounded px-2.5 py-1 text-xs font-semibold ${
                underlyingSymbol === p.label.replace(" 50", "")
                  ? "bg-blue-600 text-white"
                  : "border border-slate-300 text-slate-600 hover:bg-slate-100 dark:border-[#1E222D] dark:text-slate-400 dark:hover:bg-[#1E222D]"
              }`}
            >
              {p.label}
            </button>
          ))}

          <select
            value={selectedExpiry}
            onChange={(e) => {
              setSelectedExpiry(e.target.value);
              loadExpiriesAndChain(underlyingId, e.target.value);
            }}
            className="rounded border border-slate-300 bg-slate-50 px-2.5 py-1 text-xs dark:border-[#1E222D] dark:bg-[#0B0E14]"
          >
            {expiries.length === 0 ? (
              <option value="">No expiries loaded</option>
            ) : (
              expiries.map((exp) => (
                <option key={exp} value={exp}>
                  {exp}
                </option>
              ))
            )}
          </select>

          {spot > 0 && (
            <span className="ml-2 rounded bg-blue-500/15 px-2.5 py-1 font-mono text-xs font-bold text-blue-400 tabular-nums">
              Spot: ₹{spot.toFixed(2)}
            </span>
          )}
        </div>

        <button
          onClick={() => loadExpiriesAndChain(underlyingId, selectedExpiry)}
          disabled={loading}
          className="flex items-center gap-1 rounded border border-slate-300 px-2.5 py-1 text-xs dark:border-[#1E222D]"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
          Refresh Chain
        </button>
      </div>

      {!session?.authenticated ? (
        <div className="rounded-md border border-slate-200 bg-white p-8 text-center text-xs text-slate-500 dark:border-[#1E222D] dark:bg-[#131722]">
          Connect your Sahi API key (top-right) to load live Option Chain quotes, IV, and Greeks.
        </div>
      ) : (
        <div className="overflow-x-auto rounded-md border border-slate-200 bg-white dark:border-[#1E222D] dark:bg-[#131722]">
          <table className="w-full text-center text-[11px] font-mono tabular-nums">
            <thead className="border-b border-slate-200 bg-slate-50 text-[10px] uppercase text-slate-500 dark:border-[#1E222D] dark:bg-[#0B0E14]">
              <tr>
                <th className="px-2 py-2">Call OI</th>
                <th className="px-2 py-2">IV %</th>
                <th className="px-2 py-2">Delta</th>
                <th className="px-2 py-2">Call LTP</th>
                <th className="px-2 py-2">Trade CE</th>
                <th className="bg-slate-200/70 px-3 py-2 font-bold text-slate-800 dark:bg-[#1E222D] dark:text-slate-200">
                  STRIKE
                </th>
                <th className="px-2 py-2">Trade PE</th>
                <th className="px-2 py-2">Put LTP</th>
                <th className="px-2 py-2">Delta</th>
                <th className="px-2 py-2">IV %</th>
                <th className="px-2 py-2">Put OI</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 dark:divide-[#1E222D]">
              {(chain?.strikes ?? []).map((row) => {
                const isAtm = spot > 0 && Math.abs(row.strike - spot) <= 75;
                const ceOiPct = ((row.ce?.open_interest ?? 0) / maxOi) * 100;
                const peOiPct = ((row.pe?.open_interest ?? 0) / maxOi) * 100;
                return (
                  <tr
                    key={row.strike}
                    className={isAtm ? "bg-blue-600/10" : "hover:bg-slate-50 dark:hover:bg-[#1A202C]/50"}
                  >
                    <td className="relative px-2 py-1.5">
                      <div
                        className="absolute inset-y-0 right-0 bg-emerald-500/15"
                        style={{ width: `${ceOiPct}%` }}
                      />
                      <span className="relative">{(row.ce?.open_interest ?? 0).toLocaleString()}</span>
                    </td>
                    <td className="px-2 py-1.5 text-slate-400">
                      {row.ce?.implied_volatility?.toFixed(1) ?? "—"}
                    </td>
                    <td className="px-2 py-1.5 text-slate-400">
                      {row.ce?.greeks?.delta?.toFixed(2) ?? "—"}
                    </td>
                    <td className="px-2 py-1.5 font-semibold text-emerald-400">
                      {row.ce ? row.ce.last_trade_price.toFixed(2) : "—"}
                    </td>
                    <td className="px-2 py-1.5">
                      {row.ce && (
                        <span className="inline-flex gap-1">
                          <button
                            onClick={() => tradeOptionLeg(row.ce!.instrument_id, "B", row.ce!.last_trade_price)}
                            className="rounded bg-emerald-600 px-1.5 py-0.5 text-[10px] text-white"
                          >
                            B
                          </button>
                          <button
                            onClick={() => tradeOptionLeg(row.ce!.instrument_id, "S", row.ce!.last_trade_price)}
                            className="rounded bg-red-600 px-1.5 py-0.5 text-[10px] text-white"
                          >
                            S
                          </button>
                        </span>
                      )}
                    </td>
                    <td className="bg-slate-200/40 px-3 py-1.5 font-bold dark:bg-[#1E222D]/60">
                      {row.strike.toFixed(0)}
                    </td>
                    <td className="px-2 py-1.5">
                      {row.pe && (
                        <span className="inline-flex gap-1">
                          <button
                            onClick={() => tradeOptionLeg(row.pe!.instrument_id, "B", row.pe!.last_trade_price)}
                            className="rounded bg-emerald-600 px-1.5 py-0.5 text-[10px] text-white"
                          >
                            B
                          </button>
                          <button
                            onClick={() => tradeOptionLeg(row.pe!.instrument_id, "S", row.pe!.last_trade_price)}
                            className="rounded bg-red-600 px-1.5 py-0.5 text-[10px] text-white"
                          >
                            S
                          </button>
                        </span>
                      )}
                    </td>
                    <td className="px-2 py-1.5 font-semibold text-red-400">
                      {row.pe ? row.pe.last_trade_price.toFixed(2) : "—"}
                    </td>
                    <td className="px-2 py-1.5 text-slate-400">
                      {row.pe?.greeks?.delta?.toFixed(2) ?? "—"}
                    </td>
                    <td className="px-2 py-1.5 text-slate-400">
                      {row.pe?.implied_volatility?.toFixed(1) ?? "—"}
                    </td>
                    <td className="relative px-2 py-1.5">
                      <div
                        className="absolute inset-y-0 left-0 bg-red-500/15"
                        style={{ width: `${peOiPct}%` }}
                      />
                      <span className="relative">{(row.pe?.open_interest ?? 0).toLocaleString()}</span>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
