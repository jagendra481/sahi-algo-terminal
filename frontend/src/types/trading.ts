export type ExecutionMode = "PAPER" | "LIVE";
export type KeyType = "REGULAR" | "TOTP";
export type Timeframe = "1s" | "1m" | "3m" | "5m" | "15m" | "30m" | "1h" | "1d";
export type NavTab =
  | "dashboard"
  | "strategies"
  | "backtest"
  | "orders"
  | "positions"
  | "option-chain"
  | "charts"
  | "risk"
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
  last_tick_at: string | null;
  rest_latency_ms: number | null;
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
  prev_close_price: number;
  volume_today: number;
  open_price: number;
  high_price: number;
  low_price: number;
  total_buy_qty?: number;
  total_sell_qty?: number;
  best_buys?: DepthLevel[];
  best_sells?: DepthLevel[];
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
  last_trade_price: number;
  volume_today: number;
  open_interest: number | null;
  prev_open_interest: number | null;
  prev_close_price: number;
  top_bid_price: number | null;
  top_bid_qty: number | null;
  top_ask_price: number | null;
  top_ask_qty: number | null;
  implied_volatility: number | null;
  greeks: OptionGreeks | null;
}

export interface OptionStrikeRow {
  strike: number;
  ce: OptionLeg | null;
  pe: OptionLeg | null;
}

export interface OptionChain {
  underlying_id: number;
  expiry: string;
  last_price: number | null;
  strikes: OptionStrikeRow[];
}

export interface MarginQuote {
  required_margin: number;
  available_margin: number;
  affordable: boolean;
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
}
