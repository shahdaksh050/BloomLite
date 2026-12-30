"""
Institutional Multi-Factor Alpha Combiner (Grinold & Kahn Fundamental Law + XVARY Methodology).

Implements strictly observed-data cross-sectional synthesis per market (`US`, `IN`):
1. MAD Winsorization (+-3 sigma) & Cross-Sectional Z-Scoring
2. Symmetric Löwdin orthogonalization on the supported factor subspace
3. Shrinkage IC-Covariance Combination: w ∝ (lam * Sigma + (1 - lam) * I)^{-1} * IC_prior
4. 5-Vector Triangulation Agreement Score (penalizes divergence across independent vectors)
5. XVARY 4-Pillar Scorecard (0..100): Momentum, Stability, Financial Health, Upside
6. Deterministic Variant Perception, Adversarial Counter-Case & Machine-Checkable Kill Criteria
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np

# Stable names for matrix columns and IC priors. No column gets priority.
FACTOR_ORDER: tuple[str, ...] = (
    "quality_novy_marx",  # Novy-Marx GP/Assets (or ROE fallback)
    "accrual_quality",    # -Sloan Accrual Ratio (cash-backed earnings)
    "mom_12_1",           # Jegadeesh-Titman 12-1M skip-month momentum
    "pead_drift",         # Standardized Unexpected Earnings (SUE) + 30D Rev Breadth
    "value_yield",        # FCF Yield / inverse P/E blend
    "low_vol_stability",  # -EWMA realized volatility
    "india_delivery",     # NSE Demat delivery % (IN only; 0 for US)
)

# Structural empirical-Bayes IC priors (Grinold & Kahn; swappable once ledger N >= 30 resolved)
IC_PRIOR: dict[str, float] = {
    "quality_novy_marx": 0.045,
    "accrual_quality": 0.035,
    "mom_12_1": 0.055,
    "pead_drift": 0.060,
    "value_yield": 0.032,
    "low_vol_stability": 0.030,
    "india_delivery": 0.040,
}


@dataclass(frozen=True)
class AlphaProfile:
    symbol: str
    alpha_zscore: float
    expected_factor_ret_5d_pct: float
    triangulation_score: float  # 0..1 convergence across 5 independent vectors
    xvary_pillars: dict[str, int]  # Momentum, Stability, FinancialHealth, Upside (0..100)
    vector_signs: dict[str, int]   # +1, 0, -1 for each of 5 vectors
    variant_perception: str
    adversarial_case: str
    kill_criteria: list[str]
    factor_z: dict[str, float]


def _winsorized_z(values: list[float | None]) -> np.ndarray:
    """MAD winsorization (+-3 sigma equivalent) then Z-score; missing values map cleanly to 0.0."""
    valid = np.array([float(v) for v in values if v is not None and math.isfinite(float(v))], dtype=float)
    out = np.zeros(len(values), dtype=float)
    if len(valid) < 4:
        return out
    med = float(np.median(valid))
    mad = float(np.median(np.abs(valid - med)))
    scale = 1.4826 * mad if mad > 1e-8 else float(np.std(valid))
    if scale <= 1e-8 or not math.isfinite(scale):
        return out
    lo, hi = med - 3.0 * scale, med + 3.0 * scale
    clipped = np.clip(valid, lo, hi)
    mu = float(np.mean(clipped))
    sd = float(np.std(clipped))
    if sd <= 1e-8 or not math.isfinite(sd):
        return out
    for i, v in enumerate(values):
        if v is not None and math.isfinite(float(v)):
            out[i] = float(np.clip((float(v) - mu) / sd, -3.0, 3.0))
    return out


def _orthogonalize_matrix(z_mat: np.ndarray) -> np.ndarray:
    """X (X'X/n)^(-1/2), using a pseudoinverse for missing or duplicate factors."""
    if len(z_mat) < 4:
        return np.zeros_like(z_mat)
    x = z_mat - z_mat.mean(axis=0)
    values, vectors = np.linalg.eigh(x.T @ x / len(x))
    keep = values > max(1e-10, values.max() * 1e-8)
    basis = vectors[:, keep]
    return ((x @ basis) / np.sqrt(values[keep])) @ basis.T


def _raw_factor_extractors(row: dict[str, Any]) -> dict[str, float | None]:
    # Quality: prefer T1 SEC XBRL Novy-Marx GP/Assets, fallback to Yahoo ROE
    gp = row.get("novy_marx_gross_prof_pct")
    roe = row.get("roe_pct")
    qual = gp if gp is not None else roe

    # Accrual Quality: negate Sloan accrual ratio (negative accruals = cash-backed earnings)
    acc = row.get("accrual_ratio_pct")
    acc_q = -float(acc) if acc is not None else None

    # Momentum: prefer 12-1M skip-month, fallback to 6-1M or 3M RS
    mom = row.get("mom_12_1_pct")
    if mom is None:
        mom = row.get("mom_6_1_pct")
    if mom is None:
        mom = row.get("perf_3m_pct")

    # PEAD / Revisions composite
    sue = row.get("sue_score")
    breadth = row.get("eps_rev_breadth_30d")
    if sue is not None and breadth is not None:
        pead = float(sue) * 0.55 + float(breadth) * 2.0 * 0.45
    elif sue is not None:
        pead = float(sue)
    elif breadth is not None:
        pead = float(breadth) * 2.0
    else:
        pead = None

    # Value yield: FCF yield preferred, else earnings yield (100 / PE)
    fcf_y = row.get("fcf_yield_pct")
    pe = row.get("pe_ttm")
    if fcf_y is not None:
        val_y = float(fcf_y)
    elif pe is not None and float(pe) > 1.0:
        val_y = 100.0 / float(pe)
    else:
        val_y = None

    # Stability: negate EWMA realized volatility
    evol = row.get("ewma_vol_ann_pct")
    stab = -float(evol) if evol is not None else None

    # India Smart Money: NSE Bhavcopy delivery % (only meaningful for IN)
    deliv = row.get("delivery_pct") if row.get("market") == "IN" else None

    return {
        "quality_novy_marx": qual,
        "accrual_quality": acc_q,
        "mom_12_1": mom,
        "pead_drift": pead,
        "value_yield": val_y,
        "low_vol_stability": stab,
        "india_delivery": deliv,
    }


def _to_0_100(z: float, bias: float = 50.0, scale: float = 18.0) -> int:
    return int(max(8, min(96, round(bias + z * scale))))


def _build_kill_criteria(row: dict[str, Any], alpha_z: float, macro_bias: float) -> list[str]:
    kills: list[str] = []
    inv = row.get("invalidation_price")
    if inv is not None and inv > 0:
        kills.append(f"Price closes past invalidation stop {inv:,.2f}.")
    d_next = row.get("days_to_next_earnings")
    if d_next is not None and 0 <= d_next <= 14:
        kills.append(f"Binary earnings event in {d_next}d — re-underwrite post-release.")
    oil_beta = float(row.get("oil_beta") or 0.0)
    if oil_beta <= -0.35:
        kills.append("Brent crude spikes >8% above 20D baseline (margin squeeze).")
    elif oil_beta >= 0.45 and alpha_z > 0:
        kills.append("Middle East de-escalation drops Brent crude >8% (beta drag).")
    if row.get("piotroski_xbrl_score") is not None and row["piotroski_xbrl_score"] <= 3:
        kills.append(f"Weak audited XBRL health ({row['piotroski_xbrl_score']}/{row.get('piotroski_xbrl_checks', 9)}).")
    if macro_bias < -1.0 and alpha_z > 0.3:
        kills.append("Macro/geopolitical event shock flips negative against thesis.")
    if row.get("eps_rev_breadth_30d") is not None and row["eps_rev_breadth_30d"] <= -0.3 and alpha_z > 0:
        kills.append("Analyst EPS revisions deepen negative (breadth <= -0.30).")
    if not kills:
        kills.append("30D realized volatility doubles above EWMA baseline or factor z flips sign.")
    return kills[:4]


def compute_universe_alphas(
    rows: list[dict[str, Any]],
    *,
    ic_overrides: dict[str, float] | None = None,
    eff_ic_override: float | None = None,
    shrinkage: float = 0.35,
) -> dict[str, AlphaProfile]:
    """
    Compute cross-sectional orthogonalized alpha scores, XVARY 4-pillar ratings,
    5-vector triangulation scores, and kill criteria partitioned cleanly by market (`US`/`IN`).
    """
    if not rows:
        return {}
    ic_map = {**IC_PRIOR, **(ic_overrides or {})}
    profiles: dict[str, AlphaProfile] = {}

    # Partition by market so US & IN securities are compared cross-sectionally against domestic peers
    buckets: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        mkt = str(r.get("market") or "US")
        buckets.setdefault(mkt, []).append(r)

    for group in buckets.values():
        n = len(group)
        raw_feats = [_raw_factor_extractors(r) for r in group]
        z_mat = np.zeros((n, len(FACTOR_ORDER)), dtype=float)
        for j, fname in enumerate(FACTOR_ORDER):
            z_mat[:, j] = _winsorized_z([rf[fname] for rf in raw_feats])

        orth_mat = _orthogonalize_matrix(z_mat) if n >= 6 else z_mat

        # Shrinkage IC-covariance weights: w ∝ (lam * Sigma + (1 - lam) * I)^{-1} * IC
        ic_vec = np.array([ic_map[f] for f in FACTOR_ORDER], dtype=float)
        if n >= 8:
            cov = np.cov(orth_mat, rowvar=False)
            if cov.ndim == 2:
                reg = shrinkage * cov + (1.0 - shrinkage) * np.eye(len(FACTOR_ORDER))
                try:
                    w_raw = np.linalg.solve(reg, ic_vec)
                except np.linalg.LinAlgError:
                    w_raw = ic_vec
            else:
                w_raw = ic_vec
        else:
            w_raw = ic_vec

        w_norm = w_raw / max(float(np.sum(np.abs(w_raw))), 1e-6)
        composite = orth_mat @ w_norm
        # Re-normalize composite to cross-sectional z-score (~mean 0, std 1)
        c_sd = float(np.std(composite))
        if c_sd > 1e-6:
            composite_z = np.clip((composite - float(np.mean(composite))) / c_sd, -3.0, 3.0)
        else:
            composite_z = composite

        for idx, row in enumerate(group):
            sym = str(row["symbol"])
            alpha_z = round(float(composite_z[idx]), 3)
            fz = {FACTOR_ORDER[j]: round(float(z_mat[idx, j]), 2) for j in range(len(FACTOR_ORDER))}

            # Expected 5-day idiosyncratic alpha return (Grinold & Kahn: IC * sigma_5d * z)
            # Uses verified offline IC estimate when supplied; conservative 0.052 default (avoids 3.6x inflation).
            ewma_ann = float(row.get("ewma_vol_ann_pct") or row.get("annualized_vol_pct") or 22.0)
            sigma_5d = ewma_ann * math.sqrt(5.0 / 252.0)
            eff_ic = max(0.015, min(0.12, float(eff_ic_override))) if eff_ic_override is not None else 0.052
            exp_ret_5d = round(max(-6.0, min(6.0, eff_ic * sigma_5d * alpha_z)), 2)

            # 5-Vector Triangulation (XVARY): Accounting, Valuation/Mkt-Implied, PEAD/Ops, Trend, Macro
            v_acct = 0.6 * fz["quality_novy_marx"] + 0.4 * fz["accrual_quality"]
            v_val = fz["value_yield"]
            v_ops = fz["pead_drift"]
            v_trend = fz["mom_12_1"]
            ev_imp = float(row.get("event_impact_p50_pct") or 0.0)
            v_macro = max(-2.5, min(2.5, ev_imp / 2.5))

            vectors = {
                "accounting": v_acct,
                "valuation": v_val,
                "operations_pead": v_ops,
                "price_trend": v_trend,
                "macro_geo": v_macro,
            }
            def _sgn(val: float) -> int:
                return 1 if val >= 0.25 else (-1 if val <= -0.25 else 0)

            signs = {k: _sgn(v) for k, v in vectors.items()}
            active = [s for s in signs.values() if s != 0]
            if len(active) >= 2:
                dominant_dir = 1 if sum(active) >= 0 else -1
                agree = sum(1 for s in active if s == dominant_dir) / len(active)
                triang = round(max(0.25, min(1.0, agree)), 2)
            else:
                triang = 0.50

            # XVARY 4-Pillar Scorecard (0..100)
            p_mom = _to_0_100(0.55 * fz["mom_12_1"] + 0.45 * fz["pead_drift"])
            p_stab = _to_0_100(fz["low_vol_stability"])
            p_health = _to_0_100(0.60 * fz["quality_novy_marx"] + 0.40 * fz["accrual_quality"])
            p_upside = _to_0_100(0.55 * fz["value_yield"] + 0.45 * v_macro)
            pillars = {
                "momentum": p_mom,
                "stability": p_stab,
                "financial_health": p_health,
                "upside": p_upside,
            }

            # Deterministic Variant Perception & Adversarial Counter-Case (exclude non-applicable factors)
            mkt_val = str(row.get("market") or "US")
            applicable = {
                k: v for k, v in fz.items()
                if not (k == "india_delivery" and mkt_val != "IN")
            }
            top_pos = max(applicable.items(), key=lambda kv: kv[1])
            top_neg = min(applicable.items(), key=lambda kv: kv[1])
            factor_labels = {
                "quality_novy_marx": "profitability", "accrual_quality": "cash conversion",
                "mom_12_1": "12-month momentum excluding the latest month",
                "pead_drift": "earnings drift", "value_yield": "value yield",
                "low_vol_stability": "price stability", "india_delivery": "delivery volume",
            }
            strongest = factor_labels.get(top_pos[0], top_pos[0].replace("_", " "))
            weakest = factor_labels.get(top_neg[0], top_neg[0].replace("_", " "))
            if alpha_z >= 0.4:
                variant = f"{strongest.capitalize()} leads the positive factor score ({top_pos[1]:+.2f}σ)."
                adversarial = f"The weakest factor is {weakest} ({top_neg[1]:+.2f}σ)."
                if (row.get("accrual_ratio_pct") or 0) > 6:
                    adversarial += f" Accruals of {row['accrual_ratio_pct']:+.1f}% suggest weak cash conversion."
            elif alpha_z <= -0.4:
                variant = f"{weakest.capitalize()} weighs on the factor score ({top_neg[1]:+.2f}σ)."
                adversarial = f"{strongest.capitalize()} ({top_pos[1]:+.2f}σ) could support a rebound."
            elif top_pos[1] == top_neg[1]:
                variant = "The available factors give no directional edge."
                adversarial = "Review again when new observations are available."
            else:
                variant = f"The overall factor score is close to neutral ({alpha_z:+.2f}σ)."
                adversarial = f"Compare {strongest} ({top_pos[1]:+.2f}σ) with {weakest} ({top_neg[1]:+.2f}σ)."
            if len(active) < 2:
                variant += " Too few active factors to measure agreement."

            profiles[sym] = AlphaProfile(
                symbol=sym,
                alpha_zscore=alpha_z,
                expected_factor_ret_5d_pct=exp_ret_5d,
                triangulation_score=triang,
                xvary_pillars=pillars,
                vector_signs=signs,
                variant_perception=variant,
                adversarial_case=adversarial,
                kill_criteria=_build_kill_criteria(row, alpha_z, v_macro),
                factor_z=fz,
            )
    return profiles
