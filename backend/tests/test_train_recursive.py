"""Unit tests for the Recursive Self-Improvement Offline Trainer (strict no-lookahead, gate & checksum)."""

from __future__ import annotations

import json

import numpy as np

from app.adapters.earnings_adapter import compute_pit_sue_at_date
from app.learning_loop.train_recursive import (
    _compute_oil_20d_zscore,
    _extract_pit_extra_features,
    _synthetic_demo_panel,
    build_pit_panel,
    compute_pit_features_at_bar,
    load_verified_challenger_artifact,
    run_recursive_training,
)


def test_pit_features_strictly_zero_lookahead():
    panel, oil = _synthetic_demo_panel(days=340, n_assets=8, seed=19)
    col = panel.iloc[:, 0].to_numpy(dtype=float).copy()
    oil_ret = oil.pct_change().to_numpy(dtype=float).copy()
    t = 220

    feats_orig, vol_orig = compute_pit_features_at_bar(col, t, oil_ret_arr=oil_ret)

    # Corrupt every future bar strictly after t
    col_mod = col.copy()
    col_mod[t + 1 :] = col_mod[t + 1 :] * 50.0
    oil_mod = oil_ret.copy()
    oil_mod[t + 1 :] = 0.99

    feats_mod, vol_mod = compute_pit_features_at_bar(col_mod, t, oil_ret_arr=oil_mod)
    assert vol_orig == vol_mod
    for a, b in zip(feats_orig, feats_mod, strict=True):
        if np.isnan(a) and np.isnan(b):
            continue
        assert np.isclose(a, b, rtol=1e-12, atol=1e-12)


def test_build_pit_panel_and_recursive_training_artifact(tmp_path):
    panel, oil = _synthetic_demo_panel(days=520, n_assets=20, seed=42)
    samples = build_pit_panel(panel, horizon=5, min_warmup=160, oil_series=oil)
    assert len(samples) >= 50
    for s in samples:
        assert s.feature_matrix.shape[1] == 8
        assert np.all(np.isfinite(s.feature_matrix))

    out_file = tmp_path / "challenger_trained.json"
    art = run_recursive_training(panel, horizon=5, rounds=3, oil_series=oil, output_path=out_file)
    assert out_file.is_file()
    assert art["data_source"] == "SYNTHETIC_FIXTURE"
    assert load_verified_challenger_artifact(out_file) is None
    assert len(art["rounds"]) == 3
    assert art["status"] in ("PROMOTED_OFFLINE", "REJECTED_KEEP_BASELINE")
    assert 0.0 <= art["cpcv_positive_ratio"] <= 1.0
    assert len(art["artifact_sha256"]) == 64

    # Checksum tamper detection: corrupted artifact MUST NOT load
    tampered = json.loads(out_file.read_text(encoding="utf-8"))
    tampered["selected_scale_lo"] = 9.99
    out_file.write_text(json.dumps(tampered), encoding="utf-8")
    assert load_verified_challenger_artifact(out_file) is None


def test_pit_sue_and_xbrl_zero_lookahead_and_14f_training(tmp_path):
    # 1. PEAD/SUE strictly ignores future earnings reports after as_of_date
    hist = [
        ("2025-01-20", 1.00, 1.05),
        ("2025-04-20", 1.00, 1.02),
        ("2025-07-20", 1.00, 1.10),
        ("2025-10-20", 1.00, 2.50),  # huge future surprise
    ]
    sue_before = compute_pit_sue_at_date(hist, "2025-07-25")
    hist_corrupted_future = hist[:-1] + [("2025-10-20", 1.00, -99.0)]
    assert compute_pit_sue_at_date(hist_corrupted_future, "2025-07-25") == sue_before
    sue_stale = compute_pit_sue_at_date(hist, "2025-10-01")  # >60d past 2025-07-20
    sue_after = compute_pit_sue_at_date(hist, "2025-10-21")
    assert np.isfinite(sue_before) and sue_before > 0
    assert sue_stale == 0.0
    assert np.isfinite(sue_after) and sue_after > sue_before

    # 2. XBRL strictly ignores filings with filed > as_of_date
    def _entry(fy_end: str, filed: str, val: float, start: str | None = None) -> dict:
        row = {"form": "10-K", "end": fy_end, "filed": filed, "val": val}
        if start:
            row["start"] = start
        return row

    payload = {
        "facts": {
            "us-gaap": {
                "Assets": {"units": {"USD": [_entry("2024-12-31", "2025-02-20", 1000.0), _entry("2025-12-31", "2026-02-20", 2000.0)]}},
                "GrossProfit": {"units": {"USD": [_entry("2024-12-31", "2025-02-20", 400.0, "2024-01-01"), _entry("2025-12-31", "2026-02-20", 1200.0, "2025-01-01")]}},
            }
        }
    }
    f_early = _extract_pit_extra_features(
        symbol="SYN00", as_of_date="2025-06-01", oil_beta=0.2, oil_20d_z=1.0, xbrl_payload=payload, earnings_hist=hist
    )
    f_late = _extract_pit_extra_features(
        symbol="SYN00", as_of_date="2026-03-01", oil_beta=0.2, oil_20d_z=1.0, xbrl_payload=payload, earnings_hist=hist
    )
    assert np.isclose(f_early[0], 40.0)   # FY2024: 400 / 1000
    assert np.isclose(f_late[0], 60.0)    # FY2025: 1200 / 2000

    # 3. Causal oil shock z-score ignores future bars
    panel, oil = _synthetic_demo_panel(days=520, n_assets=18, seed=11)
    oil_ret = oil.pct_change().to_numpy(dtype=float)
    oil_mod = oil_ret.copy()
    oil_mod[251:] = 0.50
    assert _compute_oil_20d_zscore(oil_ret, 250) == _compute_oil_20d_zscore(oil_mod, 250)

    # 4. 14-factor PIT panel & training
    xbrl_map = {"SYN00": payload, "SYN01": payload, "SYN02": payload, "SYN03": payload}
    earn_map = {"SYN00": hist, "SYN01": hist, "SYN02": hist, "SYN03": hist}
    samples = build_pit_panel(
        panel,
        horizon=5,
        min_warmup=160,
        oil_series=oil,
        xbrl_payloads=xbrl_map,
        earnings_history=earn_map,
        include_pit_fundamentals=True,
    )
    assert len(samples) >= 50
    assert all(s.feature_matrix.shape[1] == 14 and np.all(np.isfinite(s.feature_matrix)) for s in samples)

    out_pit = tmp_path / "challenger_pit.json"
    art = run_recursive_training(
        panel,
        horizon=5,
        rounds=2,
        oil_series=oil,
        xbrl_payloads=xbrl_map,
        earnings_history=earn_map,
        include_pit_fundamentals=True,
        output_path=out_pit,
    )
    assert art["feature_set"] == "pit_14f"
    assert len(art["selected_weights"]) == 14
    assert art["pit_xbrl_symbols"] == 4
    assert art["pit_earnings_symbols"] == 4
