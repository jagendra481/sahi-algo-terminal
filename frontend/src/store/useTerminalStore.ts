import { create } from "zustand";
import { api } from "../api/client";
import type {
  AiAnalystSuggestion,
  Candle,
  DashboardSummary,
  ExecutionConfig,
  FeedHealth,
  Holding,
  LogEvent,
  NavTab,
  Order,
  OrderTicketDraft,
  PendingTradeApproval,
  Position,
  SessionStatus,
  StrategySignalRecord,
  StrategyStateSnapshot,
  Tick,
  Timeframe,
  ToastItem,
  WatchlistEntry,
} from "../types/trading";

interface ActiveSymbol {
  instrument_id: number;
  symbol: string;
  exchange_segment: "NSE" | "NFO" | "BSE" | "BFO";
  lot_size?: number;
}

interface TerminalState {
  theme: "dark" | "light";
  activeTab: NavTab;
  showLoginModal: boolean;
  session: SessionStatus | null;
  feed: FeedHealth;
  instrumentCount: number;
  instrumentLastRefreshAt: string | null;
  instrumentStale: boolean;
  summary: DashboardSummary;
  positions: Position[];
  holdings: Holding[];
  orders: Order[];
  watchlist: WatchlistEntry[];
  ticks: Record<number, Tick>;
  prevPrices: Record<number, number>;
  liveCandle: { instrument_id: number; timeframe: Timeframe; candle: Candle } | null;
  liveCandles: Record<string, Candle>;
  pipelineStats: {
    wsTicksRx: number;
    wsCandlesRx: number;
    chartSeriesUpdates: number;
    lastChartUpdateAt: number | null;
  };
  activeSymbol: ActiveSymbol;
  orderDraft: OrderTicketDraft | null;
  logs: LogEvent[];
  toasts: ToastItem[];
  executionConfig: ExecutionConfig;
  pendingApprovals: PendingTradeApproval[];
  strategyStates: StrategyStateSnapshot[];
  recentSignals: (StrategySignalRecord & { strategy_id?: number })[];
  aiSuggestions: Record<string, AiAnalystSuggestion>;
  activeTimeframe: Timeframe;
  chartCaptureFn: (() => string | null) | null;
  loading: boolean;

  setActiveTimeframe: (tf: Timeframe) => void;
  setChartCaptureFn: (fn: (() => string | null) | null) => void;
  upsertAiSuggestion: (s: AiAnalystSuggestion) => void;
  dismissAiSuggestionLocal: (symbol: string) => void;
  setExecutionConfig: (cfg: ExecutionConfig) => void;
  upsertApproval: (apr: PendingTradeApproval) => void;
  upsertStrategyState: (st: StrategyStateSnapshot) => void;
  refreshApprovalsAndStates: () => Promise<void>;

  setTheme: (theme: "dark" | "light") => void;
  setActiveTab: (tab: NavTab) => void;
  setShowLoginModal: (show: boolean) => void;
  setSession: (session: SessionStatus) => void;
  setFeed: (feed: FeedHealth) => void;
  setActiveSymbol: (sym: ActiveSymbol) => void;
  openOrderTicket: (draft: OrderTicketDraft | null) => void;
  upsertTick: (tick: Tick) => void;
  upsertTicksBatch: (ticksList: Tick[]) => void;
  upsertOrder: (order: Order) => void;
  setLiveCandle: (payload: { instrument_id: number; timeframe: Timeframe; candle: Candle }) => void;
  setLiveCandlesBatch: (
    payloads: { instrument_id: number; timeframe: Timeframe; candle: Candle }[]
  ) => void;
  bumpChartSeriesUpdates: () => void;
  pushLog: (log: LogEvent) => void;
  clearLogs: () => void;
  addToast: (toast: Omit<ToastItem, "id">) => void;
  dismissToast: (id: string) => void;
  refreshWatchlist: () => Promise<void>;
  refreshAll: () => Promise<void>;
}

const DEFAULT_FEED: FeedHealth = {
  rest_ok: false,
  market_feed_connected: false,
  order_feed_connected: false,
  feed_stale: false,
  subscribed_count: 0,
  last_tick_at: null,
  rest_latency_ms: null,
};

const DEFAULT_SUMMARY: DashboardSummary = {
  available_funds: 0,
  available_delivery: 0,
  margin_used: 0,
  realised_pnl: 0,
  unrealised_pnl: 0,
  day_pnl: 0,
  total_pnl: 0,
  open_positions_count: 0,
  active_strategies_count: 0,
};

const toastTimers = new Map<string, ReturnType<typeof setTimeout>>();

export const useTerminalStore = create<TerminalState>((set, get) => ({
  theme: "dark",
  activeTab: "dashboard",
  showLoginModal: false,
  session: null,
  feed: DEFAULT_FEED,
  instrumentCount: 0,
  instrumentLastRefreshAt: null,
  instrumentStale: false,
  summary: DEFAULT_SUMMARY,
  positions: [],
  holdings: [],
  orders: [],
  watchlist: [],
  ticks: {},
  prevPrices: {},
  liveCandle: null,
  liveCandles: {},
  pipelineStats: {
    wsTicksRx: 0,
    wsCandlesRx: 0,
    chartSeriesUpdates: 0,
    lastChartUpdateAt: null,
  },
  activeSymbol: { instrument_id: 12027, symbol: "RELIANCE", exchange_segment: "NSE", lot_size: 1 },
  orderDraft: null,
  logs: [],
  toasts: [],
  executionConfig: {
    placement_mode: "APPROVE",
    auto_explicitly_enabled: false,
    signal_ttl_seconds: 60,
    price_drift_warn_pct: 1.0,
    price_drift_block_pct: 2.5,
    sound_enabled: true,
  },
  pendingApprovals: [],
  strategyStates: [],
  recentSignals: [],
  aiSuggestions: {},
  activeTimeframe: "5m",
  chartCaptureFn: null,
  loading: false,

  setActiveTimeframe: (activeTimeframe) => set({ activeTimeframe }),
  setChartCaptureFn: (chartCaptureFn) => set({ chartCaptureFn }),
  upsertAiSuggestion: (s) =>
    set((state) => ({
      aiSuggestions: { ...state.aiSuggestions, [s.symbol]: s },
    })),
  dismissAiSuggestionLocal: (symbol) =>
    set((state) => {
      const next = { ...state.aiSuggestions };
      delete next[symbol];
      return { aiSuggestions: next };
    }),
  setExecutionConfig: (executionConfig) => set({ executionConfig }),
  upsertApproval: (apr) =>
    set((state) => {
      const idx = state.pendingApprovals.findIndex((a) => a.approval_id === apr.approval_id);
      if (idx === -1) return { pendingApprovals: [apr, ...state.pendingApprovals].slice(0, 50) };
      const next = [...state.pendingApprovals];
      next[idx] = apr;
      return { pendingApprovals: next };
    }),
  upsertStrategyState: (st) =>
    set((state) => {
      const idx = state.strategyStates.findIndex((s) => s.strategy_id === st.strategy_id);
      if (idx === -1) return { strategyStates: [...state.strategyStates, st] };
      const next = [...state.strategyStates];
      next[idx] = st;
      return { strategyStates: next };
    }),
  refreshApprovalsAndStates: async () => {
    try {
      const [aprRes, stRes] = await Promise.all([
        api.getApprovals(true),
        api.getStrategyStates(),
      ]);
      set({
        pendingApprovals: aprRes.approvals,
        executionConfig: aprRes.config,
        strategyStates: stRes.states,
        recentSignals: stRes.recent_signals,
      });
    } catch {
      // ignore transient errors
    }
  },

  setTheme: (theme) => {
    document.documentElement.classList.toggle("dark", theme === "dark");
    set({ theme });
  },

  setActiveTab: (activeTab) => set({ activeTab }),
  setShowLoginModal: (showLoginModal) => set({ showLoginModal }),
  setSession: (session) => set({ session }),
  setFeed: (feed) => set({ feed }),
  setActiveSymbol: (activeSymbol) => set({ activeSymbol }),
  openOrderTicket: (orderDraft) => set({ orderDraft }),

  upsertTick: (tick) =>
    set((state) => {
      const oldPrice = state.ticks[tick.instrument_id]?.last_trade_price ?? tick.last_trade_price;
      const updatedPositions = state.positions.map((pos) => {
        if (pos.instrument_id !== tick.instrument_id) return pos;
        const ltp = tick.last_trade_price;
        const unrealised =
          pos.net_qty !== 0 ? Number((pos.net_qty * (ltp - pos.net_avg_price)).toFixed(2)) : 0;
        return { ...pos, ltp, unrealised_pnl: unrealised };
      });
      return {
        prevPrices: { ...state.prevPrices, [tick.instrument_id]: oldPrice },
        ticks: { ...state.ticks, [tick.instrument_id]: tick },
        positions: updatedPositions,
        pipelineStats: {
          ...state.pipelineStats,
          wsTicksRx: state.pipelineStats.wsTicksRx + 1,
        },
      };
    }),

  upsertTicksBatch: (ticksList) =>
    set((state) => {
      if (ticksList.length === 0) return state;
      const nextPrev = { ...state.prevPrices };
      const nextTicks = { ...state.ticks };
      for (const tick of ticksList) {
        const oldPrice = nextTicks[tick.instrument_id]?.last_trade_price ?? tick.last_trade_price;
        nextPrev[tick.instrument_id] = oldPrice;
        nextTicks[tick.instrument_id] = tick;
      }
      const updatedPositions = state.positions.map((pos) => {
        const latest = nextTicks[pos.instrument_id];
        if (!latest) return pos;
        const ltp = latest.last_trade_price;
        const unrealised =
          pos.net_qty !== 0 ? Number((pos.net_qty * (ltp - pos.net_avg_price)).toFixed(2)) : 0;
        return { ...pos, ltp, unrealised_pnl: unrealised };
      });
      return {
        prevPrices: nextPrev,
        ticks: nextTicks,
        positions: updatedPositions,
        pipelineStats: {
          ...state.pipelineStats,
          wsTicksRx: state.pipelineStats.wsTicksRx + ticksList.length,
        },
      };
    }),

  upsertOrder: (order) =>
    set((state) => {
      const idx = state.orders.findIndex((o) => o.order_id === order.order_id);
      if (idx === -1) {
        return { orders: [order, ...state.orders] };
      }
      const existing = state.orders[idx];
      if (order.last_modified_at < existing.last_modified_at) return state;
      const next = [...state.orders];
      next[idx] = order;
      return { orders: next };
    }),

  setLiveCandle: (liveCandle) =>
    set((state) => ({
      liveCandle,
      liveCandles: {
        ...state.liveCandles,
        [`${liveCandle.instrument_id}:${liveCandle.timeframe}`]: liveCandle.candle,
      },
      pipelineStats: {
        ...state.pipelineStats,
        wsCandlesRx: state.pipelineStats.wsCandlesRx + 1,
      },
    })),

  setLiveCandlesBatch: (payloads) =>
    set((state) => {
      if (payloads.length === 0) return state;
      const next = { ...state.liveCandles };
      for (const p of payloads) {
        next[`${p.instrument_id}:${p.timeframe}`] = p.candle;
      }
      const last = payloads[payloads.length - 1];
      return {
        liveCandle: last,
        liveCandles: next,
        pipelineStats: {
          ...state.pipelineStats,
          wsCandlesRx: state.pipelineStats.wsCandlesRx + payloads.length,
        },
      };
    }),

  bumpChartSeriesUpdates: () =>
    set((state) => ({
      pipelineStats: {
        ...state.pipelineStats,
        chartSeriesUpdates: state.pipelineStats.chartSeriesUpdates + 1,
        lastChartUpdateAt: Date.now(),
      },
    })),

  pushLog: (log) =>
    set((state) => ({
      logs: [log, ...state.logs].slice(0, 250),
    })),

  clearLogs: () => set({ logs: [] }),

  addToast: (toast) => {
    const existing = get().toasts.find(
      (t) =>
        t.type === toast.type &&
        t.title === toast.title &&
        (t.message ?? "") === (toast.message ?? "")
    );
    const id = existing ? existing.id : `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
    if (existing) {
      set((state) => ({
        toasts: state.toasts.map((t) =>
          t.id === id ? { ...t, count: (t.count ?? 1) + 1 } : t
        ),
      }));
    } else {
      set((state) => ({ toasts: [...state.toasts, { ...toast, id, count: 1 }] }));
    }
    const existingTimer = toastTimers.get(id);
    if (existingTimer) clearTimeout(existingTimer);
    toastTimers.set(
      id,
      setTimeout(() => {
        toastTimers.delete(id);
        get().dismissToast(id);
      }, 5000)
    );
  },

  dismissToast: (id) => {
    const existingTimer = toastTimers.get(id);
    if (existingTimer) {
      clearTimeout(existingTimer);
      toastTimers.delete(id);
    }
    set((state) => ({ toasts: state.toasts.filter((t) => t.id !== id) }));
  },

  refreshWatchlist: async () => {
    try {
      const res = await api.getWatchlist();
      set({ watchlist: res.items });
    } catch {
      // ignore transient errors
    }
  },

  refreshAll: async () => {
    set({ loading: true });
    try {
      const [statusRes, fundsRes, posRes, holdRes, ordRes, wlRes] = await Promise.all([
        api.getAuthStatus(),
        api.getFundsAndSummary(),
        api.getPositions(),
        api.getHoldings(),
        api.getOrders(false),
        api.getWatchlist(),
      ]);
      set({
        session: statusRes.session,
        feed: statusRes.feed,
        instrumentCount: statusRes.instruments.count,
        instrumentLastRefreshAt: statusRes.instruments.last_refresh_at,
        instrumentStale: Boolean(statusRes.instruments.is_stale),
        summary: fundsRes.summary,
        positions: posRes.positions,
        holdings: holdRes.holdings,
        orders: ordRes.orders,
        watchlist: wlRes.items,
      });
      get().refreshApprovalsAndStates().catch(() => {});

      // Ensure watchlist, active chart symbol, and open positions stay subscribed cleanly
      if (statusRes.session?.authenticated) {
        const subIds = new Set<number>();
        const activeId = get().activeSymbol.instrument_id;
        if (activeId > 0) subIds.add(activeId);
        for (const w of wlRes.items) {
          if (w.instrument_id > 0) subIds.add(w.instrument_id);
        }
        for (const p of posRes.positions) {
          if (p.net_qty !== 0 && p.instrument_id > 0) subIds.add(p.instrument_id);
        }
        if (subIds.size > 0) {
          api.subscribeInstruments(Array.from(subIds), "QUOTE").catch(() => {});
        }
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to load terminal data";
      get().addToast({ type: "error", title: "Refresh failed", message: msg });
    } finally {
      set({ loading: false });
    }
  },
}));
