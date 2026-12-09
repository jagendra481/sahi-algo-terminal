import { useState } from "react";
import { LayoutGrid } from "lucide-react";
import { AccountTiles } from "../components/AccountTiles";
import { AiAnalystPanel } from "../components/AiAnalystPanel";
import { ChartPanel } from "../components/ChartPanel";
import { InstrumentSearchBar } from "../components/InstrumentSearchBar";
import { LogConsole } from "../components/LogConsole";
import { OrdersAndHoldingsPanel } from "../components/OrdersAndHoldingsPanel";
import { PositionsTable } from "../components/PositionsTable";
import { StrategySignalsPanel } from "../components/StrategySignalsPanel";
import { WatchlistPanel } from "../components/WatchlistPanel";

type LayoutPrefs = {
  showWatchlist: boolean;
  showChart: boolean;
  showPositions: boolean;
  showOrders: boolean;
  showLogs: boolean;
  watchlistRight: boolean;
};

const STORAGE_KEY = "sahiquant_dashboard_layout_v1";

const DEFAULT_PREFS: LayoutPrefs = {
  showWatchlist: true,
  showChart: true,
  showPositions: true,
  showOrders: true,
  showLogs: true,
  watchlistRight: false,
};

function loadPrefs(): LayoutPrefs {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    return raw ? { ...DEFAULT_PREFS, ...JSON.parse(raw) } : DEFAULT_PREFS;
  } catch {
    return DEFAULT_PREFS;
  }
}

export function DashboardPage() {
  const [prefs, setPrefs] = useState<LayoutPrefs>(loadPrefs);
  const [customizing, setCustomizing] = useState(false);

  const updatePref = (key: keyof LayoutPrefs) => {
    const next = { ...prefs, [key]: !prefs[key] };
    setPrefs(next);
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
    } catch {
      // ignore storage errors
    }
  };

  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between gap-2">
        <div className="flex-1">
          <AccountTiles />
        </div>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex-1">
          <InstrumentSearchBar />
        </div>
        <button
          onClick={() => setCustomizing(!customizing)}
          className="flex items-center gap-1 rounded border border-slate-300 bg-white px-2.5 py-2 text-xs font-medium text-slate-600 hover:text-slate-900 dark:border-[#1E222D] dark:bg-[#131722] dark:text-slate-400 dark:hover:text-slate-200"
          title="Customize Dashboard Layout"
        >
          <LayoutGrid className="h-3.5 w-3.5" />
          Layout
        </button>
      </div>

      {customizing && (
        <div className="flex flex-wrap items-center gap-3 rounded-md border border-blue-500/30 bg-blue-500/5 px-3 py-2 text-xs">
          {(
            [
              ["showWatchlist", "Watchlist"],
              ["showChart", "Chart"],
              ["showPositions", "Positions"],
              ["showOrders", "Orders & Holdings"],
              ["showLogs", "Live Console"],
              ["watchlistRight", "Dock Watchlist Right"],
            ] as const
          ).map(([k, label]) => (
            <label key={k} className="flex items-center gap-1.5 cursor-pointer">
              <input
                type="checkbox"
                checked={prefs[k]}
                onChange={() => updatePref(k)}
              />
              <span>{label}</span>
            </label>
          ))}
        </div>
      )}

      <div className="grid grid-cols-1 gap-3 xl:grid-cols-12">
        {(prefs.showWatchlist || prefs.showLogs) && (
          <div
            className={`space-y-3 xl:col-span-3 ${
              prefs.watchlistRight ? "xl:order-2" : "xl:order-1"
            }`}
          >
            {prefs.showWatchlist && <WatchlistPanel />}
            {prefs.showLogs && <LogConsole />}
          </div>
        )}
        <div
          className={`space-y-3 ${
            prefs.showWatchlist || prefs.showLogs ? "xl:col-span-9" : "xl:col-span-12"
          } ${prefs.watchlistRight ? "xl:order-1" : "xl:order-2"}`}
        >
          {prefs.showChart && (
            <div className="grid grid-cols-1 gap-3 lg:grid-cols-12">
              <div className="lg:col-span-8">
                <ChartPanel />
              </div>
              <div className="lg:col-span-4">
                <AiAnalystPanel />
              </div>
            </div>
          )}
          <StrategySignalsPanel />
          <div className="grid grid-cols-1 gap-3 lg:grid-cols-12">
            {prefs.showPositions && (
              <div className={prefs.showOrders ? "lg:col-span-6" : "lg:col-span-12"}>
                <PositionsTable />
              </div>
            )}
            {prefs.showOrders && (
              <div className={prefs.showPositions ? "lg:col-span-6" : "lg:col-span-12"}>
                <OrdersAndHoldingsPanel />
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
