import { useEffect } from "react";
import { ChartPanel } from "./components/ChartPanel";
import { LoginModal } from "./components/LoginModal";
import { OrderTicketModal } from "./components/OrderTicketModal";
import { OrdersAndHoldingsPanel } from "./components/OrdersAndHoldingsPanel";
import { PositionsTable } from "./components/PositionsTable";
import { Sidebar } from "./components/Sidebar";
import { ToastContainer } from "./components/ToastContainer";
import { TopBar } from "./components/TopBar";
import { TradeApprovalModal } from "./components/TradeApprovalModal";
import { useWebSocketRelay } from "./hooks/useWebSocketRelay";
import { BacktestPage } from "./pages/BacktestPage";
import { DashboardPage } from "./pages/DashboardPage";
import { MultiChartPage } from "./pages/MultiChartPage";
import { OptionChainPage } from "./pages/OptionChainPage";
import { RiskPage } from "./pages/RiskPage";
import { LogsAndReportsPage, SettingsPage } from "./pages/SettingsPage";
import { StrategiesPage } from "./pages/StrategiesPage";
import { SystemHealthPage } from "./pages/SystemHealthPage";
import { useTerminalStore } from "./store/useTerminalStore";

export function App() {
  useWebSocketRelay();

  const activeTab = useTerminalStore((s) => s.activeTab);
  const refreshAll = useTerminalStore((s) => s.refreshAll);
  const activeSymbol = useTerminalStore((s) => s.activeSymbol);
  const ticks = useTerminalStore((s) => s.ticks);
  const openOrderTicket = useTerminalStore((s) => s.openOrderTicket);

  useEffect(() => {
    refreshAll();
  }, [refreshAll]);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      const isInput =
        target &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.tagName === "SELECT" ||
          target.isContentEditable);

      if (e.key === "Escape") {
        openOrderTicket(null);
        return;
      }
      if (isInput) return;

      const key = e.key.toUpperCase();
      if (key === "B" || key === "S") {
        e.preventDefault();
        const ltp = ticks[activeSymbol.instrument_id]?.last_trade_price ?? 0;
        openOrderTicket({
          exchange_segment: activeSymbol.exchange_segment,
          symbol: activeSymbol.symbol,
          instrument_id: activeSymbol.instrument_id,
          txn_type: key as "B" | "S",
          qty: activeSymbol.lot_size ?? 1,
          lot_size: activeSymbol.lot_size,
          price: ltp,
        });
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [activeSymbol, ticks, openOrderTicket]);

  const renderContent = () => {
    switch (activeTab) {
      case "dashboard":
        return <DashboardPage />;
      case "strategies":
        return <StrategiesPage />;
      case "backtest":
        return <BacktestPage />;
      case "orders":
        return <OrdersAndHoldingsPanel />;
      case "positions":
        return <PositionsTable />;
      case "options":
      case "option-chain":
        return <OptionChainPage />;
      case "multi-chart":
        return <MultiChartPage />;
      case "charts":
        return <ChartPanel />;
      case "risk":
        return <RiskPage />;
      case "health":
        return <SystemHealthPage />;
      case "logs":
        return <LogsAndReportsPage />;
      case "settings":
        return <SettingsPage />;
    }
  };

  return (
    <div className="flex h-screen flex-col overflow-hidden bg-[#F3F5F8] text-slate-900 dark:bg-[#0B0E14] dark:text-[#E6EDF3]">
      <TopBar />
      <div className="flex flex-1 overflow-hidden">
        <Sidebar />
        <main className="flex-1 overflow-y-auto p-3">{renderContent()}</main>
      </div>
      <LoginModal />
      <OrderTicketModal />
      <TradeApprovalModal />
      <ToastContainer />
    </div>
  );
}

export default App;
