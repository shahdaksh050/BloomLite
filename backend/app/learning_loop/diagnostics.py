"""Data-science & quantitative diagnostics: PSI drift, factor collinearity, coverage, sector tilt & reliability."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

# Canonical factor fields mapped cleanly from screener_rows
DIAGNOSTIC_FACTORS: tuple[tuple[str, str], ...] = (
    ("mom_12_1", "mom_12_1_pct"),
    ("low_vol", "ewma_vol_ann_pct"),
    ("quality_nm", "novy_marx_gross_prof_pct"),
    ("accrual_q", "accrual_ratio_pct"),
    ("pead_sue", "sue_score"),
    ("value_fcf", "fcf_yield_pct"),
    ("piotroski", "piotroski_xbrl_score"),
    ("in_delivery", "delivery_pct"),
)

# Factors whose raw value sign is inverted for bullishness (used only for correlation alignment)
_INVERTED_SIGN = {"low_vol", "accrual_q"}


def _finite_vals(rows: list[dict[str, Any]], key: str) -> list[float]:
    out: list[float] = []
    for r in rows:
        v = r.get(key)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v)):
            out.append(float(v))
    return out


def compute_psi(
    expected: list[float] | np.ndarray,
    actual: list[float] | np.ndarray,
    *,
    n_bins: int = 8,
) -> float | None:
    """
    Population Stability Index (PSI) between reference (`expected`) and live (`actual`) arrays.
    Returns None when either sample is too small (<8) or degenerate.
    Thresholds: <0.10 STABLE, 0.10..0.25 MODERATE_SHIFT, >0.25 SIGNIFICANT_SHIFT.
    """
    e = np.asarray([float(x) for x in expected if math.isfinite(float(x))], dtype=float)
    a = np.asarray([float(x) for x in actual if math.isfinite(float(x))], dtype=float)
    if len(e) < 8 or len(a) < 8:
        return None
    if float(np.std(e)) < 1e-8:
        return None
    quantiles = np.linspace(0.0, 1.0, max(3, n_bins) + 1)
    edges = np.unique(np.quantile(e, quantiles))
    if len(edges) < 3:
        return None
    edges[0] = -np.inf
    edges[-1] = np.inf
    e_counts, _ = np.histogram(e, bins=edges)
    a_counts, _ = np.histogram(a, bins=edges)
    eps = 1e-4
    e_pct = np.maximum(e_counts / max(1, len(e)), eps)
    a_pct = np.maximum(a_counts / max(1, len(a)), eps)
    e_pct /= float(np.sum(e_pct))
    a_pct /= float(np.sum(a_pct))
    psi = float(np.sum((a_pct - e_pct) * np.log(a_pct / e_pct)))
    return round(max(0.0, psi), 4) if math.isfinite(psi) else None


def classify_psi(psi: float | None) -> str:
    if psi is None:
        return "COLLECTING"
    if psi < 0.10:
        return "STABLE"
    if psi <= 0.25:
        return "MODERATE_SHIFT"
    return "SIGNIFICANT_SHIFT"


def compute_factor_diagnostics(
    screener_rows: list[dict[str, Any]],
    *,
    baseline_distributions: dict[str, list[float]] | None = None,
) -> dict[str, Any]:
    """
    Compute honest cross-sectional data quality & statistical diagnostics:
    - per-factor observed coverage % and missing count
    - pairwise Pearson correlation matrix + high collinearity warnings (|r| >= 0.70)
    - effective independent factor count N_eff (eigenvalue participation ratio) & condition #
    - Population Stability Index (PSI) drift vs reference snapshot when available
    - top-quartile sector tilt concentration check
    """
    n_total = len(screener_rows)
    if n_total == 0:
        return {
            "universe_size": 0,
            "coverage": [],
            "correlation": {"labels": [], "matrix": [], "high_pairs": []},
            "effective_factors": None,
            "condition_number": None,
            "psi_drift": {},
            "sector_tilt": [],
        }

    # 1. Coverage / missingness per factor (surfaces US-only XBRL & IN-only Delivery honestly)
    coverage_rows: list[dict[str, Any]] = []
    valid_series: dict[str, list[float]] = {}
    for label, field in DIAGNOSTIC_FACTORS:
        vals = _finite_vals(screener_rows, field)
        valid_series[label] = vals
        obs = len(vals)
        pct = round((obs / n_total) * 100.0, 1)
        coverage_rows.append(
            {
                "factor": label,
                "field": field,
                "observed": obs,
                "missing": n_total - obs,
                "coverage_pct": pct,
                "mean": round(float(np.mean(vals)), 2) if vals else None,
                "std": round(float(np.std(vals, ddof=1)), 2) if len(vals) >= 2 else None,
            }
        )

    # 2. Pairwise Pearson correlation matrix (pairwise complete observations, min 8 pairs)
    corr_labels = [lbl for lbl, _ in DIAGNOSTIC_FACTORS if len(valid_series[lbl]) >= 8]
    field_by_label = dict(DIAGNOSTIC_FACTORS)
    m = len(corr_labels)
    matrix: list[list[float | None]] = [[None for _ in range(m)] for _ in range(m)]
    high_pairs: list[dict[str, Any]] = []

    for i in range(m):
        li = corr_labels[i]
        fi = field_by_label[li]
        si = -1.0 if li in _INVERTED_SIGN else 1.0
        matrix[i][i] = 1.0
        for j in range(i + 1, m):
            lj = corr_labels[j]
            fj = field_by_label[lj]
            sj = -1.0 if lj in _INVERTED_SIGN else 1.0
            xs: list[float] = []
            ys: list[float] = []
            for r in screener_rows:
                vx, vy = r.get(fi), r.get(fj)
                if (
                    isinstance(vx, (int, float)) and not isinstance(vx, bool) and math.isfinite(float(vx))
                    and isinstance(vy, (int, float)) and not isinstance(vy, bool) and math.isfinite(float(vy))
                ):
                    xs.append(si * float(vx))
                    ys.append(sj * float(vy))
            if len(xs) >= 8 and float(np.std(xs)) > 1e-8 and float(np.std(ys)) > 1e-8:
                corr = float(np.corrcoef(xs, ys)[0, 1])
                if math.isfinite(corr):
                    rc = round(corr, 3)
                    matrix[i][j] = rc
                    matrix[j][i] = rc
                    if abs(rc) >= 0.70:
                        high_pairs.append({"a": li, "b": lj, "r": rc, "n": len(xs)})

    high_pairs.sort(key=lambda p: abs(p["r"]), reverse=True)

    # 3. Effective factor count N_eff & condition number on a guaranteed-PSD listwise-complete submatrix.
    # (Imputing missing pairwise correlations to 0 breaks PSD and produces bogus clamped condition numbers.)
    n_eff: float | None = None
    cond_num: float | None = None
    dense_factors = [
        (lbl, field_by_label[lbl])
        for lbl in corr_labels
        if (len(valid_series[lbl]) / n_total) >= 0.70
    ]
    if len(dense_factors) >= 3:
        complete_rows: list[list[float]] = []
        for r in screener_rows:
            vals_row: list[float] = []
            ok = True
            for lbl, fld in dense_factors:
                v = r.get(fld)
                if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v)):
                    vals_row.append((-1.0 if lbl in _INVERTED_SIGN else 1.0) * float(v))
                else:
                    ok = False
                    break
            if ok:
                complete_rows.append(vals_row)
        if len(complete_rows) >= max(8, len(dense_factors) + 2):
            mat_x = np.asarray(complete_rows, dtype=float)
            keep_cols = [j for j in range(mat_x.shape[1]) if float(np.std(mat_x[:, j])) > 1e-8]
            if len(keep_cols) >= 3:
                psd_corr = np.corrcoef(mat_x[:, keep_cols], rowvar=False)
                psd_corr = 0.5 * (psd_corr + psd_corr.T)
                eigvals = np.maximum(np.linalg.eigvalsh(psd_corr), 0.0)
                s1 = float(np.sum(eigvals))
                s2 = float(np.sum(eigvals * eigvals))
                if s2 > 0:
                    n_eff = round((s1 * s1) / s2, 2)
                e_min = float(np.min(eigvals))
                e_max = float(np.max(eigvals))
                if e_min > 1e-6:
                    cond_num = round(min(999.0, e_max / e_min), 2)

    # 4. Population Stability Index (PSI) drift vs reference distribution (or prior refresh)
    psi_drift: dict[str, dict[str, Any]] = {}
    if baseline_distributions:
        for lbl, cur_vals in valid_series.items():
            ref_vals = baseline_distributions.get(lbl)
            if not ref_vals:
                continue
            val = compute_psi(ref_vals, cur_vals)
            if val is not None:
                psi_drift[lbl] = {"psi": val, "status": classify_psi(val)}

    # 5. Sector tilt check among top-conviction directional/watch signals
    scored = [
        r for r in screener_rows
        if isinstance(r.get("conviction"), (int, float)) and r.get("sector")
        and r.get("signal_action") not in (None, "INSUFFICIENT_DATA")
    ]
    sector_tilt: list[dict[str, Any]] = []
    if len(scored) >= 8:
        scored.sort(key=lambda r: float(r["conviction"]), reverse=True)
        top_q = scored[: max(4, len(scored) // 4)]
        counts: dict[str, int] = {}
        for r in top_q:
            sec = str(r["sector"])
            counts[sec] = counts.get(sec, 0) + 1
        for sec, cnt in sorted(counts.items(), key=lambda kv: kv[1], reverse=True)[:5]:
            share = round((cnt / len(top_q)) * 100.0, 1)
            sector_tilt.append({"sector": sec, "count": cnt, "share_pct": share, "concentrated": share >= 45.0})

    return {
        "universe_size": n_total,
        "coverage": coverage_rows,
        "correlation": {"labels": corr_labels, "matrix": matrix, "high_pairs": high_pairs},
        "effective_factors": n_eff,
        "condition_number": cond_num,
        "psi_drift": psi_drift,
        "sector_tilt": sector_tilt,
    }


def compute_calibration_diagnostics(
    prob_up_list: list[float],
    realized_up_list: list[int],
    *,
    n_bins: int = 5,
) -> dict[str, Any]:
    """
    Compute Brier Skill Score (vs base-rate climatology) and reliability diagram bins.
    Returns None / empty bins when sample size < 10 so UI never shows noisy charts.
    """
    pairs = [
        (max(0.0, min(1.0, float(p))), 1 if int(y) > 0 else 0)
        for p, y in zip(prob_up_list, realized_up_list, strict=False)
        if math.isfinite(float(p))
    ]
    n = len(pairs)
    if n < 10:
        return {"samples": n, "brier_score": None, "brier_ref": None, "brier_skill_score": None, "bins": []}

    probs = np.array([p for p, _ in pairs], dtype=float)
    ys = np.array([y for _, y in pairs], dtype=float)
    bs = float(np.mean((probs - ys) ** 2))
    base_rate = float(np.mean(ys))
    bs_ref = float(base_rate * (1.0 - base_rate))
    bss = round(1.0 - (bs / bs_ref), 4) if bs_ref > 1e-6 else None

    bins: list[dict[str, Any]] = []
    edges = np.linspace(0.0, 1.0, max(2, n_bins) + 1)
    for k in range(len(edges) - 1):
        lo, hi = float(edges[k]), float(edges[k + 1])
        mask = (probs >= lo) & (probs <= hi if k == len(edges) - 2 else probs < hi)
        cnt = int(mask.sum())
        if cnt == 0:
            continue
        bins.append(
            {
                "label": f"{round(lo * 100)}-{round(hi * 100)}%",
                "avg_prob_pct": round(float(np.mean(probs[mask])) * 100.0, 1),
                "empirical_pct": round(float(np.mean(ys[mask])) * 100.0, 1),
                "count": cnt,
            }
        )

    return {
        "samples": n,
        "brier_score": round(bs, 4),
        "brier_ref": round(bs_ref, 4),
        "brier_skill_score": bss,
        "bins": bins,
    }
