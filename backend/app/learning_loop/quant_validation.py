"""
Phase 4 Quantitative Validation & Adaptive Uncertainty Suite.

Implements four institutional anti-overfit & calibration primitives:
1. Gibbs & Candes (2021) Asymmetric Adaptive Conformal Inference (ASACI)
   Separate lower/upper online miscoverage updates to widen crash tails without bloating upside.
2. Lopez de Prado (2018) Triple-Barrier Outcome Labeling (+1 PT hit first, -1 SL hit first, 0 expiry).
3. Combinatorially Purged Cross-Validation (CPCV) split generator with purging & embargo.
4. Bailey & Lopez de Prado (2014) Deflated Sharpe Ratio (DSR) correcting for skew, kurtosis & multiple trials.
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass

import numpy as np
from scipy.stats import kurtosis, norm, skew


@dataclass(frozen=True)
class ASACIState:
    alpha_lo: float
    alpha_hi: float
    samples: int
    lo_miss_rate: float
    hi_miss_rate: float
    status: str


def run_asaci_update_sequence(
    realized_returns: list[float],
    q_lows: list[float],
    q_highs: list[float],
    *,
    target_tail: float = 0.10,
    gamma: float = 0.05,
) -> ASACIState:
    """
    Replay online ASACI updates strictly in chronological order:
        alpha_{t+1}^{(lo)} = clip(alpha_t^{(lo)} + gamma * (target - I[y_t < q_lo]), 0.01, 0.35)
        alpha_{t+1}^{(hi)} = clip(alpha_t^{(hi)} + gamma * (target - I[y_t > q_hi]), 0.01, 0.35)
    """
    n = min(len(realized_returns), len(q_lows), len(q_highs))
    if n == 0:
        return ASACIState(target_tail, target_tail, 0, 0.0, 0.0, "COLLECTING_DATA")

    alpha_lo = target_tail
    alpha_hi = target_tail
    lo_misses = 0
    hi_misses = 0
    for y, ql, qh in zip(realized_returns[:n], q_lows[:n], q_highs[:n], strict=True):
        err_lo = 1.0 if y < ql else 0.0
        err_hi = 1.0 if y > qh else 0.0
        lo_misses += int(err_lo)
        hi_misses += int(err_hi)
        alpha_lo = max(0.01, min(0.35, alpha_lo + gamma * (target_tail - err_lo)))
        alpha_hi = max(0.01, min(0.35, alpha_hi + gamma * (target_tail - err_hi)))

    lo_rate = round(lo_misses / n, 4)
    hi_rate = round(hi_misses / n, 4)
    if n < 30:
        status = "COLLECTING_DATA"
    elif 0.05 <= lo_rate <= 0.16 and 0.05 <= hi_rate <= 0.16:
        status = "CALIBRATED"
    else:
        status = "RECALIBRATING"
    return ASACIState(round(alpha_lo, 4), round(alpha_hi, 4), n, lo_rate, hi_rate, status)


def label_triple_barrier(
    price_path: list[float],
    *,
    entry_price: float,
    profit_take_pct: float,
    stop_loss_pct: float,
    direction: int = 1,
) -> int:
    """
    Label a realized price path according to which barrier is touched FIRST:
    +1 = profit-take hit first
    -1 = stop-loss hit first
     0 = vertical time barrier expired without touching either horizontal barrier
    """
    if not price_path or entry_price <= 0 or profit_take_pct <= 0 or stop_loss_pct <= 0:
        return 0
    sgn = 1.0 if direction >= 0 else -1.0
    for px in price_path:
        if not math.isfinite(px) or px <= 0:
            continue
        ret_pct = sgn * ((px - entry_price) / entry_price * 100.0)
        if ret_pct >= profit_take_pct:
            return 1
        if ret_pct <= -stop_loss_pct:
            return -1
    return 0


def purged_embargo_splits(
    event_spans: list[tuple[int, int]],
    *,
    n_groups: int = 6,
    n_test_groups: int = 2,
    embargo_bars: int = 5,
) -> list[tuple[list[int], list[int]]]:
    """
    Combinatorially Purged Cross-Validation (CPCV) split generator.
    Given event index spans `(start_bar, end_bar)` sorted chronologically, generates
    every C(n_groups, n_test_groups) train/test pair while:
    - Purging any training sample whose label span overlaps any test sample span
    - Embargoing training samples starting within `embargo_bars` after any test span ends
    """
    n = len(event_spans)
    if n < n_groups or n_test_groups < 1 or n_test_groups >= n_groups:
        return []
    groups = [list(arr) for arr in np.array_split(np.arange(n), n_groups)]
    splits: list[tuple[list[int], list[int]]] = []

    for combo in itertools.combinations(range(n_groups), n_test_groups):
        test_idx = sorted(i for g in combo for i in groups[g])
        test_set = set(test_idx)
        test_windows = [event_spans[i] for i in test_idx]

        train_idx: list[int] = []
        for i in range(n):
            if i in test_set:
                continue
            s_i, e_i = event_spans[i]
            leak = False
            for t_s, t_e in test_windows:
                # Overlap check (purge) OR immediate post-test window (embargo)
                if (s_i <= t_e and e_i >= t_s) or (t_e < s_i <= t_e + embargo_bars):
                    leak = True
                    break
            if not leak:
                train_idx.append(i)
        splits.append((train_idx, test_idx))
    return splits


def compute_deflated_sharpe_ratio(
    returns: list[float],
    *,
    n_trials: int = 1,
    annualization_factor: float = 252.0 / 5.0,
) -> float:
    """
    Bailey & Lopez de Prado (2014) Deflated Sharpe Ratio:
    Probability in [0, 1] that the strategy's true Sharpe Ratio exceeds 0 after
    adjusting for sample length, skewness, excess kurtosis, and multiple-testing trials.
    """
    arr = np.array([float(r) for r in returns if math.isfinite(float(r))], dtype=float)
    t_len = len(arr)
    if t_len < 10:
        return 0.0
    sd = float(np.std(arr, ddof=1))
    if sd <= 1e-10:
        return 0.0

    # Per-period Sharpe (scale-invariant in z-stat)
    sr_hat = float(np.mean(arr)) / sd
    g3 = float(skew(arr, bias=False)) if t_len >= 3 else 0.0
    g4 = float(kurtosis(arr, fisher=False, bias=False)) if t_len >= 4 else 3.0
    if not math.isfinite(g3):
        g3 = 0.0
    if not math.isfinite(g4) or g4 < 1.0:
        g4 = 3.0

    # Expected maximum Sharpe across M independent trials under null SR=0
    m = max(1, int(n_trials))
    if m <= 1:
        sr_star = 0.0
    else:
        euler = 0.5772156649
        std_null = 1.0 / math.sqrt(max(t_len - 1, 1))
        sr_star = std_null * (
            (1.0 - euler) * float(norm.ppf(1.0 - 1.0 / m))
            + euler * float(norm.ppf(1.0 - 1.0 / (m * math.e)))
        )

    denom_sq = 1.0 - g3 * sr_hat + ((g4 - 1.0) / 4.0) * (sr_hat * sr_hat)
    if denom_sq <= 1e-8 or not math.isfinite(denom_sq):
        return 0.0
    z = (sr_hat - sr_star) * math.sqrt(t_len - 1) / math.sqrt(denom_sq)
    _ = annualization_factor  # kept in signature for caller documentation parity
    return round(max(0.0, min(1.0, float(norm.cdf(z)))), 4)
