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
    dates = pd.bdate_range("2025-12-01", periods=days)
    close = start * np.cumprod(1.0 + np.full(days, 0.0012))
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
    assert tp["stop_loss_price"] < res["price"] < tp["target_mid"]
    assert tp["net_rr_ratio"] > 0


def test_master_analysis_api_rejects_bad_symbol():
    client = TestClient(main.app)
    r = client.get("/api/master-analysis/BAD!SYMBOL")
    assert r.status_code == 400
