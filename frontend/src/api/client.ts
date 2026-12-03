import type {
  Candle,
  DashboardSummary,
  ExecutionMode,
  FeedHealth,
  Holding,
  Instrument,
  KeyType,
  MarginQuote,
  OptionChain,
  Order,
  Position,
  SessionStatus,
  StrategyRecord,
  StrategySignalRecord,
  StrategyTemplate,
  StrategyVersionRecord,
  Tick,
  Timeframe,
  Trade,
  WatchlistEntry,
} from "../types/trading";

export class ApiError extends Error {
  status: number;
  code: string;
  hint?: string;

  constructor(status: number, code: string, message: string, hint?: string) {
    super(message);
    this.status = status;
    this.code = code;
    this.hint = hint;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
    ...init,
  });
  const text = await res.text();
  const payload = text ? JSON.parse(text) : {};
  if (!res.ok) {
    const detail = payload.detail ?? payload;
    throw new ApiError(
      res.status,
      detail.code ?? "API_ERROR",
      detail.message ?? `Request failed (${res.status})`,
      detail.hint
    );
  }
  return payload as T;
}

export interface PlaceOrderPayload {
  exchange_segment: "NSE" | "NFO" | "BSE" | "BFO";
  symbol: string;
  txn_type: "B" | "S";
  qty: number;
  order_type: "LMT" | "MKT" | "SL-LMT" | "SL-MKT";
  product: "C" | "I" | "M" | "F";
  validity: "DAY" | "IOC";
  price: number;
  trigger_price?: number;
  disclosed_qty?: number;
  market_protection?: number;
  variant: "REGULAR" | "AMO";
  reference_ltp?: number;
}

export interface StrategyUpsertPayload {
  name: string;
  description: string;
  kind: "VISUAL" | "PYTHON";
  timeframe: Timeframe;
  symbols: { instrument_id: number; symbol: string; exchange_segment: string }[];
  direction: "LONG" | "SHORT" | "BOTH";
  entry_order_type: "MKT" | "LMT" | "SL-LMT" | "SL-MKT";
  product: "C" | "I" | "M" | "F";
  params: Record<string, unknown>;
  rules: Record<string, unknown>;
  python_code: string;
  sizing: Record<string, unknown>;
  exit_config: Record<string, unknown>;
  version_note?: string;
}

export const api = {
  getAuthStatus: () =>
    request<{
      session: SessionStatus;
      feed: FeedHealth;
      instruments: { count: number; last_refresh_at: string | null };
    }>("/api/auth/status"),

  login: (body: {
    key_id: string;
    secret: string;
    key_type: KeyType;
    totp_code?: string;
    totp_secret?: string;
  }) =>
    request<{ ok: boolean; session: SessionStatus }>("/api/auth/login", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  logout: () =>
    request<{ ok: boolean; session: SessionStatus }>("/api/auth/logout", {
      method: "POST",
    }),

  switchMode: (mode: ExecutionMode, confirmLive: boolean) =>
    request<{ ok: boolean; execution_mode: ExecutionMode; session: SessionStatus }>(
      "/api/auth/mode",
      {
        method: "POST",
        body: JSON.stringify({ mode, confirm_live: confirmLive }),
      }
    ),

  getFundsAndSummary: () =>
    request<{ funds: Record<string, number>; summary: DashboardSummary }>("/api/account/funds"),

  getPositions: () => request<{ positions: Position[] }>("/api/portfolio/positions"),

  getHoldings: () => request<{ holdings: Holding[] }>("/api/portfolio/holdings"),

  squareOffOne: (body: {
    exchange_segment: string;
    symbol: string;
    product: string;
    net_qty: number;
  }) =>
    request<{ ok: boolean; order_ids: string[] }>("/api/portfolio/square-off", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  squareOffAll: (confirm: boolean) =>
    request<{ ok: boolean; squared_off: unknown[] }>("/api/portfolio/square-off-all", {
      method: "POST",
      body: JSON.stringify({ confirm }),
    }),

  getOrders: (refresh = false) =>
    request<{ orders: Order[] }>(`/api/orders?refresh=${refresh}`),

  placeOrder: (body: PlaceOrderPayload) =>
    request<{ ok: boolean; execution_mode: ExecutionMode; order_ids: string[] }>("/api/orders", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  modifyOrder: (
    orderId: string,
    body: { qty?: number; price?: number; trigger_price?: number }
  ) =>
    request<{ ok: boolean; order_id: string }>(`/api/orders/${encodeURIComponent(orderId)}`, {
      method: "PUT",
      body: JSON.stringify(body),
    }),

  cancelOrder: (orderId: string) =>
    request<{ ok: boolean; order_id: string }>(`/api/orders/${encodeURIComponent(orderId)}`, {
      method: "DELETE",
    }),

  quoteOrderMargin: (body: Omit<PlaceOrderPayload, "reference_ltp">) =>
    request<MarginQuote>("/api/orders/margin", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  getTradesForOrder: (orderId: string) =>
    request<{ trades: Trade[] }>(`/api/orders/${encodeURIComponent(orderId)}/trades`),

  searchInstruments: (q: string, segment?: string) => {
    const params = new URLSearchParams({ q, limit: "30" });
    if (segment) params.set("segment", segment);
    return request<{ instruments: Instrument[]; total_loaded: number }>(
      `/api/marketdata/instruments/search?${params.toString()}`
    );
  },

  refreshInstruments: () =>
    request<{ ok: boolean; count: number }>("/api/marketdata/instruments/refresh", {
      method: "POST",
    }),

  subscribeInstruments: (instrumentIds: number[], mode: "LTP" | "QUOTE" | "DEPTH" = "QUOTE") =>
    request<{ ok: boolean; subscribed: number }>("/api/marketdata/subscribe", {
      method: "POST",
      body: JSON.stringify({ instrument_ids: instrumentIds, mode }),
    }),

  getCachedTicks: () => request<{ ticks: Record<string, Tick> }>("/api/marketdata/ticks"),

  getCandles: (instrumentId: number, timeframe: Timeframe, days = 5) =>
    request<{ instrument_id: number; timeframe: Timeframe; candles: Candle[] }>(
      `/api/marketdata/candles?instrument_id=${instrumentId}&timeframe=${timeframe}&days=${days}`
    ),

  getOptionExpiries: (underlyingId: number) =>
    request<{ expiries: string[] }>(
      `/api/marketdata/optionchain/expiries?underlying_id=${underlyingId}`
    ),

  getOptionChain: (underlyingId: number, expiry?: string) => {
    const params = new URLSearchParams({ underlying_id: String(underlyingId) });
    if (expiry) params.set("expiry", expiry);
    return request<OptionChain>(`/api/marketdata/optionchain?${params.toString()}`);
  },

  getWatchlist: (name = "Default") =>
    request<{ items: WatchlistEntry[] }>(
      `/api/marketdata/watchlist?watchlist_name=${encodeURIComponent(name)}`
    ),

  addToWatchlist: (body: {
    watchlist_name?: string;
    instrument_id: number;
    symbol: string;
    exchange_segment: string;
  }) =>
    request<{ ok: boolean; instrument_id: number }>("/api/marketdata/watchlist", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  removeFromWatchlist: (instrumentId: number, name = "Default") =>
    request<{ ok: boolean }>(
      `/api/marketdata/watchlist/${instrumentId}?watchlist_name=${encodeURIComponent(name)}`,
      { method: "DELETE" }
    ),

  // Strategies
  getTemplates: () => request<{ templates: StrategyTemplate[] }>("/api/strategies/templates"),

  validateCode: (code: string) =>
    request<{ valid: boolean; error?: string }>("/api/strategies/validate-code", {
      method: "POST",
      body: JSON.stringify({ code }),
    }),

  getStrategies: () => request<{ strategies: StrategyRecord[] }>("/api/strategies"),

  createStrategy: (body: StrategyUpsertPayload) =>
    request<{ strategy: StrategyRecord }>("/api/strategies", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  cloneTemplate: (templateId: string, name?: string) =>
    request<{ strategy: StrategyRecord }>("/api/strategies/clone", {
      method: "POST",
      body: JSON.stringify({ template_id: templateId, name }),
    }),

  updateStrategy: (id: number, body: StrategyUpsertPayload) =>
    request<{ strategy: StrategyRecord }>(`/api/strategies/${id}`, {
      method: "PUT",
      body: JSON.stringify(body),
    }),

  getStrategyVersions: (id: number) =>
    request<{ versions: StrategyVersionRecord[] }>(`/api/strategies/${id}/versions`),

  getStrategySignals: (id: number) =>
    request<{ signals: StrategySignalRecord[] }>(`/api/strategies/${id}/signals`),

  startStrategy: (id: number) =>
    request<{ ok: boolean; strategy: StrategyRecord }>(`/api/strategies/${id}/start`, {
      method: "POST",
    }),

  pauseStrategy: (id: number) =>
    request<{ ok: boolean; strategy: StrategyRecord }>(`/api/strategies/${id}/pause`, {
      method: "POST",
    }),

  stopStrategy: (id: number) =>
    request<{ ok: boolean; strategy: StrategyRecord }>(`/api/strategies/${id}/stop`, {
      method: "POST",
    }),

  squareOffStrategy: (id: number) =>
    request<{ ok: boolean; order_ids: string[] }>(`/api/strategies/${id}/square-off`, {
      method: "POST",
    }),

  // Backtest & Optimizer
  runBacktest: (body: Record<string, unknown>) =>
    request<{
      metrics: Record<string, unknown>;
      trades: Record<string, unknown>[];
      equity_curve: { timestamp: number; equity: number; drawdown_pct: number }[];
    }>("/api/backtest/run", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  optimizeBacktest: (body: Record<string, unknown>) =>
    request<{
      evaluated: number;
      metric: string;
      best: Record<string, unknown> | null;
      results: Record<string, unknown>[];
      overfitting_warnings: string[];
    }>("/api/backtest/optimize", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  getBacktestHistory: () =>
    request<{ runs: Record<string, unknown>[] }>("/api/backtest/history"),

  // Risk & Kill Switch
  getRiskStatus: () =>
    request<{
      kill_switch_active: boolean;
      kill_reason: string | null;
      limits: Record<string, unknown>;
      rejections: { timestamp: string; rule: string; message: string }[];
    }>("/api/risk/status"),

  updateRiskLimits: (updates: Record<string, unknown>) =>
    request<{ kill_switch_active: boolean; limits: Record<string, unknown> }>("/api/risk/limits", {
      method: "PUT",
      body: JSON.stringify(updates),
    }),

  triggerKillSwitch: (reason = "Manual Global Kill Switch", squareOff = true) =>
    request<{ kill_switch_active: boolean; stopped_strategies: number[]; squared_off_orders: string[] }>(
      "/api/risk/kill-switch",
      {
        method: "POST",
        body: JSON.stringify({ reason, square_off_positions: squareOff }),
      }
    ),

  resetKillSwitch: () =>
    request<{ kill_switch_active: boolean }>("/api/risk/reset-kill-switch", {
      method: "POST",
    }),

  // Reports, Journal & Settings
  getPnlReport: () =>
    request<{
      daily: { period: string; pnl: number }[];
      weekly: { period: string; pnl: number }[];
      monthly: { period: string; pnl: number }[];
      equity_curve: { date: string; day_pnl: number; cumulative_pnl: number }[];
      by_strategy: { id: number; name: string; kind: string; status: string; realised_pnl: number }[];
    }>("/api/reports/pnl"),

  getJournal: () =>
    request<{
      entries: { id: number; symbol: string; trade_date: string; pnl: number; tags: string; notes: string }[];
    }>("/api/reports/journal"),

  addJournal: (body: { symbol: string; trade_date: string; pnl: number; tags: string; notes: string }) =>
    request<{ entry: Record<string, unknown> }>("/api/reports/journal", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  getSettings: () =>
    request<{
      session: SessionStatus;
      risk: { limits: Record<string, unknown> };
      alerts: Record<string, unknown>;
      default_product_type: string;
      feed_stale_seconds: number;
    }>("/api/settings"),

  updateSettings: (body: Record<string, unknown>) =>
    request<Record<string, unknown>>("/api/settings", {
      method: "PUT",
      body: JSON.stringify(body),
    }),

  testAlert: () =>
    request<{ ok: boolean; dispatched: { telegram: boolean; email: boolean } }>(
      "/api/settings/test-alert",
      { method: "POST" }
    ),
};
