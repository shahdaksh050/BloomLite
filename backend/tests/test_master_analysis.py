"""Unit tests for custom-ticker Master Analysis service & API endpoint."""

from __future__ import annotations

from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app import main
from app.services.master_analysis import build_master_analysis, normalize_symbol


def _fake_ohlcv(days: int = 260, start: float = 100.0) -> pd.DataFrame:
    rng = np.random.default_rng(7)
    dates = pd.bdate_range("2025-12-01", periods=days)
    rets = 0.0012 + rng.normal(0.0, 0.015, size=days)
    close = start * np.cumprod(1.0 + rets)
    return pd.DataFrame(
        {
            "Open": close * 0.995,
            "High": close * 1.01,
            "Low": close * 0.99,
            "Close": close,
            "Volume": np.full(days, 1_500_000.0),
        },
        index=dates,
    )


def test_normalize_symbol_validation():
    assert normalize_symbol("  aapl ") == "AAPL"
    assert normalize_symbol("tcs.ns") == "TCS.NS"
    for bad in ("", "AAPL; DROP", "../../etc", "https://evil.com", "A" * 25):
        with pytest.raises(ValueError):
            normalize_symbol(bad)


async def test_master_analysis_custom_ticker_renormalizes_missing_pillars():
    from app.services.hub import BloomLiteHub

    runtime = BloomLiteHub()
    df = _fake_ohlcv()
    with (
        patch("app.services.master_analysis._fetch_custom_ohlcv", return_value=(df, {"currency": "USD"})),
        patch("app.services.master_analysis.fetch_fundamentals_batch", return_value={"PLTR": {"marketCap": 1e11, "trailingPE": 40.0, "returnOnEquity": 0.22}}),
        patch("app.services.master_analysis.fetch_earnings_batch", return_value={"PLTR": {"has_earnings_data": True, "sue_score": 1.6, "eps_rev_breadth_30d": 0.5, "pead_signal": "POSITIVE_DRIFT"}}),
        patch("app.services.master_analysis.fetch_edgar_xbrl_batch", return_value={}),
        patch("app.services.master_analysis.fetch_live_option_chain", return_value=None),
    ):
        res = await build_master_analysis(runtime, "pltr")

    assert res["symbol"] == "PLTR"
    assert res["market"] == "US"
    assert not res["in_core_universe"]
    assert 0 <= res["master"]["conviction"] <= 100
    assert res["master"]["pillars_available"] == 4  # options excluded cleanly when unavailable
    eff_weights = sum(p["effective_weight_pct"] for p in res["master"]["pillars"])
    assert abs(eff_weights - 100.0) < 0.3
    opt_p = next(p for p in res["master"]["pillars"] if p["id"] == "options")
    assert opt_p["available"] is False and opt_p["effective_weight_pct"] == 0.0
    tp = res["trade_plan"]
    if tp["side"] == "SHORT":
        assert tp["target_mid"] < res["price"] < tp["stop_loss_price"]
    else:
        assert tp["stop_loss_price"] < res["price"] < tp["target_mid"]
    assert tp["net_rr_ratio"] > 0


def test_master_analysis_api_rejects_bad_symbol():
    client = TestClient(main.app)
    r = client.get("/api/master-analysis/BAD!SYMBOL")
    assert r.status_code == 400


async def test_intraday_mode_and_support_resistance_levels():
    from app.services.hub import BloomLiteHub
    from app.services.master_analysis import compute_intraday_metrics, compute_support_resistance

    # Synthetic 5-min intraday bars with a clear bounce range around 100
    idx = pd.date_range("2026-12-30 09:30", periods=48, freq="5min")
    wave = 100.0 + 1.2 * np.sin(np.linspace(0, 6 * np.pi, 48))
    idf = pd.DataFrame(
        {"Open": wave - 0.05, "High": wave + 0.15, "Low": wave - 0.15, "Close": wave, "Volume": np.full(48, 50_000.0)},
        index=idx,
    )
    spot = float(idf["Close"].iloc[-1])
    intra = compute_intraday_metrics(idf, spot=spot)
    assert intra["available"] is True
    assert intra["vwap"] > 0
    assert intra["orb_high"] >= intra["orb_low"]
    assert 0 <= intra["rsi_14"] <= 100

    sr = compute_support_resistance(idf, spot=spot, mode="intraday", vwap=intra["vwap"])
    assert sr["available"] is True
    assert sr["pivot"] is not None
    assert len(sr["chart_bars"]) == 48
    assert sr["supports"] or sr["resistances"]

    # Compare intraday vs swing trade plan width (intraday stops MUST be much tighter)
    runtime = BloomLiteHub()
    df_daily = _fake_ohlcv()
    with (
        patch("app.services.master_analysis._fetch_custom_ohlcv", return_value=(df_daily, {"currency": "USD"})),
        patch("app.services.master_analysis._fetch_intraday_ohlcv", return_value=idf),
        patch("app.services.master_analysis.fetch_fundamentals_batch", return_value={}),
        patch("app.services.master_analysis.fetch_earnings_batch", return_value={}),
        patch("app.services.master_analysis.fetch_edgar_xbrl_batch", return_value={}),
        patch("app.services.master_analysis.fetch_live_option_chain", return_value=None),
    ):
        sw = await build_master_analysis(runtime, "AMD", mode="swing")
        it = await build_master_analysis(runtime, "AMD", mode="intraday")

    assert sw["mode"] == "swing" and it["mode"] == "intraday"
    assert it["intraday"]["available"] is True
    assert it["support_resistance"]["available"] is True
    assert it["trade_plan"]["horizon_label"] == "Same-day intraday"
    assert abs(it["trade_plan"]["stop_loss_pct"]) < abs(sw["trade_plan"]["stop_loss_pct"])
    assert any(p["id"] == "intraday_action" for p in it["master"]["pillars"])


def test_technicals_pillar_rescales_signed_score_and_excludes_empty_bars():
    from app.services.master_analysis import _score_technicals_pillar

    # Missing OHLCV (bars_count == 0) MUST return None so pillar is excluded, not scored 0!
    score_empty, _ = _score_technicals_pillar({"tech_score": 0, "bars_count": 0, "ema_stack": "MIXED"})
    assert score_empty is None

    # Neutral signed tech_score (0 on [-100, +100]) with neutral Minervini (4/8) -> 50.0 (NOT 0!)
    score_neutral, _ = _score_technicals_pillar(
        {"tech_score": 0, "minervini_score": 4, "bars_count": 200, "ema_stack": "MIXED", "rsi_14": 50.0}
    )
    assert score_neutral == pytest.approx(50.0, abs=0.5)

    # Strong bullish (+80 -> 90 on 0..100) with 8/8 Minervini -> >90
    score_bull, _ = _score_technicals_pillar(
        {"tech_score": 80, "minervini_score": 8, "bars_count": 200, "ema_stack": "BULLISH", "rsi_14": 62.0}
    )
    assert score_bull is not None and score_bull > 90.0

    # Bearish (-60 -> 20 on 0..100) with 1/8 Minervini -> ~17 (not silently clamped to 0!)
    score_bear, _ = _score_technicals_pillar(
        {"tech_score": -60, "minervini_score": 1, "bars_count": 200, "ema_stack": "BEARISH", "rsi_14": 38.0}
    )
    assert score_bear is not None and 10.0 < score_bear < 30.0


async def test_production_edge_cases_lru_tz_staleness_and_nan():
    from collections import OrderedDict

    from app.services.hub import BloomLiteHub
    from app.services.master_analysis import (
        _MAX_CACHE_ENTRIES,
        _cache_set,
        _safe_returns,
        compute_support_resistance,
    )

    # 1. Bounded LRU cache evicts oldest beyond cap
    lru: OrderedDict = OrderedDict()
    for i in range(_MAX_CACHE_ENTRIES + 12):
        _cache_set(lru, f"S{i}", (float(i), i))
    assert len(lru) == _MAX_CACHE_ENTRIES
    assert "S0" not in lru and f"S{_MAX_CACHE_ENTRIES + 11}" in lru

    # 2. Timezone-aware custom series joins cleanly with tz-naive benchmark series
    idx_tz = pd.date_range("2026-11-01", periods=40, tz="America/New_York")
    idx_naive = pd.date_range("2026-11-01", periods=40)
    r_tz = _safe_returns(pd.DataFrame({"Close": np.linspace(100, 120, 40)}, index=idx_tz))
    r_naive = _safe_returns(pd.DataFrame({"Close": np.linspace(500, 520, 40)}, index=idx_naive))
    assert r_tz is not None and r_naive is not None
    joined = pd.concat([r_tz.rename("a"), r_naive.rename("b")], axis=1, join="inner")
    assert len(joined) == 39

    # 3. Stale custom ticker (>5 days old) fails closed to STALE / INSUFFICIENT_DATA
    old_idx = pd.bdate_range("2025-01-01", periods=60)
    old_df = pd.DataFrame(
        {"Open": 100.0, "High": 101.0, "Low": 99.0, "Close": 100.0, "Volume": 1000.0},
        index=old_idx,
    )
    runtime = BloomLiteHub()
    with (
        patch("app.services.master_analysis._fetch_custom_ohlcv", return_value=(old_df, {"currency": "USD"})),
        patch("app.services.master_analysis.fetch_fundamentals_batch", return_value={}),
        patch("app.services.master_analysis.fetch_earnings_batch", return_value={}),
        patch("app.services.master_analysis.fetch_edgar_xbrl_batch", return_value={}),
        patch("app.services.master_analysis.fetch_live_option_chain", return_value=None),
    ):
        stale_res = await build_master_analysis(runtime, "DEADCO")
    assert stale_res["data_status"] == "STALE"
    assert stale_res["master"]["action"] == "INSUFFICIENT_DATA"

    # 4. Flat series with NaN High/Low does not crash compute_support_resistance
    nan_df = pd.DataFrame(
        {
            "Open": np.full(20, 50.0),
            "High": np.full(20, np.nan),
            "Low": np.full(20, np.nan),
            "Close": np.full(20, 50.0),
        },
        index=pd.bdate_range("2026-12-01", periods=20),
    )
    sr_nan = compute_support_resistance(nan_df, spot=50.0, mode="swing")
    assert sr_nan["available"] is True
    assert len(sr_nan["chart_bars"]) == 20
