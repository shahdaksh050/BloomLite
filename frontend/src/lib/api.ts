export const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000";
export const WS_BASE = process.env.NEXT_PUBLIC_WS_URL || "ws://127.0.0.1:8000/ws/live";

export interface Provenance {
  source_id: string;
  source_name: string;
  source_tier: "T1_REGULATORY" | "T2_COMPANY_IR" | "T3_CORROBORATED_WIRE" | "T4_UNVERIFIED";
  source_url: string;
  raw_sha256: string;
  published_at_utc: string;
  fetched_at_utc: string;
  freshness_label: "LIVE" | "DELAYED_15M" | "EOD" | "SYNTHETIC_FIXTURE" | "UNKNOWN";
  discrepancy_pct?: number | null;
  status: "VERIFIED" | "CORROBORATING" | "CONFLICTING" | "STALE" | "DEGRADED";
}

export interface ImpactBand {
  event_id: string;
  symbol: string;
  company_name: string;
  market: string;
  sector: string;
  horizon: string;
  p10_pct: number;
  p50_pct: number;
  p90_pct: number;
  confidence: number;
  regime: string;
  analog_sample_size: number;
  model_version: string;
  causal_path: string[];
  plain_english_reason: string;
  direction_bias: "POSITIVE" | "NEGATIVE" | "MIXED";
}

export type Exposure = Pick<ImpactBand, "symbol" | "company_name" | "market" | "sector" | "causal_path">;

export interface VerifiedEvent {
  exposures?: Exposure[];
  event_id: string;
  category: string;
  region: string;
  severity: "CRITICAL" | "HIGH" | "MEDIUM" | "LOW";
  affected_sectors: string[];
  affected_symbols: string[];
  chokepoints: string[];
  shock_magnitude: number;
  summary: {
    headline: string;
    eli10: string;
    why_it_matters: string;
    investor_detail: string;
    key_numbers: string[];
    llm_provider: string;
    verifier_passed: boolean;
    verifier_fallback: boolean;
    verifier_notes: string[];
  };
  provenance: Provenance;
  impacts: ImpactBand[];
  raw_excerpt: string;
  latency_ms: number;
}

export interface TradeSignal {
  signal_id: string;
  symbol: string;
  company_name: string;
  market: string;
  sector: string;
  action:
    | "STRONG_BULLISH"
    | "BULLISH"
    | "NEUTRAL_WATCH"
    | "BEARISH"
    | "STRONG_BEARISH"
    | "HEDGE_VOL"
    | "INSUFFICIENT_DATA";
  conviction: number;
  horizon: string;
  reference_price: number;
  entry_zone_low?: number | null;
  entry_zone_high?: number | null;
  invalidation_price?: number | null;
  target_band_low?: number | null;
  target_band_high?: number | null;
  expected_range_pct: [number, number];
  risk_reward_ratio?: number | null;
  median_return_pct?: number | null;
  suggested_position_pct?: number | null;
  cost_round_trip_bps?: number | null;
  alpha_zscore?: number | null;
  triangulation_score?: number | null;
  active_vectors?: number | null;
  xvary_pillars?: Record<string, number> | null;
  variant_perception?: string | null;
  adversarial_case?: string | null;
  kill_criteria?: string[];
  evidence_event_ids?: string[];
  derivatives_playbook?: string | null;
  key_drivers: string[];
  key_risks: string[];
  freshness_label: string;
  data_status: string;
  regime: string;
  disclaimer: string;
}

export interface BellwetherShock {
  shock_id: string;
  symbol: string;
  company_name: string;
  market: string;
  sector: string;
  direction: "SURGE" | "DROP";
  severity: "CRITICAL" | "HIGH" | "MEDIUM" | "LOW";
  price: number;
  prev_close: number;
  change_pct: number;
  change_5m_pct: number | null;
  rvol: number;
  z_score: number;
  vwap_break?: string | null;
  trigger_reason: string;
  eli10_explanation: string;
  domino_impacts: { symbol: string; name: string; market: string; estimated_ripple_pct: number; relation: string }[];
  chart_url?: string | null;
  freshness_label: string;
}

export interface MarketQuote {
  symbol: string;
  name: string;
  market: string;
  sector: string;
  currency: string;
  price: number;
  prev_close: number;
  change_pct: number;
  rvol: number;
  provenance: Provenance;
}

export interface SectorPulse {
  sector_id: string;
  sector_name: string;
  market: string;
  proxy_symbol: string;
  change_pct: number;
  momentum_score: number;
  rotation_state: "LEADING" | "IMPROVING" | "WEAKENING" | "LAGGING";
  top_gainer: string;
  top_loser: string;
  active_catalysts: number;
  oil_beta: number;
  rate_beta: number;
  geopolitical_sensitivity: number;
}

export interface OpenIPO {
  freshness_label: string;
  ipo_id: string;
  company_name: string;
  market: string;
  board: string;
  sector: string;
  status: string;
  price_band: string;
  issue_size: string;
  open_date: string;
  close_date: string;
  listing_date: string;
  subscription_total_x?: number | null;
  subscription_qib_x?: number | null;
  subscription_nii_x?: number | null;
  subscription_retail_x?: number | null;
  unofficial_gmp_pct?: number | null;
  gmp_quarantine_note: string;
  peer_sector_change_pct: number;
  vix_regime: string;
  world_event_headwind: number;
  verdict: string;
  conviction: number;
  eli10_note: string;
  risk_flags: string[];
  filing_url: string;
  source_tier: string;
}

export interface ScreenerCheck {
  label: string;
  status: "PASS" | "WATCH" | "FLAG";
  detail: string;
}

export interface ScreenerRow {
  symbol: string;
  name: string;
  market: string;
  sector: string;
  sector_name: string;
  currency: string;
  price: number;
  in_watchlist: boolean;
  has_active_shock: boolean;
  domino_peers: string[];
  oil_beta: number;
  rate_beta: number;
  geopolitical_sensitivity: number;
  active_events_count: number;
  event_impact_p50_pct: number;
  causal_path: string[];
  top_event_headline: string;
  signal_action: TradeSignal["action"];
  conviction: number;
  invalidation_price?: number | null;
  risk_reward_ratio?: number | null;
  expected_range_pct: [number, number];
  derivatives_playbook?: string | null;
  // Technicals
  ema_stack: string;
  golden_death_cross: string;
  dist_ema20_pct: number;
  dist_ema50_pct: number;
  dist_ema200_pct: number;
  rsi_14: number;
  rsi_zone: string;
  macd_state: string;
  adx_14: number;
  adx_regime: string;
  bb_width_pct: number;
  squeeze_on: boolean;
  atr_pct: number;
  gap_pct: number;
  dist_52w_high_pct: number;
  dist_52w_low_pct: number;
  perf_1d_pct: number;
  perf_1w_pct?: number | null;
  perf_1m_pct?: number | null;
  perf_3m_pct?: number | null;
  perf_6m_pct?: number | null;
  perf_1y_pct?: number | null;
  rs_vs_bench_3m?: number | null;
  rs_rank: number;
  z_score_20: number;
  max_drawdown_90d_pct: number;
  annualized_vol_pct: number;
  minervini_score: number;
  minervini_pass: boolean;
  rvol: number;
  tech_score: number;
  technical_rating: string;
  sparkline_20d: number[];
  // Fundamentals
  has_fundamentals: boolean;
  market_cap_display?: number | null;
  market_cap_unit: string;
  pe_ttm?: number | null;
  forward_pe?: number | null;
  peg?: number | null;
  pb?: number | null;
  ps?: number | null;
  ev_ebitda?: number | null;
  fcf_yield_pct?: number | null;
  dividend_yield_pct?: number | null;
  roe_pct?: number | null;
  roa_pct?: number | null;
  opm_pct?: number | null;
  net_margin_pct?: number | null;
  debt_to_equity?: number | null;
  current_ratio?: number | null;
  beta?: number | null;
  rev_growth_pct?: number | null;
  earn_growth_pct?: number | null;
  short_pct_float?: number | null;
  analyst_upside_pct?: number | null;
  graham_number?: number | null;
  graham_discount_pct?: number | null;
  piotroski_score?: number | null;
  dvm_durability: number;
  dvm_valuation: number;
  dvm_momentum: number;
  quality_score: number;
  snowflake: {
    valuation: number;
    growth: number;
    profitability: number;
    health: number;
    momentum: number;
  };
  checks: ScreenerCheck[];
  pros: string[];
  cons: string[];
  // Options / F&O
  pcr_oi: number;
  iv_rank: number;
  iv_percentile: number;
  atm_iv_pct: number;
  max_pain: number;
  max_pain_dist_pct: number;
  gamma_flip: number;
  gamma_flip_dist_pct: number;
  call_wall: number;
  put_wall: number;
  net_gex_total: number;
  dealer_regime: string;
  futures_basis_pct: number;
  oi_change_pct: number;
  oi_buildup_quadrant: string;
  vol_oi_ratio: number;
  options_eli10: string;
  // Provenance
  source_tier: string;
  data_status: string;
  freshness_label: string;
  regime: string;
  matched_reasons?: string[];
}

export interface ScreenerPreset {
  preset_id: string;
  name: string;
  group: "MOMENTUM" | "QUALITY" | "OPTIONS" | "WORLD";
  query: string;
  description: string;
  eli10: string;
  match_count: number;
}

export interface SavedScreen {
  filters?: {
    search?: string;
    hideUnverified?: boolean;
    watchlistOnly?: boolean;
    sortBy?: string;
    sortDir?: "asc" | "desc";
  };
  screen_id: string;
  name: string;
  description: string;
  query: string;
  market: string;
  created_at_utc: string;
}

export async function apiGet<T>(path: string): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, { cache: "no-store" });
  if (!res.ok) throw new Error(`API ${res.status}: ${path}`);
  return res.json();
}

export async function apiPost<T>(path: string, body?: unknown): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    method: "POST",
    headers: body ? { "Content-Type": "application/json" } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!res.ok) throw new Error(`API ${res.status}: ${path}`);
  return res.json();
}

export async function apiPut<T>(path: string, body?: unknown): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    method: "PUT",
    headers: body ? { "Content-Type": "application/json" } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!res.ok) throw new Error(`API ${res.status}: ${path}`);
  return res.json();
}

export async function apiDelete<T>(path: string): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, { method: "DELETE" });
  if (!res.ok) throw new Error(`API ${res.status}: ${path}`);
  return res.json();
}
