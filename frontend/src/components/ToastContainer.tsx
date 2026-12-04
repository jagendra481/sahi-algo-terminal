import { AlertCircle, CheckCircle2, Info, X } from "lucide-react";
import { useTerminalStore } from "../store/useTerminalStore";

export function ToastContainer() {
  const { toasts, dismissToast } = useTerminalStore();
  if (toasts.length === 0) return null;

  return (
    <div className="fixed bottom-4 right-4 z-50 flex w-80 flex-col gap-2">
      {toasts.map((t) => {
        const icon =
          t.type === "success" ? (
            <CheckCircle2 className="h-4 w-4 text-emerald-400" />
          ) : t.type === "error" ? (
            <AlertCircle className="h-4 w-4 text-red-400" />
          ) : t.type === "warning" ? (
            <AlertCircle className="h-4 w-4 text-amber-400" />
          ) : (
            <Info className="h-4 w-4 text-blue-400" />
          );
        return (
          <div
            key={t.id}
            className="flex items-start gap-2.5 rounded-md border border-slate-200 bg-white p-3 text-xs shadow-xl dark:border-[#1E222D] dark:bg-[#131722]"
          >
            <div className="mt-0.5 shrink-0">{icon}</div>
            <div className="flex-1">
              <div className="flex items-center gap-1.5 font-semibold">
                <span>{t.title}</span>
                {(t.count ?? 1) > 1 && (
                  <span className="rounded bg-red-500/20 px-1.5 py-0.2 font-mono text-[10px] font-bold text-red-600 dark:text-red-400">
                    ×{t.count}
                  </span>
                )}
              </div>
              {t.message && (
                <div className="mt-0.5 text-[11px] text-slate-500 dark:text-slate-400">
                  {t.message}
                </div>
              )}
            </div>
            <button
              onClick={() => dismissToast(t.id)}
              className="rounded p-0.5 text-slate-400 hover:text-slate-700 dark:hover:text-slate-200"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        );
      })}
    </div>
  );
}
