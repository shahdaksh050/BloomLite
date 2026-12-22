"""Tests for P1 India live NSE IPO/option-chain parsers & real-time WebSocket tick freshness gate."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.adapters.india_feeds import (
    map_bloomlite_to_nse_symbol,
    parse_nse_category_breakdown,
    parse_nse_ipo_rows,
    parse_nse_option_chain_v3,
)
from app.adapters.realtime_ws import RealTimeTickHub, TickRecord
from app.core.security import sha256_hex
from app.ipo_engine.stress import evaluate_open_ipos
from app.schemas.truth import DataStatus, FreshnessLabel, MarketQuote, ProvenanceEnvelope, SourceTier


def _make_quote(symbol: str = "NVDA", price: float = 140.0) -> MarketQuote:
    now = datetime.now(UTC)
    return MarketQuote(
        symbol=symbol,
        name="NVIDIA Corp",
        market="US",
        sector="SEMICONDUCTORS",
        currency="USD",
        price=price,
        prev_close=138.0,
        change_pct=1.45,
        provenance=ProvenanceEnvelope(
            source_id="yahoo_daily",
            source_name="Yahoo Daily",
            source_tier=SourceTier.T3_CORROBORATED_WIRE,
            source_url="https://finance.yahoo.com",
            raw_sha256=sha256_hex(f"{symbol}:{price}"),
            published_at_utc=now - timedelta(hours=12),
            fetched_at_utc=now,
            freshness_label=FreshnessLabel.EOD,
            status=DataStatus.VERIFIED,
        ),
    )


def test_parse_nse_ipo_rows_and_categories_no_fabricated_gmp() -> None:
    cats = parse_nse_category_breakdown(
        {
            "dataList": [
                {"srNo": "1", "category": "Qualified Institutional Buyers(QIBs)", "noOfTotalMeant": "226.58"},
                {"srNo": "2", "category": "Non Institutional Investors", "noOfTotalMeant": "120.83"},
                {"srNo": "3", "category": "Retail Individual Investors(RIIs)", "noOfTotalMeant": "24.21"},
                {"srNo": None, "category": "Total", "noOfTotalMeant": "102.74"},
            ]
        }
    )
    assert cats == {"qib": 226.58, "nii": 120.83, "retail": 24.21, "total": 102.74}

    rows = parse_nse_ipo_rows(
        current_items=[
            {
                "symbol": "ANJALILAB",
                "companyName": "Anjali Labtech Limited",
                "issuePrice": "Rs.512 to Rs.539",
                "issueSize": "15039062",
                "issueStartDate": "18-Dec-2026",
                "issueEndDate": "22-Dec-2026",
                "segment": "Equity",
                "series": "EQ",
                "status": "Active",
                "noOfTime": "61.61",
            },
            {
                "symbol": "NDRINVIT",
                "companyName": "NDR InvIT Trust",
                "segment": "InvIT",
                "series": "IV",
                "status": "Active",
            },
        ],
        upcoming_items=[
            {
                "symbol": "TRANSLINE",
                "companyName": "Transline Technologies Limited",
                "issuePrice": "Rs.252 to Rs.265",
                "issueSize": "16191500",
                "issueStartDate": "28-Dec-2026",
                "issueEndDate": "30-Dec-2026",
                "series": "Equity",
                "status": "Forthcoming",
            }
        ],
        category_map={"ANJALILAB": cats},
    )
    assert len(rows) == 2
    assert rows[0]["company_name"] == "Anjali Labtech Limited"
    assert rows[0]["subscription_qib_x"] == 226.58
    assert rows[0]["subscription_total_x"] == 102.74
    assert rows[0]["unofficial_gmp_pct"] is None
    assert rows[0]["source_tier"] == SourceTier.T1_REGULATORY
    assert rows[1]["status"] == "UPCOMING"
    assert rows[1]["subscription_qib_x"] is None

    scored = evaluate_open_ipos(sector_pulses=[], india_ipo_rows=rows)
    assert scored[0].ipo_id == "nse-ipo-anjalilab"
    assert scored[0].freshness_label == FreshnessLabel.DELAYED_15M
    assert scored[0].unofficial_gmp_pct is None


def test_parse_nse_option_chain_v3_and_symbol_mapping() -> None:
    assert map_bloomlite_to_nse_symbol("^NSEI") == ("NIFTY", "Indices")
    assert map_bloomlite_to_nse_symbol("^NSEBANK") == ("BANKNIFTY", "Indices")
    assert map_bloomlite_to_nse_symbol("RELIANCE.NS") == ("RELIANCE", "Equity")
    assert map_bloomlite_to_nse_symbol("NVDA") is None

    payload = {
        "records": {
            "underlyingValue": 25465.2,
            "timestamp": "22-Dec-2026 15:45:00",
            "data": [
                {
                    "strikePrice": 25400,
                    "CE": {"openInterest": 1200, "changeinOpenInterest": 100, "totalTradedVolume": 600, "impliedVolatility": 13.5},
                    "PE": {"openInterest": 2400, "changeinOpenInterest": 250, "totalTradedVolume": 1200, "impliedVolatility": 14.5},
                },
                {
                    "strikePrice": 25500,
                    "CE": {"openInterest": 3000, "changeinOpenInterest": 400, "totalTradedVolume": 1500, "impliedVolatility": 0},
                    "PE": {"openInterest": 1500, "changeinOpenInterest": -50, "totalTradedVolume": 700, "impliedVolatility": 15.0},
                },
            ],
        }
    }
    parsed = parse_nse_option_chain_v3(payload, spot_fallback=25400.0, expiry_str="29-Dec-2026", dte=7, fallback_iv=0.22)
    assert parsed is not None
    assert parsed["source"] == "nse_live"
    assert parsed["expiry_date"] == "2026-12-29"
    assert parsed["total_oi"] == 8100
    assert parsed["total_oi_change"] == 700
    assert parsed["vol_oi_ratio"] == round(4000 / 8100, 2)
    assert len(parsed["oi_rows"]) == 2
    # Zero IV placeholder on 25500 CE should fall back to 0.22 rather than 0
    assert parsed["oi_rows"][1]["call_iv"] == 0.22


def test_realtime_tick_hub_enforces_10s_freshness_gate() -> None:
    hub = RealTimeTickHub()
    base = datetime(2026, 12, 22, 14, 0, 0, tzinfo=UTC)
    quote = _make_quote("NVDA", 140.0)

    # Without ticks, quote stays EOD with no fabricated 5m change or VWAP
    unchanged = hub.apply_to_quote(quote, max_age_seconds=10, now=base)
    assert unchanged.provenance.freshness_label == FreshnessLabel.EOD
    assert unchanged.change_5m_pct is None
    assert unchanged.vwap is None

    # Record 2 observed ticks inside 5m window
    hub.record_tick(TickRecord(symbol="NVDA", price=140.0, size=100, timestamp_utc=base - timedelta(seconds=60), provider="finnhub"))
    hub.record_tick(TickRecord(symbol="NVDA", price=141.4, size=100, timestamp_utc=base - timedelta(seconds=4), provider="finnhub"))

    live = hub.apply_to_quote(quote, max_age_seconds=10, now=base)
    assert live.provenance.freshness_label == FreshnessLabel.LIVE
    assert live.price == 141.4
    assert live.change_5m_pct == 1.0
    assert live.vwap == 140.7
    assert hub.is_fresh_for_daytrading("NVDA", max_age_seconds=10, now=base) is True

    # After 15 seconds without a new tick, gate closes cleanly
    later = base + timedelta(seconds=15)
    assert hub.is_fresh_for_daytrading("NVDA", max_age_seconds=10, now=later) is False
    reverted = hub.apply_to_quote(quote, max_age_seconds=10, now=later)
    assert reverted.provenance.freshness_label == FreshnessLabel.EOD
