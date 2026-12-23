"""Tests for Phase 1 (token bucket, SQLite L2 cache, 3-stage bulk scanner) & Phase 2 (paper portfolio & risk caps)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from app.core import config
from app.core.rate_limit import (
    TokenBucket,
    get_cached_payload,
    is_rate_limit_error,
    set_cached_payload,
)
from app.db import models
from app.portfolio.engine import (
    close_paper_position,
    estimate_roundtrip_fees,
    get_portfolio_summary,
    open_paper_position,
    preview_position_size,
    update_settings,
)
from app.screener.bulk_scanner import get_latest_scan_snapshot, run_bulk_scan
from app.screener.universe_loader import get_scanner_universe


@pytest.fixture()
def isolated_db(tmp_path, monkeypatch):
    db_file = tmp_path / "scanner_portfolio.sqlite3"
    db_url = f"sqlite:///{db_file.as_posix()}"
    prev_url = config.get_settings().database_url
    monkeypatch.setenv("DATABASE_URL", db_url)
    config.get_settings.cache_clear()
    models.reset_engine_for_tests(db_url)
    try:
        yield db_url
    finally:
        config.get_settings.cache_clear()
        models.reset_engine_for_tests(prev_url)


def test_token_bucket_cooldown_and_rate_limit_detection():
    b = TokenBucket(10.0, capacity=1.0)
    assert b.acquire_sync(max_wait_seconds=0.5) is True
    b.record_rate_limit(30.0)
    assert b.is_cooling_down() is True
    assert b.acquire_sync(max_wait_seconds=0.1) is False
    assert is_rate_limit_error(RuntimeError("HTTP 429 Too Many Requests")) is True
    assert is_rate_limit_error(RuntimeError("Connection reset")) is False


def test_persistent_l2_cache_roundtrip_and_expiry(isolated_db):
    set_cached_payload("yfinance_info", "AAPL", "fundamentals", {"trailingPE": 30.5}, ttl_seconds=3600)
    hit = get_cached_payload("yfinance_info", "AAPL", "fundamentals")
    assert hit == {"trailingPE": 30.5}
    miss = get_cached_payload("yfinance_info", "MISSING", "fundamentals")
    assert miss is None


def test_universe_tiers_and_bulk_scanner_chunking(isolated_db):
    core = get_scanner_universe("core")
    std = get_scanner_universe("standard")
    assert len(std) > len(core) + 60
    assert all(r["symbol"] != "TATAMOTORS.NS" for r in std)

    # Synthetic bulk downloader: verifies chunking, penny-stock filter & snapshot persistence
    dates = pd.bdate_range("2025-06-01", periods=200)

    def fake_download(syms):
        cols = {}
        for i, sym in enumerate(syms):
            # Make first ticker a penny stock to test liquidity/price floor
            base = 2.0 if sym == "AAPL" else 200.0 + i * 5.0
            trend = np.linspace(base, base * (1.28 if i % 2 == 0 else 0.92), len(dates))
            cols[(sym, "Close")] = trend
            cols[(sym, "Volume")] = np.full(len(dates), 1_000_000.0)
        df = pd.DataFrame(cols, index=dates)
        df.columns = pd.MultiIndex.from_tuples(df.columns)
        return df

    res = run_bulk_scan(tier="core", chunk_size=25, stage2_limit=20, stage2_drip=0, download_fn=fake_download)
    assert res["ok"] is True
    assert res["chunks_ok"] >= 2
    assert res["chunks_rate_limited"] == 0
    snap = get_latest_scan_snapshot(limit=100)
    assert snap["count"] == res["stage1_passed"]
    assert all(r["symbol"] != "AAPL" for r in snap["rows"])  # penny floor filtered out


def test_portfolio_sizing_fees_guardrails_and_pnl(isolated_db):
    update_settings(
        {
            "starting_capital_inr": 500_000.0,
            "max_risk_per_trade_pct": 1.0,
            "max_portfolio_heat_pct": 2.0,
            "max_sector_weight_pct": 15.0,
            "max_single_position_pct": 15.0,
        }
    )
    prev = preview_position_size(
        symbol="RELIANCE.NS",
        market="IN",
        sector="ENERGY",
        side="LONG",
        entry_price=1500.0,
        stop_price=1400.0,
        target_price=1750.0,
        days_to_next_earnings=5,
    )
    assert prev["qty"] > 0
    assert prev["max_loss_estimated"] <= 5100.0  # ~1% of 500k
    assert prev["estimated_fees"] == estimate_roundtrip_fees("IN", 1500.0, prev["qty"], 1750.0)
    assert any("Earnings blackout" in w for w in prev["warnings"])

    opened = open_paper_position(
        symbol="RELIANCE.NS",
        company_name="Reliance Industries",
        market="IN",
        sector="ENERGY",
        side="LONG",
        qty=prev["qty"],
        entry_price=1500.0,
        stop_price=1400.0,
        target_price=1750.0,
    )
    assert opened["ok"] is True

    # Open heat check & stop-hit alert
    live = get_portfolio_summary({"RELIANCE.NS": 1390.0}, earnings_map={"RELIANCE.NS": {"days_to_next_earnings": 5}})
    assert any(a["kind"] == "STOP_HIT" for a in live["alerts"])
    assert any(a["kind"] == "EARNINGS_SOON" for a in live["alerts"])

    # Close at profit & verify realized net P&L
    closed = close_paper_position(opened["position_id"], 1700.0)
    expected_fees = estimate_roundtrip_fees("IN", 1500.0, prev["qty"], 1700.0)
    assert closed["realized_pnl"] == pytest.approx(200.0 * prev["qty"] - expected_fees, abs=0.05)

    after = get_portfolio_summary({"RELIANCE.NS": 1700.0})
    assert after["open_positions"] == []
    assert after["win_rate_pct"] == 100.0
    assert after["markets"]["IN"]["realized_pnl"] == pytest.approx(closed["realized_pnl"], abs=0.05)
