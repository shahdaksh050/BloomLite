"""Tests for BloomLite Screener Engine: technicals, fundamentals, safe AST formula DSL, presets, F&O & API."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app.db.models import reset_engine_for_tests
from app.derivatives.options_engine import build_options_summary, classify_oi_buildup
from app.screener.engine import (
    SCREENER_PRESETS,
    QuerySyntaxError,
    describe_query_plain_english,
    evaluate_query_on_row,
    export_screener_csv,
    filter_and_sort_screener,
)
from app.screener.fundamentals import compute_fundamentals_snapshot
from app.screener.technicals import compute_technicals


def _sample_ohlcv(trend: float = 0.003, days: int = 260) -> pd.DataFrame:
    rng = np.random.default_rng(7)
    prices = [100.0]
    for _ in range(days - 1):
        prices.append(prices[-1] * (1 + trend + rng.normal(0, 0.003)))
    c = np.array(prices)
    return pd.DataFrame(
        {
            "Open": c * 0.998,
            "High": c * 1.012,
            "Low": c * 0.988,
            "Close": c,
            "Volume": rng.integers(800_000, 1_500_000, size=days),
        }
    )


def test_technicals_uptrend_and_indicators():
    df = _sample_ohlcv(trend=0.003, days=260)
    t = compute_technicals(df, bench_ret_3m=5.0)
    assert t["bars_count"] == 260
    assert t["ema_stack"] in ("BULL_STACK", "BULL_BIAS")
    assert 0.0 <= t["rsi_14"] <= 100.0
    assert t["adx_14"] > 0
    assert len(t["sparkline_20d"]) == 20
    assert t["minervini_score"] >= 4
    assert t["technical_rating"] in ("STRONG_BUY", "BUY", "NEUTRAL", "SELL", "STRONG_SELL")


def test_fundamentals_scores_and_eli10_checks():
    info = {
        "marketCap": 250_000_000_000,
        "trailingPE": 18.5,
        "forwardPE": 16.0,
        "pegRatio": 1.1,
        "priceToBook": 3.2,
        "returnOnEquity": 0.24,
        "returnOnAssets": 0.14,
        "operatingMargins": 0.22,
        "profitMargins": 0.16,
        "debtToEquity": 25.0,  # 0.25x
        "currentRatio": 2.1,
        "freeCashflow": 12_000_000_000,
        "revenueGrowth": 0.19,
        "earningsGrowth": 0.22,
        "dividendYield": 0.028,
        "trailingEps": 8.0,
        "bookValue": 40.0,
    }
    snap = compute_fundamentals_snapshot("ACME", info, spot_price=148.0, currency="USD", tech_score=38, market="US")
    assert snap["has_fundamentals"] is True
    assert snap["debt_to_equity"] == 0.25
    assert snap["piotroski_score"] >= 7
    assert snap["quality_score"] >= 70
    assert any("ROE" in p for p in snap["pros"])
    assert len(snap["checks"]) >= 4


def test_options_enhanced_fields_and_oi_quadrant():
    assert classify_oi_buildup(1.2, 4.5) == "LONG_BUILDUP"
    assert classify_oi_buildup(-1.5, 5.0) == "SHORT_BUILDUP"
    assert classify_oi_buildup(1.8, -3.5) == "SHORT_COVERING"
    assert classify_oi_buildup(-2.0, -4.0) == "LONG_UNWINDING"
    assert classify_oi_buildup(0.1, 0.5) == "NEUTRAL_CHURN"

    opts = build_options_summary(
        symbol="NVDA",
        market="US",
        spot_price=140.0,
        base_iv=0.32,
        spot_change_pct=2.4,
        realized_vol_pct=28.0,
        rvol=2.1,
    )
    assert 0.0 <= opts.iv_rank <= 100.0
    assert 0.0 <= opts.iv_percentile <= 100.0
    assert opts.oi_buildup_quadrant == "LONG_BUILDUP"
    assert opts.vol_oi_ratio > 0.5


def test_safe_formula_dsl_no_eval_and_presets():
    row = {
        "symbol": "ONGC.NS",
        "market": "IN",
        "sector": "ENERGY",
        "pe_ttm": 11.2,
        "roe_pct": 18.5,
        "debt_to_equity": 0.35,
        "rsi_14": 58.0,
        "rvol": 1.8,
        "squeeze_on": True,
        "oil_beta": 0.85,
        "geopolitical_sensitivity": 0.9,
        "data_status": "VERIFIED",
        "has_active_shock": False,
        "minervini_pass": True,
        "minervini_score": 7,
        "quality_score": 78,
        "technical_rating": "BUY",
        "signal_action": "BULLISH",
        "conviction": 74,
        "in_watchlist": False,
        "name": "ONGC",
        "sector_name": "Energy",
        "dealer_regime": "POSITIVE_GAMMA_PINNING",
        "pcr_oi": 1.15,
        "dist_52w_high_pct": -3.2,
        "rs_rank": 82,
        "tech_score": 35,
        "div_yield": 4.2,
        "dividend_yield_pct": 4.2,
        "piotroski_score": 7,
        "z_score_20": 0.5,
    }
    assert evaluate_query_on_row("pe < 15 AND roe > 15 AND de < 0.5", row) is True
    assert evaluate_query_on_row("(pe > 30 OR rsi < 25) AND oil_beta > 0.5", row) is False
    assert evaluate_query_on_row("squeeze = true AND market = IN", row) is True
    assert evaluate_query_on_row("NOT (rsi > 70)", row) is True
    assert evaluate_query_on_row("pe + 2 < 20", row) is True

    # Reject unknown / dangerous tokens safely
    with pytest.raises(QuerySyntaxError):
        evaluate_query_on_row("__import__('os').system('ls')", row)

    assert "P/E" in describe_query_plain_english("pe < 20 AND roe > 15")
    assert len(SCREENER_PRESETS) >= 12

    matched, _, err = filter_and_sort_screener([row], preset="hormuz_winners")
    assert err is None and len(matched) == 1
    csv_out = export_screener_csv(matched)
    assert "ONGC.NS" in csv_out and "symbol" in csv_out


def test_screener_saved_and_watchlist_api(tmp_path):
    db_file = tmp_path / "scr_test.db"
    reset_engine_for_tests(f"sqlite:///{db_file.as_posix()}")

    from app.main import app

    client = TestClient(app)
    assert client.get("/api/screener/presets").status_code == 200
    assert client.get("/api/screener").status_code == 200

    # Save screen
    r_save = client.post("/api/screener/saved", json={"name": "Oil Test", "query": "oil_beta >= 0.4", "market": "IN"})
    assert r_save.status_code == 200
    sid = r_save.json()["screen_id"]
    listed = client.get("/api/screener/saved").json()
    assert any(x["screen_id"] == sid for x in listed)
    assert client.delete(f"/api/screener/saved/{sid}").status_code == 200

    # Watchlist
    assert client.post("/api/watchlist/NVDA").status_code == 200
    wl = client.get("/api/watchlist").json()
    assert any(x["symbol"] == "NVDA" for x in wl)
    assert client.delete("/api/watchlist/NVDA").status_code == 200


def test_formula_limits_missing_values_and_public_aliases():
    assert evaluate_query_on_row("1d > 0 AND current price < 123", {"perf_1d_pct": 1, "price": 100})
    assert not evaluate_query_on_row("pe + 1 + 2 < 4", {"pe_ttm": None})
    assert not evaluate_query_on_row("pe / 0 * 2 < 4", {"pe_ttm": 10})
    for invalid in ("pe <", "NOT " * 400 + "true", "(" * 100 + "true" + ")" * 100):
        assert filter_and_sort_screener([], query=invalid)[2] is not None
    assert filter_and_sort_screener([], preset="missing")[2] is not None
    assert compute_technicals(pd.DataFrame({"Close": [float("nan")]}))["bars_count"] == 0
