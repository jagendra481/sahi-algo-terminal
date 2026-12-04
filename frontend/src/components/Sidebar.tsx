import {
  Activity,
  BarChart2,
  BookOpen,
  Briefcase,
  Columns2,
  Cpu,
  FileText,
  FlaskConical,
  Layers,
  LayoutDashboard,
  Settings,
  ShieldAlert,
} from "lucide-react";
import { useTerminalStore } from "../store/useTerminalStore";
import type { NavTab } from "../types/trading";

const NAV_ITEMS: { id: NavTab; label: string; icon: typeof LayoutDashboard; phase?: string }[] = [
  { id: "dashboard", label: "Dashboard", icon: LayoutDashboard },
  { id: "strategies", label: "Strategies", icon: Cpu },
  { id: "backtest", label: "Backtest", icon: FlaskConical },
  { id: "orders", label: "Orders", icon: BookOpen },
  { id: "positions", label: "Positions", icon: Briefcase },
  { id: "options", label: "Options", icon: Layers },
  { id: "multi-chart", label: "Charts 4X", icon: Columns2 },
  { id: "charts", label: "Charts", icon: BarChart2 },
  { id: "risk", label: "Risk", icon: ShieldAlert },
  { id: "health", label: "System Health", icon: Activity },
  { id: "logs", label: "Logs & Reports", icon: FileText },
  { id: "settings", label: "Settings", icon: Settings },
];

export function Sidebar() {
  const activeTab = useTerminalStore((s) => s.activeTab);
  const setActiveTab = useTerminalStore((s) => s.setActiveTab);

  return (
    <aside className="flex w-14 shrink-0 flex-col border-r border-slate-200 bg-white py-2 lg:w-48 dark:border-[#1E222D] dark:bg-[#131722]">
      <nav className="flex flex-1 flex-col gap-0.5 px-2">
        {NAV_ITEMS.map((item) => {
          const Icon = item.icon;
          const active = activeTab === item.id;
          return (
            <button
              key={item.id}
              onClick={() => setActiveTab(item.id)}
              className={`flex items-center justify-between rounded-md px-2.5 py-2 text-xs font-medium transition ${
                active
                  ? "bg-blue-600/15 text-blue-500"
                  : "text-slate-600 hover:bg-slate-100 hover:text-slate-900 dark:text-slate-400 dark:hover:bg-[#1E222D] dark:hover:text-slate-100"
              }`}
              title={item.label}
            >
              <span className="flex items-center gap-2.5">
                <Icon className="h-4 w-4 shrink-0" />
                <span className="hidden lg:inline">{item.label}</span>
              </span>
              {item.phase && (
                <span className="hidden rounded bg-slate-500/15 px-1 py-0.5 text-[9px] text-slate-400 lg:inline">
                  {item.phase}
                </span>
              )}
            </button>
          );
        })}
      </nav>
      <div className="hidden px-3 pt-2 text-[10px] text-slate-500 lg:flex lg:items-center lg:gap-1.5">
        <Activity className="h-3 w-3 text-emerald-500" />
        <span>Sahi v1 Adapter</span>
      </div>
    </aside>
  );
}
