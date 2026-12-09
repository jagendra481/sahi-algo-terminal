import type {
  Candle,
  DashboardSummary,
  ExecutionMode,
  FeedHealth,
  Holding,
  Instrument,
  KeyType,
  MarginQuote,
  MarketPhase,
  OptionChain,
  OptionExpiryMeta,
  OptionStructureResponse,
  OptionUnderlyingPreset,
  Order,
  PayoffResponse,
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
  ExecutionConfig,
  ExecutionPlacementMode,
  PendingTradeApproval,
  StrategyStateSnapshot,
  AiAnalystConfig,
  AiAnalystSuggestion,
  AiTestConnectionResult,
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
  protective?: {
    enabled?: boolean;
    sl_order_type?: "SL-MKT" | "SL-LMT";
    sl_pct?: number;
    sl_pts?: number;
    target_pct?: number;
    target_pts?: number;
    trailing_sl_pct?: number;
  };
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
      instruments: {
        count: number;
        last_refresh_at: string | null;
        age_hours?: number | null;
        is_stale?: boolean;
      };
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
    request<{ account_mode?: ExecutionMode; funds: Record<string, number>; summary: DashboardSummary }>("/api/account/funds"),

  resetPaperAccount: (initialCapital = 1000000) =>
    request<{
      ok: boolean;
      account_mode: ExecutionMode;
      initial_capital: number;
      funds: Record<string, number>;
      summary: DashboardSummary;
    }>("/api/account/paper/reset", {
      method: "POST",
      body: JSON.stringify({ initial_capital: initialCapital }),
    }),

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

  getProtectiveBrackets: () =>
    request<{ brackets: Record<string, unknown>[] }>("/api/orders/brackets"),

  reconcileProtectiveBrackets: () =>
    request<{ ran: boolean; reattached: number; unprotected_found: number; recovered: number; squared_off: number }>(
      "/api/orders/brackets/reconcile",
      { method: "POST" }
    ),

  runPaperLifecycleTest: (body?: {
    symbol?: string;
    qty?: number;
    entry_price?: number;
    sl_pct?: number;
    target_pct?: number;
    trailing_sl_pct?: number;
    sl_order_type?: "SL-MKT" | "SL-LMT";
  }) =>
    request<{ ok: boolean; execution_mode: ExecutionMode; steps: Record<string, unknown>[]; bracket: Record<string, unknown> }>(
      "/api/orders/paper/test-lifecycle",
      {
        method: "POST",
        body: JSON.stringify(body ?? {}),
      }
    ),

  searchInstruments: (
    q: string,
    segmentOrOpts?:
      | string
      | { segment?: string; category?: string; expiry?: string; option_type?: string }
  ) => {
    const params = new URLSearchParams({ q, limit: "50" });
    if (typeof segmentOrOpts === "string") {
      if (segmentOrOpts) params.set("segment", segmentOrOpts);
    } else if (segmentOrOpts) {
      if (segmentOrOpts.segment) params.set("segment", segmentOrOpts.segment);
      if (segmentOrOpts.category) params.set("category", segmentOrOpts.category);
      if (segmentOrOpts.expiry) params.set("expiry", segmentOrOpts.expiry);
      if (segmentOrOpts.option_type) params.set("option_type", segmentOrOpts.option_type);
    }
    return request<{
      instruments: Instrument[];
      expiries?: string[];
      total_matches?: number;
      total_loaded: number;
    }>(`/api/marketdata/instruments/search?${params.toString()}`);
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

  unsubscribeInstruments: (instrumentIds: number[]) =>
    request<{ ok: boolean; unsubscribed: number }>("/api/marketdata/unsubscribe", {
      method: "POST",
      body: JSON.stringify({ instrument_ids: instrumentIds }),
    }),

  getCachedTicks: () => request<{ ticks: Record<string, Tick> }>("/api/marketdata/ticks"),

  reconnectFeed: () =>
    request<{ ok: boolean; feed: FeedHealth }>("/api/marketdata/reconnect", {
      method: "POST",
    }),

  getFeedDiagnostics: () =>
    request<FeedHealth & { per_instrument?: Record<string, unknown>; subscribed_ids?: number[] }>(
      "/api/marketdata/feed-diagnostics"
    ),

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

  getExecutionMode: () =>
    request<ExecutionConfig>("/api/strategies/execution-mode"),

  setExecutionMode: (body: {
    placement_mode?: ExecutionPlacementMode;
    confirm_auto?: boolean;
    signal_ttl_seconds?: number;
    sound_enabled?: boolean;
  }) =>
    request<{ ok: boolean } & ExecutionConfig>("/api/strategies/execution-mode", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  getApprovals: (includeResolved = true) =>
    request<{ approvals: PendingTradeApproval[]; config: ExecutionConfig }>(
      `/api/strategies/approvals?include_resolved=${includeResolved}`
    ),

  approveSignal: (
    approvalId: string,
    body: {
      qty?: number;
      sl_trigger_price?: number;
      target_price?: number;
      confirm_price_drift?: boolean;
    }
  ) =>
    request<{ ok: boolean; approval: PendingTradeApproval; order_ids: string[] }>(
      `/api/strategies/approvals/${encodeURIComponent(approvalId)}/approve`,
      {
        method: "POST",
        body: JSON.stringify(body),
      }
    ),

  rejectSignal: (approvalId: string, reason = "Rejected by operator") =>
    request<{ ok: boolean; approval: PendingTradeApproval }>(
      `/api/strategies/approvals/${encodeURIComponent(approvalId)}/reject`,
      {
        method: "POST",
        body: JSON.stringify({ reason }),
      }
    ),

  getStrategyStates: () =>
    request<{
      states: StrategyStateSnapshot[];
      recent_signals: (StrategySignalRecord & { strategy_id?: number })[];
    }>("/api/strategies/states"),

  // Backtest & Optimizer
  runBacktest: (body: Record<string, unknown>) =>
    request<{
      metrics: Record<string, unknown>;
      trades: Record<string, unknown>[];
      equity_curve: { timestamp: number; equity: number; drawdown_pct: number }[];
      filter_block_counts?: Record<string, number>;
      comparison?: {
        enabled: boolean;
        with_filters: Record<string, unknown>;
        without_filters: Record<string, unknown>;
        filter_block_counts: Record<string, number>;
        bars_blocked: number;
        trades_blocked_by_filter: number;
        net_return_diff_pct: number;
        sharpe_diff: number;
        drawdown_diff_pct: number;
      };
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

  // AI Analyst (suggestions only, backend Anthropic API)
  getAiConfig: () => request<AiAnalystConfig>("/api/ai/config"),

  updateAiConfig: (body: Partial<AiAnalystConfig>) =>
    request<{ ok: boolean } & AiAnalystConfig>("/api/ai/config", {
      method: "PUT",
      body: JSON.stringify(body),
    }),

  testAiConnection: (body?: { provider?: string; model?: string }) =>
    request<AiTestConnectionResult>("/api/ai/test-connection", {
      method: "POST",
      body: JSON.stringify(body ?? {}),
    }),

  analyzeAi: (body: {
    instrument_id: number;
    symbol: string;
    exchange_segment: string;
    timeframe: string;
    include_chart_image?: boolean;
    chart_image_base64?: string | null;
    force_refresh?: boolean;
  }) =>
    request<AiAnalystSuggestion>("/api/ai/analyze", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  getLatestAi: (symbol: string, exchangeSegment: string, timeframe: string) =>
    request<{ suggestion: AiAnalystSuggestion | null }>(
      `/api/ai/latest?symbol=${encodeURIComponent(symbol)}&exchange_segment=${encodeURIComponent(
        exchangeSegment
      )}&timeframe=${encodeURIComponent(timeframe)}`
    ),

  sendAiToApproval: (suggestionId: string, lots = 1) =>
    request<{ ok: boolean; approval: PendingTradeApproval }>(
      `/api/ai/suggestions/${encodeURIComponent(suggestionId)}/send-to-approval`,
      { method: "POST", body: JSON.stringify({ lots }) }
    ),

  dismissAi: (suggestionId: string) =>
    request<{ ok: boolean; suggestion_id: string }>(
      `/api/ai/suggestions/${encodeURIComponent(suggestionId)}/dismiss`,
      { method: "POST" }
    ),

  getAiPerformance: () =>
    request<{
      overall: Record<string, number>;
      strategy_comparison: {
        strategy_alone: Record<string, number>;
        strategy_filtered_by_ai: Record<string, number>;
        disagreed_blocked_count: number;
      };
      by_timeframe: Record<string, Record<string, number>>;
      by_strategy: Record<string, Record<string, number>>;
      recent_suggestions: Record<string, unknown>[];
    }>("/api/ai/performance"),

  getAiAuditLogs: (limit = 30) =>
    request<{ logs: Record<string, unknown>[] }>(`/api/ai/audit?limit=${limit}`),

  testAlert: () =>
    request<{ ok: boolean; dispatched: { telegram: boolean; email: boolean } }>(
      "/api/settings/test-alert",
      { method: "POST" }
    ),

  // Options Analytics
  getOptionUnderlyings: (q = "") =>
    request<{ presets: OptionUnderlyingPreset[]; stocks: OptionUnderlyingPreset[] }>(
      `/api/options/underlyings?q=${encodeURIComponent(q)}`
    ),

  getOptionsExpiries: (underlyingId: number, underlyingSymbol: string) =>
    request<{ expiries: string[]; items: OptionExpiryMeta[]; source: string }>(
      `/api/options/expiries?underlying_id=${underlyingId}&underlying_symbol=${encodeURIComponent(underlyingSymbol)}`
    ),

  getEnrichedOptionChain: (underlyingId: number, underlyingSymbol: string, expiry?: string) => {
    const params = new URLSearchParams({
      underlying_id: String(underlyingId),
      underlying_symbol: underlyingSymbol,
    });
    if (expiry) params.set("expiry", expiry);
    return request<OptionChain>(`/api/options/chain?${params.toString()}`);
  },

  getOptionStructure: (underlyingId: number, underlyingSymbol: string, expiry?: string) => {
    const params = new URLSearchParams({
      underlying_id: String(underlyingId),
      underlying_symbol: underlyingSymbol,
    });
    if (expiry) params.set("expiry", expiry);
    return request<OptionStructureResponse>(`/api/options/structure?${params.toString()}`);
  },

  getOptionsConfig: () =>
    request<{ risk_free_rate: number; dividend_yield: number }>("/api/options/config"),

  updateOptionsConfig: (body: { risk_free_rate?: number; dividend_yield?: number }) =>
    request<{ risk_free_rate: number; dividend_yield: number }>("/api/options/config", {
      method: "PUT",
      body: JSON.stringify(body),
    }),

  subscribeOptionWindow: (instrumentIds: number[], mode: "LTP" | "QUOTE" | "DEPTH" = "DEPTH") =>
    request<{
      ok: boolean;
      subscribed: number;
      total_subscribed: number;
      ws_limit: number;
      limit_reached: boolean;
      error?: string;
    }>("/api/options/subscribe-window", {
      method: "POST",
      body: JSON.stringify({ instrument_ids: instrumentIds, mode }),
    }),

  unsubscribeOptionWindow: () =>
    request<{ ok: boolean; unsubscribed: number; total_subscribed: number }>(
      "/api/options/unsubscribe",
      { method: "POST" }
    ),

  calculatePayoff: (body: {
    legs: {
      txn_type: "B" | "S";
      option_type: "CE" | "PE" | "FUT" | "EQ";
      strike: number;
      premium: number;
      qty: number;
      iv?: number;
      expiry_date?: string;
    }[];
    spot: number;
    days_offset?: number;
    spot_range_pct?: number;
  }) =>
    request<PayoffResponse>("/api/options/payoff", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  quoteOptionBasketMargin: (
    legs: {
      exchange_segment: "NSE" | "NFO" | "BSE" | "BFO";
      symbol: string;
      txn_type: "B" | "S";
      qty: number;
      order_type?: string;
      product?: string;
      price?: number;
      strike?: number;
    }[]
  ) =>
    request<{ required_margin: number; available_margin: number; affordable: boolean; source: string }>(
      "/api/options/basket/margin",
      { method: "POST", body: JSON.stringify({ legs }) }
    ),

  placeOptionBasket: (body: {
    legs: {
      exchange_segment: "NSE" | "NFO" | "BSE" | "BFO";
      symbol: string;
      txn_type: "B" | "S";
      qty: number;
      order_type?: string;
      product?: string;
      price?: number;
      reference_ltp?: number;
      strike?: number;
    }[];
    confirm_live: boolean;
  }) =>
    request<{ ok: boolean; execution_mode: ExecutionMode; legs_placed: unknown[] }>(
      "/api/options/basket/order",
      { method: "POST", body: JSON.stringify(body) }
    ),

  getOptionCandlesBundle: (params: {
    spotId?: number;
    ceId?: number;
    peId?: number;
    timeframe: Timeframe;
    days?: number;
  }) => {
    const q = new URLSearchParams({
      spot_id: String(params.spotId ?? 0),
      ce_id: String(params.ceId ?? 0),
      pe_id: String(params.peId ?? 0),
      timeframe: params.timeframe,
      days: String(params.days ?? 3),
    });
    return request<{
      timeframe: Timeframe;
      spot_candles: Candle[];
      ce_candles: Candle[];
      pe_candles: Candle[];
      combined_candles: Candle[];
    }>(`/api/options/candles-bundle?${q.toString()}`);
  },

  // Multi-Chart Workspace
  getChartPresets: () =>
    request<{ presets: Record<string, unknown>[] }>("/api/charts/presets"),

  getChartMarketBar: () =>
    request<{
      items: { label: string; instrument_id: number; segment: string; tick: Tick | null }[];
    }>("/api/charts/market-bar"),

  syncChartSubscriptions: (instrumentIds: number[]) =>
    request<{
      ok: boolean;
      unique_chart_subscribed: number;
      deduplicated_requested: number;
      total_subscribed: number;
      ws_limit: number;
      limit_reached: boolean;
      error?: string;
    }>("/api/charts/subscribe-sync", {
      method: "POST",
      body: JSON.stringify({ instrument_ids: instrumentIds }),
    }),

  unsubscribeAllCharts: () =>
    request<{ ok: boolean; unsubscribed: number }>("/api/charts/unsubscribe", { method: "POST" }),

  listChartLayouts: () =>
    request<{ layouts: Record<string, unknown>[] }>("/api/charts/layouts"),

  saveChartLayout: (body: {
    name: string;
    layout_type: string;
    panels: unknown[];
    sync: Record<string, unknown>;
    split_ratios: Record<string, unknown>;
    set_active?: boolean;
  }) =>
    request<{ layout: Record<string, unknown> }>("/api/charts/layouts", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  deleteChartLayout: (id: number) =>
    request<{ ok: boolean }>(`/api/charts/layouts/${id}`, { method: "DELETE" }),

  getChartDrawings: (symbol: string) =>
    request<{ symbol: string; drawings: unknown[] }>(
      `/api/charts/drawings/${encodeURIComponent(symbol)}`
    ),

  saveChartDrawings: (symbol: string, instrumentId: number, drawings: unknown[]) =>
    request<{ symbol: string; drawings: unknown[] }>(
      `/api/charts/drawings/${encodeURIComponent(symbol)}`,
      {
        method: "PUT",
        body: JSON.stringify({ instrument_id: instrumentId, drawings }),
      }
    ),

  listChartAlerts: (symbol?: string) =>
    request<{ alerts: Record<string, unknown>[] }>(
      symbol ? `/api/charts/alerts?symbol=${encodeURIComponent(symbol)}` : "/api/charts/alerts"
    ),

  createChartAlert: (body: {
    instrument_id: number;
    symbol: string;
    exchange_segment: string;
    target_price: number;
    condition: "ABOVE" | "BELOW";
    note?: string;
  }) =>
    request<{ alert: Record<string, unknown> }>("/api/charts/alerts", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  deleteChartAlert: (id: number) =>
    request<{ ok: boolean }>(`/api/charts/alerts/${id}`, { method: "DELETE" }),

  getSystemHealth: () =>
    request<{
      overall_status: "HEALTHY" | "DEGRADED" | "CRITICAL";
      data_source?: {
        strict_sahi_only: boolean;
        badge: string;
        primary_stream: string;
        history_snapshot: string;
        scrip_master: string;
        chart_library: string;
        third_party_market_feeds: string[];
      };
      server_perf?: {
        cpu_cores: number;
        rss_mb: number | null;
        event_loop_lag_ms: number;
        tick_rate_per_sec: number;
        ws_connected_clients: number;
        ws_current_queue_size: number;
        ws_max_queue_size: number;
        ws_dropped_frames: number;
      };
      pipeline?: {
        sahi_ticks_in: number;
        md_cache_updates: number;
        candle_bar_updates: number;
        ws_batches_sent: number;
        ws_ticks_sent: number;
        ws_candles_sent: number;
        ws_dropped_frames: number;
      };
      rest: {
        authenticated: boolean;
        session_expired: boolean;
        key_id: string | null;
        key_type: string;
        user_id: string;
        scopes: string[];
        expires_at: string | null;
        expires_in_seconds: number | null;
        static_ip_error: string | null;
        latency_ms: number | null;
      };
      market_feed: FeedHealth & {
        per_instrument?: Record<
          string,
          { mode: string; last_tick_at: string; source?: string; ltp: number | null }
        >;
        subscribed_ids?: number[];
      };
      order_feed: { connected: boolean };
      mode: { execution_mode: ExecutionMode; live_unlocked: boolean };
      market: MarketPhase;
      instruments: {
        count: number;
        last_refresh_at: string | null;
        age_hours: number | null;
        is_stale: boolean;
      };
      rate_limits: Record<string, { per_sec: number; per_min: number; per_day: number; cooldown_remaining: number }>;
      risk: { kill_switch_active: boolean; limits: Record<string, unknown> };
      recent_errors: {
        timestamp: string;
        data: { level: string; category: string; message: string; details?: Record<string, unknown> };
      }[];
      go_live_checklist: {
        all_passed: boolean;
        live_unlocked: boolean;
        execution_mode: ExecutionMode;
        items: {
          id: string;
          label: string;
          passed: boolean;
          actionable: boolean;
          action?: "static_ip" | "reconciliation" | "kill_switch" | "one_lot_plan";
          detail: string;
        }[];
        one_lot_test_plan: { step: string; title: string; detail: string }[];
      };
    }>("/api/system/health"),

  verifyChecklistItem: (action: "static_ip" | "kill_switch" | "reconciliation" | "one_lot_plan") =>
    request<{
      ok: boolean;
      action: string;
      go_live_checklist: {
        all_passed: boolean;
        live_unlocked: boolean;
        execution_mode: ExecutionMode;
        items: {
          id: string;
          label: string;
          passed: boolean;
          actionable: boolean;
          action?: "static_ip" | "reconciliation" | "kill_switch" | "one_lot_plan";
          detail: string;
        }[];
        one_lot_test_plan: { step: string; title: string; detail: string }[];
      };
    }>("/api/system/verify-checklist", {
      method: "POST",
      body: JSON.stringify({ action }),
    }),

  unlockLiveMode: (ackPhrase: string) =>
    request<{ ok: boolean; live_unlocked: boolean; session: SessionStatus }>(
      "/api/auth/live-unlock",
      {
        method: "POST",
        body: JSON.stringify({ ack_phrase: ackPhrase }),
      }
    ),

  lockLiveMode: () =>
    request<{ ok: boolean; live_unlocked: boolean; session: SessionStatus }>(
      "/api/auth/live-lock",
      { method: "POST" }
    ),
};
