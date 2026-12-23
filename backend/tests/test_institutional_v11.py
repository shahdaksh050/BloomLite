"""Regression tests for v1.1 institutional accuracy stack (ADR-011)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import numpy as np
import pandas as pd

from app.db.models import PredictionOutcomeRow, get_session, reset_engine_for_tests
from app.impact_engine.priced_in import compute_priced_in_analysis
from app.learning_loop.engine import append_prediction, evaluate_due_predictions
from app.learning_loop.forensics import compute_forensics_report
from app.portfolio.xray import compute_portfolio_xray, preview_xray_impact
from app.screener.internals import compute_market_internals


def _make_ohlcv(prices: np.ndarray, start: str = "2026-01-01") -> pd.DataFrame:
    idx = pd.date_range(start, periods=len(prices), freq="B")
    return pd.DataFrame({"Close": prices}, index=idx)


def test_evaluate_due_predictions_passes_beta_adjusted_benchmark(tmp_path):
    reset_engine_for_tests(f"sqlite:///{tmp_path / 'alpha_attr.db'}")
    issued = datetime.now(UTC) - timedelta(days=2)
    append_prediction(
        prediction_id="pred-alpha-1",
        kind="SIGNAL",
        symbol="NVDA",
        market="US",
        horizon="1d",
        model_version="v1",
        reference_price=100.0,
        p10_pct=-2.0,
        p50_pct=2.0,
        p90_pct=5.0,
        as_of_utc=issued,
    )
    ref = datetime.now(UTC)
    scored = evaluate_due_predictions(
        {"NVDA": 106.0},
        now=ref,
        observed_at={"NVDA": ref},
        benchmark_returns={"US": 3.0},
        betas={"NVDA": 1.5},
    )
    assert scored == 1
    with get_session() as db:
        out = db.query(PredictionOutcomeRow).filter_by(prediction_id="pred-alpha-1").one()
        assert round(out.realized_return_pct, 2) == 6.0
        # Abnormal = 6.0 - (1.5 * 3.0) = 1.5%
        assert round(out.abnormal_return_pct, 2) == 1.5


def test_portfolio_xray_detects_crowding_and_hedge_preview():
    rng = np.random.default_rng(7)
    base = rng.normal(0.001, 0.015, 130)
    p_a = 100.0 * np.cumprod(1.0 + base)
    p_b = 100.0 * np.cumprod(1.0 + base * 0.95 + rng.normal(0.0, 0.002, 130))
    ohlcv = {"AAA": _make_ohlcv(p_a), "BBB": _make_ohlcv(p_b)}
    betas = {
        "AAA": {"market_beta": 1.2, "brent_beta": 0.5, "fx_inrusd_beta": 0.1, "vix_beta": -0.2},
        "BBB": {"market_beta": 1.1, "brent_beta": 0.4, "fx_inrusd_beta": 0.1, "vix_beta": -0.2},
    }
    empty = compute_portfolio_xray([], ohlcv, betas)
    assert empty["crowding_level"] == "EMPTY"

    pos_a = {"symbol": "AAA", "market": "US", "side": "LONG", "qty": 10, "last_price": 100.0, "avg_entry": 100.0}
    pos_b = {"symbol": "BBB", "market": "US", "side": "LONG", "qty": 10, "last_price": 100.0, "avg_entry": 100.0}
    xray = compute_portfolio_xray([pos_a, pos_b], ohlcv, betas, usd_inr_rate=85.0)
    assert xray["crowding_level"] == "HIGH_CROWDING"
    assert xray["avg_pairwise_corr"] is not None and xray["avg_pairwise_corr"] > 0.85
    assert xray["var_95_1d_pct"] is not None and xray["var_95_1d_pct"] > 0

    hedge = {"symbol": "BBB", "market": "US", "side": "SHORT", "qty": 10, "last_price": 100.0, "avg_entry": 100.0}
    prev = preview_xray_impact([pos_a], hedge, ohlcv, betas, usd_inr_rate=85.0)
    assert prev["after"]["var_95_1d_pct"] < prev["before"]["var_95_1d_pct"]
    assert abs(prev["after"]["factor_betas"]["market_beta"]) < abs(prev["before"]["factor_betas"]["market_beta"])


def test_market_internals_breadth_rrg_and_posture():
    class _Meta:
        def __init__(self, market: str, sector: str):
            self.market = market
            self.sector = sector

    rng = np.random.default_rng(42)
    n = 260
    idx = pd.date_range("2025-01-01", periods=n, freq="B")
    bench = 100.0 * np.cumprod(1.0 + rng.normal(0.0005, 0.01, n))
    ohlcv = {"SPY": pd.DataFrame({"Close": bench}, index=idx)}
    asset_map = {}
    for i, sec in enumerate(("TECH", "TECH", "ENERGY", "ENERGY")):
        sym = f"S{i}"
        drift = 0.002 if i < 2 else -0.0015
        ser = 100.0 * np.cumprod(1.0 + rng.normal(drift, 0.012, n))
        ohlcv[sym] = pd.DataFrame({"Close": ser}, index=idx)
        asset_map[sym] = _Meta("US", sec)

    res = compute_market_internals(ohlcv, asset_map, regime="ELEVATED", crisis_prob=0.1)
    assert res["sample_size"] == 4
    assert res["breadth"]["pct_above_50dma"] is not None
    assert len(res["rrg"]) == 2
    assert res["risk_posture"]["label"] in ("FULL", "REDUCED", "DEFENSIVE")


def test_forensics_and_priced_in(tmp_path):
    reset_engine_for_tests(f"sqlite:///{tmp_path / 'forensics.db'}")
    issued = datetime.now(UTC) - timedelta(days=3)
    append_prediction(
        prediction_id="pred-for-1",
        kind="SIGNAL",
        symbol="AAPL",
        market="US",
        horizon="1d",
        model_version="v1",
        reference_price=100.0,
        p10_pct=-2.0,
        p50_pct=2.0,
        p90_pct=5.0,
        signal_action="BULLISH",
        features={"regime": "ELEVATED"},
        as_of_utc=issued,
    )
    ref = datetime.now(UTC)
    evaluate_due_predictions(
        {"AAPL": 105.0},
        now=ref,
        observed_at={"AAPL": ref},
        benchmark_returns={"US": 2.0},
        betas={"AAPL": 1.0},
    )
    idx = pd.date_range(issued.date(), periods=10, freq="D")
    ohlcv_small = pd.DataFrame({"High": [108.0] * 10, "Low": [98.0] * 10, "Close": [105.0] * 10}, index=idx)
    rep = compute_forensics_report({"AAPL": ohlcv_small})
    assert rep["resolved_directional_count"] == 1
    assert rep["attribution"]["avg_raw_return_pct"] == 5.0
    assert rep["attribution"]["avg_alpha_return_pct"] == 3.0
    assert rep["excursion_summary"]["avg_mfe_pct"] == 8.0
    assert rep["excursion_summary"]["avg_mae_pct"] == -2.0

    # Priced-in stretch detection
    prices = np.concatenate([np.full(50, 100.0), np.linspace(100.0, 118.0, 10)])
    ohlcv_run = _make_ohlcv(prices)
    pi = compute_priced_in_analysis("AAPL", ohlcv_run, implied_move_pct=6.0)
    assert pi["verdict"] == "ALREADY_PRICED_IN"
    assert pi["pre_event_moves"]["t_10d_pct"] > 10.0
