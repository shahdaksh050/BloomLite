"""Unit tests for Phase 2-4 Institutional Quant Math: Vanna/Charm/VRP, Empirical Betas, HMM, Alpha Combiner, Kelly/Barriers, ASACI, CPCV & DSR."""

from __future__ import annotations

from datetime import UTC, datetime

import numpy as np
import pandas as pd

from app.derivatives.options_engine import bsm_price_greeks, build_options_summary
from app.impact_engine.empirical_betas import estimate_shrunk_beta, estimate_universe_betas
from app.learning_loop.quant_validation import (
    compute_deflated_sharpe_ratio,
    label_triple_barrier,
    purged_embargo_splits,
    run_asaci_update_sequence,
)
from app.schemas.truth import (
    DataStatus,
    FreshnessLabel,
    MarketQuote,
    ProvenanceEnvelope,
    SignalAction,
    SourceTier,
)
from app.signal_engine.alpha_combiner import compute_universe_alphas
from app.signal_engine.recommender import generate_trade_signal
from app.signal_engine.regime_hmm import compute_regime_posteriors


def _quote(symbol: str = "NVDA", market: str = "US", price: float = 140.0, chg: float = 2.0, status: DataStatus = DataStatus.VERIFIED) -> MarketQuote:
    return MarketQuote(
        symbol=symbol,
        name=symbol,
        market=market,
        sector="SEMICONDUCTORS",
        currency="INR" if market == "IN" else "USD",
        price=price,
        prev_close=price / (1 + chg / 100.0),
        change_pct=chg,
        rvol=1.4,
        provenance=ProvenanceEnvelope(
            source_id="yahoo_daily",
            source_tier=SourceTier.T3_CORROBORATED_WIRE,
            source_url="https://finance.yahoo.com",
            raw_sha256="a" * 64,
            published_at_utc=datetime.now(UTC),
            freshness_label=FreshnessLabel.EOD,
            status=status,
        ),
    )


def test_options_vanna_matches_finite_difference_and_vrp_skew():
    s, k, t, r, sig = 100.0, 110.0, 30 / 365.0, 0.045, 0.25
    eps = 0.005
    g_mid = bsm_price_greeks(s, k, t, r, sig, "C")
    g_up = bsm_price_greeks(s, k, t, r, sig + eps, "C")
    g_dn = bsm_price_greeks(s, k, t, r, sig - eps, "C")
    # dDelta / d(1% vol)
    fd_vanna = (g_up["delta"] - g_dn["delta"]) / (2 * eps) * 0.01
    assert abs(g_mid["vanna"] - fd_vanna) < 1e-3

    # Put and call charm must match identically for q=0 European options
    g_put = bsm_price_greeks(s, k, t, r, sig, "P")
    assert g_mid["charm"] == g_put["charm"]

    opts = build_options_summary(symbol="NVDA", market="US", spot_price=140.0, base_iv=0.30, realized_vol_pct=24.0)
    assert opts.vrp_pct == 6.0
    assert opts.skew_25d_pct is not None and opts.skew_25d_pct > 0  # downside put skew
    assert opts.vanna_regime in ("SUPPORTIVE_VANNA", "PRESSURE_VANNA", "NEUTRAL")


def test_empirical_shrunk_beta_recovers_slope_and_resists_outliers():
    rng = np.random.default_rng(11)
    idx = pd.date_range("2026-01-01", periods=140, freq="B")
    factor = rng.normal(0.0, 0.015, size=140)
    asset = 1.4 * factor + rng.normal(0.0, 0.004, size=140)
    # Inject a freak one-day print
    asset[50] = 0.45
    beta, r2, n_obs = estimate_shrunk_beta(pd.Series(asset, index=idx), pd.Series(factor, index=idx), prior_beta=1.0, shrinkage_k=40.0)
    assert n_obs == 126
    assert r2 > 0.5
    assert 1.05 < beta < 1.55

    # Universe helper handles macro + equity maps cleanly
    df_f = pd.DataFrame({"Close": 80.0 * np.cumprod(1 + factor)}, index=idx)
    df_a = pd.DataFrame({"Close": 250.0 * np.cumprod(1 + asset)}, index=idx)
    uni = estimate_universe_betas({"BZ=F": df_f, "ONGC.NS": df_a})
    assert "ONGC.NS" in uni and "oil_beta_emp" in uni["ONGC.NS"]
    assert "BZ=F" in uni and "ONGC.NS" in uni["BZ=F"]["peer_ripples"]


def test_hmm_regime_posteriors_smooth_and_normalized():
    calm = compute_regime_posteriors(vix_us=12.5, vix_in=11.5, me_risk_score=34.0)
    elev = compute_regime_posteriors(vix_us=20.0, vix_in=17.5, me_risk_score=60.0)
    cris = compute_regime_posteriors(vix_us=36.0, vix_in=28.0, me_risk_score=88.0)

    for st in (calm, elev, cris):
        assert abs(sum(st.probs.values()) - 1.0) < 1e-3
    assert calm.dominant == "CALM"
    assert elev.dominant == "ELEVATED"
    assert cris.dominant == "CRISIS"
    assert calm.regime_damp > elev.regime_damp > cris.regime_damp
    assert calm.vol_target_pct > elev.vol_target_pct > cris.vol_target_pct


def test_alpha_combiner_orthogonalizes_and_emits_xvary_pillars():
    rows = []
    for i in range(12):
        rows.append({
            "symbol": f"SYM{i}",
            "market": "US",
            "novy_marx_gross_prof_pct": 10.0 + i * 4.0,
            "accrual_ratio_pct": 8.0 - i * 1.2,
            "mom_12_1_pct": -10.0 + i * 6.0,
            "sue_score": -1.0 + i * 0.35,
            "eps_rev_breadth_30d": -0.5 + i * 0.12,
            "fcf_yield_pct": 1.0 + i * 0.5,
            "ewma_vol_ann_pct": 38.0 - i * 1.6,
            "event_impact_p50_pct": -1.0 + i * 0.4,
            "oil_beta": -0.5 if i == 0 else 0.1,
            "invalidation_price": 100.0 + i,
            "days_to_next_earnings": 7 if i == 11 else 45,
        })
    # Outlier should be winsorized safely
    rows[0]["mom_12_1_pct"] = -999.0

    profiles = compute_universe_alphas(rows)
    assert len(profiles) == 12
    assert profiles["SYM11"].alpha_zscore > profiles["SYM0"].alpha_zscore
    assert all(8 <= v <= 96 for v in profiles["SYM11"].xvary_pillars.values())
    assert 0.25 <= profiles["SYM11"].triangulation_score <= 1.0
    assert any("earnings" in k.lower() for k in profiles["SYM11"].kill_criteria)
    assert profiles["SYM11"].adversarial_case
    assert profiles["SYM0"].variant_perception


def test_recommender_kelly_vol_scaling_costs_and_fail_closed():
    rows = [
        {"symbol": "NVDA", "market": "US", "novy_marx_gross_prof_pct": 65.0, "accrual_ratio_pct": -3.0, "mom_12_1_pct": 42.0, "sue_score": 2.5, "eps_rev_breadth_30d": 0.8, "fcf_yield_pct": 3.5, "ewma_vol_ann_pct": 22.0, "event_impact_p50_pct": 3.0},
        {"symbol": "AAPL", "market": "US", "novy_marx_gross_prof_pct": 55.0, "accrual_ratio_pct": -2.0, "mom_12_1_pct": 18.0, "sue_score": 1.1, "eps_rev_breadth_30d": 0.4, "fcf_yield_pct": 4.0, "ewma_vol_ann_pct": 18.0, "event_impact_p50_pct": 1.0},
        {"symbol": "MSFT", "market": "US", "novy_marx_gross_prof_pct": 45.0, "accrual_ratio_pct": -1.0, "mom_12_1_pct": 12.0, "sue_score": 0.5, "eps_rev_breadth_30d": 0.2, "fcf_yield_pct": 3.0, "ewma_vol_ann_pct": 19.0, "event_impact_p50_pct": 0.5},
        {"symbol": "WEAK", "market": "US", "novy_marx_gross_prof_pct": 8.0, "accrual_ratio_pct": 12.0, "mom_12_1_pct": -25.0, "sue_score": -2.0, "eps_rev_breadth_30d": -0.7, "fcf_yield_pct": -1.0, "ewma_vol_ann_pct": 48.0, "event_impact_p50_pct": -3.0},
    ]
    profiles = compute_universe_alphas(rows)
    s_low_vol = generate_trade_signal(quote=_quote("NVDA", "US"), impacts=[], alpha_profile=profiles["NVDA"], ewma_vol_ann_pct=18.0)
    s_high_vol = generate_trade_signal(quote=_quote("NVDA", "US"), impacts=[], alpha_profile=profiles["NVDA"], ewma_vol_ann_pct=55.0)
    assert s_low_vol.action in (SignalAction.BULLISH, SignalAction.STRONG_BULLISH)
    assert s_low_vol.suggested_position_pct is not None and 0 < s_low_vol.suggested_position_pct <= 8.0
    assert s_high_vol.suggested_position_pct is not None
    assert s_low_vol.suggested_position_pct >= s_high_vol.suggested_position_pct
    assert s_low_vol.xvary_pillars is not None and s_low_vol.kill_criteria

    # India round-trip cost bps > US round-trip cost bps
    s_in = generate_trade_signal(quote=_quote("RELIANCE.NS", "IN", price=1290.0), impacts=[])
    assert s_in.cost_round_trip_bps is not None and s_low_vol.cost_round_trip_bps is not None
    assert s_in.cost_round_trip_bps > s_low_vol.cost_round_trip_bps

    # Fail-closed invariant preserved
    s_stale = generate_trade_signal(quote=_quote("NVDA", "US", status=DataStatus.STALE), impacts=[])
    assert s_stale.action == SignalAction.INSUFFICIENT_DATA
    assert s_stale.conviction == 0


def test_asaci_triple_barrier_cpcv_and_dsr():
    # Frequent lower-tail misses drive alpha_lo DOWN (wider crash tail) while alpha_hi drifts UP
    y = [-6.0] * 35
    ql = [-2.0] * 35
    qh = [2.0] * 35
    st = run_asaci_update_sequence(y, ql, qh, target_tail=0.10, gamma=0.05)
    assert st.alpha_lo < 0.05
    assert st.alpha_hi > 0.15
    assert st.status == "RECALIBRATING"

    # Triple-barrier path labeling
    assert label_triple_barrier([101, 106, 95], entry_price=100, profit_take_pct=5.0, stop_loss_pct=3.0, direction=1) == 1
    assert label_triple_barrier([99, 96, 110], entry_price=100, profit_take_pct=5.0, stop_loss_pct=3.0, direction=1) == -1
    assert label_triple_barrier([101, 99, 102], entry_price=100, profit_take_pct=5.0, stop_loss_pct=3.0, direction=1) == 0

    # CPCV purged & embargoed splits must have zero overlap or embargo leak
    spans = [(i * 2, i * 2 + 4) for i in range(24)]
    splits = purged_embargo_splits(spans, n_groups=6, n_test_groups=2, embargo_bars=3)
    assert len(splits) == 15  # C(6, 2)
    for train_idx, test_idx in splits:
        assert not (set(train_idx) & set(test_idx))
        for tr in train_idx:
            s_tr, e_tr = spans[tr]
            for te in test_idx:
                s_te, e_te = spans[te]
                assert not (s_tr <= e_te and e_tr >= s_te)
                assert not (e_te < s_tr <= e_te + 3)

    # DSR penalizes multiple-testing trials strictly
    rng = np.random.default_rng(5)
    rets = (0.008 + rng.normal(0.0, 0.02, size=80)).tolist()
    dsr_1 = compute_deflated_sharpe_ratio(rets, n_trials=1)
    dsr_50 = compute_deflated_sharpe_ratio(rets, n_trials=50)
    assert 0.0 <= dsr_50 < dsr_1 <= 1.0
