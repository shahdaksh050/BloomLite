"""Tests for P1 live US option chain parser and real SEC S-1 IPO ingestion."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.adapters.option_chains import _clean_iv, _pick_expiry
from app.derivatives.options_engine import build_options_summary
from app.ipo_engine.stress import evaluate_open_ipos
from app.schemas.truth import (
    DataStatus,
    FreshnessLabel,
    ProvenanceEnvelope,
    SectorPulse,
    SourceTier,
    VerifiedEvent,
    VerifiedSummary,
)


def test_option_chain_helpers_clean_iv_and_pick_expiry():
    assert _clean_iv(1e-5, 0.25) == 0.25
    assert _clean_iv(0.38, 0.25) == 0.38
    assert _clean_iv(9.0, 0.25) == 0.25

    today = datetime.now(UTC).date()
    exp_short = (today + timedelta(days=2)).isoformat()
    exp_target = (today + timedelta(days=13)).isoformat()
    exp_far = (today + timedelta(days=45)).isoformat()
    picked = _pick_expiry((exp_short, exp_target, exp_far), preferred_days=14)
    assert picked is not None and picked[0] == exp_target


def test_real_oi_rows_mark_observed_freshness_not_synthetic():
    oi_rows = [
        {"strike": 130.0, "call_oi": 1200, "put_oi": 4200, "call_iv": 0.32, "put_iv": 0.35},
        {"strike": 140.0, "call_oi": 3800, "put_oi": 3100, "call_iv": 0.30, "put_iv": 0.31},
        {"strike": 150.0, "call_oi": 5500, "put_oi": 900, "call_iv": 0.29, "put_iv": 0.33},
    ]
    opts = build_options_summary(
        symbol="NVDA",
        market="US",
        spot_price=140.0,
        oi_rows=oi_rows,
        freshness_label=FreshnessLabel.EOD,
        expiry_date="2027-01-08",
        chain_vol_oi_ratio=1.24,
        atm_iv_override_pct=30.5,
    )
    assert opts.freshness_label == FreshnessLabel.EOD
    assert opts.expiry == "2027-01-08"
    assert opts.vol_oi_ratio == 1.24
    assert opts.atm_iv_pct == 30.5
    assert opts.call_wall == 150.0
    assert opts.put_wall == 130.0


def test_sec_s1_events_ingested_as_t1_non_synthetic_ipos():
    now = datetime.now(UTC)
    s1 = VerifiedEvent(
        event_id="evt-s1-test",
        category="IPO",
        region="United States",
        severity="MEDIUM",
        summary=VerifiedSummary(
            headline="S-1 - Helios Chip Corp (0001999999) (Filer)",
            eli10="New SEC S-1 filing.",
            why_it_matters="IPO pipeline.",
            investor_detail="Form S-1 filed.",
        ),
        provenance=ProvenanceEnvelope(
            source_id="sec_edgar_s1",
            source_name="SEC EDGAR S-1",
            source_tier=SourceTier.T1_REGULATORY,
            source_url="https://www.sec.gov/Archives/edgar/data/1999999/s1.htm",
            raw_sha256="a" * 64,
            published_at_utc=now,
            freshness_label=FreshnessLabel.EOD,
            status=DataStatus.VERIFIED,
        ),
        raw_excerpt="Semiconductor wafer equipment maker.",
    )
    pulses = [
        SectorPulse(
            sector_id="SEMICONDUCTORS",
            sector_name="Semiconductors",
            market="US",
            proxy_symbol="SOXX",
            change_pct=1.8,
            momentum_score=24,
            rotation_state="LEADING",
        )
    ]
    rows = evaluate_open_ipos(sector_pulses=pulses, vix_regime="ELEVATED", middle_east_risk_score=55.0, sec_s1_events=[s1])
    top = rows[0]
    assert top.company_name == "Helios Chip Corp"
    assert top.source_tier == SourceTier.T1_REGULATORY
    assert top.freshness_label == FreshnessLabel.EOD
    assert top.price_band == "See S-1 filing"
    assert top.subscription_total_x is None
    assert any(r.freshness_label == FreshnessLabel.SYNTHETIC_FIXTURE for r in rows)
