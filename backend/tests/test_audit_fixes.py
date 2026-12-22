"""Regression tests for the fresh-eyes logic, math & data-quality audit fixes."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.adapters.india_feeds import _guess_india_sector, parse_nse_option_chain_v3
from app.adapters.live_feeds import classify_event_tags, headline_cluster_tokens, headlines_corroborate
from app.adapters.option_chains import _clean_iv, _safe_price
from app.core.security import sha256_hex
from app.derivatives.options_engine import build_options_summary
from app.impact_engine.knowledge_graph import ASSET_MAP
from app.ipo_engine.stress import _guess_sector_from_text
from app.schemas.truth import DataStatus, FreshnessLabel, MarketQuote, ProvenanceEnvelope, SourceTier
from app.shock_engine.detector import detect_bellwether_shocks


def test_headline_token_clustering_corroborates_same_story_not_unrelated() -> None:
    bbc = headline_cluster_tokens("Hormuz ship attacks reach new weekly record")
    aj = headline_cluster_tokens("Attacks on ships in Strait of Hormuz hit record")
    unrelated = headline_cluster_tokens("US passes bill to ban prediction market bets on death")
    assert headlines_corroborate(bbc, aj) is True
    assert headlines_corroborate(bbc, unrelated) is False


def test_geopolitical_classifier_rejects_domestic_and_human_rights_false_positives() -> None:
    cps1, tags1, _, _, _, _ = classify_event_tags("Human rights experts urge Oman to call off deportation of Guantanamo Yemenis")
    assert "RED_SEA_BAB_EL_MANDEB" not in cps1
    assert "BRENT_CRUDE" not in tags1

    cps2, tags2, _, _, _, _ = classify_event_tags("Iranians tell of escalating torture and executions during crackdown")
    assert "STRAIT_OF_HORMUZ" not in cps2
    assert "BRENT_CRUDE" not in tags2

    cps3, tags3, _, _, _, _ = classify_event_tags("Hormuz ship attacks reach new weekly record as oil tankers reroute")
    assert "STRAIT_OF_HORMUZ" in cps3
    assert "BRENT_CRUDE" in tags3


def test_option_chain_uses_real_last_price_and_rejects_bogus_low_iv() -> None:
    assert _clean_iv(0.0625, 0.22) == 0.22
    assert _clean_iv(0.03126, 0.22) == 0.22
    assert _clean_iv(0.28, 0.22) == 0.28
    assert _safe_price(2.69, 0.0, 0.0) == 2.69
    assert _safe_price(2.69, 2.50, 2.90) == 2.70

    opts = build_options_summary(
        symbol="NVDA",
        market="US",
        spot_price=141.44,
        days_to_expiry=17,
        oi_rows=[
            {"strike": 140.0, "call_oi": 11000, "put_oi": 1500, "call_iv": 0.22, "put_iv": 0.22, "call_last": 7.00, "put_last": 4.20},
            {"strike": 150.0, "call_oi": 9000, "put_oi": 1400, "call_iv": 0.22, "put_iv": 0.22, "call_last": 2.69, "put_last": 10.10},
        ],
        freshness_label=FreshnessLabel.EOD,
        real_oi_change_pct=4.5,
    )
    k150 = next(s for s in opts.strikes if s.strike == 150.0)
    assert k150.call_price == 2.69
    assert opts.oi_change_pct == 4.5


def test_put_wall_above_spot_eli10_does_not_claim_floor() -> None:
    opts = build_options_summary(
        symbol="RELIANCE.NS",
        market="IN",
        spot_price=1235.0,
        oi_rows=[
            {"strike": 1200.0, "call_oi": 1000, "put_oi": 500, "call_iv": 0.18, "put_iv": 0.19},
            {"strike": 1300.0, "call_oi": 8000, "put_oi": 9000, "call_iv": 0.18, "put_iv": 0.19},
        ],
        freshness_label=FreshnessLabel.DELAYED_15M,
    )
    assert "floor near 1,300" not in opts.eli10_summary
    assert "ITM hedging" in opts.eli10_summary


def test_nse_v3_computes_real_oi_change_pct_and_last_prices() -> None:
    parsed = parse_nse_option_chain_v3(
        {
            "records": {
                "underlyingValue": 25000.0,
                "timestamp": "22-Dec-2026 15:45:00",
                "data": [
                    {
                        "strikePrice": 25000,
                        "CE": {"openInterest": 5000, "changeinOpenInterest": 500, "totalTradedVolume": 2000, "impliedVolatility": 14.0, "lastPrice": 210.5},
                        "PE": {"openInterest": 5500, "changeinOpenInterest": 500, "totalTradedVolume": 2100, "impliedVolatility": 15.0, "lastPrice": 195.25},
                    }
                ],
            }
        },
        spot_fallback=25000.0,
        expiry_str="29-Dec-2026",
        dte=7,
    )
    assert parsed is not None
    assert parsed["oi_change_pct"] == round(1000 / 9500 * 100.0, 2)
    assert parsed["oi_rows"][0]["call_last"] == 210.5
    assert parsed["oi_rows"][0]["put_last"] == 195.25


def test_sector_classification_and_vix_shock_phrasing() -> None:
    assert ASSET_MAP["^VIX"].sector == "VOLATILITY"
    assert ASSET_MAP["^INDIAVIX"].sector == "VOLATILITY"
    assert ASSET_MAP["SPY"].sector == "INDEX"
    assert ASSET_MAP["^NSEI"].sector == "INDEX"

    assert _guess_india_sector("Krishna Buildspace Limited") == "METALS_INFRA"
    assert _guess_india_sector("Sagar Defence Engineering Limited") == "DEFENSE"
    assert _guess_india_sector("Anjali Labtech Limited") == "PHARMA"
    assert _guess_india_sector("Random Ventures Ltd") == "GENERAL"

    assert _guess_sector_from_text("Uranium Royalty Corp.") == "METALS_INFRA"
    assert _guess_sector_from_text("Beauty Star Inc.") == "FMCG"
    assert _guess_sector_from_text("NTH CYCLE HOLDINGS, INC.") == "GENERAL"

    now = datetime.now(UTC)
    vix = MarketQuote(
        symbol="^VIX",
        name="CBOE VIX (US Fear)",
        market="US",
        sector="VOLATILITY",
        currency="USD",
        price=17.8,
        prev_close=17.0,
        change_pct=4.7,
        rvol=1.0,
        is_bellwether=True,
        provenance=ProvenanceEnvelope(
            source_id="yfinance_public",
            source_name="Yahoo",
            source_tier=SourceTier.T3_CORROBORATED_WIRE,
            source_url="https://finance.yahoo.com",
            raw_sha256=sha256_hex("vix-shock"),
            published_at_utc=now - timedelta(hours=1),
            freshness_label=FreshnessLabel.EOD,
            status=DataStatus.VERIFIED,
        ),
    )
    shocks = detect_bellwether_shocks([vix], render_charts=False)
    assert len(shocks) == 1
    assert "banking" not in shocks[0].eli10_explanation.lower()
    assert "volatility" in shocks[0].eli10_explanation.lower()
