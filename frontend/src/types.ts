export interface AuthUser {
  email: string;
  name: string;
  picture: string;
  auth_method: string;
}

export interface AuthStateResponse {
  authenticated: boolean;
  user: AuthUser | null;
}

export interface QuantFactors {
  momentum_impulse: number;
  orderflow_obi: number;
  tape_aggression: number;
  mean_reversion_z: number;
  volatility_expansion: number;
  perp_basis_carry: number;
}

export interface InstrumentSnapshot {
  product_id: string;
  display_name: string;
  root_symbol: string;
  spot_pair: string;
  contract_type: 'PERP_FUTURE' | 'SPOT';
  contract_size: number;
  max_leverage: number;
  category: string;
  price: number;
  spot_index_price: number;
  best_bid: number;
  best_ask: number;
  spread_bps: number;
  change_24h_pct: number;
  volume_24h: number;
  quote_volume_24h: number;
  high_24h: number;
  low_24h: number;
  range_24h_pct: number;
  velocity_5m_pct: number;
  velocity_15m_pct: number;
  realized_vol_ann_pct: number;
  atr_pct: number;
  z_score: number;
  rsi_14: number;
  vwap: number;
  vwap_dev_pct: number;
  ema_9: number;
  ema_21: number;
  ema_trend_bps: number;
  macd_hist_bps: number;
  bb_upper: number;
  bb_mid: number;
  bb_lower: number;
  bb_width_pct: number;
  obi_pct: number;
  tape_delta_pct: number;
  basis_bps: number;
  funding_bps_hr: number;
  funding_apr_pct: number;
  open_interest: number;
  alpha_score: number;
  conviction_abs: number;
  signal: 'STRONG LONG' | 'LONG' | 'NEUTRAL' | 'SHORT' | 'STRONG SHORT';
  recommended_side: 'LONG' | 'SHORT';
  dominant_strategy: string;
  regime: string;
  hmm_state?: 'BULL' | 'CHOP' | 'BEAR';
  hmm_confidence?: number;
  hmm_probs?: { bull: number; chop: number; bear: number };
  efficiency_ratio?: number;
  rvol?: number;
  quant_summary: string;
  factors: QuantFactors;
  updated_at: number;
}

export interface Position {
  id: string;
  product_id: string;
  display_name: string;
  contract_type: 'PERP_FUTURE' | 'SPOT';
  side: 'LONG' | 'SHORT';
  contracts: number;
  contract_size: number;
  base_quantity: number;
  leverage: number;
  entry_price: number;
  mark_price: number;
  notional_usd: number;
  margin_used_usd: number;
  stop_loss: number;
  take_profit: number;
  tp1_price?: number;
  high_watermark_price: number;
  unrealized_pnl: number;
  gross_unrealized_pnl?: number;
  net_unrealized_pnl?: number;
  entry_fee_usd?: number;
  round_trip_fee_usd?: number;
  unrealized_pnl_pct: number;
  strategy_id: string;
  alpha_score: number;
  spark_conviction: number;
  spark_rationale: string;
  spark_evaluated_at?: number;
  opened_at: number;
  updated_at: number;
}

export interface OpenOrder {
  order_id: string;
  product_id: string;
  display_name: string;
  side: 'BUY' | 'SELL';
  position_side: 'LONG' | 'SHORT';
  contracts: number;
  base_quantity: number;
  limit_price: number;
  mark_price: number;
  notional_usd: number;
  hold_usd: number;
  post_only: boolean;
  completion_pct: number;
  created_time: string;
}

export interface PortfolioSummary {
  initial_capital: number;
  total_equity: number;
  available_cash: number;
  margin_used: number;
  margin_utilization_pct: number;
  gross_notional: number;
  net_exposure_usd: number;
  long_notional: number;
  short_notional: number;
  unrealized_pnl: number;
  realized_pnl: number;
  gross_realized_pnl?: number;
  gross_unrealized_pnl?: number;
  gross_pnl?: number;
  closed_fees?: number;
  open_entry_fees?: number;
  total_return_usd: number;
  total_return_pct: number;
  total_fees: number;
  win_count: number;
  loss_count: number;
  win_rate_pct: number;
  max_drawdown_pct: number;
  open_positions_count: number;
  positions: Position[];
  open_orders_count?: number;
  open_orders_hold_usd?: number;
  open_orders?: OpenOrder[];
  trading_mode: 'PAPER' | 'LIVE';
  coinbase_configured: boolean;
  cfm_margin_health?: {
    active_window: 'INTRADAY' | 'OVERNIGHT';
    minutes_to_overnight: number;
    intraday_level: string;
    intraday_initial_margin: number;
    intraday_maintenance_margin: number;
    intraday_liq_buffer_pct: number;
    intraday_buying_power: number;
    overnight_level: string;
    overnight_initial_margin: number;
    overnight_maintenance_margin: number;
    overnight_liq_buffer_pct: number;
    overnight_buying_power: number;
    spark_derisk_pick?: {
      decision_id: string;
      close_product_id: string;
      close_display_name: string;
      keep_product_id: string;
      keep_display_name: string;
      conviction: number;
      thesis: string;
      latency_ms: number;
    } | null;
  };
  analytics?: {
    db_path: string;
    total_executions: number;
    open_trades_count?: number;
    closed_trades_count: number;
    entry_fees_usd?: number;
    exit_fees_usd?: number;
    total_fees_usd?: number;
    avg_fee_per_fill_usd?: number;
    gross_profit_usd: number;
    gross_loss_usd: number;
    avg_win_usd: number;
    avg_loss_usd: number;
    profit_factor: number;
    expectancy_usd: number;
    by_strategy: {
      strategy_id: string;
      entries: number;
      closed: number;
      wins: number;
      losses: number;
      gross_pnl?: number;
      net_pnl: number;
      fees_usd: number;
    }[];
    by_product: {
      product_id: string;
      display_name: string;
      trades: number;
      closed: number;
      wins: number;
      gross_pnl?: number;
      net_pnl: number;
      fees_usd: number;
    }[];
  };
  champions_cup?: {
    handle: string;
    competition_name: string;
    status: 'PRE_START' | 'ACTIVE' | 'COMPLETED';
    start_ts: number;
    end_ts: number;
    seconds_to_start: number;
    seconds_remaining: number;
    starting_equity: number;
    official_baseline_locked: boolean;
    current_equity: number;
    net_pnl_usd: number;
    return_pct: number;
    rank_notional?: number;
    rank_pct?: number;
    qualifying_volume_usd: number;
    qualifying_trades_count: number;
    warmup_volume_usd: number;
    warmup_trades_count: number;
    official_volume_usd: number;
    official_trades_count: number;
    open_cde_notional_usd: number;
    qualifying_only_mode: boolean;
    next_volume_milestone_usd: number;
    milestone_progress_pct: number;
  };
}

export interface TradeRecord {
  id: string;
  product_id: string;
  display_name: string;
  contract_type: string;
  action: string;
  side: string;
  position_side: string;
  price: number;
  base_quantity: number;
  contracts: number;
  notional_usd: number;
  leverage: number;
  fee_usd: number;
  realized_pnl: number;
  realized_pnl_pct: number;
  strategy_id: string;
  alpha_score: number;
  spark_conviction: number;
  rationale: string;
  venue: string;
  created_at: number;
}

export interface SparkTelemetry {
  online: boolean;
  status: string;
  host: string;
  base_url: string;
  model: string;
  gpu_name: string;
  gpu_util_pct: number;
  gpu_temp_c: number;
  mem_used_gb: number;
  mem_total_gb: number;
  kv_cache_pct: number;
  spec_decode_accept_pct: number;
  prefix_cache_hit_pct: number;
  requests_running: number;
  requests_waiting: number;
  last_latency_ms: number;
  tokens_per_sec: number;
  total_inferences: number;
  total_tokens: number;
  is_inferring?: boolean;
  active_stream_type?: string;
  current_stream_text?: string;
  updated_at: number;
}

export interface SparkDecision {
  id: string;
  trigger_source: string;
  model: string;
  regime: string;
  product_id: string;
  action: 'LONG' | 'SHORT' | 'HOLD' | 'CLOSE';
  conviction: number;
  recommended_leverage: number;
  stop_loss_pct: number;
  take_profit_pct: number;
  thesis: string;
  risk_notes: string;
  prompt_tokens: number;
  completion_tokens: number;
  latency_ms: number;
  executed: number;
  created_at: number;
}

export interface SparkChatMessage {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  ts: number;
  tokens?: number;
  latency_ms?: number;
  model?: string;
}

export interface BackendProcessStatus {
  id: string;
  name: string;
  status: string;
  metric_primary: string;
  metric_secondary: string;
  latency_ms: number;
  heartbeat_age_s: number;
  detail: string;
}

export interface EnrichedCandle {
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  ema9: number;
  ema21: number;
  bb_upper: number;
  bb_mid: number;
  bb_lower: number;
  vwap: number;
  rsi?: number;
  z_score?: number;
}

export interface OrderbookLevel {
  price: number;
  size: number;
}

export interface OrderbookData {
  product_id?: string;
  bids: OrderbookLevel[];
  asks: OrderbookLevel[];
  bid_depth_10?: number;
  ask_depth_10?: number;
  obi_pct: number;
}

export interface MarketTradeTape {
  trade_id: string;
  product_id: string;
  display_name: string;
  contract_type: string;
  price: number;
  size: number;
  notional_usd: number;
  side: 'BUY' | 'SELL';
  time: string;
  ts: number;
}

export interface ChartSeriesData {
  product_id: string;
  timeframe?: string;
  snapshot: InstrumentSnapshot;
  candles: EnrichedCandle[];
  orderbook: OrderbookData;
  recent_trades: MarketTradeTape[];
}

export type CandidateStatus =
  | 'EXECUTED'
  | 'ELIGIBLE'
  | 'BELOW_THRESHOLD'
  | 'LOW_LIQUIDITY'
  | 'REGIME_CHOP'
  | 'REGIME_MISMATCH'
  | 'COOLDOWN'
  | 'IN_POSITION'
  | 'STRATEGY_OFF'
  | 'SPOT_NO_SHORT'
  | 'SPOT_DISABLED'
  | 'PAUSED'
  | 'CAPACITY'
  | 'REJECTED'
  | 'NO_PRICE';

export interface AgentCycleCandidate {
  product_id: string;
  display_name: string;
  contract_type: 'PERP_FUTURE' | 'SPOT';
  side: 'LONG' | 'SHORT';
  conviction: number;
  alpha: number;
  strategy: string;
  status: CandidateStatus;
}

/** Published by the backend every autonomous cycle (~5s) as `agent_cycle`. */
export interface AgentCycleReport {
  cycle: number;
  ts: number;
  auto_pilot: boolean;
  min_conviction: number;
  max_positions: number;
  universe: number;
  passed_conviction: number;
  eligible: number;
  executed: number;
  exits: number;
  open_positions: number;
  outcome: string;
  spark: {
    id: string;
    product_id: string;
    action: 'LONG' | 'SHORT' | 'HOLD' | 'CLOSE';
    conviction: number;
    age_s: number;
    status: string;
  } | null;
  candidates: AgentCycleCandidate[];
  kind?: 'trade' | 'exit' | 'idle' | 'capacity' | 'paused' | 'error';
  duration_ms?: number;
  interval_s?: number;
  spark_evaluated?: boolean;
  spark_interval_s?: number;
  at_capacity?: boolean;
}

export interface AgentStats {
  runs_1h: number;
  runs_24h: number;
  avg_interval_s: number;
  avg_duration_ms: number;
  entries_1h: number;
  entries_24h: number;
  closes_24h: number;
  last_trade_ts: number;
}

export interface ActivityEvent {
  id: string;
  subsystem: string;
  level: string;
  message: string;
  meta?: Record<string, any>;
  ts: number;
}

export interface Toast {
  id: number;
  message: string;
  tone: 'neutral' | 'up' | 'down' | 'warn';
}
