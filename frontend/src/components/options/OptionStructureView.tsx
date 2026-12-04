import { useEffect, useState } from "react";
import { RefreshCw } from "lucide-react";
import { api } from "../../api/client";
import type { OptionStructureResponse } from "../../types/trading";

interface OptionStructureViewProps {
  underlyingId: number;
  underlyingSymbol: string;
  expiry: string;
}

export function OptionStructureView({
  underlyingId,
  underlyingSymbol,
  expiry,
}: OptionStructureViewProps) {
  const [data, setData] = useState<OptionStructureResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);
  const [buildupFilter, setBuildupFilter] = useState<string>("ALL");

  const loadStructure = async () => {
    setLoading(true);
    try {
      const res = await api.getOptionStructure(underlyingId, underlyingSymbol, expiry || undefined);
      setData(res);
    } catch {
      // keep existing state on transient errors
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadStructure();
  }, [underlyingId, underlyingSymbol, expiry]);

  const rows = data?.by_strike ?? [];
  const maxOi = Math.max(1, ...rows.flatMap((r) => [r.ce_oi, r.pe_oi]));
  const maxAbsChg = Math.max(1, ...rows.flatMap((r) => [Math.abs(r.ce_oi_change), Math.abs(r.pe_oi_change)]));

  const ivPoints = rows.flatMap((r) => [r.ce_iv ?? 0, r.pe_iv ?? 0]).filter((v) => v > 0);
  const minIv = ivPoints.length > 0 ? Math.max(0, Math.min(...ivPoints) - 2) : 0;
  const maxIv = ivPoints.length > 0 ? Math.max(...ivPoints) + 2 : 30;
  const ivSpan = Math.max(1, maxIv - minIv);

  const series = data?.intraday_series ?? [];
  const pcrVals = series.map((s) => s.pcr_oi);
  const minPcr = pcrVals.length > 0 ? Math.min(...pcrVals) * 0.95 : 0;
  const maxPcr = pcrVals.length > 0 ? Math.max(...pcrVals) * 1.05 : 2;
  const pcrSpan = Math.max(0.1, maxPcr - minPcr);

  const atmIvVals = series.map((s) => s.atm_iv).filter((v): v is number => v !== null && v > 0);
  const minAtmIv = atmIvVals.length > 0 ? Math.min(...atmIvVals) - 1 : 5;
  const maxAtmIv = atmIvVals.length > 0 ? Math.max(...atmIvVals) + 1 : 25;
  const atmIvSpan = Math.max(1, maxAtmIv - minAtmIv);

  const hovered = hoverIdx !== null ? rows[hoverIdx] : null;

  return (
    <div className="space-y-3 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-slate-200 bg-white px-3 py-2 dark:border-[#1E222D] dark:bg-[#131722]">
        <div className="flex flex-wrap items-center gap-4">
          <span className="font-bold uppercase tracking-wider text-slate-600 dark:text-slate-300">
            OI & Volatility Structure ({underlyingSymbol} · {data?.expiry || expiry || "—"})
          </span>
          <span className="font-mono text-slate-500">
            Spot: <strong className="text-blue-600 dark:text-blue-400">{data?.spot?.toFixed(2) ?? "—"}</strong>
          </span>
          <span className="font-mono text-slate-500">
            ATM: <strong>{data?.atm_strike ? data.atm_strike.toFixed(0) : "—"}</strong>
          </span>
          <span className="font-mono text-slate-500">
            Max Pain: <strong>{data?.max_pain ? data.max_pain.toFixed(0) : "—"}</strong>
          </span>
          <span className="font-mono text-slate-500">
            PCR: <strong>{data?.pcr_oi?.toFixed(2) ?? "—"}</strong>
          </span>
        </div>
        <button
          onClick={loadStructure}
          disabled={loading}
          className="flex items-center gap-1 rounded border border-slate-300 px-2.5 py-1 hover:bg-slate-100 dark:border-[#1E222D] dark:hover:bg-[#1E222D]"
        >
          <RefreshCw className={`h-3 w-3 ${loading ? "animate-spin" : ""}`} /> Refresh
        </button>
      </div>

      {/* Top Row: Open Interest by Strike & Change in OI */}
      <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
        <div className="rounded-md border border-slate-200 bg-white p-3 dark:border-[#1E222D] dark:bg-[#131722]">
          <div className="mb-2 flex items-center justify-between">
            <h4 className="font-bold uppercase text-slate-600 dark:text-slate-400">
              Open Interest by Strike (CE vs PE)
            </h4>
            {hovered && (
              <span className="font-mono text-[11px]">
                {hovered.strike}: CE {hovered.ce_oi.toLocaleString()} | PE {hovered.pe_oi.toLocaleString()}
              </span>
            )}
          </div>
          {rows.length === 0 ? (
            <div className="py-12 text-center text-slate-500">No strike OI data available yet.</div>
          ) : (
            <svg viewBox="0 0 640 190" className="h-48 w-full rounded bg-slate-50 p-2 dark:bg-[#0B0E14]">
              {rows.map((r, i) => {
                const slotW = 600 / rows.length;
                const x = 20 + i * slotW;
                const barW = Math.max(2, slotW * 0.38);
                const ceH = (r.ce_oi / maxOi) * 145;
                const peH = (r.pe_oi / maxOi) * 145;
                const isAtm = data?.atm_strike === r.strike;
                const isMaxPain = data?.max_pain === r.strike;
                return (
                  <g
                    key={r.strike}
                    onMouseEnter={() => setHoverIdx(i)}
                    onMouseLeave={() => setHoverIdx(null)}
                  >
                    {isAtm && <rect x={x} y={10} width={slotW} height={150} fill="rgba(59,130,246,0.12)" />}
                    {isMaxPain && (
                      <line x1={x + slotW / 2} y1={10} x2={x + slotW / 2} y2={160} stroke="#A855F7" strokeWidth="1" strokeDasharray="3,2" />
                    )}
                    <rect x={x + 1} y={160 - ceH} width={barW} height={ceH} fill="#10B981" rx={1} />
                    <rect x={x + 1 + barW} y={160 - peH} width={barW} height={peH} fill="#EF4444" rx={1} />
                    {i % Math.max(1, Math.floor(rows.length / 8)) === 0 && (
                      <text x={x + slotW / 2} y={176} textAnchor="middle" fontSize="9" fill="#94A3B8">
                        {r.strike.toFixed(0)}
                      </text>
                    )}
                  </g>
                );
              })}
            </svg>
          )}
          <div className="mt-1.5 flex gap-4 text-[10px] text-slate-500">
            <span className="flex items-center gap-1"><span className="inline-block h-2 w-2 bg-emerald-500" /> Call OI</span>
            <span className="flex items-center gap-1"><span className="inline-block h-2 w-2 bg-red-500" /> Put OI</span>
            <span className="flex items-center gap-1"><span className="inline-block h-2 w-2 bg-purple-500" /> Max Pain</span>
            <span className="flex items-center gap-1"><span className="inline-block h-2 w-2 bg-blue-500/40" /> ATM Zone</span>
          </div>
        </div>

        {/* Change in OI Bar Chart */}
        <div className="rounded-md border border-slate-200 bg-white p-3 dark:border-[#1E222D] dark:bg-[#131722]">
          <div className="mb-2 flex items-center justify-between">
            <h4 className="font-bold uppercase text-slate-600 dark:text-slate-400">
              Change in OI by Strike (+/-)
            </h4>
            {hovered && (
              <span className="font-mono text-[11px]">
                {hovered.strike}: CE {hovered.ce_oi_change.toLocaleString()} | PE {hovered.pe_oi_change.toLocaleString()}
              </span>
            )}
          </div>
          {rows.length === 0 ? (
            <div className="py-12 text-center text-slate-500">No Change-in-OI data available yet.</div>
          ) : (
            <svg viewBox="0 0 640 190" className="h-48 w-full rounded bg-slate-50 p-2 dark:bg-[#0B0E14]">
              <line x1={20} y1={85} x2={620} y2={85} stroke="#64748B" strokeWidth="1" />
              {rows.map((r, i) => {
                const slotW = 600 / rows.length;
                const x = 20 + i * slotW;
                const barW = Math.max(2, slotW * 0.38);
                const ceH = (Math.abs(r.ce_oi_change) / maxAbsChg) * 68;
                const peH = (Math.abs(r.pe_oi_change) / maxAbsChg) * 68;
                return (
                  <g key={r.strike} onMouseEnter={() => setHoverIdx(i)} onMouseLeave={() => setHoverIdx(null)}>
                    <rect
                      x={x + 1}
                      y={r.ce_oi_change >= 0 ? 85 - ceH : 85}
                      width={barW}
                      height={ceH}
                      fill="#10B981"
                    />
                    <rect
                      x={x + 1 + barW}
                      y={r.pe_oi_change >= 0 ? 85 - peH : 85}
                      width={barW}
                      height={peH}
                      fill="#EF4444"
                    />
                    {i % Math.max(1, Math.floor(rows.length / 8)) === 0 && (
                      <text x={x + slotW / 2} y={176} textAnchor="middle" fontSize="9" fill="#94A3B8">
                        {r.strike.toFixed(0)}
                      </text>
                    )}
                  </g>
                );
              })}
            </svg>
          )}
        </div>
      </div>

      {/* Middle Row: IV Skew/Smile & Intraday PCR / ATM IV */}
      <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
        <div className="rounded-md border border-slate-200 bg-white p-3 dark:border-[#1E222D] dark:bg-[#131722]">
          <h4 className="mb-2 font-bold uppercase text-slate-600 dark:text-slate-400">
            IV Skew / Smile Curve across Strikes (%)
          </h4>
          {ivPoints.length === 0 ? (
            <div className="py-10 text-center text-slate-500">IV curve will populate once option premiums arrive.</div>
          ) : (
            <svg viewBox="0 0 640 175" className="h-44 w-full rounded bg-slate-50 p-2 dark:bg-[#0B0E14]">
              <polyline
                fill="none"
                stroke="#10B981"
                strokeWidth="2"
                points={rows
                  .map((r, i) => {
                    if (r.ce_iv === null || r.ce_iv <= 0) return null;
                    const x = 25 + (i / Math.max(1, rows.length - 1)) * 590;
                    const y = 145 - ((r.ce_iv - minIv) / ivSpan) * 120;
                    return `${x.toFixed(1)},${y.toFixed(1)}`;
                  })
                  .filter(Boolean)
                  .join(" ")}
              />
              <polyline
                fill="none"
                stroke="#EF4444"
                strokeWidth="2"
                points={rows
                  .map((r, i) => {
                    if (r.pe_iv === null || r.pe_iv <= 0) return null;
                    const x = 25 + (i / Math.max(1, rows.length - 1)) * 590;
                    const y = 145 - ((r.pe_iv - minIv) / ivSpan) * 120;
                    return `${x.toFixed(1)},${y.toFixed(1)}`;
                  })
                  .filter(Boolean)
                  .join(" ")}
              />
              <text x="28" y="20" fontSize="10" fill="#94A3B8">{maxIv.toFixed(1)}%</text>
              <text x="28" y="148" fontSize="10" fill="#94A3B8">{minIv.toFixed(1)}%</text>
            </svg>
          )}
          <div className="mt-1 flex gap-4 text-[10px] text-slate-500">
            <span className="flex items-center gap-1"><span className="inline-block h-2 w-2 bg-emerald-500" /> Call IV%</span>
            <span className="flex items-center gap-1"><span className="inline-block h-2 w-2 bg-red-500" /> Put IV%</span>
          </div>
        </div>

        <div className="rounded-md border border-slate-200 bg-white p-3 dark:border-[#1E222D] dark:bg-[#131722]">
          <h4 className="mb-2 font-bold uppercase text-slate-600 dark:text-slate-400">
            Intraday PCR Trend & ATM IV vs Time ({series.length} snapshots)
          </h4>
          {series.length < 2 ? (
            <div className="py-10 text-center text-slate-500">
              Collecting live intraday PCR & ATM IV snapshots ({series.length}/2 recorded). Refresh as the session progresses.
            </div>
          ) : (
            <svg viewBox="0 0 640 175" className="h-44 w-full rounded bg-slate-50 p-2 dark:bg-[#0B0E14]">
              <polyline
                fill="none"
                stroke="#38BDF8"
                strokeWidth="2"
                points={series
                  .map((pt, i) => {
                    const x = 25 + (i / (series.length - 1)) * 590;
                    const y = 145 - ((pt.pcr_oi - minPcr) / pcrSpan) * 120;
                    return `${x.toFixed(1)},${y.toFixed(1)}`;
                  })
                  .join(" ")}
              />
              {atmIvVals.length >= 2 && (
                <polyline
                  fill="none"
                  stroke="#F59E0B"
                  strokeWidth="2"
                  points={series
                    .map((pt, i) => {
                      if (pt.atm_iv === null) return null;
                      const x = 25 + (i / (series.length - 1)) * 590;
                      const y = 145 - ((pt.atm_iv - minAtmIv) / atmIvSpan) * 120;
                      return `${x.toFixed(1)},${y.toFixed(1)}`;
                    })
                    .filter(Boolean)
                    .join(" ")}
                />
              )}
              <text x="28" y="165" fontSize="9" fill="#94A3B8">{series[0].time_label}</text>
              <text x="560" y="165" fontSize="9" fill="#94A3B8">{series[series.length - 1].time_label}</text>
            </svg>
          )}
          <div className="mt-1 flex gap-4 text-[10px] text-slate-500">
            <span className="flex items-center gap-1"><span className="inline-block h-2 w-2 bg-sky-400" /> PCR (OI)</span>
            <span className="flex items-center gap-1"><span className="inline-block h-2 w-2 bg-amber-500" /> ATM IV%</span>
          </div>
        </div>
      </div>

      {/* OI Buildup Classification */}
      <div className="rounded-md border border-slate-200 bg-white p-3 dark:border-[#1E222D] dark:bg-[#131722]">
        <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
          <h4 className="font-bold uppercase text-slate-600 dark:text-slate-400">
            Intraday OI Buildup Classification
          </h4>
          <div className="flex flex-wrap gap-1.5">
            {["ALL", "Long Buildup", "Short Buildup", "Long Unwinding", "Short Covering"].map((tag) => (
              <button
                key={tag}
                onClick={() => setBuildupFilter(tag)}
                className={`rounded px-2 py-0.5 text-[11px] font-semibold ${
                  buildupFilter === tag
                    ? "bg-blue-600 text-white"
                    : "border border-slate-300 text-slate-600 dark:border-[#1E222D] dark:text-slate-300"
                }`}
              >
                {tag} {tag !== "ALL" && `(${data?.buildup_counts?.[tag] ?? 0})`}
              </button>
            ))}
          </div>
        </div>
        <div className="max-h-56 overflow-y-auto">
          <table className="w-full text-left font-mono text-[11px]">
            <thead className="border-b border-slate-200 text-[10px] uppercase text-slate-500 dark:border-[#1E222D] dark:text-slate-400">
              <tr>
                <th className="py-1.5">Strike</th>
                <th>CE LTP</th>
                <th>CE OI Chg</th>
                <th>CE Buildup</th>
                <th>PE LTP</th>
                <th>PE OI Chg</th>
                <th>PE Buildup</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200 dark:divide-[#1E222D]">
              {rows
                .filter(
                  (r) =>
                    buildupFilter === "ALL" ||
                    r.ce_buildup === buildupFilter ||
                    r.pe_buildup === buildupFilter
                )
                .map((r) => (
                  <tr key={r.strike}>
                    <td className="py-1 font-bold">{r.strike.toFixed(0)}</td>
                    <td>{r.ce_ltp.toFixed(2)}</td>
                    <td className={r.ce_oi_change >= 0 ? "text-emerald-600 dark:text-emerald-400" : "text-red-600 dark:text-red-400"}>
                      {r.ce_oi_change.toLocaleString()}
                    </td>
                    <td>{r.ce_buildup}</td>
                    <td>{r.pe_ltp.toFixed(2)}</td>
                    <td className={r.pe_oi_change >= 0 ? "text-emerald-600 dark:text-emerald-400" : "text-red-600 dark:text-red-400"}>
                      {r.pe_oi_change.toLocaleString()}
                    </td>
                    <td>{r.pe_buildup}</td>
                  </tr>
                ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
