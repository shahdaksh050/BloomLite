"""
Deterministic Actionable Signal & Recommendation Engine.
Fail-closed on stale, conflicting, or T4-only evidence.
Always emits concrete invalidation level, expected p10..p90 range, risk-reward, and derivatives playbook.
"""

from __future__ import annotations

import math
from typing import Any

from app.core.reliability import quote_status
from app.core.security import sha256_hex
from app.schemas.truth import (
    DataStatus,
    FreshnessLabel,
    HorizonCode,
    ImpactBand,
    MarketQuote,
    OptionsSummary,
    RegimeCode,
    SignalAction,
    SourceTier,
    TradeSignal,
)

# Realistic round-trip execution cost + slippage (bps): US equities ~10 bps, India cash/F&O ~22 bps (incl. STT)
ROUND_TRIP_COST_BPS: dict[str, float] = {"US": 10.0, "IN": 22.0, "GLOBAL": 15.0}
HORIZON_DAYS: dict[str, int] = {"1h": 1, "1d": 1, "5d": 5, "21d": 21, "30d": 30}


def _compute_quarter_kelly_pct(
    *,
    conviction: int,
    net_rr: float,
    ewma_vol_ann_pct: float,
    vol_target_pct: float = 12.0,
    max_pos_pct: float = 8.0,
) -> tuple[float, float]:
    """
    Volatility-targeted Quarter-Kelly position sizing (% of equity portfolio).
    Returns (suggested_position_pct, raw_kelly_fraction).
    """
    if net_rr <= 0.15 or conviction <= 0:
        return 0.0, 0.0
    # Conservative calibrated hit-probability estimate mapped linearly from conviction [0..100] -> [0.46..0.64]
    p_win = max(0.42, min(0.66, 0.44 + (conviction / 100.0) * 0.20))
    kelly_raw = p_win - (1.0 - p_win) / net_rr
    if kelly_raw <= 0:
        return 0.0, round(kelly_raw, 4)
    vol_scale = max(0.30, min(1.50, vol_target_pct / max(ewma_vol_ann_pct, 8.0)))
    quarter_kelly_pct = 0.25 * kelly_raw * 100.0 * vol_scale
    return round(max(0.25, min(max_pos_pct, quarter_kelly_pct)), 2), round(kelly_raw, 4)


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
    alpha_profile: Any | None = None,
    ewma_vol_ann_pct: float | None = None,
    regime_damp_override: float | None = None,
    vol_target_pct: float = 12.0,
    factor_horizon: HorizonCode = "21d",
    scale_lo_override: float | None = None,
    scale_hi_override: float | None = None,
) -> TradeSignal:
    """Compute a fully auditable, deterministic Research Signal for a stock."""
    status = quote_status(quote)
    if status == DataStatus.VERIFIED:
        status = evidence_status
    if status == DataStatus.VERIFIED and (
        (impacts and not source_tiers)
        or (source_tiers and all(t == SourceTier.T4_UNVERIFIED for t in source_tiers))
        or any(b.symbol != quote.symbol or b.horizon != impacts[0].horizon for b in impacts)
    ):
        status = DataStatus.DEGRADED

    # Resolve the forecast horizon before assigning its immutable ledger key.
    horizon: HorizonCode
    if status != DataStatus.VERIFIED:
        horizon = "5d"
    elif impacts:
        horizon = impacts[0].horizon
    else:
        horizon = factor_horizon if alpha_profile is not None else "1d"
    evidence = sorted((b.event_id, b.p10_pct, b.p50_pct, b.p90_pct) for b in impacts)
    identity = (
        quote.market, quote.symbol, horizon, quote.provenance.raw_sha256,
        evidence, regime, model_version, status.value, "lowdin-session-v1",
    )
    sig_id = f"sig-{sha256_hex(repr(identity))[:32]}"

    if status != DataStatus.VERIFIED:
        return TradeSignal(
            signal_id=sig_id,
            symbol=quote.symbol,
            company_name=quote.name,
            market=quote.market,
            sector=quote.sector,
            action=SignalAction.INSUFFICIENT_DATA,
            conviction=0,
            horizon=horizon,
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
        event_ids = [b.event_id for b in impacts]
        drivers = [f"{b.causal_path[0] if b.causal_path else b.event_id} → {b.company_name}: {b.p50_pct:+.2f}% median ({b.p10_pct:+.1f}% to {b.p90_pct:+.1f}%)" for b in impacts[:3]]
    else:
        spread = 2.6 if regime == "CALM" else (3.6 if regime == "ELEVATED" else 5.0)
        p50 = quote.change_pct * 0.45
        p10 = p50 - spread
        p90 = p50 + spread
        avg_conf = 0.56
        event_ids = []
        drivers = [f"Price momentum {quote.change_pct:+.2f}% on {quote.rvol:.1f}x relative volume."]

    p10 = p50 - (p50 - p10) * interval_scale
    p90 = p50 + (p90 - p50) * interval_scale

    # Composite directional score (-100..+100)
    event_component = max(-65.0, min(65.0, p50 * 11.5 * avg_conf))
    momentum_component = max(-25.0, min(25.0, quote.change_pct * 4.5))
    factor_component = 0.0
    triang_mult = 1.0
    if alpha_profile is not None:
        # Orthogonalized multi-factor alpha contributes directly while reducing noisy 1D momentum dominance
        factor_component = max(-38.0, min(38.0, float(alpha_profile.alpha_zscore) * 20.0))
        momentum_component = max(-10.0, min(10.0, quote.change_pct * 1.8))
        # XVARY 5-vector triangulation agreement damps conviction when vectors diverge
        triang_mult = max(0.68, min(1.0, 0.58 + 0.42 * float(alpha_profile.triangulation_score)))
        if not impacts:
            # Only positional forecasts use the offline 21-day calibration.
            h_scale = math.sqrt(HORIZON_DAYS.get(horizon, 21) / 5.0)
            p50 = round(float(alpha_profile.expected_factor_ret_5d_pct) * h_scale, 2)
            base_half = max(1.8, (p90 - p10) * 0.5 * h_scale)
            # Never shrink the downside crash tail below 1.0x solely from a bull-market calibration window.
            s_lo = max(1.0, float(scale_lo_override)) if horizon == "21d" and scale_lo_override is not None else 1.0
            s_hi = max(0.75, float(scale_hi_override)) if horizon == "21d" and scale_hi_override is not None else 1.0
            p10 = round(p50 - base_half * s_lo, 2)
            p90 = round(p50 + base_half * s_hi, 2)
            drivers.insert(0, alpha_profile.variant_perception)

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
        if options.vanna_regime == "SUPPORTIVE_VANNA":
            opt_component += 3.0
        elif options.vanna_regime == "PRESSURE_VANNA":
            opt_component -= 3.0
        if options.dealer_regime == "NEGATIVE_GAMMA_AMPLIFYING":
            playbook = f"Negative gamma regime: fast moves possible. Watch Gamma Flip {options.gamma_flip:,.0f} (use defined-risk spreads)."
        elif p50 >= 1.0:
            playbook = f"Bullish call-debit bias toward Call Wall {options.call_wall:,.0f}; floor near Put Wall {options.put_wall:,.0f}."
        elif p50 <= -1.0:
            playbook = f"Bearish put-debit bias toward Put Wall {options.put_wall:,.0f}; cap near Call Wall {options.call_wall:,.0f}."
        else:
            playbook = f"Pinning regime around Max Pain {options.max_pain:,.0f}; range-bound iron condor / wait for break."

    raw_score = max(-100.0, min(100.0, event_component + momentum_component + factor_component + opt_component))
    # Smooth HMM regime posterior damping (falls back to discrete multiplier if HMM not supplied)
    regime_damp = (
        float(regime_damp_override)
        if regime_damp_override is not None
        else {"CALM": 1.0, "ELEVATED": 0.90, "CRISIS": 0.80}[regime]
    )
    conviction = int(max(18, min(94, round((30 + abs(raw_score) * 0.68) * regime_damp * triang_mult))))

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
    # Lopez de Prado Triple-Barrier stops/targets scaled by EWMA daily vol * sqrt(H)
    h_days = HORIZON_DAYS.get(horizon, 5)
    ann_vol = float(ewma_vol_ann_pct) if (ewma_vol_ann_pct and ewma_vol_ann_pct > 2.0) else (
        28.0 if regime == "CRISIS" else (22.0 if regime == "ELEVATED" else 17.0)
    )
    daily_vol_pct = ann_vol / math.sqrt(252.0)
    vol_barrier_pct = daily_vol_pct * math.sqrt(h_days)
    # Cap both SL & PT volatility multipliers symmetrically so extreme volatility never inflates R:R
    stop_dist_pct = max(1.4, min(7.5, max(band_width * 0.30, vol_barrier_pct * 1.15)))
    pt_vol_pct = min(stop_dist_pct * 1.65, vol_barrier_pct * 1.9)
    cost_bps = ROUND_TRIP_COST_BPS.get(quote.market, 15.0)
    cost_abs = px * (cost_bps / 10000.0)

    if action in (SignalAction.STRONG_BULLISH, SignalAction.BULLISH):
        entry_lo = round(px * 0.992, 2)
        entry_hi = round(px * 1.006, 2)
        invalidation = round(px * (1 - stop_dist_pct / 100.0), 2)
        target_lo = round(px * (1 + max(0.8, p50 * 0.75, pt_vol_pct * 0.45) / 100.0), 2)
        target_hi = round(px * (1 + max(1.5, max(p90 * 0.9, pt_vol_pct)) / 100.0), 2)
        reward = max(0.01, (target_hi + target_lo) / 2 - px - cost_abs)
        risk = max(0.01, px - invalidation + cost_abs)
        rr = round(reward / risk, 2)
    elif action in (SignalAction.STRONG_BEARISH, SignalAction.BEARISH):
        entry_lo = round(px * 0.994, 2)
        entry_hi = round(px * 1.008, 2)
        invalidation = round(px * (1 + stop_dist_pct / 100.0), 2)
        target_lo = round(px * (1 + min(-1.5, min(p10 * 0.9, -pt_vol_pct)) / 100.0), 2)
        target_hi = round(px * (1 + min(-0.8, p50 * 0.75, -pt_vol_pct * 0.45) / 100.0), 2)
        reward = max(0.01, px - (target_hi + target_lo) / 2 - cost_abs)
        risk = max(0.01, invalidation - px + cost_abs)
        rr = round(reward / risk, 2)
    else:
        # No proposed directional trade means no order levels or net reward/risk.
        entry_lo = entry_hi = invalidation = target_lo = target_hi = rr = None

    if rr is not None:
        pos_pct, kelly_raw = _compute_quarter_kelly_pct(
            conviction=conviction,
            net_rr=rr,
            ewma_vol_ann_pct=ann_vol,
            vol_target_pct=vol_target_pct,
        )
    else:
        pos_pct, kelly_raw = 0.0, 0.0

    if playbook is None:
        if action in (SignalAction.STRONG_BULLISH, SignalAction.BULLISH):
            playbook = "Review a defined-risk call spread after verifying live strikes and liquidity."
        elif action in (SignalAction.STRONG_BEARISH, SignalAction.BEARISH):
            playbook = "Review a defined-risk put spread after verifying live strikes and liquidity."
        elif action == SignalAction.HEDGE_VOL:
            playbook = "Review protective puts against existing exposure using live premiums."
        else:
            playbook = "Wait for confirmed option-chain data."

    criteria = list(alpha_profile.kill_criteria[:3]) if alpha_profile is not None else []
    risks = [f"Unexpected headlines can change the {band_width:.1f}% forecast band in this regime."]
    if invalidation is not None:
        direction = "below" if invalidation < px else "above"
        trigger = f"Price closes {direction} {invalidation:,.2f}."
        criteria.insert(0, trigger)
        risks.insert(0, trigger)
    if quote.provenance.freshness_label != "LIVE":
        risks.append(f"Data freshness is {quote.provenance.freshness_label.value} — verify live broker quote before execution.")

    active_vectors = sum(v != 0 for v in alpha_profile.vector_signs.values()) if alpha_profile is not None else 0
    # A new factor forecast or interval calibration can arrive against an unchanged bar.
    if alpha_profile is not None:
        forecast = (round(p10, 2), round(p50, 2), round(p90, 2), action.value, conviction)
        sig_id = f"sig-{sha256_hex(repr((identity, forecast)))[:32]}"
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
        suggested_position_pct=pos_pct,
        kelly_fraction_raw=kelly_raw,
        cost_round_trip_bps=cost_bps,
        vertical_barrier_days=h_days,
        alpha_zscore=alpha_profile.alpha_zscore if alpha_profile is not None else None,
        triangulation_score=alpha_profile.triangulation_score if active_vectors >= 2 else None,
        active_vectors=active_vectors if alpha_profile is not None else None,
        xvary_pillars=alpha_profile.xvary_pillars if alpha_profile is not None else None,
        variant_perception=alpha_profile.variant_perception if alpha_profile is not None else None,
        adversarial_case=alpha_profile.adversarial_case if alpha_profile is not None else None,
        kill_criteria=criteria,
        freshness_label=quote.provenance.freshness_label,
        data_status=status,
        regime=regime,
        model_version=model_version,
    )
