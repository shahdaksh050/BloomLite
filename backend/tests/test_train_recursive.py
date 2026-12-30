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


def test_phase1_block_bootstrap_tail_floor_and_swing_3way():
    from datetime import UTC, datetime

    import pandas as pd

    from app.adapters.edgar_xbrl import _extract_annual_series
    from app.core.security import sha256_hex
    from app.impact_engine.knowledge_graph import score_event_impacts
    from app.learning_loop.engine import evaluate_champion_challenger_gate
    from app.learning_loop.train_recursive import compute_pit_swing_features_at_bar
    from app.schemas.truth import FreshnessLabel, MarketQuote
    from app.signal_engine.alpha_combiner import AlphaProfile, compute_universe_alphas
    from app.signal_engine.recommender import generate_trade_signal

    # 1. Date-clustered block bootstrap reports true date cluster count (not inflated N_rows)
    champ = [1.2] * 40 + [0.9] * 40 + [1.1] * 40 + [1.0] * 40
    chal = [1.0] * 40 + [1.0] * 40 + [1.0] * 40 + [0.95] * 40
    dates = ["2026-01-01"] * 40 + ["2026-01-08"] * 40 + ["2026-01-15"] * 40 + ["2026-01-22"] * 40
    res_clust = evaluate_champion_challenger_gate(champ, chal, 0.80, min_samples=30, cluster_ids=dates)
    res_iid = evaluate_champion_challenger_gate(champ, chal, 0.80, min_samples=30)
    assert res_clust["effective_clusters"] == 4
    assert res_iid["effective_clusters"] == 160
    assert res_clust["p_value"] >= res_iid["p_value"]

    # 2. mom_12_1 returns NaN before bar 252 (no silent 7M fallback)
    panel, oil = _synthetic_demo_panel(days=700, n_assets=20, seed=5)
    col = panel.iloc[:, 0].to_numpy(dtype=float)
    f_early, _ = compute_pit_features_at_bar(col, 180)
    assert np.isnan(f_early[0])
    f_full, _ = compute_pit_features_at_bar(col, 260)
    assert np.isfinite(f_full[0])

    # 3. 3-way purged holdout + swing_8f + residual targets + market partition
    art_sw = run_recursive_training(
        panel,
        horizon=10,
        rounds=2,
        oil_series=oil,
        feature_set="swing_8f",
        target_mode="residual",
        market_partition=True,
    )
    assert art_sw["split_mode"] == "3way_purged_holdout"
    assert art_sw["feature_set"] == "swing_8f"
    assert art_sw["val_period"][1] < art_sw["oos_test_period"][0]
    assert art_sw["selected_scale_lo_safe"] >= 1.0
    assert "holdout_metrics" in art_sw
    assert art_sw["ic_decay_scope"] == "HOLDOUT_NON_OVERLAPPING"

    # Swing feature zero-lookahead check
    vol_arr = np.full(len(col), 1_000_000.0)
    sw_orig, _ = compute_pit_swing_features_at_bar(col, 300, vol_arr=vol_arr)
    col_corrupt = col.copy()
    col_corrupt[301:] = 99999.0
    vol_corrupt = vol_arr.copy()
    vol_corrupt[301:] = 999999999.0
    sw_mod, _ = compute_pit_swing_features_at_bar(col_corrupt, 300, vol_arr=vol_corrupt)
    for a, b in zip(sw_orig, sw_mod, strict=True):
        assert (np.isnan(a) and np.isnan(b)) or np.isclose(a, b)

    # 4. XBRL 52/53-week fiscal year-end collision fix (Jan 4 belongs to prior FY)
    gaap = {
        "Assets": {
            "units": {
                "USD": [
                    {"form": "10-K", "end": "2024-01-04", "filed": "2024-02-20", "val": 100.0},
                    {"form": "10-K", "end": "2024-12-29", "filed": "2025-02-20", "val": 120.0},
                ]
            }
        }
    }
    series = _extract_annual_series(gaap, ("Assets",))
    assert set(series.keys()) == {2023, 2024}

    # 5. Live downside tail floor: scale_lo_override < 1.0 is clamped to 1.0
    q = MarketQuote(
        symbol="NVDA", name="NVIDIA", price=100.0, prev_close=99.0, change_pct=1.0,
        sector="SEMICONDUCTORS", market="US", currency="USD",
        provenance={
            "source_id": "test", "source_url": "https://example.org",
            "source_tier": "T3_CORROBORATED_WIRE", "raw_sha256": sha256_hex("bar"),
            "published_at_utc": datetime.now(UTC), "freshness_label": FreshnessLabel.EOD,
        },
    )
    prof = AlphaProfile(
        symbol="NVDA", alpha_zscore=0.5, expected_factor_ret_5d_pct=0.5,
        triangulation_score=0.8, xvary_pillars={}, vector_signs={"a": 1, "b": 1},
        variant_perception="ok", adversarial_case="risk", kill_criteria=[], factor_z={},
    )
    s_bull_lo = generate_trade_signal(quote=q, impacts=[], alpha_profile=prof, factor_horizon="21d", scale_lo_override=0.85)
    s_unit_lo = generate_trade_signal(quote=q, impacts=[], alpha_profile=prof, factor_horizon="21d", scale_lo_override=1.0)
    assert s_bull_lo.expected_range_pct[0] == s_unit_lo.expected_range_pct[0]

    # 6. Empirical beta blending in knowledge graph adjusts magnitude cleanly
    base_b = {b.symbol: b.p50_pct for b in score_event_impacts(
        event_id="e1", chokepoints=["STRAIT_OF_HORMUZ"], shock_tags=[], shock_magnitude=0.9,
        affected_sectors=["ENERGY"], affected_symbols=[],
    )}
    emp = {"XOM": {"beta_obs": 100, "oil_r2": 0.25, "oil_beta_emp": 1.2}}
    blend_b = {b.symbol: b.p50_pct for b in score_event_impacts(
        event_id="e1", chokepoints=["STRAIT_OF_HORMUZ"], shock_tags=[], shock_magnitude=0.9,
        affected_sectors=["ENERGY"], affected_symbols=[], empirical_betas=emp,
    )}
    assert blend_b["XOM"] > base_b["XOM"]

    # 7. alpha_combiner default eff_ic is conservative (not 0.08 * 2.2)
    rows = [{"symbol": f"T{i}", "market": "US", "mom_12_1_pct": float(i), "ewma_vol_ann_pct": 25.0} for i in range(10)]
    ap_def = compute_universe_alphas(rows)
    ap_hi = compute_universe_alphas(rows, eff_ic_override=0.10)
    assert abs(ap_hi["T9"].expected_factor_ret_5d_pct) > abs(ap_def["T9"].expected_factor_ret_5d_pct)
    assert pd.notna(art_sw["holdout_metrics"]["mean_ic"])
