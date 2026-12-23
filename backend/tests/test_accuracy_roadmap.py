"""Regression coverage for the second half of ADR-011."""

import math
from datetime import UTC, date, datetime, timedelta

import numpy as np
import pandas as pd
import pytest
from scipy.special import ndtr

from app import main
from app.adapters import india_feeds
from app.db.models import PredictionOutcomeRow, get_session, reset_engine_for_tests
from app.derivatives.options_engine import bsm_price_greeks
from app.derivatives.research import Payoff, payoff, skew_rank, treasury_rate
from app.impact_engine.replay import SYMBOLS, replay
from app.learning_loop.engine import (
    append_prediction,
    evaluate_due_predictions,
    get_calibration_report,
    record_outcome,
    verify_ledger_chain_integrity,
)
from app.portfolio.engine import close_paper_position, get_portfolio_summary, open_paper_position
from app.portfolio.xray import compute_portfolio_xray
from app.screener.catalysts import catalyst_calendar, hedge_pairs
from app.signal_engine.alpha_combiner import _orthogonalize_matrix


@pytest.fixture
def ledger(tmp_path):
    reset_engine_for_tests(f"sqlite:///{tmp_path / 'research.db'}")


def test_replay_windows_are_disjoint_and_future_data_cannot_change_results():
    dates = pd.bdate_range("2017-01-02", periods=1250)
    values = np.random.default_rng(6).normal(0, 1, (len(dates), len(SYMBOLS)))
    archive = pd.DataFrame(100 + values.cumsum(axis=0) * 0.1, index=dates, columns=SYMBOLS)
    cutoff = dates[-80].date()
    result = replay(archive, "^NSEI", cutoff)
    positions = sorted(dates.get_loc(row["date"]) for row in result["episodes"])
    assert len(positions) == 5 and min(np.diff(positions)) >= 63
    assert all(e["entry_date"] > e["date"] for e in result["episodes"])
    assert positions[-1] + 63 <= len(dates) - 80
    assert [r["sessions"] for r in result["fan"]] == [5, 21, 63]
    archive.iloc[-79:] = 9999
    assert replay(archive, "^NSEI", cutoff) == result
    assert replay(archive.drop(columns="^TNX"), "SPY", cutoff)["episodes"] == []
    assert replay(archive.iloc[:-100], "SPY", cutoff)["status"] == "STALE"


async def test_nse_calendar_uses_cached_contract_dates(monkeypatch):
    requests = []

    async def fake(url, **kwargs):
        requests.append(url)
        return b'{"expiryDates":["bad","13-Jan-2027","13-Jan-2027"]}', {}

    monkeypatch.setattr(india_feeds, "safe_fetch_bytes", fake)
    monkeypatch.setattr(india_feeds, "_EXPIRY_CACHE", {})
    dates = await india_feeds.nifty_expiries()
    assert dates == await india_feeds.nifty_expiries() == [date(2027, 1, 13)]
    assert len(requests) == 1
    data = catalyst_calendar({}, date(2027, 1, 12), 2, dates)
    assert data["rows"][0]["collision"] and "Nifty OPEX" in data["rows"][0]["events"]


def test_calendar_filters_dates_and_counts_same_day_risks():
    data = catalyst_calendar(
        {"AAA": {"next_earnings_date": "2027-01-13"}, "BBB": {}, "CCC": {"next_earnings_date": "2026-10-11"}},
        date(2027, 1, 1),
        30,
    )
    assert data["rows"][0] == {"date": "2027-01-13", "events": ["US CPI", "AAA"], "collision": True}
    assert [r["events"] for r in data["rows"][1:]] == [["US OPEX"], ["FOMC"]]


def test_pairs_match_beta_and_reject_nonoverlap():
    dates = pd.bdate_range("2024-01-01", periods=120)
    moves = np.random.default_rng(0).normal(0, 0.01, len(dates)).cumsum()
    frames = {
        name: pd.DataFrame({"Close": np.exp(column)}, index=dates)
        for name, column in {
            "SPY": moves,
            "X": 1.5 * moves + np.sin(np.arange(120)) * 0.0005,
            "Y": 0.75 * moves,
            "constant": np.ones_like(moves),
        }.items()
    }
    frames["stale"] = frames["Y"].iloc[:-1]
    rows = hedge_pairs("X", frames, "SPY")
    assert len(rows) == 1 and rows[0]["symbol"] == "Y"
    assert rows[0]["ratio"] == pytest.approx(2, abs=0.01)
    assert rows[0]["half_life"] > 0
    assert hedge_pairs("X", frames, "^NSEI") == []


def test_lowdin_is_order_invariant_and_handles_rank_deficiency():
    x = np.random.default_rng(5).normal(size=(21, 4))
    m = _orthogonalize_matrix(x)
    np.testing.assert_allclose(m.T @ m / len(x), np.eye(4), atol=1e-9)
    x = np.column_stack([x, x[:, 0], np.zeros(len(x))])
    m = _orthogonalize_matrix(x)
    np.testing.assert_allclose(m, _orthogonalize_matrix(x[:, ::-1])[:, ::-1], atol=1e-9)
    np.testing.assert_allclose(m[:, 0], m[:, 4], atol=1e-9)
    assert np.all(m[:, -1] == 0)


@pytest.mark.parametrize(("market", "hour", "fee"), [("US", 21, 0.1), ("IN", 10, 0.22)])
def test_session_clock_and_late_refresh(ledger, market, hour, fee):
    dates = pd.bdate_range("2025-01-03", periods=24).delete(5)  # Simulated market closure
    issued = datetime(2025, 1, 3, hour, tzinfo=UTC)
    append_prediction(
        prediction_id="session",
        market=market,
        symbol="ABC",
        kind="SIGNAL",
        model_version="test",
        signal_action="BEARISH",
        as_of_utc=issued,
        reference_price=100,
        horizon="21d",
        p10_pct=-10,
        p50_pct=-3,
        p90_pct=2,
        features={"session_clock": True, "entry_beta": 2.0},
    )
    bench = pd.Series(np.linspace(100, 122, 23), index=dates)
    assert get_calibration_report({market: bench[:21]}).recent_ledger_entries[0]["sessions_remaining"] == 1
    assert record_outcome(prediction_id="session", realized_price=200) is None
    args = {
        "benchmark_series": {market: bench},
        "betas": {"ABC": 3.0},
        "price_series": {"ABC": pd.Series([100] * 21 + [90, 200], index=dates)},
    }
    latest = {"ABC": 200}
    assert evaluate_due_predictions(latest, now=issued + timedelta(days=21), **args) == 0
    assert evaluate_due_predictions(latest, now=dates[21].to_pydatetime().replace(tzinfo=UTC), **args) == 0
    assert evaluate_due_predictions(latest, **args) == 1
    assert evaluate_due_predictions(latest, **args) == 0
    with get_session() as db:
        out = db.query(PredictionOutcomeRow).one()
        assert out.realized_price == 90 and out.signal_pnl_pct == pytest.approx(10 - fee)
        assert out.abnormal_return_pct == -52
    report = main.compute_forensics_report(
        {
            "ABC": args["price_series"]["ABC"].to_frame("Close"),
            ("SPY" if market == "US" else "^NSEI"): bench.to_frame("Close"),
        }
    )
    assert report["excursions"][0]["mae_pct"] == 0
    assert report["excursions"][0]["mfe_pct"] == 10
    assert verify_ledger_chain_integrity()


def test_legacy_attribution_ignores_post_issue_beta(ledger):
    dates = pd.bdate_range("2025-01-03", periods=63)
    bench = pd.Series(100 * np.cumprod(1 + np.array([0.01, -0.01] * 31 + [0.01])), index=dates)
    stock = bench.copy()
    stock.iloc[-2:] = [110, 250]
    append_prediction(
        prediction_id="legacy",
        market="US",
        symbol="ABC",
        kind="SIGNAL",
        model_version="test",
        as_of_utc=dates[-3].to_pydatetime().replace(hour=22, tzinfo=UTC),
        reference_price=100,
        horizon="1d",
        p10_pct=-10,
        p50_pct=0,
        p90_pct=10,
    )
    assert (
        evaluate_due_predictions(
            {"ABC": 250},
            benchmark_series={"US": bench},
            price_series={"ABC": stock},
            betas={"ABC": 9},
        )
        == 1
    )
    with get_session() as db:
        assert db.query(PredictionOutcomeRow).one().abnormal_return_pct == 11


def test_thesis_process_is_independent_of_pnl(ledger):
    thesis = main.ThesisIn(premise="Growth", failure_case="Margin loss", risk_checked=True)
    position = open_paper_position(
        symbol="NVDA",
        company_name="NVDA",
        market="US",
        sector="TECH",
        side="LONG",
        qty=3,
        entry_price=100,
        stop_price=95,
        thesis=thesis.model_dump(),
    )
    entry = get_portfolio_summary({})["open_positions"][0]["thesis"]
    assert entry["outcome"] == "OPEN" and entry["process_score"] == 3
    close_paper_position(position["position_id"], 98)
    closed = get_portfolio_summary({})["closed_positions"][0]["thesis"]
    assert closed == {**entry, "outcome": "LOSS"}


def test_portfolio_uses_actual_estimator_keys_even_for_zero_beta():
    result = compute_portfolio_xray(
        [{"symbol": "AAA", "market": "US", "side": "LONG", "qty": 1, "last_price": 50}],
        {},
        {"AAA": {"market_beta_emp": 0, "oil_beta_emp": -0.4, "fx_beta_emp": 0.3, "vix_beta_emp": -0.1}},
        usd_inr_rate=80,
    )
    assert result["factor_betas"] == {
        "market_beta": 0,
        "brent_beta": -0.4,
        "fx_inrusd_beta": 0.3,
        "vix_beta": -0.1,
    }


def test_yield_curve_and_dividend_parity():
    today = date(2026, 1, 12)
    curve = [
        {"series_id": "DGS1MO", "as_of_date": today.isoformat(), "value": 4},
        {"series_id": "DGS2MO", "as_of_date": today.isoformat(), "value": 5},
    ]
    assert treasury_rate(curve, 45, today)[0] == pytest.approx(0.045)
    assert treasury_rate(curve, 45, today + timedelta(days=8))[0] is None
    c, p = [bsm_price_greeks(100, 100, 0.5, 0.04, 0.22, side, 0.03) for side in ("C", "P")]
    assert c["price"] - p["price"] == pytest.approx(100 * (math.exp(-0.015) - math.exp(-0.02)), abs=0.011)
    assert c["delta"] - p["delta"] == pytest.approx(math.exp(-0.015), abs=0.00011)


def test_skew_requires_prior_sessions_and_deduplicates_refreshes(ledger):
    start = date(2025, 1, 1)
    for i in range(20):
        day = start + timedelta(days=i)
        for _ in range(2):
            r = skew_rank("X", day, "2025-02-01", 14, float(i))
            assert r["samples"] == i and r["percentile"] is None
    assert skew_rank("X", date(2025, 1, 21), "2025-02-01", 14, 9)["percentile"] == 50
    assert skew_rank("X", date(2025, 1, 21), "2025-03-01", 60, 9)["samples"] == 0


@pytest.mark.parametrize("condor", [False, True])
def test_payoff_probability_integrates_only_profitable_regions(condor):
    legs = [
        {"kind": "call", "side": 1, "strike": 100, "premium": 5},
        {"kind": "call", "side": -1, "strike": 110, "premium": 2},
    ]
    if condor:
        legs = [
            {"kind": kind, "side": side, "strike": k, "premium": p}
            for kind, side, k, p in (
                ("put", 1, 80, 1),
                ("put", -1, 90, 3),
                ("call", -1, 110, 3),
                ("call", 1, 120, 1),
            )
        ]
    r = payoff(Payoff(legs=legs, spot=100, iv=0.2, days=365, rate=0.02, dividend=0))
    assert (r["min_pnl"], r["max_pnl"]) == ((-6, 4) if condor else (-3, 7))
    prob = (
        ndtr(math.log(1.14) / 0.2) - ndtr(math.log(0.86) / 0.2) if condor else 1 - ndtr(math.log(1.03) / 0.2)
    )
    assert r["pop"] == pytest.approx(prob * 100, abs=0.01)


async def test_curve_excludes_fixture_and_duplicate_expiries(monkeypatch):
    async def fake(symbol, tenor):
        return {
            "spot_status": "VERIFIED",
            "chain_source": "modeled_fixture" if tenor == 14 else "nse_live",
            "expiry": str(min(60, tenor)),
            "days_to_expiry": tenor,
            "atm_iv_pct": 20,
            "atm_iv_observed": True,
            "skew_25d_pct": None,
            "risk_free_rate": 0.06,
            "rate_source": "Estimated",
        }

    monkeypatch.setattr(main, "derivatives", fake)
    result = await main.term_structure("^NSEI")
    assert [row["expiry"] for row in result["points"]] == ["30", "60"]
