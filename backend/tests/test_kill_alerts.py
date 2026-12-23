"""Regression tests for deterministic kill-criteria exit & earnings blackout alerts."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from app.alerts.kill_alerts import (
    compute_brent_vs_20d_pct,
    evaluate_kill_criteria_alerts,
    get_open_directional_stops,
)
from app.db.models import (
    PredictionLedgerRow,
    PredictionOutcomeRow,
    get_session,
    init_db,
)
from app.learning_loop.engine import log_signal_to_ledger
from app.schemas.truth import (
    DataStatus,
    FreshnessLabel,
    MarketQuote,
    ProvenanceEnvelope,
    SignalAction,
    SourceTier,
    TradeSignal,
)


def _make_quote(symbol: str, price: float, *, status: DataStatus = DataStatus.VERIFIED) -> MarketQuote:
    now = datetime.now(UTC)
    return MarketQuote(
        symbol=symbol,
        name=symbol,
        market="US",
        sector="Technology",
        currency="USD",
        price=price,
        prev_close=price * 0.99,
        change_pct=1.0,
        volume=1_000_000,
        provenance=ProvenanceEnvelope(
            source_id="yfinance",
            source_name="Yahoo Finance",
            source_tier=SourceTier.T3_CORROBORATED_WIRE,
            source_url="https://finance.yahoo.com",
            raw_sha256="a" * 64,
            published_at_utc=now,
            fetched_at_utc=now,
            freshness_label=FreshnessLabel.EOD,
            status=status,
        ),
    )


def _make_signal(
    symbol: str,
    action: SignalAction,
    price: float,
    *,
    invalidation: float | None = None,
    conviction: int = 72,
    status: DataStatus = DataStatus.VERIFIED,
    signal_id: str | None = None,
) -> TradeSignal:
    return TradeSignal(
        signal_id=signal_id or f"sig-{symbol}-{action.value}",
        symbol=symbol,
        company_name=symbol,
        market="US",
        sector="Technology",
        horizon="21d",
        action=action,
        conviction=conviction,
        reference_price=price,
        expected_range_pct=(-4.0, 8.0),
        median_return_pct=2.0,
        invalidation_price=invalidation,
        regime="ELEVATED",
        data_status=status,
        freshness_label=FreshnessLabel.EOD,
    )


def test_compute_brent_vs_20d_pct():
    assert compute_brent_vs_20d_pct({}) is None
    short = {"BZ=F": [{"c": 70.0} for _ in range(15)]}
    assert compute_brent_vs_20d_pct(short) is None
    bars = [{"c": 80.0} for _ in range(20)] + [{"c": 88.0}]
    assert compute_brent_vs_20d_pct({"BZ=F": bars}) == 10.0
    # Verify live series_map list[float] format
    float_bars = [80.0] * 20 + [90.0]
    assert compute_brent_vs_20d_pct({"BZ=F": float_bars}) == 12.5


def test_evaluate_kill_criteria_stop_breach_and_stale_gate():
    quotes = [
        _make_quote("AAPL", 185.0),
        _make_quote("TSLA", 220.0),
        _make_quote("MSFT", 390.0, status=DataStatus.STALE),
    ]
    open_stops = [
        {"prediction_id": "p1", "symbol": "AAPL", "signal_action": "BULLISH", "reference_price": 200.0, "invalidation_price": 190.0, "horizon": "21d"},
        {"prediction_id": "p2", "symbol": "TSLA", "signal_action": "BEARISH", "reference_price": 200.0, "invalidation_price": 215.0, "horizon": "21d"},
        {"prediction_id": "p3", "symbol": "MSFT", "signal_action": "BULLISH", "reference_price": 420.0, "invalidation_price": 400.0, "horizon": "21d"},
    ]
    alerts = evaluate_kill_criteria_alerts(
        quotes=quotes,
        signals=[],
        earnings_map={},
        open_stops=open_stops,
    )
    by_sym = {a.symbol: a for a in alerts}
    assert set(by_sym.keys()) == {"AAPL", "TSLA"}
    assert by_sym["AAPL"].kind == "STOP_BREACH"
    assert by_sym["AAPL"].severity == "CRITICAL"
    assert by_sym["TSLA"].kind == "STOP_BREACH"
    assert by_sym["TSLA"].dedupe_key == "kill:stop:TSLA:p2"


def test_evaluate_kill_criteria_earnings_blackout_and_crude_shock():
    quotes = [
        _make_quote("NVDA", 120.0),
        _make_quote("DAL", 50.0),
        _make_quote("XOM", 110.0),
        _make_quote("META", 500.0),
    ]
    signals = [
        _make_signal("NVDA", SignalAction.STRONG_BULLISH, 120.0, conviction=80),
        _make_signal("DAL", SignalAction.BULLISH, 50.0, conviction=65),
        _make_signal("XOM", SignalAction.BULLISH, 110.0, conviction=68),
        _make_signal("META", SignalAction.NEUTRAL_WATCH, 500.0, conviction=40),
    ]
    earnings_map = {
        "NVDA": {"days_to_next_earnings": 7, "next_earnings_date": "2026-12-29"},
        "DAL": {"days_to_next_earnings": 25, "next_earnings_date": "2027-01-16"},
        "META": {"days_to_next_earnings": 3, "next_earnings_date": "2026-12-25"},
    }
    oil_betas = {"DAL": -0.60, "XOM": 0.70}

    spike_alerts = evaluate_kill_criteria_alerts(
        quotes=quotes,
        signals=signals,
        earnings_map=earnings_map,
        oil_beta_map=oil_betas,
        brent_vs_20d_pct=9.5,
    )
    kinds = {(a.symbol, a.kind) for a in spike_alerts}
    assert ("NVDA", "EARNINGS_BLACKOUT") in kinds
    assert ("DAL", "CRUDE_SHOCK") in kinds
    assert ("XOM", "CRUDE_SHOCK") not in kinds
    assert ("META", "EARNINGS_BLACKOUT") not in kinds  # neutral watch ignored

    drop_alerts = evaluate_kill_criteria_alerts(
        quotes=quotes,
        signals=signals,
        earnings_map={},
        oil_beta_map=oil_betas,
        brent_vs_20d_pct=-10.2,
    )
    assert {(a.symbol, a.kind) for a in drop_alerts} == {("XOM", "CRUDE_SHOCK")}


def test_ledger_stores_invalidation_price_and_excludes_resolved(tmp_path, monkeypatch):
    from app.core import config
    from app.db import models

    db_file = tmp_path / "test_kill_ledger.sqlite3"
    db_url = f"sqlite:///{db_file.as_posix()}"
    prev_url = config.get_settings().database_url
    monkeypatch.setenv("DATABASE_URL", db_url)
    config.get_settings.cache_clear()
    models.reset_engine_for_tests(db_url)
    try:
        init_db()
        open_sig = _make_signal("AAPL", SignalAction.BULLISH, 200.0, invalidation=188.5, signal_id="sig-open-aapl")
        closed_sig = _make_signal("NVDA", SignalAction.BEARISH, 140.0, invalidation=152.0, signal_id="sig-closed-nvda")
        old_msft = _make_signal("MSFT", SignalAction.BULLISH, 400.0, invalidation=380.0, signal_id="sig-old-msft")
        new_msft = _make_signal("MSFT", SignalAction.NEUTRAL_WATCH, 410.0, invalidation=None, signal_id="sig-new-msft")
        log_signal_to_ledger(open_sig)
        log_signal_to_ledger(closed_sig)
        log_signal_to_ledger(old_msft)
        log_signal_to_ledger(new_msft)

        with get_session() as db:
            row = db.query(PredictionLedgerRow).filter_by(prediction_id="sig-open-aapl").one()
            feats = json.loads(row.feature_snapshot_json)
            assert feats["invalidation_price"] == 188.5
            db.add(
                PredictionOutcomeRow(
                    prediction_id="sig-closed-nvda",
                    evaluated_at_utc=datetime.now(UTC),
                    realized_price=135.0,
                    realized_return_pct=-3.5,
                    abnormal_return_pct=-2.0,
                    inside_80_band=True,
                    direction_correct=True,
                    brier_error=0.1,
                    pinball_loss=0.2,
                    signal_pnl_pct=3.5,
                )
            )
            db.commit()

        stops = get_open_directional_stops()
        assert len(stops) == 1
        assert stops[0]["symbol"] == "AAPL"
        assert stops[0]["invalidation_price"] == 188.5
    finally:
        config.get_settings.cache_clear()
        models.reset_engine_for_tests(prev_url)
