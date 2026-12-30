"""Integration boundaries for the research dashboard and its evidence."""
import asyncio
import json
from datetime import UTC, date, datetime
from unittest.mock import Mock

import pandas as pd
import pytest

from app import main
from app.adapters.india_feeds import parse_nse_fii_dii
from app.adapters.live_feeds import headlines_corroborate
from app.core.security import sha256_hex
from app.impact_engine.empirical_betas import estimate_shrunk_beta, estimate_universe_betas
from app.learning_loop.train_recursive import (
    _artifact_checksum,
    artifact_path,
    load_verified_challenger_artifact,
)
from app.schemas.truth import DataStatus, MarketQuote
from app.screener.engine import attach_signals
from app.services.hub import BloomLiteHub, _gather_feeds
from app.signal_engine.alpha_combiner import AlphaProfile
from app.signal_engine.recommender import generate_trade_signal


def quote():
    return MarketQuote(
        symbol="NVDA", name="NVIDIA", price=100, prev_close=99, change_pct=1,
        sector="SEMICONDUCTORS", market="US", currency="USD",
        provenance={
            "source_id": "test", "source_url": "https://example.org",
            "source_tier": "T3_CORROBORATED_WIRE", "raw_sha256": sha256_hex("bar"),
            "published_at_utc": datetime.now(UTC), "freshness_label": "EOD",
        },
    )


def test_partial_and_mismatched_flow_reports():
    rows = [
        {"category": "FII", "date": "21-Dec-2026", "netValue": "100"},
        {"category": "DII", "date": "22-Dec-2026", "netValue": "-100"},
    ]
    assert not parse_nse_fii_dii(rows)["available"]
    day = date(2026, 12, 22)
    partial = parse_nse_fii_dii(rows[:1])
    assert partial["combined_net_cr"] is None
    assert main._flow_status(partial, day) == "DEGRADED"
    rows[1]["date"] = rows[0]["date"]
    both = parse_nse_fii_dii(rows)
    assert both["combined_net_cr"] == 0
    assert main._flow_status(both, day) == "VERIFIED"
    assert main._flow_status(both, date(2026, 12, 23)) == "STALE"
    assert main._flow_status(both, date(2026, 12, 20)) == "DEGRADED"


def test_shared_topic_words_do_not_establish_news_quorum():
    common = {"shipping", "international", "oil", "gulf"}
    a = common | {"minister", "agreement", "exports", "raises", "forecast", "demand"}
    b = common | {"fire", "vessel", "rescue", "coast", "patrol", "incident"}
    assert not headlines_corroborate(a, b)


def test_offline_model_gate_requires_matching_selected_round(tmp_path):
    path = tmp_path / "model.json"
    selected = {
        "status": "PROMOTED", "accepted": True, "oos_samples": 34,
        "challenger_pinball": 1.0, "champion_pinball": 1.1, "coverage_80_pct": 80,
        "bootstrap_p_value": 0.01, "scale_lo": 0.8, "scale_hi": 1.1,
    }
    def write_round(source="HISTORICAL", **updates):
        data = {
            "data_source": source, "trained_at_utc": "2024-01-01T00:00:00+00:00", "status": "PROMOTED_OFFLINE",
            "horizon_days": 21, "selected_scale_lo": 0.8, "selected_scale_hi": 1.1,
            "cpcv_mean_ic": 0.06, "rounds": [{**selected, **updates}],
        }
        path.write_text(json.dumps({**data, "artifact_sha256": _artifact_checksum(data)}))
    write_round()
    assert load_verified_challenger_artifact(path, expected_horizon=21)
    assert load_verified_challenger_artifact(path, expected_horizon=5) is None
    write_round(source="SYNTHETIC_FIXTURE")
    assert load_verified_challenger_artifact(path) is None
    for change in ({"oos_samples": 29}, {"bootstrap_p_value": 0.05}, {"coverage_80_pct": 90},
                   {"scale_hi": 1.9}, {"challenger_pinball": 1.1}):
        write_round(**change)
        assert load_verified_challenger_artifact(path) is None


async def test_vrp_requires_observed_atm_iv_and_complete_price_history(monkeypatch):
    runtime = BloomLiteHub()
    runtime.quote_map["NVDA"] = quote()
    frame = pd.DataFrame({"Close": [100.0, 101.0] * 32})
    runtime.ohlcv_map["NVDA"] = frame
    monkeypatch.setattr(main, "hub", runtime)
    chain = {
        "expiry_date": "2027-01-08", "days_to_expiry": 14, "vol_oi_ratio": 1.5, "atm_iv_pct": 32.0,
        "oi_rows": [{"strike": 100, "call_iv": 0.32, "put_iv": 0.32, "call_oi": 28, "put_oi": 40}],
    }
    monkeypatch.setattr(main, "fetch_live_option_chain", Mock(return_value=chain))
    result = await main.derivatives("NVDA", 14)
    assert result["realized_vol_63d_pct"] == pytest.approx(15.92, abs=0.02)
    assert result["vrp_pct"] == round(32 - result["realized_vol_63d_pct"], 2)
    assert result["skew_25d_pct"] is None
    chain["atm_iv_pct"] = None
    assert (await main.derivatives("NVDA", 14))["vrp_pct"] is None
    chain["atm_iv_pct"] = 32.0
    frame.loc[1, "Close"] = float("nan")
    assert (await main.derivatives("NVDA", 14))["vrp_pct"] is None


def test_screener_forecast_join_preserves_features_and_clears_stale_size():
    runtime = BloomLiteHub()
    runtime.quotes = [quote()]
    rows = [{"symbol": "NVDA", "quote_status": "VERIFIED", "ewma_vol_ann_pct": 13}]
    attach_signals(rows, runtime._rebuild_signals())
    assert rows[0]["horizon"] == "1d"
    runtime.quotes[0].provenance.status = DataStatus.STALE
    attach_signals(rows, runtime._rebuild_signals())
    assert rows[0]["ewma_vol_ann_pct"] == 13
    assert rows[0]["data_status"] == "STALE"
    assert rows[0]["conviction"] == 0
    assert not rows[0]["suggested_position_pct"]


def test_training_paths_are_isolated():
    assert artifact_path(21).name == "challenger_trained_21d.json"
    assert len({artifact_path(h, synthetic=s) for h in (5, 21) for s in (False, True)}) == 4


def test_single_factor_watch_and_horizon_specific_calibration():
    profile = AlphaProfile(
        symbol="NVDA", alpha_zscore=0.1, expected_factor_ret_5d_pct=0.4,
        triangulation_score=0.5, xvary_pillars={}, vector_signs={"price": 1, "macro": 0},
        variant_perception="Mixed", adversarial_case="Reversal", kill_criteria=[], factor_z={},
    )
    q = quote()

    def forecast(horizon, scale):
        return generate_trade_signal(
            quote=q, impacts=[], alpha_profile=profile, factor_horizon=horizon, scale_lo_override=scale
        )

    watch = forecast("21d", 1)
    assert watch.action == "NEUTRAL_WATCH"
    assert watch.active_vectors == 1 and watch.triangulation_score is None
    assert watch.entry_zone_low is watch.invalidation_price is watch.target_band_high is watch.risk_reward_ratio is None
    assert watch.suggested_position_pct == 0
    assert watch.signal_id == forecast("21d", 1).signal_id
    # Downside crash-tail floor clamps bull-skewed scale_lo < 1.0 to 1.0; > 1.0 widens the band.
    assert watch.signal_id == forecast("21d", 0.85).signal_id
    assert watch.signal_id != forecast("21d", 1.25).signal_id
    assert forecast("5d", 1).signal_id == forecast("5d", 1.25).signal_id


async def test_failed_feed_cancels_slow_siblings():
    stopped = asyncio.Event()

    async def slow():
        try:
            await asyncio.sleep(30)
        finally:
            stopped.set()

    async def fail():
        raise TimeoutError

    with pytest.raises(TimeoutError):
        await _gather_feeds(slow(), fail())
    assert stopped.is_set()


def test_beta_alignment_preserves_observed_dates_and_etf_metrics():
    a = pd.Series([i % 7 * 0.01 for i in range(45)])
    b = pd.Series([i % 5 * 0.02 for i in range(45)])
    a.loc[40] = float("nan")
    aligned = estimate_shrunk_beta(a, b, max_obs=30)
    assert aligned[2] == 30
    assert aligned == estimate_shrunk_beta(a.dropna(), b, max_obs=30)
    frame = pd.DataFrame({"Close": 100 * (1 + b).cumprod()})
    metrics = estimate_universe_betas({"SPY": frame, "QQQ": frame})
    assert metrics["SPY"]["market_beta_emp"] == 1
    assert metrics["QQQ"]["beta_obs"] == 44
