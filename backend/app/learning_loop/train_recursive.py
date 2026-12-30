"""
Recursive Self-Improvement Offline Training Script (Point-in-Time, Purged Walk-Forward + CPCV).

Trains BloomLite's multi-factor alpha weights & asymmetric conformal interval scales strictly
on historical daily OHLCV data without touching the live immutable `prediction_ledger` or
`raw_artifacts` tables.

Hard Invariants Enforced:
1. Strict Point-in-Time Features: At rebalance bar `t`, features read ONLY `bars[:t+1]`.
   Cached snapshots (e.g., Yahoo `.info`, today's news) are NEVER leaked into past dates.
2. Purged & Embargoed Evaluation: Out-of-sample windows strictly exclude overlapping labels
   and add an embargo buffer so forward returns cannot leak backward.
3. Fail-Closed Champion-vs-Challenger Gate: A candidate round is accepted ONLY if it achieves:
   - Lower mean OOS pinball loss than the incumbent
   - Paired bootstrap p < 0.05
   - Empirical 80% interval coverage in [0.72, 0.88]
   - Deflated Sharpe Ratio (DSR) reported against cumulative trial count `M`
4. Ledger Isolation: Writes strictly to an atomic SHA-256 checksummed JSON artifact under
   `backend/data/models/challenger_trained.json` (gitignored).

Usage:
    Set-Location "d:\\BloomLite\\backend"
    uv run python -m app.learning_loop.train_recursive --period 3y --horizon 5 --rounds 3
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from scipy.stats import spearmanr

from app.adapters.earnings_adapter import compute_pit_sue_at_date, fetch_earnings_history_batch
from app.adapters.edgar_xbrl import fetch_edgar_companyfacts_raw_batch, parse_companyfacts_factors
from app.adapters.yahoo import yahoo_session
from app.impact_engine.knowledge_graph import UNIVERSE
from app.learning_loop.engine import evaluate_champion_challenger_gate, pinball_loss
from app.learning_loop.quant_validation import (
    compute_deflated_sharpe_ratio,
    label_triple_barrier,
    purged_embargo_splits,
    run_asaci_update_sequence,
)
from app.signal_engine.alpha_combiner import _orthogonalize_matrix
from app.signal_engine.recommender import ROUND_TRIP_COST_BPS

TRAIN_FACTORS: tuple[str, ...] = (
    "mom_12_1",
    "mom_6_1",
    "rev_1m",
    "low_vol_stability",
    "trend_ema_ratio",
    "zscore_20_rev",
    "frac_diff_z",
    "oil_beta_emp",
)

BASELINE_WEIGHTS: dict[str, float] = {
    "mom_12_1": 0.24,
    "mom_6_1": 0.14,
    "rev_1m": 0.10,
    "low_vol_stability": 0.14,
    "trend_ema_ratio": 0.14,
    "zscore_20_rev": 0.08,
    "frac_diff_z": 0.08,
    "oil_beta_emp": 0.08,
}

PIT_EXTRA_FACTORS: tuple[str, ...] = (
    "novy_marx_gp_a",
    "accrual_quality",
    "cma_asset_growth",
    "piotroski_xbrl",
    "pead_sue_pit",
    "oil_shock_interact",
)

PIT_BASELINE_WEIGHTS: dict[str, float] = {
    **BASELINE_WEIGHTS,
    "novy_marx_gp_a": 0.12,
    "accrual_quality": 0.08,
    "cma_asset_growth": 0.06,
    "piotroski_xbrl": 0.08,
    "pead_sue_pit": 0.10,
    "oil_shock_interact": 0.06,
}

SWING_FACTORS: tuple[str, ...] = (
    "rev_5d",
    "rev_21d",
    "mom_12_1",
    "breakout_pos_20d",
    "vol_ratio_signed",
    "low_vol_stability",
    "frac_diff_z",
    "oil_beta_emp",
)

SWING_BASELINE_WEIGHTS: dict[str, float] = {
    "rev_5d": 0.16,
    "rev_21d": 0.14,
    "mom_12_1": 0.16,
    "breakout_pos_20d": 0.14,
    "vol_ratio_signed": 0.12,
    "low_vol_stability": 0.10,
    "frac_diff_z": 0.10,
    "oil_beta_emp": 0.08,
}

# Annualized short-borrow fee assumption for US equities (conservative liquid large-cap)
US_SHORT_BORROW_ANN_BPS = 50.0

DEFAULT_ARTIFACT_PATH = Path(__file__).resolve().parents[2] / "data" / "models" / "challenger_trained.json"


def artifact_path(horizon: int, *, synthetic: bool = False, pit: bool = False, feature_set: str = "ohlcv_8f") -> Path:
    suffix = "" if horizon == 5 else f"_{horizon}d"
    if feature_set == "swing_8f":
        suffix += "_swing"
    if pit:
        suffix += "_pit"
    if synthetic:
        suffix += "_synthetic"
    return DEFAULT_ARTIFACT_PATH.with_stem(DEFAULT_ARTIFACT_PATH.stem + suffix)



@dataclass(frozen=True)
class RebalanceSample:
    rebalance_idx: int
    as_of_date: str
    symbols: list[str]
    markets: list[str]
    feature_matrix: np.ndarray  # shape: (n_assets, n_factors) — Z-scored & orthogonalized (per market when enabled)
    forward_returns_pct: np.ndarray  # target return over (t, t+H] (beta/market-neutral residual when target_mode='residual')
    ewma_vol_5d_pct: np.ndarray  # volatility forecast made at t (for base p10/p90 band width)
    entry_prices: np.ndarray  # exact observed close price at rebalance bar t
    price_paths: list[list[float]]  # bars (t+1..t+H] strictly for triple-barrier labeling
    raw_forward_returns_pct: np.ndarray | None = None  # actual tradable return over (t, t+H] for execution P&L


@dataclass(frozen=True)
class RoundMetrics:
    round_num: int
    status: str
    accepted: bool
    oos_samples: int
    mean_ic: float
    ic_ir: float
    champion_pinball: float
    challenger_pinball: float
    pinball_improvement: float
    bootstrap_p_value: float
    coverage_80_pct: float
    asaci_alpha_lo: float
    asaci_alpha_hi: float
    net_sharpe: float
    win_rate_pct: float
    triple_barrier_hit_rate_pct: float
    deflated_sharpe_prob: float
    cpcv_mean_ic: float
    cpcv_positive_ratio: float
    scale_lo: float
    scale_hi: float
    weights: dict[str, float]


def _winsorized_z_col(vals: np.ndarray) -> np.ndarray:
    out = np.zeros_like(vals, dtype=float)
    mask = np.isfinite(vals)
    valid = vals[mask]
    if len(valid) < 4:
        return out
    med = float(np.median(valid))
    mad = float(np.median(np.abs(valid - med)))
    scale = 1.4826 * mad if mad > 1e-8 else float(np.std(valid))
    if scale <= 1e-8 or not math.isfinite(scale):
        return out
    clipped = np.clip(valid, med - 3.0 * scale, med + 3.0 * scale)
    mu = float(np.mean(clipped))
    sd = float(np.std(clipped))
    if sd <= 1e-8 or not math.isfinite(sd):
        return out
    out[mask] = np.clip((vals[mask] - mu) / sd, -3.0, 3.0)
    return out


def _ewma_vol_ann_from_slice(close: np.ndarray, lam: float = 0.94) -> float:
    tail = close[-min(65, len(close)) :]
    if len(tail) < 10:
        return 22.0
    ratios = tail[1:] / np.maximum(tail[:-1], 1e-6)
    lr = np.log(np.maximum(ratios, 1e-6))
    r2 = lr * lr
    var = float(np.mean(r2[: min(10, len(r2))]))
    for v in r2:
        var = lam * var + (1.0 - lam) * float(v)
    return max(5.0, min(120.0, math.sqrt(max(var, 0.0) * 252.0) * 100.0))


def _frac_diff_z_from_slice(close: np.ndarray, d: float = 0.4, max_w: int = 35) -> float:
    n = len(close)
    if n < 30:
        return 0.0
    log_c = np.log(np.maximum(close[-min(110, n) :], 1e-6))
    w = [1.0]
    for k in range(1, min(max_w, len(log_c) - 10)):
        wk = -w[-1] * (d - k + 1.0) / k
        if abs(wk) < 1e-3:
            break
        w.append(wk)
    weights = np.array(w, dtype=float)
    fd = np.convolve(log_c, weights, mode="valid")
    if len(fd) < 6:
        return 0.0
    win = fd[-min(60, len(fd)) :]
    sd = float(np.std(win))
    if sd <= 1e-8 or not math.isfinite(sd):
        return 0.0
    return max(-4.0, min(4.0, float((fd[-1] - np.mean(win)) / sd)))


def compute_pit_features_at_bar(
    close_arr: np.ndarray,
    t: int,
    *,
    oil_ret_arr: np.ndarray | None = None,
) -> tuple[list[float], float]:
    """
    Strictly point-in-time feature vector for a single asset at bar index `t`.
    Reads ONLY `close_arr[:t+1]` and `oil_ret_arr[:t+1]`. Returns (features, ewma_vol_ann_pct).
    """
    hist = close_arr[: t + 1]
    n = len(hist)
    last = float(hist[-1])

    def _ret(start_off: int, end_off: int) -> float:
        if n <= start_off or end_off >= start_off:
            return float("nan")
        p0 = float(hist[-1 - start_off])
        p1 = float(hist[-1 - end_off])
        return ((p1 / p0) - 1.0) * 100.0 if (p0 > 0 and p1 > 0) else float("nan")

    mom_12_1 = _ret(252, 21) if n >= 253 else float("nan")
    mom_6_1 = _ret(126, 21) if n >= 127 else float("nan")
    rev_1m = -_ret(21, 0) if n >= 22 else float("nan")

    ewma_vol = _ewma_vol_ann_from_slice(hist)
    low_vol_stab = -ewma_vol

    s_hist = pd.Series(hist[-min(120, n) :], dtype=float)
    ema20 = float(s_hist.ewm(span=20, adjust=False).mean().iloc[-1])
    ema50 = float(s_hist.ewm(span=50, adjust=False).mean().iloc[-1])
    trend_ema = ((ema20 - ema50) / max(ema50, 1e-6)) * 100.0

    sma20_slice = hist[-min(20, n) :]
    sd20 = float(np.std(sma20_slice))
    z20_rev = -float((last - np.mean(sma20_slice)) / sd20) if sd20 > 1e-8 else 0.0

    fd_z = _frac_diff_z_from_slice(hist, d=0.4)

    oil_beta = 0.0
    if oil_ret_arr is not None and n >= 40:
        a_slice = hist[-64:]
        o_slice = oil_ret_arr[max(0, t - 62) : t + 1]
        if len(a_slice) >= 31 and len(o_slice) == len(a_slice) - 1:
            ar = (a_slice[1:] / np.maximum(a_slice[:-1], 1e-6)) - 1.0
            mask = np.isfinite(ar) & np.isfinite(o_slice)
            if int(mask.sum()) >= 25:
                vx = float(np.var(o_slice[mask]))
                if vx > 1e-10:
                    cov = float(np.cov(o_slice[mask], ar[mask], ddof=0)[0, 1])
                    n_ok = int(mask.sum())
                    lam = n_ok / (n_ok + 60.0)
                    oil_beta = max(-2.0, min(2.0, lam * (cov / vx)))

    feats = [mom_12_1, mom_6_1, rev_1m, low_vol_stab, trend_ema, z20_rev, fd_z, oil_beta]
    return feats, ewma_vol


def compute_pit_swing_features_at_bar(
    close_arr: np.ndarray,
    t: int,
    *,
    oil_ret_arr: np.ndarray | None = None,
    vol_arr: np.ndarray | None = None,
) -> tuple[list[float], float]:
    """
    Strictly point-in-time higher-velocity swing feature vector (5d-15d focus).
    Reads ONLY `close_arr[:t+1]`, `vol_arr[:t+1]`, and `oil_ret_arr[:t+1]`.
    """
    hist = close_arr[: t + 1]
    n = len(hist)
    last = float(hist[-1])

    def _ret(start_off: int, end_off: int) -> float:
        if n <= start_off or end_off >= start_off:
            return float("nan")
        p0 = float(hist[-1 - start_off])
        p1 = float(hist[-1 - end_off])
        return ((p1 / p0) - 1.0) * 100.0 if (p0 > 0 and p1 > 0) else float("nan")

    rev_5d = -_ret(5, 0) if n >= 6 else float("nan")
    rev_21d = -_ret(21, 0) if n >= 22 else float("nan")
    mom_12_1 = _ret(252, 21) if n >= 253 else float("nan")

    win20 = hist[-min(20, n) :]
    hi20 = float(np.nanmax(win20))
    lo20 = float(np.nanmin(win20))
    rng20 = hi20 - lo20
    breakout_pos = ((last - lo20) / rng20 - 0.5) * 2.0 if rng20 > 1e-8 else 0.0

    vol_ratio_signed = 0.0
    if vol_arr is not None and t >= 20:
        v5 = vol_arr[max(0, t - 4) : t + 1]
        v20 = vol_arr[max(0, t - 19) : t + 1]
        v5_ok = v5[np.isfinite(v5) & (v5 > 0)]
        v20_ok = v20[np.isfinite(v20) & (v20 > 0)]
        r5 = _ret(5, 0)
        if len(v5_ok) >= 3 and len(v20_ok) >= 10 and math.isfinite(r5):
            rvol = float(np.mean(v5_ok)) / max(float(np.mean(v20_ok)), 1e-6)
            sgn = 1.0 if r5 > 0 else (-1.0 if r5 < 0 else 0.0)
            vol_ratio_signed = max(-3.0, min(3.0, (rvol - 1.0) * sgn))

    ewma_vol = _ewma_vol_ann_from_slice(hist)
    low_vol_stab = -ewma_vol
    fd_z = _frac_diff_z_from_slice(hist, d=0.4)

    oil_beta = 0.0
    if oil_ret_arr is not None and n >= 40:
        a_slice = hist[-64:]
        o_slice = oil_ret_arr[max(0, t - 62) : t + 1]
        if len(a_slice) >= 31 and len(o_slice) == len(a_slice) - 1:
            ar = (a_slice[1:] / np.maximum(a_slice[:-1], 1e-6)) - 1.0
            mask = np.isfinite(ar) & np.isfinite(o_slice)
            if int(mask.sum()) >= 25:
                vx = float(np.var(o_slice[mask]))
                if vx > 1e-10:
                    cov = float(np.cov(o_slice[mask], ar[mask], ddof=0)[0, 1])
                    n_ok = int(mask.sum())
                    lam = n_ok / (n_ok + 60.0)
                    oil_beta = max(-2.0, min(2.0, lam * (cov / vx)))

    feats = [rev_5d, rev_21d, mom_12_1, breakout_pos, vol_ratio_signed, low_vol_stab, fd_z, oil_beta]
    return feats, ewma_vol


def _estimate_pit_market_beta(close_col: np.ndarray, bench_ret_arr: np.ndarray | None, t: int) -> float:
    """Strictly causal shrunk market beta at bar `t` (uses only returns up to bar `t`)."""
    if bench_ret_arr is None or t < 40:
        return 1.0
    a_slice = close_col[max(0, t - 126) : t + 1]
    b_slice = bench_ret_arr[max(0, t - len(a_slice) + 2) : t + 1]
    if len(a_slice) < 31 or len(b_slice) != len(a_slice) - 1:
        return 1.0
    ar = (a_slice[1:] / np.maximum(a_slice[:-1], 1e-6)) - 1.0
    mask = np.isfinite(ar) & np.isfinite(b_slice)
    n_ok = int(mask.sum())
    if n_ok < 25:
        return 1.0
    vx = float(np.var(b_slice[mask]))
    if vx <= 1e-10:
        return 1.0
    cov = float(np.cov(b_slice[mask], ar[mask], ddof=0)[0, 1])
    beta_ols = cov / vx
    lam = n_ok / (n_ok + 60.0)
    return max(-0.5, min(2.5, lam * beta_ols + (1.0 - lam) * 1.0))


def _compute_oil_20d_zscore(oil_ret_arr: np.ndarray | None, t: int) -> float:
    """Strictly causal 20D Brent oil shock z-score using only `oil_ret_arr[:t+1]`."""
    if oil_ret_arr is None or t < 25:
        return 0.0
    win60 = oil_ret_arr[max(0, t - 59) : t + 1]
    win20 = oil_ret_arr[max(0, t - 19) : t + 1]
    m60 = win60[np.isfinite(win60)]
    m20 = win20[np.isfinite(win20)]
    if len(m60) < 20 or len(m20) < 10:
        return 0.0
    sd = float(np.std(m60))
    if sd <= 1e-8 or not math.isfinite(sd):
        return 0.0
    cum20 = float(np.sum(m20))
    return max(-4.0, min(4.0, cum20 / (sd * math.sqrt(len(m20)))))


def _extract_pit_extra_features(
    *,
    symbol: str,
    as_of_date: Any,
    oil_beta: float,
    oil_20d_z: float,
    xbrl_payload: dict[str, Any] | None,
    earnings_hist: list[tuple[str, float, float]] | None,
) -> list[float]:
    """Compute strictly point-in-time fundamental, PEAD/SUE, and oil-shock interaction features."""
    nan = float("nan")
    gp_a = accrual_q = cma_q = pio_q = nan
    if xbrl_payload is not None:
        ref_d = pd.Timestamp(as_of_date).date()
        xf = parse_companyfacts_factors(xbrl_payload, symbol=symbol, as_of_date=ref_d)
        if xf.get("has_xbrl"):
            if xf.get("novy_marx_gross_prof_pct") is not None:
                gp_a = float(xf["novy_marx_gross_prof_pct"])
            if xf.get("accrual_ratio_pct") is not None:
                accrual_q = -float(xf["accrual_ratio_pct"])
            if xf.get("asset_growth_yoy_pct") is not None:
                cma_q = -float(xf["asset_growth_yoy_pct"])
            score = xf.get("piotroski_xbrl_score")
            checks = xf.get("piotroski_xbrl_checks") or 0
            if score is not None and checks >= 4:
                pio_q = float(score) / float(checks)
    pead_sue = compute_pit_sue_at_date(earnings_hist, as_of_date) if earnings_hist else nan
    oil_interact = max(-4.0, min(4.0, oil_beta * oil_20d_z))
    return [gp_a, accrual_q, cma_q, pio_q, pead_sue, oil_interact]


def build_pit_panel(
    close_panel: pd.DataFrame,
    *,
    horizon: int = 5,
    step: int | None = None,
    min_warmup: int = 253,
    oil_series: pd.Series | None = None,
    volume_panel: pd.DataFrame | None = None,
    benchmark_map: dict[str, pd.Series] | None = None,
    xbrl_payloads: dict[str, dict[str, Any]] | None = None,
    earnings_history: dict[str, list[tuple[str, float, float]]] | None = None,
    include_pit_fundamentals: bool = False,
    feature_set: str = "ohlcv_8f",
    target_mode: str = "residual",
    market_partition: bool = True,
) -> list[RebalanceSample]:
    """
    Construct non-overlapping point-in-time cross-sectional rebalance samples from a
    DataFrame of aligned daily Close prices (index = dates, columns = symbols).
    - `market_partition=True` z-scores and orthogonalizes US & IN separately (matches live combiner).
    - `target_mode='residual'` removes PIT market beta * benchmark return (or within-market mean
      when benchmark series are absent) so alpha models cannot win purely on bull-market beta drift.
    """
    if close_panel.empty or horizon < 1:
        return []
    use_pit = bool(include_pit_fundamentals or xbrl_payloads or earnings_history)
    df = close_panel.sort_index().replace([np.inf, -np.inf], np.nan).ffill()
    dates = df.index
    syms = [str(c) for c in df.columns if not str(c).startswith("^") and not str(c).endswith(("=F", "=X"))]
    if len(syms) < 6:
        return []

    oil_ret_arr: np.ndarray | None = None
    if oil_series is not None and not oil_series.empty:
        aligned_oil = oil_series.reindex(dates).ffill()
        oil_ret_arr = aligned_oil.pct_change().to_numpy(dtype=float)

    vol_mat: np.ndarray | None = None
    if volume_panel is not None and not volume_panel.empty:
        vp = volume_panel.reindex(index=dates, columns=syms).replace([np.inf, -np.inf], np.nan)
        vol_mat = vp.to_numpy(dtype=float)

    bench_close_arrs: dict[str, np.ndarray] = {}
    bench_ret_arrs: dict[str, np.ndarray] = {}
    if benchmark_map:
        for mk, bs in benchmark_map.items():
            if bs is not None and not bs.empty:
                al = bs.reindex(dates).ffill()
                bench_close_arrs[mk] = al.to_numpy(dtype=float)
                bench_ret_arrs[mk] = al.pct_change().to_numpy(dtype=float)

    markets_lookup = {a.symbol: a.market for a in UNIVERSE}
    step_bars = max(1, step or horizon)
    mat_close = df[syms].to_numpy(dtype=float)
    n_bars = len(dates)
    samples: list[RebalanceSample] = []

    for t in range(min_warmup, n_bars - horizon, step_bars):
        raw_rows: list[list[float]] = []
        valid_syms: list[str] = []
        valid_mkts: list[str] = []
        raw_fwd_rets: list[float] = []
        target_rets: list[float] = []
        vol_h_list: list[float] = []
        entry_px_list: list[float] = []
        paths: list[list[float]] = []
        oil_20d_z = _compute_oil_20d_zscore(oil_ret_arr, t) if use_pit else 0.0
        as_of_dt = dates[t]

        for j, sym in enumerate(syms):
            col = mat_close[:, j]
            p_now = float(col[t])
            p_fut = float(col[t + horizon])
            if not (math.isfinite(p_now) and math.isfinite(p_fut) and p_now > 0 and p_fut > 0):
                continue
            v_col = vol_mat[:, j] if vol_mat is not None else None
            if feature_set == "swing_8f":
                feats, ewma_ann = compute_pit_swing_features_at_bar(col, t, oil_ret_arr=oil_ret_arr, vol_arr=v_col)
            else:
                feats, ewma_ann = compute_pit_features_at_bar(col, t, oil_ret_arr=oil_ret_arr)
            if use_pit:
                feats = feats + _extract_pit_extra_features(
                    symbol=sym,
                    as_of_date=as_of_dt,
                    oil_beta=feats[7],
                    oil_20d_z=oil_20d_z,
                    xbrl_payload=xbrl_payloads.get(sym) if xbrl_payloads else None,
                    earnings_hist=earnings_history.get(sym) if earnings_history else None,
                )
            mkt = markets_lookup.get(sym, "IN" if sym.endswith(".NS") else "US")
            raw_ret = ((p_fut / p_now) - 1.0) * 100.0
            resid_ret = raw_ret
            if target_mode == "residual" and mkt in bench_close_arrs:
                bc = bench_close_arrs[mkt]
                b_now, b_fut = float(bc[t]), float(bc[t + horizon])
                if math.isfinite(b_now) and math.isfinite(b_fut) and b_now > 0 and b_fut > 0:
                    b_fwd = ((b_fut / b_now) - 1.0) * 100.0
                    beta_i = _estimate_pit_market_beta(col, bench_ret_arrs.get(mkt), t)
                    resid_ret = raw_ret - beta_i * b_fwd
            path = [float(x) for x in col[t + 1 : t + horizon + 1] if math.isfinite(x) and x > 0]
            raw_rows.append(feats)
            valid_syms.append(sym)
            valid_mkts.append(mkt)
            raw_fwd_rets.append(raw_ret)
            target_rets.append(resid_ret)
            vol_h_list.append(ewma_ann * math.sqrt(horizon / 252.0))
            entry_px_list.append(p_now)
            paths.append(path)

        if len(valid_syms) < 6:
            continue

        raw_mat = np.array(raw_rows, dtype=float)
        orth_mat = np.zeros_like(raw_mat)
        target_arr = np.array(target_rets, dtype=float)

        if market_partition:
            # Partition standardization & orthogonalization by market (matches live alpha_combiner.py)
            mkt_groups: dict[str, list[int]] = {}
            for i_row, mk in enumerate(valid_mkts):
                mkt_groups.setdefault(mk, []).append(i_row)
            for mk, idxs in mkt_groups.items():
                if len(idxs) >= 4:
                    sub_raw = raw_mat[idxs]
                    sub_z = np.column_stack([_winsorized_z_col(sub_raw[:, k]) for k in range(sub_raw.shape[1])])
                    orth_mat[idxs] = _orthogonalize_matrix(sub_z)
                else:
                    sub_z = np.column_stack([_winsorized_z_col(raw_mat[:, k]) for k in range(raw_mat.shape[1])])
                    orth_mat[idxs] = sub_z[idxs]
                # Fallback cross-sectional demeaning when benchmark series for that market is absent
                if target_mode == "residual" and mk not in bench_close_arrs and len(idxs) >= 4:
                    target_arr[idxs] = target_arr[idxs] - float(np.mean(target_arr[idxs]))
        else:
            z_mat = np.column_stack([_winsorized_z_col(raw_mat[:, k]) for k in range(raw_mat.shape[1])])
            orth_mat = _orthogonalize_matrix(z_mat)
            if target_mode == "residual" and not bench_close_arrs:
                target_arr = target_arr - float(np.mean(target_arr))

        dt_str = str(dates[t].date()) if hasattr(dates[t], "date") else str(dates[t])
        samples.append(
            RebalanceSample(
                rebalance_idx=t,
                as_of_date=dt_str,
                symbols=valid_syms,
                markets=valid_mkts,
                feature_matrix=orth_mat,
                forward_returns_pct=target_arr,
                ewma_vol_5d_pct=np.array(vol_h_list, dtype=float),
                entry_prices=np.array(entry_px_list, dtype=float),
                price_paths=paths,
                raw_forward_returns_pct=np.array(raw_fwd_rets, dtype=float),
            )
        )
    return samples


def _weights_dict_to_vec(weights: dict[str, float], factor_names: tuple[str, ...] = TRAIN_FACTORS) -> np.ndarray:
    v = np.array([float(weights.get(f, 0.0)) for f in factor_names], dtype=float)
    denom = float(np.sum(np.abs(v)))
    return v / denom if denom > 1e-8 else v


def _fit_shrunk_ic_weights(
    train_samples: list[RebalanceSample],
    prior_weights: dict[str, float],
    *,
    factor_names: tuple[str, ...] = TRAIN_FACTORS,
    shrinkage: float = 0.45,
) -> tuple[dict[str, float], float, float, float]:
    """
    Learn IC-covariance shrinkage weights + asymmetric conformal band scales strictly from `train_samples`.
    Returns (weights_dict, scale_lo, scale_hi, eff_ic).
    """
    n_f = len(factor_names)
    ic_rows: list[list[float]] = []
    for s in train_samples:
        y = s.forward_returns_pct
        if len(y) < 6 or float(np.std(y)) < 1e-8:
            continue
        row_ic: list[float] = []
        for j in range(n_f):
            x = s.feature_matrix[:, j]
            if float(np.std(x)) < 1e-8:
                row_ic.append(0.0)
            else:
                corr = spearmanr(x, y).statistic
                row_ic.append(float(corr) if (corr is not None and math.isfinite(corr)) else 0.0)
        ic_rows.append(row_ic)

    if len(ic_rows) < 5:
        return dict(prior_weights), 1.0, 1.0, 0.04

    ic_mat = np.array(ic_rows, dtype=float)
    mean_ic = np.mean(ic_mat, axis=0)
    prior_vec = _weights_dict_to_vec(prior_weights, factor_names)
    # Shrink empirical mean IC toward incumbent prior direction (prevents noisy sign flips)
    n_t = len(ic_rows)
    emp_share = min(0.75, n_t / (n_t + 18.0))
    shrunk_ic = emp_share * mean_ic + (1.0 - emp_share) * (prior_vec * 0.05)

    cov = np.cov(ic_mat, rowvar=False)
    if cov.ndim == 2:
        reg = shrinkage * cov + (1.0 - shrinkage) * np.eye(n_f)
        try:
            w_raw = np.linalg.solve(reg, shrunk_ic)
        except np.linalg.LinAlgError:
            w_raw = shrunk_ic
    else:
        w_raw = shrunk_ic

    # Box-clamp factor dominance so one lucky factor cannot absorb >40% of weight
    w_raw = np.clip(w_raw, -0.30, 0.40)
    denom = float(np.sum(np.abs(w_raw)))
    w_norm = (w_raw / denom) if denom > 1e-8 else prior_vec
    w_dict = {factor_names[j]: round(float(w_norm[j]), 4) for j in range(n_f)}

    # Learn asymmetric conformal 80% tail scales on training residuals
    lo_ratios: list[float] = []
    hi_ratios: list[float] = []
    eff_ic = max(0.02, min(0.18, float(np.mean(np.abs(mean_ic))) * 1.4))
    for s in train_samples:
        scores = s.feature_matrix @ w_norm
        preds = eff_ic * s.ewma_vol_5d_pct * scores
        base_half = np.maximum(0.8, s.ewma_vol_5d_pct * 1.2816)  # 80% Gaussian nominal half-width
        res = s.forward_returns_pct - preds
        for r_val, h_val in zip(res, base_half, strict=True):
            ratio = abs(float(r_val)) / max(float(h_val), 0.1)
            if r_val < 0:
                lo_ratios.append(ratio)
            else:
                hi_ratios.append(ratio)

    scale_lo = round(float(np.clip(np.quantile(lo_ratios, 0.80), 0.55, 2.20)), 3) if len(lo_ratios) >= 15 else 1.0
    scale_hi = round(float(np.clip(np.quantile(hi_ratios, 0.80), 0.55, 2.20)), 3) if len(hi_ratios) >= 15 else 1.0
    return w_dict, scale_lo, scale_hi, round(eff_ic, 4)


def _evaluate_model_oos(
    test_samples: list[RebalanceSample],
    weights: dict[str, float],
    *,
    factor_names: tuple[str, ...] = TRAIN_FACTORS,
    scale_lo: float,
    scale_hi: float,
    eff_ic: float,
    horizon: int,
) -> dict[str, Any]:
    w_vec = _weights_dict_to_vec(weights, factor_names)
    period_ics: list[float] = []
    period_rets: list[float] = []
    losses: list[float] = []
    cluster_ids: list[str] = []
    reals: list[float] = []
    qls: list[float] = []
    qhs: list[float] = []
    hits_80 = 0
    tb_hits = 0
    tb_total = 0
    trades_won = 0
    trades_total = 0
    us_ls_rets: list[float] = []
    in_lo_rets: list[float] = []
    borrow_pct = (US_SHORT_BORROW_ANN_BPS / 100.0) * (max(1, horizon) / 252.0)

    for s in test_samples:
        scores = s.feature_matrix @ w_vec
        y = s.forward_returns_pct
        y_exec = s.raw_forward_returns_pct if s.raw_forward_returns_pct is not None else y
        if len(y) >= 6 and float(np.std(scores)) > 1e-8 and float(np.std(y)) > 1e-8:
            c = spearmanr(scores, y).statistic
            if c is not None and math.isfinite(c):
                period_ics.append(float(c))

        preds = eff_ic * s.ewma_vol_5d_pct * scores
        base_half = np.maximum(0.8, s.ewma_vol_5d_pct * 1.2816)
        p10s = preds - base_half * scale_lo
        p90s = preds + base_half * scale_hi

        # Realistic per-market execution (A1): US Long+Short (incl. borrow), India Long-only cash (incl. STT)
        p_pnl: list[float] = []
        us_idxs = [i for i, mk in enumerate(s.markets) if mk != "IN"]
        in_idxs = [i for i, mk in enumerate(s.markets) if mk == "IN"]

        us_period: list[float] = []
        if len(us_idxs) >= 4:
            u_ord = sorted(us_idxs, key=lambda i: float(scores[i]))
            q_u = max(1, len(u_ord) // 4)
            for idx_i in u_ord[-q_u:]:
                cost_pct = ROUND_TRIP_COST_BPS.get("US", 10.0) / 100.0
                net_r = float(y_exec[idx_i]) - cost_pct
                p_pnl.append(net_r)
                us_period.append(net_r)
                trades_total += 1
                trades_won += int(net_r > 0)
                pt = max(1.5, float(s.ewma_vol_5d_pct[idx_i]) * 1.4)
                sl = max(1.2, float(s.ewma_vol_5d_pct[idx_i]) * 1.1)
                lbl = label_triple_barrier(
                    s.price_paths[idx_i],
                    entry_price=float(s.entry_prices[idx_i]),
                    profit_take_pct=pt,
                    stop_loss_pct=sl,
                    direction=1,
                )
                if lbl != 0:
                    tb_total += 1
                    tb_hits += int(lbl == 1)
            for idx_i in u_ord[:q_u]:
                cost_pct = (ROUND_TRIP_COST_BPS.get("US", 10.0) / 100.0) + borrow_pct
                net_r = -float(y_exec[idx_i]) - cost_pct
                p_pnl.append(net_r)
                us_period.append(net_r)
                trades_total += 1
                trades_won += int(net_r > 0)
        if us_period:
            us_ls_rets.append(float(np.mean(us_period)))

        in_period: list[float] = []
        if len(in_idxs) >= 4:
            i_ord = sorted(in_idxs, key=lambda i: float(scores[i]))
            q_in = max(1, len(i_ord) // 4)
            # India equity delivery: LONG-ONLY cash (bearish signals are exits/avoids or F&O hedges, never free cash shorts)
            for idx_i in i_ord[-q_in:]:
                cost_pct = 0.24  # STT + stamp + exchange/SEBI/GST round-trip estimate
                net_r = float(y_exec[idx_i]) - cost_pct
                p_pnl.append(net_r)
                in_period.append(net_r)
                trades_total += 1
                trades_won += int(net_r > 0)
                pt = max(1.5, float(s.ewma_vol_5d_pct[idx_i]) * 1.4)
                sl = max(1.2, float(s.ewma_vol_5d_pct[idx_i]) * 1.1)
                lbl = label_triple_barrier(
                    s.price_paths[idx_i],
                    entry_price=float(s.entry_prices[idx_i]),
                    profit_take_pct=pt,
                    stop_loss_pct=sl,
                    direction=1,
                )
                if lbl != 0:
                    tb_total += 1
                    tb_hits += int(lbl == 1)
        if in_period:
            in_lo_rets.append(float(np.mean(in_period)))

        if p_pnl:
            period_rets.append(float(np.mean(p_pnl)))

        for r_val, p10, p50, p90 in zip(y, p10s, preds, p90s, strict=True):
            rv = float(r_val)
            losses.append(
                (pinball_loss(rv, float(p10), 0.10) + pinball_loss(rv, float(p50), 0.50) + pinball_loss(rv, float(p90), 0.90)) / 3.0
            )
            cluster_ids.append(s.as_of_date)
            reals.append(rv)
            qls.append(float(p10))
            qhs.append(float(p90))
            hits_80 += int(float(p10) <= rv <= float(p90))

    mean_ic = float(np.mean(period_ics)) if period_ics else 0.0
    ic_sd = float(np.std(period_ics, ddof=1)) if len(period_ics) >= 2 else 0.0
    ic_ir = (mean_ic / ic_sd) if ic_sd > 1e-8 else 0.0
    cov80 = (hits_80 / len(reals)) if reals else 0.0
    asaci = run_asaci_update_sequence(reals, qls, qhs)
    ann_factor = 252.0 / max(1, horizon)
    r_sd = float(np.std(period_rets, ddof=1)) if len(period_rets) >= 2 else 0.0
    net_sharpe = (float(np.mean(period_rets)) / r_sd * math.sqrt(ann_factor)) if r_sd > 1e-8 else 0.0
    u_sd = float(np.std(us_ls_rets, ddof=1)) if len(us_ls_rets) >= 2 else 0.0
    us_ls_sharpe = (float(np.mean(us_ls_rets)) / u_sd * math.sqrt(ann_factor)) if u_sd > 1e-8 else 0.0
    in_sd = float(np.std(in_lo_rets, ddof=1)) if len(in_lo_rets) >= 2 else 0.0
    in_lo_sharpe = (float(np.mean(in_lo_rets)) / in_sd * math.sqrt(ann_factor)) if in_sd > 1e-8 else 0.0

    return {
        "losses": losses,
        "cluster_ids": cluster_ids,
        "mean_pinball": float(np.mean(losses)) if losses else 0.0,
        "mean_ic": round(mean_ic, 4),
        "ic_ir": round(ic_ir, 3),
        "coverage_80": cov80,
        "asaci_lo": asaci.alpha_lo,
        "asaci_hi": asaci.alpha_hi,
        "period_rets": period_rets,
        "net_sharpe": round(net_sharpe, 3),
        "us_ls_sharpe": round(us_ls_sharpe, 3),
        "in_long_only_sharpe": round(in_lo_sharpe, 3),
        "win_rate_pct": round((trades_won / max(1, trades_total)) * 100.0, 1),
        "tb_hit_rate_pct": round((tb_hits / max(1, tb_total)) * 100.0, 1) if tb_total > 0 else 0.0,
    }


def _cpcv_check(
    samples: list[RebalanceSample],
    horizon: int,
    *,
    factor_names: tuple[str, ...] = TRAIN_FACTORS,
    baseline_weights: dict[str, float] | None = None,
    embargo_samples: int = 1,
) -> tuple[float, float]:
    base_w = baseline_weights or BASELINE_WEIGHTS
    spans = [(s.rebalance_idx, s.rebalance_idx + horizon) for s in samples]
    if len(spans) < 12:
        return 0.0, 0.0
    splits = purged_embargo_splits(spans, n_groups=6, n_test_groups=2, embargo_bars=embargo_samples * horizon)
    ics: list[float] = []
    for train_idx, test_idx in splits:
        tr = [samples[i] for i in train_idx]
        te = [samples[i] for i in test_idx]
        w, _, _, _ = _fit_shrunk_ic_weights(tr, base_w, factor_names=factor_names)
        wv = _weights_dict_to_vec(w, factor_names)
        split_ics = []
        for s in te:
            sc = s.feature_matrix @ wv
            if len(s.forward_returns_pct) >= 6 and float(np.std(sc)) > 1e-8:
                c = spearmanr(sc, s.forward_returns_pct).statistic
                if c is not None and math.isfinite(c):
                    split_ics.append(float(c))
        if split_ics:
            ics.append(float(np.mean(split_ics)))
    if not ics:
        return 0.0, 0.0
    return round(float(np.mean(ics)), 4), round(sum(1 for x in ics if x > 0) / len(ics), 3)


def compute_ic_decay_profile(
    close_panel: pd.DataFrame,
    weights: dict[str, float],
    *,
    factor_names: tuple[str, ...] = TRAIN_FACTORS,
    horizons: tuple[int, ...] = (1, 5, 10, 21, 63),
    oil_series: pd.Series | None = None,
    volume_panel: pd.DataFrame | None = None,
    benchmark_map: dict[str, pd.Series] | None = None,
    xbrl_payloads: dict[str, dict[str, Any]] | None = None,
    earnings_history: dict[str, list[tuple[str, float, float]]] | None = None,
    include_pit_fundamentals: bool = False,
    feature_set: str = "ohlcv_8f",
    target_mode: str = "residual",
    market_partition: bool = True,
    min_warmup: int = 253,
) -> list[dict[str, Any]]:
    """Measure strictly non-overlapping cross-sectional Spearman IC decay across horizons."""
    w_vec = _weights_dict_to_vec(weights, factor_names)
    profile: list[dict[str, Any]] = []
    for h in horizons:
        # Strictly non-overlapping step=h so multi-week IC_IR is never inflated by overlapping returns
        step_h = max(1, h)
        samples = build_pit_panel(
            close_panel,
            horizon=h,
            step=step_h,
            min_warmup=min_warmup,
            oil_series=oil_series,
            volume_panel=volume_panel,
            benchmark_map=benchmark_map,
            xbrl_payloads=xbrl_payloads,
            earnings_history=earnings_history,
            include_pit_fundamentals=include_pit_fundamentals,
            feature_set=feature_set,
            target_mode=target_mode,
            market_partition=market_partition,
        )
        ics: list[float] = []
        for s in samples:
            scores = s.feature_matrix @ w_vec
            if len(s.forward_returns_pct) >= 6 and float(np.std(scores)) > 1e-8 and float(np.std(s.forward_returns_pct)) > 1e-8:
                c = spearmanr(scores, s.forward_returns_pct).statistic
                if c is not None and math.isfinite(c):
                    ics.append(float(c))
        mean_ic = round(float(np.mean(ics)), 4) if ics else 0.0
        ic_sd = float(np.std(ics, ddof=1)) if len(ics) >= 5 else 0.0
        ic_ir = round(mean_ic / ic_sd, 3) if ic_sd > 1e-8 else 0.0
        profile.append({"horizon_days": h, "mean_ic": mean_ic, "ic_ir": ic_ir, "samples": len(ics)})
    return profile


def _artifact_checksum(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def run_recursive_training(
    close_panel: pd.DataFrame,
    *,
    horizon: int = 5,
    rounds: int = 3,
    train_frac: float = 0.50,
    oil_series: pd.Series | None = None,
    volume_panel: pd.DataFrame | None = None,
    benchmark_map: dict[str, pd.Series] | None = None,
    xbrl_payloads: dict[str, dict[str, Any]] | None = None,
    earnings_history: dict[str, list[tuple[str, float, float]]] | None = None,
    include_pit_fundamentals: bool = False,
    feature_set: str = "ohlcv_8f",
    target_mode: str = "residual",
    market_partition: bool = True,
    output_path: Path | None = None,
    min_warmup: int = 253,
) -> dict[str, Any]:
    """
    Execute multi-round recursive self-improvement training strictly out-of-sample.
    Uses a 3-way purged/embargoed split (train / val / locked holdout) when >= 28 samples exist
    so multi-round selection never leaks into the final holdout metrics.
    Writes checksummed artifact to `output_path` if provided (NEVER touches SQLite ledger).
    """
    source = close_panel.attrs.get("data_source", "HISTORICAL")
    if (
        source == "SYNTHETIC_FIXTURE" and output_path is not None
        and output_path.resolve() in {artifact_path(h).resolve() for h in (5, 21, horizon)}
    ):
        raise ValueError("Synthetic training cannot overwrite a live model")
    use_pit = bool(include_pit_fundamentals or xbrl_payloads or earnings_history)
    base_factors = SWING_FACTORS if feature_set == "swing_8f" else TRAIN_FACTORS
    base_priors = SWING_BASELINE_WEIGHTS if feature_set == "swing_8f" else BASELINE_WEIGHTS
    factor_names = base_factors + PIT_EXTRA_FACTORS if use_pit else base_factors
    prior_base = {**base_priors, **{k: PIT_BASELINE_WEIGHTS[k] for k in PIT_EXTRA_FACTORS}} if use_pit else base_priors
    resolved_feat_name = f"{feature_set}_pit" if use_pit and feature_set == "swing_8f" else ("pit_14f" if use_pit else feature_set)

    # Guard tests/small synthetic panels where bars < 253 + 16*H
    eff_warmup = min_warmup
    if len(close_panel) - horizon - eff_warmup < 16 * horizon and min_warmup == 253:
        eff_warmup = max(120, len(close_panel) - 20 * horizon)

    samples = build_pit_panel(
        close_panel,
        horizon=horizon,
        min_warmup=eff_warmup,
        oil_series=oil_series,
        volume_panel=volume_panel,
        benchmark_map=benchmark_map,
        xbrl_payloads=xbrl_payloads,
        earnings_history=earnings_history,
        include_pit_fundamentals=use_pit,
        feature_set=feature_set,
        target_mode=target_mode,
        market_partition=market_partition,
    )
    if len(samples) < 16:
        raise ValueError(f"Need >=16 rebalance samples for walk-forward training, got {len(samples)}")

    # Strictly chronological 3-way split (train / val / untouched holdout) with 1-horizon embargo gaps
    embargo_gap = 1
    if len(samples) >= 28:
        split_mode = "3way_purged_holdout"
        train_end = max(10, int(len(samples) * train_frac))
        val_end = max(train_end + 7, int(len(samples) * 0.75))
        base_train = samples[: max(8, train_end - embargo_gap)]
        val_samples = samples[train_end : max(train_end + 5, val_end - embargo_gap)]
        holdout_samples = samples[val_end:]
    else:
        split_mode = "2way_purged_oos"
        split_i = max(8, min(len(samples) - 6, int(len(samples) * 0.60)))
        base_train = samples[: max(6, split_i - embargo_gap)]
        val_samples = samples[split_i:]
        holdout_samples = val_samples

    incumbent_w = dict(prior_base)
    incumbent_scale_lo = 1.0
    incumbent_scale_hi = 1.0
    incumbent_eff_ic = 0.05

    cpcv_ic, cpcv_pos = _cpcv_check(samples, horizon, factor_names=factor_names, baseline_weights=prior_base)
    round_logs: list[RoundMetrics] = []
    accepted_any = False

    # Rounds optimize & gate strictly on `val_samples` with DATE-CLUSTERED block bootstrap
    baseline_val_eval = _evaluate_model_oos(
        val_samples,
        dict(prior_base),
        factor_names=factor_names,
        scale_lo=1.0,
        scale_hi=1.0,
        eff_ic=0.05,
        horizon=horizon,
    )
    inc_eval = baseline_val_eval

    for r_num in range(1, max(1, rounds) + 1):
        shrink = min(0.80, 0.35 + r_num * 0.12)
        cand_w, cand_slo, cand_shi, cand_ic = _fit_shrunk_ic_weights(
            base_train, incumbent_w, factor_names=factor_names, shrinkage=shrink
        )
        cand_eval = _evaluate_model_oos(
            val_samples,
            cand_w,
            factor_names=factor_names,
            scale_lo=cand_slo,
            scale_hi=cand_shi,
            eff_ic=cand_ic,
            horizon=horizon,
        )
        gate = evaluate_champion_challenger_gate(
            inc_eval["losses"],
            cand_eval["losses"],
            cand_eval["coverage_80"],
            min_samples=30,
            seed=42 + r_num,
            cluster_ids=cand_eval["cluster_ids"],
        )
        dsr = compute_deflated_sharpe_ratio(cand_eval["period_rets"], n_trials=r_num)
        accepted = bool(gate["promote"])

        rm = RoundMetrics(
            round_num=r_num,
            status=str(gate["status"]),
            accepted=accepted,
            oos_samples=len(cand_eval["losses"]),
            mean_ic=cand_eval["mean_ic"],
            ic_ir=cand_eval["ic_ir"],
            champion_pinball=round(inc_eval["mean_pinball"], 5),
            challenger_pinball=round(cand_eval["mean_pinball"], 5),
            pinball_improvement=round(float(gate["improvement"]), 5),
            bootstrap_p_value=round(float(gate["p_value"]), 4),
            coverage_80_pct=round(cand_eval["coverage_80"] * 100.0, 1),
            asaci_alpha_lo=cand_eval["asaci_lo"],
            asaci_alpha_hi=cand_eval["asaci_hi"],
            net_sharpe=cand_eval["net_sharpe"],
            win_rate_pct=cand_eval["win_rate_pct"],
            triple_barrier_hit_rate_pct=cand_eval["tb_hit_rate_pct"],
            deflated_sharpe_prob=dsr,
            cpcv_mean_ic=cpcv_ic,
            cpcv_positive_ratio=cpcv_pos,
            scale_lo=cand_slo,
            scale_hi=cand_shi,
            weights=cand_w,
        )
        round_logs.append(rm)
        if accepted:
            incumbent_w = cand_w
            incumbent_scale_lo = cand_slo
            incumbent_scale_hi = cand_shi
            incumbent_eff_ic = cand_ic
            inc_eval = cand_eval
            accepted_any = True

    # Evaluate the single chosen winner ONCE on the untouched holdout window
    hold_base = _evaluate_model_oos(
        holdout_samples,
        dict(prior_base),
        factor_names=factor_names,
        scale_lo=1.0,
        scale_hi=1.0,
        eff_ic=0.05,
        horizon=horizon,
    )
    hold_eval = _evaluate_model_oos(
        holdout_samples,
        incumbent_w,
        factor_names=factor_names,
        scale_lo=incumbent_scale_lo,
        scale_hi=incumbent_scale_hi,
        eff_ic=incumbent_eff_ic,
        horizon=horizon,
    )
    hold_gate = evaluate_champion_challenger_gate(
        hold_base["losses"],
        hold_eval["losses"],
        hold_eval["coverage_80"],
        min_samples=30,
        seed=999,
        cluster_ids=hold_eval["cluster_ids"],
    )

    # Evaluate non-overlapping IC decay strictly on holdout (keep causal warmup before holdout_start_idx)
    oos_start_idx = holdout_samples[0].rebalance_idx
    slice_start = max(0, oos_start_idx - eff_warmup)
    oos_panel = close_panel.sort_index().iloc[slice_start:]
    oos_vol_panel = volume_panel.sort_index().iloc[slice_start:] if volume_panel is not None else None
    oos_warmup = oos_start_idx - slice_start
    ic_decay = compute_ic_decay_profile(
        oos_panel,
        incumbent_w,
        factor_names=factor_names,
        oil_series=oil_series,
        volume_panel=oos_vol_panel,
        benchmark_map=benchmark_map,
        xbrl_payloads=xbrl_payloads,
        earnings_history=earnings_history,
        include_pit_fundamentals=use_pit,
        feature_set=feature_set,
        target_mode=target_mode,
        market_partition=market_partition,
        min_warmup=oos_warmup,
    )

    sign_flipped = [
        f for f in factor_names
        if prior_base.get(f, 0.0) > 0 and incumbent_w.get(f, 0.0) < -0.05
    ]

    core_payload = {
        "data_source": source,
        "feature_set": resolved_feat_name,
        "target_mode": target_mode,
        "market_partition": market_partition,
        "split_mode": split_mode,
        "execution_model": "US_LS_10bps_50bps_borrow__IN_LONG_ONLY_24bps",
        "pit_xbrl_symbols": len(xbrl_payloads) if xbrl_payloads else 0,
        "pit_earnings_symbols": len(earnings_history) if earnings_history else 0,
        "ic_decay_scope": "HOLDOUT_NON_OVERLAPPING",
        "ic_decay_profile": ic_decay,
        "schema_version": "2.0",
        "orthogonalization": "symmetric_lowdin",
        "trained_at_utc": datetime.now(UTC).isoformat(),
        "status": "PROMOTED_OFFLINE" if accepted_any else "REJECTED_KEEP_BASELINE",
        "horizon_days": horizon,
        "rounds_executed": rounds,
        "universe_size": len(close_panel.columns),
        "rebalance_samples_total": len(samples),
        "train_period": [base_train[0].as_of_date, base_train[-1].as_of_date],
        "val_period": [val_samples[0].as_of_date, val_samples[-1].as_of_date],
        "oos_test_period": [holdout_samples[0].as_of_date, holdout_samples[-1].as_of_date],
        "cpcv_mean_ic": cpcv_ic,
        "cpcv_positive_ratio": cpcv_pos,
        "effective_val_clusters": len(val_samples),
        "effective_holdout_clusters": len(holdout_samples),
        "sign_flipped_factors": sign_flipped,
        "selected_weights": incumbent_w,
        "selected_scale_lo": incumbent_scale_lo,
        "selected_scale_lo_safe": max(1.0, incumbent_scale_lo),
        "selected_scale_hi": incumbent_scale_hi,
        "selected_eff_ic": incumbent_eff_ic,
        "holdout_metrics": {
            "mean_ic": hold_eval["mean_ic"],
            "ic_ir": hold_eval["ic_ir"],
            "net_sharpe": hold_eval["net_sharpe"],
            "us_ls_sharpe": hold_eval["us_ls_sharpe"],
            "in_long_only_sharpe": hold_eval["in_long_only_sharpe"],
            "win_rate_pct": hold_eval["win_rate_pct"],
            "tb_hit_rate_pct": hold_eval["tb_hit_rate_pct"],
            "coverage_80_pct": round(hold_eval["coverage_80"] * 100.0, 1),
            "asaci_alpha_lo": hold_eval["asaci_lo"],
            "asaci_alpha_hi": hold_eval["asaci_hi"],
            "pinball_improvement": round(float(hold_gate["improvement"]), 5),
            "bootstrap_p_value_clustered": round(float(hold_gate["p_value"]), 4),
            "effective_clusters": int(hold_gate.get("effective_clusters", 0)),
        },
        "rounds": [asdict(r) for r in round_logs],
    }
    artifact = {**core_payload, "artifact_sha256": _artifact_checksum(core_payload)}

    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = output_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(artifact, indent=2), encoding="utf-8")
        tmp.replace(output_path)

    return artifact


def load_verified_challenger_artifact(
    path: Path = DEFAULT_ARTIFACT_PATH, *, expected_horizon: int | None = None
) -> dict[str, Any] | None:
    """Safely load a trained challenger artifact ONLY if checksum matches and status is PROMOTED_OFFLINE."""
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None
        saved_hash = data.pop("artifact_sha256", "")
        if not saved_hash or _artifact_checksum(data) != saved_hash:
            return None
        if data.get("status") != "PROMOTED_OFFLINE" or data.get("data_source", "HISTORICAL") != "HISTORICAL":
            return None
        if expected_horizon is not None and data.get("horizon_days") != expected_horizon:
            return None
        trained_at = datetime.fromisoformat(data["trained_at_utc"])
        if trained_at.tzinfo is None or trained_at > datetime.now(UTC):
            return None
        # A valid file checksum alone says nothing about qualification for live use.
        rounds = data["rounds"]
        if not isinstance(rounds, list) or not all(isinstance(r, dict) for r in rounds):
            return None
        selected = next((r for r in reversed(rounds) if r.get("accepted") is True), None)
        if not selected or selected.get("status") != "PROMOTED":
            return None
        if not (
            selected["oos_samples"] >= 30
            and 0 <= selected["challenger_pinball"] < selected["champion_pinball"] < math.inf
            and 0 <= selected["bootstrap_p_value"] < 0.05
            and 72 <= selected["coverage_80_pct"] <= 88
            and -1 <= data["cpcv_mean_ic"] <= 1
            and 0 < data["selected_scale_lo"] == selected["scale_lo"] < math.inf
            and 0 < data["selected_scale_hi"] == selected["scale_hi"] < math.inf
        ):
            return None
        return {**data, "artifact_sha256": saved_hash}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def download_historical_panel(
    period: str = "3y",
    *,
    extra_symbols: list[str] | None = None,
    universe_tier: str = "core",
) -> tuple[pd.DataFrame, pd.Series | None, pd.DataFrame | None, dict[str, pd.Series]]:
    """Download free daily Close/Volume panel + Brent crude + SPY/^NSEI benchmarks via SSRF-safe yfinance."""
    import yfinance as yf  # type: ignore

    if universe_tier == "standard":
        from app.screener.universe_loader import NIFTY_50_SEED, SP_100_SEED
        eq_syms = [a.symbol for a in UNIVERSE if not a.symbol.startswith("^") and not a.symbol.endswith(("=F", "=X"))]
        eq_syms.extend([s for s, _, _ in NIFTY_50_SEED])
        eq_syms.extend([s for s, _, _ in SP_100_SEED])
        eq_syms = list(dict.fromkeys(eq_syms))
    else:
        eq_syms = [a.symbol for a in UNIVERSE if not a.symbol.startswith("^") and not a.symbol.endswith(("=F", "=X"))]
    if extra_symbols:
        eq_syms = list(dict.fromkeys(eq_syms + extra_symbols))
    all_syms = list(dict.fromkeys([*eq_syms, "BZ=F", "SPY", "^NSEI"]))
    raw = yf.download(
        tickers=" ".join(all_syms),
        period=period,
        interval="1d",
        auto_adjust=True,
        progress=False,
        group_by="column",
        threads=True,
        session=yahoo_session,
    )
    if raw is None or raw.empty:
        raise RuntimeError("Yahoo Finance returned empty historical panel")
    closes = raw["Close"] if isinstance(raw.columns, pd.MultiIndex) else raw[["Close"]]
    vols = raw["Volume"] if (isinstance(raw.columns, pd.MultiIndex) and "Volume" in raw.columns.get_level_values(0)) else None
    oil = closes["BZ=F"].dropna() if "BZ=F" in closes.columns else None
    benchmarks: dict[str, pd.Series] = {}
    if "SPY" in closes.columns:
        benchmarks["US"] = closes["SPY"].dropna()
    if "^NSEI" in closes.columns:
        benchmarks["IN"] = closes["^NSEI"].dropna()
    eq_panel = closes[[c for c in eq_syms if c in closes.columns]].dropna(axis=1, how="all")
    vol_panel = vols[[c for c in eq_panel.columns if c in vols.columns]] if vols is not None else None
    return eq_panel, oil, vol_panel, benchmarks


def _synthetic_demo_panel(days: int = 560, n_assets: int = 24, seed: int = 7) -> tuple[pd.DataFrame, pd.Series]:
    """Deterministic synthetic panel for offline verification & unit tests."""
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range("2024-01-01", periods=days)
    oil_r = rng.normal(0.0, 0.018, size=days)
    oil = pd.Series(75.0 * np.cumprod(1.0 + oil_r), index=dates, name="BZ=F")
    data: dict[str, np.ndarray] = {}
    for i in range(n_assets):
        drift = rng.normal(0.0004, 0.0005)
        beta_o = rng.normal(0.0, 0.25)
        ret = drift + beta_o * oil_r + rng.normal(0.0, 0.016, size=days)
        data[f"SYN{i:02d}"] = 100.0 * np.cumprod(1.0 + ret)
    panel = pd.DataFrame(data, index=dates)
    panel.attrs["data_source"] = "SYNTHETIC_FIXTURE"
    return panel, oil


def main() -> None:
    parser = argparse.ArgumentParser(description="BloomLite Recursive Self-Improvement Offline Trainer")
    parser.add_argument("--period", default="5y", help="Yahoo historical lookback (e.g. 3y, 5y, 10y)")
    parser.add_argument("--horizon", type=int, default=10, help="Forward return horizon in trading days")
    parser.add_argument("--rounds", type=int, default=3, help="Recursive self-improvement iterations")
    parser.add_argument("--train-frac", type=float, default=0.50, help="Chronological train split fraction")
    parser.add_argument("--universe", choices=("core", "standard"), default="core", help="Equity pool (core=41, standard=~139)")
    parser.add_argument("--feature-set", choices=("ohlcv_8f", "swing_8f"), default="ohlcv_8f", help="Feature family")
    parser.add_argument("--target", choices=("residual", "raw"), default="residual", help="Beta-adjusted residual or raw return target")
    parser.add_argument("--out", type=Path, help="Output JSON artifact path")
    parser.add_argument("--with-pit-fundamentals", action="store_true", help="Include point-in-time SEC XBRL, PEAD/SUE & oil-shock features")
    parser.add_argument("--market", choices=("ALL", "US", "IN"), default="ALL", help="Restrict training universe to one market pool")
    parser.add_argument("--offline-synthetic", action="store_true", help="Run on synthetic panel (no network)")
    args = parser.parse_args()

    output_path = args.out or artifact_path(
        args.horizon, synthetic=args.offline_synthetic, pit=args.with_pit_fundamentals, feature_set=args.feature_set
    )
    if args.universe == "standard" and args.out is None:
        output_path = output_path.with_stem(f"{output_path.stem}_std139")
    if args.market != "ALL" and args.out is None:
        output_path = output_path.with_stem(f"{output_path.stem}_{args.market.lower()}")
    xbrl_payloads: dict[str, dict[str, Any]] | None = None
    earnings_history: dict[str, list[tuple[str, float, float]]] | None = None
    vol_panel: pd.DataFrame | None = None
    benchmarks: dict[str, pd.Series] = {}
    if args.offline_synthetic:
        panel, oil = _synthetic_demo_panel()
    else:
        panel, oil, vol_panel, benchmarks = download_historical_panel(args.period, universe_tier=args.universe)
        if args.market == "IN":
            panel = panel[[c for c in panel.columns if str(c).endswith(".NS")]]
        elif args.market == "US":
            panel = panel[[c for c in panel.columns if not str(c).endswith(".NS")]]
        if args.with_pit_fundamentals:
            eq_syms = [str(c) for c in panel.columns]
            xbrl_payloads = asyncio.run(fetch_edgar_companyfacts_raw_batch(eq_syms))
            earnings_history = fetch_earnings_history_batch(eq_syms)

    artifact = run_recursive_training(
        panel,
        horizon=args.horizon,
        rounds=args.rounds,
        train_frac=args.train_frac,
        oil_series=oil,
        volume_panel=vol_panel,
        benchmark_map=benchmarks,
        xbrl_payloads=xbrl_payloads,
        earnings_history=earnings_history,
        include_pit_fundamentals=args.with_pit_fundamentals,
        feature_set=args.feature_set,
        target_mode=args.target,
        output_path=output_path,
    )

    hm = artifact["holdout_metrics"]
    print("\n=== BloomLite Recursive Self-Improvement Report (v2.0) ===")
    print(f"Status:       {artifact['status']} ({artifact['feature_set']}, target={artifact['target_mode']}, split={artifact['split_mode']})")
    print(f"Universe:     {artifact['universe_size']} symbols | Samples: {artifact['rebalance_samples_total']} (H={artifact['horizon_days']}d)")
    print(f"Execution:    {artifact['execution_model']}")
    if args.with_pit_fundamentals:
        print(f"PIT Coverage: XBRL={artifact['pit_xbrl_symbols']} | Earnings={artifact['pit_earnings_symbols']}")
    print(f"Train Window: {artifact['train_period'][0]} -> {artifact['train_period'][1]}")
    print(f"Val Window:   {artifact['val_period'][0]} -> {artifact['val_period'][1]} ({artifact['effective_val_clusters']} clusters)")
    print(f"Holdout Win:  {artifact['oos_test_period'][0]} -> {artifact['oos_test_period'][1]} ({artifact['effective_holdout_clusters']} clusters)")
    print(f"CPCV (6,2):   Mean IC={artifact['cpcv_mean_ic']:+.4f} | Positive splits={artifact['cpcv_positive_ratio']*100:.1f}%")
    if artifact["sign_flipped_factors"]:
        print(f"WARN Flipped: {artifact['sign_flipped_factors']}")
    print(f"Artifact:     {output_path} (sha256={artifact['artifact_sha256'][:16]}...)\n")
    print("Round | Status           | Accept | ValIC  | ChampPB | ChalPB  | p-clust | Cov80% | NetSR  | DSR   | Scale(L/H)")
    for r in artifact["rounds"]:
        print(
            f"  {r['round_num']:>2}  | {r['status']:<16} | {r['accepted']!s:<6} | {r['mean_ic']:+.4f} | "
            f"{r['champion_pinball']:.5f} | {r['challenger_pinball']:.5f} | {r['bootstrap_p_value']:.4f}  | "
            f"{r['coverage_80_pct']:>5.1f}% | {r['net_sharpe']:+.3f} | {r['deflated_sharpe_prob']:.3f} | "
            f"{r['scale_lo']:.2f}/{r['scale_hi']:.2f}"
        )
    print(
        f"\nUNTOUCHED HOLDOUT: IC={hm['mean_ic']:+.4f} (IR={hm['ic_ir']:+.3f}) | "
        f"Combined NetSR={hm['net_sharpe']:+.3f} | US L/S={hm['us_ls_sharpe']:+.3f} | IN LongOnly={hm['in_long_only_sharpe']:+.3f} | "
        f"Win={hm['win_rate_pct']:.1f}% | TB={hm['tb_hit_rate_pct']:.1f}% | Cov80={hm['coverage_80_pct']:.1f}% | "
        f"p-clust={hm['bootstrap_p_value_clustered']:.4f} (N={hm['effective_clusters']})"
    )
    print(f"Tail Scale:   raw lo={artifact['selected_scale_lo']:.3f} (live safe floor={artifact['selected_scale_lo_safe']:.3f}) | hi={artifact['selected_scale_hi']:.3f}")
    print("\nSelected Weights:")
    for k, v in artifact["selected_weights"].items():
        print(f"  {k:<20}: {v:+.4f}")


if __name__ == "__main__":
    main()
