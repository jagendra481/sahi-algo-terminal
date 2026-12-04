import { useTerminalStore } from "../store/useTerminalStore";

function formatInr(val: number): string {
  return new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    maximumFractionDigits: 2,
  }).format(val);
}

export function AccountTiles() {
  const summary = useTerminalStore((s) => s.summary);
  const positions = useTerminalStore((s) => s.positions);
  const mode = useTerminalStore((s) => s.session?.execution_mode ?? "PAPER");

  const liveUnrealised = positions.reduce((acc, p) => acc + p.unrealised_pnl, 0);
  const liveRealised = positions.reduce((acc, p) => acc + p.realised_pnl, 0);
  const dayPnl = positions.length > 0 ? liveRealised + liveUnrealised : summary.day_pnl;

  const tiles = [
    {
      label: "Available Margin",
      badge: mode,
      value: formatInr(summary.available_funds),
      sub: `Delivery (${mode}): ${formatInr(summary.available_delivery)}`,
      tone: "neutral" as const,
    },
    {
      label: "Margin Used",
      badge: mode,
      value: formatInr(summary.margin_used),
      sub: "SPAN + Exposure + Intraday",
      tone: "neutral" as const,
    },
    {
      label: "Day P&L",
      badge: null as string | null,
      value: formatInr(dayPnl),
      sub: `Real: ${formatInr(liveRealised)} | MTM: ${formatInr(liveUnrealised)}`,
      tone: dayPnl > 0 ? ("pos" as const) : dayPnl < 0 ? ("neg" as const) : ("neutral" as const),
    },
    {
      label: "Total P&L",
      badge: null as string | null,
      value: formatInr(dayPnl),
      sub: "Session Net",
      tone: dayPnl > 0 ? ("pos" as const) : dayPnl < 0 ? ("neg" as const) : ("neutral" as const),
    },
    {
      label: "Open Positions",
      badge: null as string | null,
      value: String(positions.filter((p) => p.net_qty !== 0).length),
      sub: `${positions.length} total rows`,
      tone: "neutral" as const,
    },
    {
      label: "Active Strategies",
      badge: null as string | null,
      value: String(summary.active_strategies_count),
      sub: "Engine ready (P3)",
      tone: "neutral" as const,
    },
  ];

  return (
    <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 xl:grid-cols-6">
      {tiles.map((t) => (
        <div
          key={t.label}
          className="rounded-md border border-slate-200 bg-white px-3 py-2.5 dark:border-[#1E222D] dark:bg-[#131722]"
        >
          <div className="flex items-center justify-between gap-1 text-[11px] font-medium uppercase tracking-wider text-slate-500 dark:text-slate-400">
            <span>{t.label}</span>
            {t.badge && (
              <span
                className={`rounded px-1.5 py-0.5 text-[9px] font-bold ${
                  t.badge === "PAPER"
                    ? "bg-blue-500/15 text-blue-500"
                    : "bg-emerald-500/15 text-emerald-500"
                }`}
              >
                {t.badge}
              </span>
            )}
          </div>
          <div
            className={`mt-1 text-base font-bold tabular-nums ${
              t.tone === "pos"
                ? "text-emerald-500"
                : t.tone === "neg"
                ? "text-red-500"
                : "text-slate-900 dark:text-slate-100"
            }`}
          >
            {t.value}
          </div>
          <div className="mt-0.5 truncate text-[11px] text-slate-500 tabular-nums dark:text-slate-400">
            {t.sub}
          </div>
        </div>
      ))}
    </div>
  );
}
