"""Tests for Prometheus telemetry, /api/observability, /api/diagnostics, PSI drift, BSS & IC decay."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.telemetry import TelemetryRegistry, normalize_route
from app.learning_loop.diagnostics import (
    classify_psi,
    compute_calibration_diagnostics,
    compute_factor_diagnostics,
    compute_psi,
)
from app.learning_loop.train_recursive import (
    BASELINE_WEIGHTS,
    _synthetic_demo_panel,
    compute_ic_decay_profile,
)


def test_normalize_route_prevents_cardinality_explosion():
    assert normalize_route("/api/stock/RELIANCE.NS") == "/api/stock/{symbol}"
    assert normalize_route("/api/derivatives/NVDA") == "/api/derivatives/{symbol}"
    assert normalize_route("/api/charts/shock-123.png") == "/api/charts/{filename}"
    assert normalize_route("/api/screener/saved/abc-1") == "/api/screener/saved/{id}"
    assert normalize_route("/api/watchlist/TCS.NS") == "/api/watchlist/{symbol}"
    assert normalize_route("/api/calibration") == "/api/calibration"


def test_telemetry_registry_red_and_prometheus_format():
    reg = TelemetryRegistry()
    reg.record_request("GET", "/api/stock/NVDA", 200, 0.042)
    reg.record_request("GET", "/api/stock/AAPL", 200, 0.088)
    reg.record_request("GET", "/api/overview", 500, 0.250)
    reg.record_refresh(1.5, ok=True)
    reg.record_kill_alert("STOP_BREACH")
    reg.update_factor_psi({"mom_12_1": 0.14})

    snap = reg.snapshot_json(runtime_gauges={"ws_clients": 2, "chain_integrity_ok": True})
    assert snap["red"]["total_requests"] == 3
    assert snap["red"]["errors_5xx"] == 1
    assert snap["refresh"]["last_duration_ms"] == 1500.0
    assert snap["kill_alerts_total"]["STOP_BREACH"] == 1

    text = reg.render_prometheus(runtime_gauges={"ws_clients": 2, "chain_integrity_ok": True})
    assert 'route="/api/stock/{symbol}"' in text
    assert "NVDA" not in text  # strictly low-cardinality!
    assert "bloomlite_http_request_duration_seconds_bucket" in text
    assert "bloomlite_factor_psi{factor=\"mom_12_1\"} 0.1400" in text
    assert "bloomlite_ledger_chain_intact 1" in text


def test_psi_drift_and_factor_diagnostics():
    ref = [float(i) for i in range(40)]
    same = [float(i) for i in range(40)]
    shifted = [float(i) + 35.0 for i in range(40)]

    psi_same = compute_psi(ref, same)
    psi_shift = compute_psi(ref, shifted)
    assert psi_same is not None and psi_same < 0.05
    assert classify_psi(psi_same) == "STABLE"
    assert psi_shift is not None and psi_shift > 0.25
    assert classify_psi(psi_shift) == "SIGNIFICANT_SHIFT"

    rows = [
        {
            "symbol": f"S{i}",
            "sector": "Energy" if i < 6 else "Tech",
            "conviction": 90 - i,
            "signal_action": "BULLISH",
            "mom_12_1_pct": float(i),
            "ewma_vol_ann_pct": 20.0 + float(i) * 0.5,
            "novy_marx_gross_prof_pct": float(i) * 2.0 if i < 10 else None,
            "accrual_ratio_pct": float(i) * -0.3,
            "sue_score": float(i % 5) - 2.0,
            "fcf_yield_pct": 3.0 + (i % 4),
            "piotroski_xbrl_score": 6 if i < 10 else None,
            "delivery_pct": None,
        }
        for i in range(16)
    ]
    diag = compute_factor_diagnostics(rows, baseline_distributions={"mom_12_1": ref})
    assert diag["universe_size"] == 16
    assert diag["effective_factors"] is not None
    # Listwise-complete PSD matrix: condition number must never be a fake 999.0 artifact from imputed 0s
    assert diag["condition_number"] is None or diag["condition_number"] < 999.0
    assert diag["correlation"]["high_pairs"]  # mom_12_1 vs accrual_q/novy_marx/low_vol are linear
    cov_map = {c["factor"]: c["coverage_pct"] for c in diag["coverage"]}
    assert cov_map["in_delivery"] == 0.0
    assert cov_map["quality_nm"] == 62.5
    assert diag["sector_tilt"][0]["concentrated"] is True


def test_disjoint_factors_do_not_produce_fake_cond_number():
    rows = [
        {
            "symbol": f"S{i}",
            "mom_12_1_pct": float(i),
            "ewma_vol_ann_pct": 18.0 + (i % 7) * 1.3,
            "sue_score": float((i * 3) % 11) - 5.0,
            "fcf_yield_pct": 2.0 + (i % 5) * 0.9,
            # Disjoint XBRL (even rows) vs India delivery (odd rows)
            "novy_marx_gross_prof_pct": float(i * 2) if i % 2 == 0 else None,
            "accrual_ratio_pct": float(i % 4) if i % 2 == 0 else None,
            "piotroski_xbrl_score": float(3 + (i % 5)) if i % 2 == 0 else None,
            "delivery_pct": float(35 + (i % 20)) if i % 2 == 1 else None,
        }
        for i in range(20)
    ]
    diag = compute_factor_diagnostics(rows)
    assert diag["effective_factors"] is not None
    assert diag["condition_number"] is not None and diag["condition_number"] < 50.0


def test_calibration_bss_and_reliability_bins():
    # Too few samples -> honestly blank
    empty = compute_calibration_diagnostics([0.7, 0.3], [1, 0])
    assert empty["brier_skill_score"] is None
    assert empty["bins"] == []

    probs = [0.1, 0.15, 0.2, 0.25, 0.45, 0.55, 0.75, 0.8, 0.85, 0.9, 0.92, 0.95]
    ys = [0, 0, 0, 0, 0, 1, 1, 1, 1, 1, 1, 1]
    res = compute_calibration_diagnostics(probs, ys)
    assert res["brier_skill_score"] is not None and res["brier_skill_score"] > 0.5
    assert len(res["bins"]) >= 3


def test_ic_decay_profile_and_grafana_assets():
    panel, oil = _synthetic_demo_panel(days=340, n_assets=14, seed=5)
    profile = compute_ic_decay_profile(panel, BASELINE_WEIGHTS, horizons=(1, 5, 21), oil_series=oil, min_warmup=160)
    assert [r["horizon_days"] for r in profile] == [1, 5, 21]
    assert all(r["samples"] >= 1 for r in profile)

    # Validate Grafana dashboard JSON syntax
    dash_path = Path(__file__).resolve().parents[2] / "observability" / "grafana" / "dashboards" / "bloomlite-terminal.json"
    dash = json.loads(dash_path.read_text(encoding="utf-8"))
    assert dash["uid"] == "bloomlite-terminal-v1"
    assert len(dash["panels"]) >= 10


def test_metrics_and_observability_endpoints_smoke():
    from app.main import app

    client = TestClient(app)
    r_m = client.get("/metrics")
    assert r_m.status_code == 200
    assert "bloomlite_uptime_seconds" in r_m.text
    r_o = client.get("/api/observability")
    assert r_o.status_code == 200
    assert "red" in r_o.json()
    r_d = client.get("/api/diagnostics")
    assert r_d.status_code == 200
    assert "factors" in r_d.json() and "calibration" in r_d.json()
