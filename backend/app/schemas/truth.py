"""Core typed contracts for BloomLite's Truth Core, Impact Engine, Shocks, IPOs, Derivatives & Signals."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field, model_validator


def utc_now() -> datetime:
    return datetime.now(UTC)


class SourceTier(str, Enum):
    T1_REGULATORY = "T1_REGULATORY"
    T2_COMPANY_IR = "T2_COMPANY_IR"
    T3_CORROBORATED_WIRE = "T3_CORROBORATED_WIRE"
    T4_UNVERIFIED = "T4_UNVERIFIED"


class DataStatus(str, Enum):
    VERIFIED = "VERIFIED"
    CORROBORATING = "CORROBORATING"
    CONFLICTING = "CONFLICTING"
    STALE = "STALE"
    DEGRADED = "DEGRADED"


class FreshnessLabel(str, Enum):
    LIVE = "LIVE"
    DELAYED_15M = "DELAYED_15M"
    EOD = "EOD"
    SYNTHETIC_FIXTURE = "SYNTHETIC_FIXTURE"
    UNKNOWN = "UNKNOWN"


class SignalAction(str, Enum):
    STRONG_BULLISH = "STRONG_BULLISH"
    BULLISH = "BULLISH"
    NEUTRAL_WATCH = "NEUTRAL_WATCH"
    BEARISH = "BEARISH"
    STRONG_BEARISH = "STRONG_BEARISH"
    HEDGE_VOL = "HEDGE_VOL"
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"


MarketCode = Literal["IN", "US", "GLOBAL"]
HorizonCode = Literal["1h", "1d", "5d", "21d", "30d"]
RegimeCode = Literal["CALM", "ELEVATED", "CRISIS"]
SeverityCode = Literal["CRITICAL", "HIGH", "MEDIUM", "LOW"]


class ProvenanceEnvelope(BaseModel):
    source_id: str
    source_name: str = ""
    source_tier: SourceTier
    source_url: str
    raw_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    published_at_utc: datetime
    fetched_at_utc: datetime = Field(default_factory=utc_now)
    freshness_label: FreshnessLabel = FreshnessLabel.UNKNOWN
    discrepancy_pct: float | None = None
    status: DataStatus = DataStatus.VERIFIED
    corroborating_sources: list[str] = Field(default_factory=list)


class CitationSpan(BaseModel):
    quote: str = Field(min_length=3)
    start_char: int = Field(ge=0)
    end_char: int = Field(gt=0)
    raw_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class VerifiedSummary(BaseModel):
    headline: str
    eli10: str
    why_it_matters: str
    investor_detail: str
    key_numbers: list[str] = Field(default_factory=list)
    citations: list[CitationSpan] = Field(default_factory=list)
    llm_provider: str = "deterministic"
    verifier_passed: bool = True
    verifier_fallback: bool = False
    verifier_notes: list[str] = Field(default_factory=list)


class MarketQuote(BaseModel):
    symbol: str
    name: str
    market: MarketCode
    sector: str
    currency: str
    price: float
    prev_close: float
    change_pct: float
    change_5m_pct: float | None = None
    volume: float = 0.0
    avg_volume: float = 0.0
    rvol: float = 1.0
    vwap: float | None = None
    day_high: float | None = None
    day_low: float | None = None
    is_bellwether: bool = False
    provenance: ProvenanceEnvelope


class ImpactBand(BaseModel):
    event_id: str
    symbol: str
    company_name: str
    market: MarketCode
    sector: str
    horizon: HorizonCode
    p10_pct: float
    p50_pct: float
    p90_pct: float
    confidence: float = Field(ge=0.0, le=1.0)
    regime: RegimeCode
    analog_sample_size: int = Field(ge=0)
    model_version: str
    causal_path: list[str]
    plain_english_reason: str
    direction_bias: Literal["POSITIVE", "NEGATIVE", "MIXED"]

    @model_validator(mode="after")
    def ordered_quantiles(self) -> ImpactBand:
        if not (self.p10_pct <= self.p50_pct <= self.p90_pct):
            raise ValueError("Quantiles must satisfy p10 <= p50 <= p90")
        return self


class VerifiedEvent(BaseModel):
    event_id: str
    category: Literal["GEOPOLITICS", "REGULATORY", "EARNINGS", "MACRO", "COMMODITY", "IPO", "SHOCK", "DERIVATIVES"]
    region: str
    severity: SeverityCode
    affected_sectors: list[str] = Field(default_factory=list)
    affected_symbols: list[str] = Field(default_factory=list)
    chokepoints: list[str] = Field(default_factory=list)
    shock_tags: list[str] = Field(default_factory=list)
    shock_magnitude: float = Field(default=0.5, ge=0.0, le=1.0)
    summary: VerifiedSummary
    provenance: ProvenanceEnvelope
    impacts: list[ImpactBand] = Field(default_factory=list)
    lat: float | None = None
    lon: float | None = None
    raw_excerpt: str = ""
    latency_ms: int = 0


class TradeSignal(BaseModel):
    signal_id: str
    symbol: str
    company_name: str
    market: MarketCode
    sector: str
    action: SignalAction
    conviction: int = Field(ge=0, le=100)
    horizon: HorizonCode
    reference_price: float
    entry_zone_low: float | None = None
    entry_zone_high: float | None = None
    invalidation_price: float | None = None
    target_band_low: float | None = None
    target_band_high: float | None = None
    expected_range_pct: tuple[float, float]
    median_return_pct: float | None = None
    risk_reward_ratio: float | None = None
    derivatives_playbook: str | None = None
    key_drivers: list[str] = Field(default_factory=list)
    key_risks: list[str] = Field(default_factory=list)
    evidence_event_ids: list[str] = Field(default_factory=list)
    # Phase 3 institutional sizing, barriers & XVARY thesis fields (optional, backward-compatible)
    suggested_position_pct: float | None = None
    kelly_fraction_raw: float | None = None
    cost_round_trip_bps: float | None = None
    vertical_barrier_days: int | None = None
    alpha_zscore: float | None = None
    triangulation_score: float | None = None
    active_vectors: int | None = None
    xvary_pillars: dict[str, int] | None = None
    variant_perception: str | None = None
    adversarial_case: str | None = None
    kill_criteria: list[str] = Field(default_factory=list)
    freshness_label: FreshnessLabel = FreshnessLabel.UNKNOWN
    data_status: DataStatus = DataStatus.VERIFIED
    regime: RegimeCode = "CALM"
    model_version: str = "champion-v1.0"
    created_at_utc: datetime = Field(default_factory=utc_now)
    disclaimer: str = "Personal Research Signal — Not SEBI/SEC Registered Advice"


class BellwetherShock(BaseModel):
    shock_id: str
    symbol: str
    company_name: str
    market: MarketCode
    sector: str
    direction: Literal["SURGE", "DROP"]
    severity: SeverityCode
    price: float
    prev_close: float
    change_pct: float
    change_5m_pct: float | None
    rvol: float
    z_score: float
    vwap_break: str | None = None
    trigger_reason: str
    eli10_explanation: str
    domino_impacts: list[dict] = Field(default_factory=list)
    chart_url: str | None = None
    detected_at_utc: datetime = Field(default_factory=utc_now)
    freshness_label: FreshnessLabel = FreshnessLabel.DELAYED_15M


class SectorPulse(BaseModel):
    sector_id: str
    sector_name: str
    market: MarketCode
    proxy_symbol: str
    change_pct: float
    momentum_score: float
    rotation_state: Literal["LEADING", "IMPROVING", "WEAKENING", "LAGGING"]
    top_gainer: str = ""
    top_loser: str = ""
    active_catalysts: int = 0
    geopolitical_sensitivity: float = 0.0
    oil_beta: float = 0.0
    rate_beta: float = 0.0
    freshness_label: FreshnessLabel = FreshnessLabel.DELAYED_15M


class OpenIPOAssessment(BaseModel):
    freshness_label: FreshnessLabel = FreshnessLabel.SYNTHETIC_FIXTURE
    ipo_id: str
    company_name: str
    market: Literal["IN", "US"]
    board: Literal["MAINBOARD", "SME", "NYSE", "NASDAQ"]
    sector: str
    status: Literal["UPCOMING", "OPEN", "CLOSED", "LISTING_SOON"]
    price_band: str
    issue_size: str
    open_date: str
    close_date: str
    listing_date: str
    # Tier-1 official metrics
    subscription_total_x: float | None = None
    subscription_qib_x: float | None = None
    subscription_nii_x: float | None = None
    subscription_retail_x: float | None = None
    # Quarantined Tier-4 estimate (explicitly separated!)
    unofficial_gmp_pct: float | None = None
    gmp_quarantine_note: str = "Tier-4 Unofficial Grey Market Estimate — NOT exchange-verified"
    # Live world-event & peer stress engine output
    peer_sector_change_pct: float = 0.0
    vix_regime: RegimeCode = "CALM"
    world_event_headwind: float = Field(default=0.0, ge=-100.0, le=100.0)
    verdict: Literal["FAVORABLE_SETUP", "SELECTIVE_APPLY", "CAUTIOUS", "AVOID_RISK_OFF"]
    conviction: int = Field(ge=0, le=100)
    eli10_note: str
    risk_flags: list[str] = Field(default_factory=list)
    filing_url: str
    source_tier: SourceTier


class OptionStrike(BaseModel):
    strike: float
    call_oi: int
    put_oi: int
    call_iv: float
    put_iv: float
    call_delta: float
    put_delta: float
    call_gamma: float
    put_gamma: float
    call_theta: float
    call_vega: float
    call_vanna: float = 0.0
    put_vanna: float = 0.0
    call_charm: float = 0.0
    put_charm: float = 0.0
    call_gex: float
    put_gex: float
    net_gex: float
    call_price: float
    put_price: float


class OptionsSummary(BaseModel):
    symbol: str
    market: MarketCode
    spot_freshness_label: FreshnessLabel = FreshnessLabel.UNKNOWN
    spot_price: float
    expiry: str
    risk_free_rate: float
    max_pain: float
    gamma_flip: float
    call_wall: float
    put_wall: float
    pcr_oi: float
    net_gex_total: float
    net_vanna_total: float = 0.0
    net_charm_total: float = 0.0
    skew_25d_pct: float | None = None
    vrp_pct: float | None = None
    vanna_regime: Literal["SUPPORTIVE_VANNA", "PRESSURE_VANNA", "NEUTRAL"] = "NEUTRAL"
    dealer_regime: Literal["POSITIVE_GAMMA_PINNING", "NEGATIVE_GAMMA_AMPLIFYING"]
    futures_fair_value: float
    futures_basis_pct: float
    # Enhanced Screener F&O fields (Sensibull / Opstra / Unusual Whales)
    atm_iv_pct: float = 22.0
    iv_rank: float = 50.0
    iv_percentile: float = 50.0
    max_pain_dist_pct: float = 0.0
    gamma_flip_dist_pct: float = 0.0
    call_wall_dist_pct: float = 0.0
    put_wall_dist_pct: float = 0.0
    gex_magnet_strike: float = 0.0
    oi_change_pct: float = 0.0
    oi_buildup_quadrant: Literal[
        "LONG_BUILDUP", "SHORT_BUILDUP", "SHORT_COVERING", "LONG_UNWINDING", "NEUTRAL_CHURN"
    ] = "NEUTRAL_CHURN"
    vol_oi_ratio: float = 0.5
    eli10_summary: str
    strikes: list[OptionStrike] = Field(default_factory=list)
    freshness_label: FreshnessLabel = FreshnessLabel.DELAYED_15M


class SourceTrustRow(BaseModel):
    source_id: str
    source_tier: SourceTier
    alpha: float
    beta: float
    posterior_trust: float
    total_events: int
    confirmed: int
    retracted: int


class CalibrationReport(BaseModel):
    champion_version: str
    challenger_version: str
    resolved_predictions: int
    pending_predictions: int
    directional_accuracy_pct: float
    brier_score: float
    pinball_loss_avg: float
    empirical_80_coverage_pct: float
    signal_win_rate_pct: float
    avg_signal_return_pct: float
    challenger_pairs: int = 0
    challenger_p_value: float | None = None
    challenger_coverage: float | None = None
    challenger_status: Literal["COLLECTING_DATA", "SHADOW_TESTING", "PROMOTED", "REJECTED_OVERFIT"]
    directional_samples: int = 0
    asaci_miss_lo: float | None = None
    asaci_miss_hi: float | None = None
    asaci_alpha_lo: float = 0.10
    asaci_alpha_hi: float = 0.10
    asaci_status: str = "COLLECTING_DATA"
    deflated_sharpe_prob: float | None = None
    meta_labeling_status: str = "COLLECTING_DATA"
    last_evaluated_utc: datetime | None = None
    source_trust: list[SourceTrustRow] = Field(default_factory=list)
    recent_ledger_entries: list[dict] = Field(default_factory=list)
    chain_integrity_ok: bool = True
