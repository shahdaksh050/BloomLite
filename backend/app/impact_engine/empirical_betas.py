"""
Empirical Shrinkage-Regularized Cross-Asset Beta & Supply-Chain Lead-Lag Estimator.

Replaces static hard-coded ripple scalars (e.g., 0.35) and prior sector betas with
Vasicek / Bayesian-shrunk rolling OLS betas estimated strictly from observed daily returns:
    beta_shrunk = lambda * beta_ols + (1 - lambda) * beta_prior,   lambda = n / (n + k)

Outlier returns are Winsorized at +-4 std before regression so single freak prints
cannot destabilize beta estimates.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd

from app.impact_engine.knowledge_graph import ASSET_MAP, SECTOR_MAP


def _daily_returns(df: pd.DataFrame | None) -> pd.Series | None:
    if df is None or df.empty or "Close" not in df:
        return None
    s = df["Close"].astype(float).replace([np.inf, -np.inf], np.nan).dropna()
    if len(s) < 25:
        return None
    ret = s.pct_change().replace([np.inf, -np.inf], np.nan).dropna()
    return ret if len(ret) >= 20 else None


def estimate_shrunk_beta(
    asset_ret: pd.Series | None,
    factor_ret: pd.Series | None,
    *,
    prior_beta: float = 0.0,
    shrinkage_k: float = 60.0,
    max_obs: int = 126,
    clip_range: tuple[float, float] = (-2.5, 2.5),
) -> tuple[float, float, int]:
    """
    Estimate Bayesian-shrunk OLS beta of asset_ret on factor_ret.
    Returns (beta_shrunk, r_squared, sample_size).
    """
    if asset_ret is None or factor_ret is None:
        return round(prior_beta, 3), 0.0, 0

    # Most domestic series already share the same sorted trading calendar.
    if asset_ret.index.is_monotonic_increasing and asset_ret.index.equals(factor_ret.index):
        y, x = asset_ret.to_numpy(dtype=float), factor_ret.to_numpy(dtype=float)
        valid = ~np.isnan(y) & ~np.isnan(x)
        y, x = y[valid][-max_obs:], x[valid][-max_obs:]
    else:
        aligned = pd.concat(
            [asset_ret.rename("y"), factor_ret.rename("x")], axis=1, join="inner", sort=True
        ).dropna().tail(max_obs)
        y, x = aligned["y"].to_numpy(dtype=float), aligned["x"].to_numpy(dtype=float)
    n = len(y)
    if n < 20:
        return round(prior_beta, 3), 0.0, n

    # Winsorize +-4 std to resist single-day data spikes
    x_sd = float(np.std(x))
    y_sd = float(np.std(y))
    if x_sd <= 1e-8 or y_sd <= 1e-8 or not math.isfinite(x_sd) or not math.isfinite(y_sd):
        return round(prior_beta, 3), 0.0, n

    x = np.clip(x, np.mean(x) - 4 * x_sd, np.mean(x) + 4 * x_sd)
    y = np.clip(y, np.mean(y) - 4 * y_sd, np.mean(y) + 4 * y_sd)

    var_x = float(np.var(x))
    if var_x <= 1e-10:
        return round(prior_beta, 3), 0.0, n

    cov_xy = float(np.cov(x, y, ddof=0)[0, 1])
    beta_ols = cov_xy / var_x
    corr = float(np.corrcoef(x, y)[0, 1])
    r2 = round(max(0.0, min(1.0, corr * corr)) if math.isfinite(corr) else 0.0, 3)

    lam = n / (n + shrinkage_k)
    beta_shrunk = lam * beta_ols + (1.0 - lam) * prior_beta
    beta_shrunk = max(clip_range[0], min(clip_range[1], beta_shrunk))
    return round(beta_shrunk, 3), r2, n


def estimate_universe_betas(ohlcv_map: dict[str, pd.DataFrame]) -> dict[str, dict[str, Any]]:
    """
    Compute empirical shrunk betas for every equity in `ohlcv_map` against:
    - Domestic market benchmark (`^NSEI` for IN, `SPY` for US/Global)
    - Brent crude (`BZ=F`)
    - USD/INR (`INR=X`)
    - Fear index (`^INDIAVIX` / `^VIX`)
    - Bellwether domino peers (for dynamic ripple magnitudes in shock_engine)
    """
    rets: dict[str, pd.Series] = {}
    for sym, df in ohlcv_map.items():
        r = _daily_returns(df)
        if r is not None:
            rets[sym] = r

    oil_r = rets.get("BZ=F")
    fx_r = rets.get("INR=X")
    spy_r = rets.get("SPY")
    nifty_r = rets.get("^NSEI")
    us_vix_r = rets.get("^VIX")
    in_vix_r = rets.get("^INDIAVIX")

    out: dict[str, dict[str, Any]] = {}
    for sym, asset_r in rets.items():
        if sym.startswith("^") or sym.endswith(("=F", "=X")):
            continue
        meta = ASSET_MAP.get(sym)
        sec = SECTOR_MAP.get(meta.sector) if meta else None
        oil_prior = sec.oil_beta if sec else 0.0
        mkt_r = nifty_r if (meta and meta.market == "IN") else spy_r
        vix_r = in_vix_r if (meta and meta.market == "IN") else us_vix_r

        mkt_beta, mkt_r2, n_obs = estimate_shrunk_beta(asset_r, mkt_r, prior_beta=1.0)
        oil_beta, oil_r2, _ = estimate_shrunk_beta(asset_r, oil_r, prior_beta=oil_prior, shrinkage_k=80.0)
        fx_beta, _, _ = estimate_shrunk_beta(asset_r, fx_r, prior_beta=0.0, shrinkage_k=80.0)
        vix_beta, _, _ = estimate_shrunk_beta(asset_r, vix_r, prior_beta=-0.05, shrinkage_k=80.0, clip_range=(-1.5, 1.5))

        peer_betas: dict[str, float] = {}
        if meta:
            for peer in meta.domino_peers:
                if peer in rets:
                    sign_prior = -0.30 if (sym in ("BZ=F", "CL=F") and peer in ("INDIGO.NS", "ASIANPAINT.NS", "DAL", "BPCL.NS")) else 0.35
                    pb, _, _ = estimate_shrunk_beta(rets[peer], asset_r, prior_beta=sign_prior, shrinkage_k=60.0, clip_range=(-1.5, 1.5))
                    peer_betas[peer] = pb

        out[sym] = {
            "market_beta_emp": mkt_beta,
            "market_r2": mkt_r2,
            "oil_beta_emp": oil_beta,
            "oil_r2": oil_r2,
            "fx_beta_emp": fx_beta,
            "vix_beta_emp": vix_beta,
            "beta_obs": n_obs,
            "peer_ripples": peer_betas,
        }

    # Also compute commodity/FX/index bellwether ripple betas toward their domino peers
    for macro_sym in ("BZ=F", "CL=F", "GC=F", "INR=X", "^VIX", "^INDIAVIX", "^NSEI", "^NSEBANK"):
        meta = ASSET_MAP.get(macro_sym)
        if not meta or macro_sym not in rets:
            continue
        peer_betas = {}
        for peer in meta.domino_peers:
            if peer in rets:
                sign_prior = -0.35 if (
                    macro_sym in ("^VIX", "^INDIAVIX")
                    or (macro_sym in ("BZ=F", "CL=F") and peer in ("INDIGO.NS", "ASIANPAINT.NS", "DAL", "BPCL.NS"))
                    or (macro_sym == "INR=X" and peer in ("INDIGO.NS", "BPCL.NS"))
                ) else 0.35
                pb, _, _ = estimate_shrunk_beta(rets[peer], rets[macro_sym], prior_beta=sign_prior, shrinkage_k=60.0, clip_range=(-1.5, 1.5))
                peer_betas[peer] = pb
        out[macro_sym] = {"peer_ripples": peer_betas}

    return out
