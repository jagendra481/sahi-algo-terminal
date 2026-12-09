export type ExecutionMode = "PAPER" | "LIVE";
export type KeyType = "REGULAR" | "TOTP";
export type Timeframe = "1s" | "1m" | "3m" | "5m" | "15m" | "30m" | "1h" | "1d";
export type NavTab =
  | "dashboard"
  | "strategies"
  | "backtest"
  | "orders"
  | "positions"
  | "options"
  | "option-chain"
  | "multi-chart"
  | "charts"
  | "risk"
  | "health"
  | "logs"
  | "settings";

export interface MarketPhase {
  phase: "OPEN" | "PRE_OPEN" | "CLOSED" | "MAINTENANCE";
  is_open: boolean;
  in_maintenance: boolean;
  ist_time: string;
}

export interface SessionStatus {
  authenticated: boolean;
  session_expired: boolean;
  execution_mode: ExecutionMode;
  live_unlocked?: boolean;
  key_id: string | null;
  key_type: KeyType;
  user_id: string;
  user_name: string;
  scopes: string[];
  expires_at: string | null;
  expires_in_seconds: number | null;
  has_totp_auto_rotate: boolean;
  static_ip_error: string | null;
  market: MarketPhase;
}

export interface FeedHealth {
  rest_ok: boolean;
  market_feed_connected: boolean;
  order_feed_connected: boolean;
  feed_stale: boolean;
  subscribed_count: number;
  subscription_limit?: number;
  last_tick_at: string | null;
  tick_rate_per_sec?: number;
  rest_latency_ms: number | null;
  state?: "CONNECTED" | "DEGRADED" | "RECONNECTING" | "DISCONNECTED";
  status_reason?: string;
  last_ws_error?: string | null;
  last_close_code?: number | null;
  reconnect_attempts?: number;
  next_reconnect_at?: string | null;
  rest_fallback_active?: boolean;
}

export interface DashboardSummary {
  available_funds: number;
  available_delivery: number;
  margin_used: number;
  realised_pnl: number;
  unrealised_pnl: number;
  day_pnl: number;
  total_pnl: number;
  open_positions_count: number;
  active_strategies_count: number;
}

export interface Position {
  exchange_segment: string;
  symbol: string;
  instrument_id: number;
  product: string;
  day_buy_qty: number;
  day_buy_avg_price: number;
  day_sell_qty: number;
  day_sell_avg_price: number;
  net_qty: number;
  net_avg_price: number;
  realised_pnl: number;
  unrealised_pnl: number;
  ltp: number;
  last_modified_at: number;
}

export interface Holding {
  isin: string;
  instrument_ids: number[];
  symbol: string;
  company_name: string;
  t1_qty: number;
  dp_qty: number;
  holding_qty: number;
  holding_avg_price: number;
  authorised_qty: number;
  net_qty: number;
  net_avg_price: number;
  ltp: number;
  pnl: number;
  last_modified_at: number;
}

export interface Order {
  order_id: string;
  exchange_order_id: string | null;
  exchange_segment: string;
  symbol: string;
  txn_type: "B" | "S";
  order_type: string;
  product: string;
  validity: string;
  qty: number;
  filled_qty: number;
  price: number;
  trigger_price: number;
  avg_price: number;
  status: string;
  rejection_reason: string | null;
  created_at: number;
  placed_at: number | null;
  last_modified_at: number;
}

export interface Trade {
  exchange_trade_id: string;
  order_id: string;
  exchange_order_id: string | null;
  exchange_segment: string;
  symbol: string;
  txn_type: "B" | "S";
  product: string;
  qty: number;
  price: number;
  traded_at: number;
}

export interface Instrument {
  id: number;
  isin: string;
  symbol: string;
  company_name: string;
  series: string;
  underlying_symbol: string;
  exchange: string;
  segment: string;
  instrument_type: string;
  option_type: string;
  expiry_date: string;
  strike_price: number;
  lot_size: number;
  tick_size: number;
  freeze_quantity: number;
}

export interface DepthLevel {
  price: number;
  qty: number;
  num_orders: number;
}

export interface Tick {
  instrument_id: number;
  last_trade_price: number;
  last_trade_time?: number | null;
  prev_close_price: number;
  volume_today: number;
  open_price: number;
  high_price: number;
  low_price: number;
  open_interest?: number | null;
  prev_open_interest?: number | null;
  total_buy_qty?: number;
  total_sell_qty?: number;
  best_buys?: DepthLevel[];
  best_sells?: DepthLevel[];
  source?: string;
  received_at_ms?: number;
}

export interface Candle {
  timestamp: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  open_interest?: number;
}

export interface WatchlistEntry {
  id: number;
  watchlist_name: string;
  instrument_id: number;
  symbol: string;
  exchange_segment: string;
  tick: Tick | null;
}

export interface OptionGreeks {
  delta: number | null;
  gamma: number | null;
  theta: number | null;
  vega: number | null;
}

export interface OptionLeg {
  instrument_id: number;
  symbol?: string;
  exchange_segment?: "NFO" | "BFO";
  lot_size?: number;
  last_trade_price: number;
  last_trade_time?: number | null;
  volume_today: number;
  open_interest: number | null;
  prev_open_interest: number | null;
  prev_close_price: number;
  price_change?: number;
  price_change_pct?: number;
  oi_change?: number;
  oi_change_pct?: number;
  buildup?: string;
  top_bid_price: number | null;
  top_bid_qty: number | null;
  top_ask_price: number | null;
  top_ask_qty: number | null;
  implied_volatility: number | null;
  greeks: OptionGreeks | null;
  greeks_source?: "sahi" | "black_scholes" | "unavailable";
}

export interface OptionStrikeRow {
  strike: number;
  ce: OptionLeg | null;
  pe: OptionLeg | null;
}

export interface OptionUnderlyingPreset {
  underlying_symbol: string;
  label: string;
  instrument_id: number;
  segment: string;
  opt_segment: "NFO" | "BFO";
  lot_size: number;
  is_index: boolean;
}

export interface OptionExpiryMeta {
  expiry: string;
  dte: number;
  is_monthly: boolean;
  kind: "WEEKLY" | "MONTHLY";
}

export interface OptionChain {
  underlying_id: number;
  underlying_symbol?: string;
  expiry: string;
  dte?: number;
  last_price: number | null;
  futures?: {
    instrument_id: number;
    symbol: string;
    segment: string;
    expiry: string;
    last_price?: number | null;
  } | null;
  atm_strike?: number | null;
  pcr_oi?: number;
  pcr_oi_change?: number;
  total_ce_oi?: number;
  total_pe_oi?: number;
  total_ce_oi_change?: number;
  total_pe_oi_change?: number;
  max_pain?: number | null;
  atm_iv?: number | null;
  strikes: OptionStrikeRow[];
  market?: MarketPhase;
  feed?: FeedHealth;
  source?: string;
  api_warning?: string | null;
  ws_subscribed_count?: number;
  ws_limit?: number;
  options_subscribed_count?: number;
  last_updated_at?: string;
  last_known_data_at?: string;
  risk_free_rate?: number;
  dividend_yield?: number;
}

export interface OptionStructureResponse {
  underlying_symbol: string;
  expiry: string;
  spot: number | null;
  atm_strike: number;
  max_pain: number | null;
  pcr_oi: number;
  by_strike: {
    strike: number;
    ce_oi: number;
    pe_oi: number;
    ce_oi_change: number;
    pe_oi_change: number;
    ce_iv: number | null;
    pe_iv: number | null;
    ce_ltp: number;
    pe_ltp: number;
    ce_buildup: string;
    pe_buildup: string;
  }[];
  buildup_counts: Record<string, number>;
  intraday_series: {
    timestamp: number;
    time_label: string;
    spot: number;
    pcr_oi: number;
    total_ce_oi: number;
    total_pe_oi: number;
    atm_iv: number | null;
  }[];
}

export interface PayoffLegDraft {
  id: string;
  txn_type: "B" | "S";
  option_type: "CE" | "PE" | "FUT" | "EQ";
  strike: number;
  expiry_date: string;
  qty: number; // total quantity (lots * lot_size)
  lots: number;
  lot_size: number;
  premium: number;
  iv: number;
  symbol: string;
  exchange_segment: "NFO" | "BFO" | "NSE" | "BSE";
  instrument_id?: number;
}

export interface PayoffResponse {
  grid: { spot: number; expiry_pnl: number; t0_pnl: number }[];
  breakevens: number[];
  max_profit: number | null;
  max_loss: number | null;
  net_premium: number;
  total_greeks: { delta: number; gamma: number; theta: number; vega: number };
  risk_free_rate: number;
  dividend_yield: number;
  days_offset: number;
}

export interface MarginQuote {
  required_margin: number;
  available_margin: number;
  affordable: boolean;
  price_used?: number;
  qty?: number;
  charges?: number;
  total_required?: number;
  account_mode?: "PAPER" | "LIVE" | string;
  is_estimated?: boolean;
  margin_note?: string;
}

export interface OrderTicketDraft {
  exchange_segment: "NSE" | "NFO" | "BSE" | "BFO";
  symbol: string;
  instrument_id?: number;
  txn_type: "B" | "S";
  qty: number;
  lot_size?: number;
  price: number;
  product?: "C" | "I" | "M" | "F";
}

export interface RuleOperand {
  kind: "indicator" | "ohlcv" | "constant" | "pattern";
  name?: string;
  field?: string;
  value?: number;
  params?: Record<string, number | string>;
  multiplier?: number;
  offset?: number;
}

export interface RuleNode {
  type: "group" | "condition";
  logic?: "AND" | "OR" | "NOT";
  children?: RuleNode[];
  left?: RuleOperand;
  operator?: ">" | "<" | ">=" | "<=" | "==" | "crosses_above" | "crosses_below" | "within_n_bars";
  right?: RuleOperand;
  within_bars?: number;
  sub_operator?: ">" | "<" | "crosses_above" | "crosses_below";
}

export interface StrategySymbolRef {
  instrument_id: number;
  symbol: string;
  exchange_segment: "NSE" | "NFO" | "BSE" | "BFO";
}

export interface StrategyRecord {
  id: number;
  name: string;
  description: string;
  kind: "VISUAL" | "PYTHON";
  status: "RUNNING" | "PAUSED" | "STOPPED";
  timeframe: Timeframe;
  symbols: StrategySymbolRef[];
  direction: "LONG" | "SHORT" | "BOTH";
  entry_order_type: "MKT" | "LMT" | "SL-LMT" | "SL-MKT";
  product: "C" | "I" | "M" | "F";
  params: Record<string, unknown>;
  rules: Record<string, RuleNode>;
  python_code: string;
  sizing: Record<string, unknown>;
  exit_config: Record<string, unknown>;
  active_version: number;
  realised_pnl: number;
  runtime: {
    running: boolean;
    open_positions: Record<string, number>;
    realised_pnl: number;
  };
  updated_at: string | null;
}

export interface StrategyTemplate {
  id: string;
  name: string;
  category: string;
  kind: "VISUAL" | "PYTHON";
  timeframe: Timeframe;
  direction: "LONG" | "SHORT" | "BOTH";
  description: string;
  params: Record<string, unknown>;
  sizing: Record<string, unknown>;
  exit_config: Record<string, unknown>;
  rules: Record<string, RuleNode>;
  python_code: string;
}

export interface StrategySignalRecord {
  signal_id: string;
  symbol: string;
  txn_type: "B" | "S";
  qty: number;
  price: number;
  reason: string;
  status: string;
  order_ids: string[];
  created_at: string;
}

export interface StrategyVersionRecord {
  version: number;
  note: string;
  params: Record<string, unknown>;
  created_at: string;
}

export interface LogEvent {
  id: string;
  timestamp: string;
  level: string;
  category: string;
  message: string;
  details?: Record<string, unknown>;
}

export interface ToastItem {
  id: string;
  type: "success" | "error" | "warning" | "info";
  title: string;
  message?: string;
  count?: number;
}

export type ExecutionPlacementMode = "OFF" | "APPROVE" | "AUTO";

export interface ExecutionConfig {
  placement_mode: ExecutionPlacementMode;
  auto_explicitly_enabled: boolean;
  signal_ttl_seconds: number;
  price_drift_warn_pct: number;
  price_drift_block_pct: number;
  sound_enabled: boolean;
}

export interface PendingTradeApproval {
  approval_id: string;
  signal_id: string;
  strategy_id: number;
  strategy_name: string;
  symbol: string;
  exchange_segment: "NSE" | "NFO" | "BSE" | "BFO";
  instrument_id: number;
  txn_type: "B" | "S";
  order_type: string;
  product: string;
  lots: number;
  lot_size: number;
  qty: number;
  entry_price: number;
  sl_trigger_price: number;
  target_price: number;
  risk_inr: number;
  risk_reward: number | null;
  margin_required: number;
  available_margin: number;
  execution_mode: ExecutionMode;
  reasons: string[];
  created_at_ms: number;
  expires_at_ms: number;
  remaining_seconds: number;
  created_at: string;
  expires_at: string;
  status: "PENDING" | "APPROVED" | "REJECTED" | "EXPIRED";
  sl_order_type: string;
  ai_opinion?: "AGREE" | "CAUTION" | "DISAGREE" | null;
  ai_opinion_reason?: string | null;
  ai_confidence?: number | null;
  ai_suggestion_id?: string | null;
  resolution_reason?: string | null;
  order_ids?: string[];
}

export interface AiProviderErrorDetail {
  provider?: string;
  http_status?: number;
  category?: string;
  error?: {
    code?: number | string | null;
    status?: string;
    message?: string;
    details?: unknown;
    raw_body?: unknown;
  };
  raw_body?: unknown;
  sanitized_request?: Record<string, unknown> | null;
}

export interface AiTestConnectionResult {
  ok: boolean;
  provider: string;
  model: string;
  http_status: number | null;
  category: string;
  message: string;
  reply_preview: string;
  latency_ms: number;
  error: {
    code?: number | string | null;
    status?: string;
    message?: string;
    details?: unknown;
    raw_body?: unknown;
  } | null;
  sanitized_request: Record<string, unknown> | null;
}

export interface AiAnalystSuggestion {
  available: boolean;
  error?: string;
  detail?: string;
  error_detail?: AiProviderErrorDetail | null;
  status?: string;
  cached?: boolean;
  suggestion_id?: string;
  symbol: string;
  exchange_segment?: string;
  instrument_id?: number;
  timeframe?: string;
  trigger_type?: string;
  action?: "BUY" | "SELL" | "EXIT" | "HOLD" | "NO_TRADE";
  confidence?: number;
  entry_price?: number;
  entry_low?: number;
  entry_high?: number;
  stop_loss?: number;
  targets?: number[];
  risk_reward?: number;
  key_reasons?: string[];
  invalidation?: string;
  regime_comment?: string;
  sanity_passed?: boolean;
  sanity_flags?: string[];
  second_opinion?: "AGREE" | "CAUTION" | "DISAGREE" | null;
  second_opinion_reason?: string | null;
  user_disposition?: string;
  outcome?: string;
  pnl_r?: number;
  current_ltp?: number;
  tick_age_seconds?: number | null;
  model?: string;
  latency_ms?: number;
  cost_usd?: number;
  created_at?: string;
}

export interface AiAnalystConfig {
  provider?: "auto" | "gemini" | "anthropic";
  active_provider?: "gemini" | "anthropic";
  api_key_configured: boolean;
  gemini_api_key_configured?: boolean;
  anthropic_api_key_configured?: boolean;
  model: string;
  available_models: string[];
  timeout_seconds: number;
  max_calls_per_minute: number;
  daily_call_limit: number;
  daily_cost_limit_usd: number;
  daily_calls_used: number;
  daily_cost_usd: number;
  cache_ttl_seconds: number;
  min_risk_reward: number;
  second_opinion_mode: "show_only" | "block_strong_disagree";
  disagree_confidence_threshold: number;
  auto_on_candle_close: boolean;
  auto_on_strategy_signal: boolean;
}

export interface StrategyStateSnapshot {
  strategy_id: number;
  strategy_name: string;
  running: boolean;
  status: string;
  open_positions: Record<string, number>;
  realised_pnl: number;
  decision: "IDLE" | "BUY" | "SELL" | "NO_TRADE";
  state_reason: string;
  regime: "TRENDING" | "SIDEWAYS" | "VOLATILE" | "UNKNOWN";
  adx: number;
  atr_pct: number;
  filter_block_counts: Record<string, number>;
  updated_at_ms?: number;
}
