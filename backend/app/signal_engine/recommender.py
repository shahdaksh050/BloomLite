"""
Deterministic Actionable Signal & Recommendation Engine.
Fail-closed on stale, conflicting, or T4-only evidence.
Always emits concrete invalidation level, expected p10..p90 range, risk-reward, and derivatives playbook.
"""

from __future__ import annotations

from app.core.reliability import quote_status
from app.core.security import sha256_hex
from app.schemas.truth import (
    DataStatus,
    FreshnessLabel,
    ImpactBand,
    MarketQuote,
    OptionsSummary,
    RegimeCode,
    SignalAction,
    SourceTier,
    TradeSignal,
)


def generate_trade_signal(
    *,
    quote: MarketQuote,
    impacts: list[ImpactBand],
    options: OptionsSummary | None = None,
    source_tiers: list[SourceTier] | None = None,
    evidence_status: DataStatus = DataStatus.VERIFIED,
    regime: RegimeCode = "ELEVATED",
    model_version: str = "champion-v1.0",
    interval_scale: float = 1.0,
    strong_threshold: float = 55.0,
    bias_threshold: float = 22.0,
) -> TradeSignal:
    """Compute a fully auditable, deterministic Research Signal for a stock."""
    evidence = sorted((b.event_id, b.p10_pct, b.p50_pct, b.p90_pct) for b in impacts)
    identity = (quote.symbol, quote.provenance.raw_sha256, evidence, regime, model_version, evidence_status.value)
    sig_id = f"sig-{sha256_hex(repr(identity))[:32]}"
    status = quote_status(quote)
    if status == DataStatus.VERIFIED:
        status = evidence_status
    if status == DataStatus.VERIFIED and (
        (impacts and not source_tiers)
        or (source_tiers and all(t == SourceTier.T4_UNVERIFIED for t in source_tiers))
        or any(b.symbol != quote.symbol or b.horizon != impacts[0].horizon for b in impacts)
    ):
        status = DataStatus.DEGRADED

    if status != DataStatus.VERIFIED:
        return TradeSignal(
            signal_id=sig_id,
            symbol=quote.symbol,
            company_name=quote.name,
            market=quote.market,
            sector=quote.sector,
            action=SignalAction.INSUFFICIENT_DATA,
            conviction=0,
            horizon="5d",
            reference_price=quote.price,
            expected_range_pct=(0.0, 0.0),
            key_drivers=["Fail-closed safety gate triggered."],
            key_risks=[f"Underlying feed status is {status.value} or lacks verified Tier 1-3 corroboration."],
            freshness_label=quote.provenance.freshness_label,
            data_status=status,
            regime=regime,
            model_version=model_version,
        )

    # Aggregate verified impact bands
    if impacts:
        p10 = sum(b.p10_pct for b in impacts) / len(impacts)
        p50 = sum(b.p50_pct for b in impacts) / len(impacts)
        p90 = sum(b.p90_pct for b in impacts) / len(impacts)
        avg_conf = sum(b.confidence for b in impacts) / len(impacts)
        horizon = impacts[0].horizon
        event_ids = [b.event_id for b in impacts]
        drivers = [f"{b.causal_path[0] if b.causal_path else b.event_id} → {b.company_name}: {b.p50_pct:+.2f}% median ({b.p10_pct:+.1f}% to {b.p90_pct:+.1f}%)" for b in impacts[:3]]
    else:
        spread = 2.6 if regime == "CALM" else (3.6 if regime == "ELEVATED" else 5.0)
        p50 = quote.change_pct * 0.45
        p10 = p50 - spread
        p90 = p50 + spread
        avg_conf = 0.56
        horizon = "1d"
        event_ids = []
        drivers = [f"Price momentum {quote.change_pct:+.2f}% on {quote.rvol:.1f}x relative volume."]

    p10 = p50 - (p50 - p10) * interval_scale
    p90 = p50 + (p90 - p50) * interval_scale

    # Composite directional score (-100..+100)
    event_component = max(-65.0, min(65.0, p50 * 11.5 * avg_conf))
    momentum_component = max(-25.0, min(25.0, quote.change_pct * 4.5))
    opt_component = 0.0
    playbook = None
    if options and options.symbol == quote.symbol and options.freshness_label in (
        FreshnessLabel.LIVE, FreshnessLabel.DELAYED_15M, FreshnessLabel.EOD
    ):
        if options.pcr_oi >= 1.15:
            opt_component += 8.0
        elif options.pcr_oi <= 0.72:
            opt_component -= 8.0
        if quote.price > options.gamma_flip:
            opt_component += 6.0
        else:
            opt_component -= 6.0
        if options.dealer_regime == "NEGATIVE_GAMMA_AMPLIFYING":
            playbook = f"Negative gamma regime: fast moves possible. Watch Gamma Flip {options.gamma_flip:,.0f} (use defined-risk spreads)."
        elif p50 >= 1.0:
            playbook = f"Bullish call-debit bias toward Call Wall {options.call_wall:,.0f}; floor near Put Wall {options.put_wall:,.0f}."
        elif p50 <= -1.0:
            playbook = f"Bearish put-debit bias toward Put Wall {options.put_wall:,.0f}; cap near Call Wall {options.call_wall:,.0f}."
        else:
            playbook = f"Pinning regime around Max Pain {options.max_pain:,.0f}; range-bound iron condor / wait for break."

    raw_score = max(-100.0, min(100.0, event_component + momentum_component + opt_component))
    # Volatility regime slightly damps raw conviction
    regime_damp = {"CALM": 1.0, "ELEVATED": 0.90, "CRISIS": 0.80}[regime]
    conviction = int(max(18, min(94, round((30 + abs(raw_score) * 0.68) * regime_damp))))

    # Check high binary event uncertainty -> HEDGE_VOL
    band_width = p90 - p10
    if regime == "CRISIS" and band_width >= 10.5 and abs(raw_score) < strong_threshold:
        action = SignalAction.HEDGE_VOL
    elif raw_score >= strong_threshold:
        action = SignalAction.STRONG_BULLISH
    elif raw_score >= bias_threshold:
        action = SignalAction.BULLISH
    elif raw_score <= -strong_threshold:
        action = SignalAction.STRONG_BEARISH
    elif raw_score <= -bias_threshold:
        action = SignalAction.BEARISH
    else:
        action = SignalAction.NEUTRAL_WATCH

    px = quote.price
    stop_dist_pct = max(1.4, min(6.5, (band_width * 0.30)))
    if action in (SignalAction.STRONG_BULLISH, SignalAction.BULLISH):
        entry_lo = round(px * 0.992, 2)
        entry_hi = round(px * 1.006, 2)
        invalidation = round(px * (1 - stop_dist_pct / 100.0), 2)
        target_lo = round(px * (1 + max(0.8, p50 * 0.75) / 100.0), 2)
        target_hi = round(px * (1 + max(1.5, p90 * 0.9) / 100.0), 2)
        reward = max(0.01, (target_hi + target_lo) / 2 - px)
        risk = max(0.01, px - invalidation)
        rr = round(reward / risk, 2)
    elif action in (SignalAction.STRONG_BEARISH, SignalAction.BEARISH):
        entry_lo = round(px * 0.994, 2)
        entry_hi = round(px * 1.008, 2)
        invalidation = round(px * (1 + stop_dist_pct / 100.0), 2)
        target_lo = round(px * (1 + min(-1.5, p10 * 0.9) / 100.0), 2)
        target_hi = round(px * (1 + min(-0.8, p50 * 0.75) / 100.0), 2)
        reward = max(0.01, px - (target_hi + target_lo) / 2)
        risk = max(0.01, invalidation - px)
        rr = round(reward / risk, 2)
    else:
        entry_lo = round(px * 0.985, 2)
        entry_hi = round(px * 1.015, 2)
        invalidation = round(px * (1 - stop_dist_pct / 100.0), 2)
        target_lo = round(px * (1 + p10 / 100.0), 2)
        target_hi = round(px * (1 + p90 / 100.0), 2)
        rr = 1.0

    if playbook is None:
        if action in (SignalAction.STRONG_BULLISH, SignalAction.BULLISH):
            playbook = "Review a defined-risk call spread after verifying live strikes and liquidity."
        elif action in (SignalAction.STRONG_BEARISH, SignalAction.BEARISH):
            playbook = "Review a defined-risk put spread after verifying live strikes and liquidity."
        elif action == SignalAction.HEDGE_VOL:
            playbook = "Review protective puts against existing exposure using live premiums."
        else:
            playbook = "Wait for confirmed option-chain data."

    risks = [
        f"Thesis invalidated if price closes past {invalidation:,.2f}.",
        f"Macro regime is {regime}: unexpected headlines can swing band width ({band_width:.1f}%).",
    ]
    if quote.provenance.freshness_label != "LIVE":
        risks.append(f"Data freshness is {quote.provenance.freshness_label.value} — verify live broker quote before execution.")

    return TradeSignal(
        signal_id=sig_id,
        symbol=quote.symbol,
        company_name=quote.name,
        market=quote.market,
        sector=quote.sector,
        action=action,
        conviction=conviction,
        horizon=horizon,
        reference_price=round(px, 2),
        entry_zone_low=entry_lo,
        entry_zone_high=entry_hi,
        invalidation_price=invalidation,
        target_band_low=target_lo,
        target_band_high=target_hi,
        expected_range_pct=(round(p10, 2), round(p90, 2)),
        median_return_pct=round(p50, 2),
        risk_reward_ratio=rr,
        derivatives_playbook=playbook,
        key_drivers=drivers,
        key_risks=risks,
        evidence_event_ids=event_ids,
        freshness_label=quote.provenance.freshness_label,
        data_status=status,
        regime=regime,
        model_version=model_version,
    )
