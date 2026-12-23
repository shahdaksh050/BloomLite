"""
3-State Gaussian Hidden Markov Regime Filter (Hamilton-Style Soft Posteriors).

Eliminates discontinuous VIX threshold cliffs (`17`, `26`) by outputting smooth
Bayesian state posteriors `[P(CALM), P(ELEVATED), P(CRISIS)]` using a numerically
stable log-sum-exp Markov transition update over standardized macro stress features:
- US VIX (`^VIX`)
- India VIX (`^INDIAVIX`)
- Middle East geopolitical event intensity (`me_score`)
- Realized benchmark volatility (optional)
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from app.schemas.truth import RegimeCode

STATES: tuple[RegimeCode, RegimeCode, RegimeCode] = ("CALM", "ELEVATED", "CRISIS")

# Sticky institutional transition matrix (daily persistence typical of vol regimes)
_TRANSITION = np.array(
    [
        [0.92, 0.07, 0.01],  # CALM -> CALM/ELEVATED/CRISIS
        [0.10, 0.82, 0.08],  # ELEVATED -> ...
        [0.02, 0.16, 0.82],  # CRISIS -> ...
    ],
    dtype=float,
)

# Emission Gaussian parameters (mean, std) per feature per state
# Features: [vix_us, vix_in, me_risk_score]
_MEANS = np.array(
    [
        [13.5, 12.5, 36.0],  # CALM
        [20.5, 17.5, 60.0],  # ELEVATED
        [32.0, 26.0, 84.0],  # CRISIS
    ],
    dtype=float,
)
_STDS = np.array(
    [
        [3.2, 2.8, 12.0],
        [4.5, 3.8, 12.0],
        [8.0, 6.5, 12.0],
    ],
    dtype=float,
)


@dataclass(frozen=True)
class RegimePosteriors:
    dominant: RegimeCode
    probs: dict[RegimeCode, float]
    stress_score: float  # 0..100 continuous composite
    regime_damp: float   # smooth conviction multiplier in [0.76, 1.00]
    vol_target_pct: float  # portfolio annualized vol target adjusted for state

    def to_dict(self) -> dict:
        return {
            "dominant": self.dominant,
            "probs": self.probs,
            "stress_score": self.stress_score,
            "regime_damp": self.regime_damp,
            "vol_target_pct": self.vol_target_pct,
        }


def _log_gaussian(x: float, mu: float, sigma: float) -> float:
    z = (x - mu) / max(sigma, 1e-4)
    return -0.5 * z * z - math.log(max(sigma, 1e-4))


def compute_regime_posteriors(
    *,
    vix_us: float = 17.0,
    vix_in: float = 14.5,
    me_risk_score: float = 55.0,
    prev_probs: dict[RegimeCode, float] | None = None,
) -> RegimePosteriors:
    """
    One-step Hamilton/HMM forward Bayesian update:
        prior = prev @ T
        post_k ∝ prior_k * prod_j N(obs_j | mu_{k,j}, sigma_{k,j})
    """
    if prev_probs:
        p0 = np.array([max(1e-4, float(prev_probs.get(s, 1 / 3))) for s in STATES], dtype=float)
        p0 /= p0.sum()
        prior = p0 @ _TRANSITION
    else:
        prior = np.array([0.30, 0.50, 0.20], dtype=float)

    obs = [
        float(vix_us) if math.isfinite(vix_us) and vix_us > 0 else 17.0,
        float(vix_in) if math.isfinite(vix_in) and vix_in > 0 else 14.5,
        float(me_risk_score) if math.isfinite(me_risk_score) else 55.0,
    ]

    log_post = np.zeros(3, dtype=float)
    for k in range(3):
        ll = sum(_log_gaussian(obs[j], float(_MEANS[k, j]), float(_STDS[k, j])) for j in range(3))
        log_post[k] = math.log(max(float(prior[k]), 1e-9)) + ll

    # Numerically stable log-sum-exp normalization
    m = float(np.max(log_post))
    weights = np.exp(log_post - m)
    post = weights / weights.sum()

    prob_map: dict[RegimeCode, float] = {
        STATES[i]: round(float(post[i]), 4) for i in range(3)
    }
    dom_idx = int(np.argmax(post))
    dominant = STATES[dom_idx]

    # Smooth continuous risk damping (no jump cliff at VIX=26!)
    regime_damp = round(float(post[0] * 1.00 + post[1] * 0.90 + post[2] * 0.76), 3)
    stress_score = round(float(post[0] * 25.0 + post[1] * 58.0 + post[2] * 92.0), 1)
    # Institutional vol-target adapts smoothly: 16% calm -> 12% elevated -> 8% crisis
    vol_target = round(float(post[0] * 16.0 + post[1] * 12.0 + post[2] * 8.0), 1)

    return RegimePosteriors(
        dominant=dominant,
        probs=prob_map,
        stress_score=stress_score,
        regime_damp=regime_damp,
        vol_target_pct=vol_target,
    )
