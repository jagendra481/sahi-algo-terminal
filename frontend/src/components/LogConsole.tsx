import { useState } from "react";
import { Terminal, Trash2 } from "lucide-react";
import { useTerminalStore } from "../store/useTerminalStore";

export function LogConsole() {
  const { logs, clearLogs } = useTerminalStore();
  const [filter, setFilter] = useState<string>("ALL");

  const visible = logs.filter((l) => filter === "ALL" || l.level === filter);

  return (
    <div className="flex flex-col rounded-md border border-slate-200 bg-white dark:border-[#1E222D] dark:bg-[#131722]">
      <div className="flex items-center justify-between border-b border-slate-200 px-3 py-2 dark:border-[#1E222D]">
        <div className="flex items-center gap-2">
          <Terminal className="h-3.5 w-3.5 text-slate-400" />
          <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-600 dark:text-slate-300">
            Live Event Console
          </h3>
        </div>
        <div className="flex items-center gap-1.5">
          {(["ALL", "INFO", "WARNING", "ERROR"] as const).map((lvl) => (
            <button
              key={lvl}
              onClick={() => setFilter(lvl)}
              className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                filter === lvl
                  ? "bg-blue-600/20 text-blue-400"
                  : "text-slate-600 hover:text-slate-900 dark:text-slate-500 dark:hover:text-slate-300"
              }`}
            >
              {lvl}
            </button>
          ))}
          <button
            onClick={clearLogs}
            className="ml-1 rounded p-1 text-slate-400 hover:bg-slate-100 dark:hover:bg-[#1E222D]"
            title="Clear console"
          >
            <Trash2 className="h-3 w-3" />
          </button>
        </div>
      </div>

      <div className="h-56 overflow-y-auto bg-slate-50 p-2 font-mono text-[11px] dark:bg-[#0B0E14]">
        {visible.length === 0 ? (
          <div className="py-6 text-center text-slate-500">No events logged yet.</div>
        ) : (
          visible.map((l) => {
            const ts = new Date(l.timestamp).toLocaleTimeString("en-IN", { hour12: false });
            const levelColor =
              l.level === "ERROR"
                ? "text-red-400"
                : l.level === "WARNING"
                ? "text-amber-400"
                : "text-emerald-400";
            return (
              <div key={l.id} className="flex gap-2 border-b border-slate-200/40 py-1 dark:border-[#1E222D]/60">
                <span className="shrink-0 text-slate-500 tabular-nums">{ts}</span>
                <span className={`w-14 shrink-0 font-bold ${levelColor}`}>{l.level}</span>
                <span className="w-24 shrink-0 truncate text-blue-400">[{l.category}]</span>
                <span className="text-slate-800 dark:text-slate-200">{l.message}</span>
              </div>
            );
          })
        )}
      </div>
    </div>
  );
}
