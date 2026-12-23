"""Portfolio Factor X-Ray, Covariance-Aware 1D VaR 95%, Pairwise Correlation Matrix & Marginal Preview."""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd


def _returns_from_ohlcv(ohlcv_map: dict[str, Any], symbol: str, max_obs: int = 126) -> pd.Series | None:
    df = ohlcv_map.get(symbol)
    if df is None or getattr(df, "empty", True) or "Close" not in df:
        return None
    s = df["Close"].astype(float).replace([np.inf, -np.inf], np.nan).dropna()
    if len(s) < 22:
        return None
    r = s.pct_change().replace([np.inf, -np.inf], np.nan).dropna().tail(max_obs)
    return r if len(r) >= 20 else None


def _compute_book_metrics(
    positions: list[dict[str, Any]],
    ohlcv_map: dict[str, Any],
    empirical_betas: dict[str, dict[str, Any]],
    usd_inr_rate: float,
) -> dict[str, Any]:
    """Compute signed factor betas, covariance-based 1D VaR 95%, vol, and pairwise correlations."""
    if not positions:
        return {
            "position_count": 0,
            "gross_notional_inr_equiv": 0.0,
            "net_notional_inr_equiv": 0.0,
            "net_exposure_pct": 0.0,
            "factor_betas": {"market_beta": 0.0, "brent_beta": 0.0, "fx_inrusd_beta": 0.0, "vix_beta": 0.0},
            "portfolio_vol_ann_pct": None,
            "var_95_1d_pct": None,
            "var_95_1d_inr_equiv": None,
            "avg_pairwise_corr": None,
            "crowding_level": "EMPTY",
            "correlation_matrix": {"symbols": [], "matrix": [], "high_pairs": []},
            "warnings": [],
            "data_note": "No open paper positions yet. Use Size & Paper Trade to inspect book risk.",
        }

    # Normalize notionals to INR equivalent so US & IN positions share a single risk basis.
    signed_notionals: dict[str, float] = {}
    gross_inr = 0.0
    net_inr = 0.0
    for p in positions:
        sym = str(p["symbol"]).upper()
        mkt = str(p.get("market") or "US")
        px = float(p.get("last_price") or p.get("avg_entry") or 0.0)
        qty = float(p.get("qty") or 0.0)
        if px <= 0 or qty <= 0:
            continue
        sgn = 1.0 if str(p.get("side") or "LONG").upper() != "SHORT" else -1.0
        n_inr = px * qty * (usd_inr_rate if mkt == "US" else 1.0)
        signed_notionals[sym] = signed_notionals.get(sym, 0.0) + sgn * n_inr
        gross_inr += abs(n_inr)
        net_inr += sgn * n_inr

    if gross_inr <= 0 or not signed_notionals:
        return {
            "position_count": 0,
            "gross_notional_inr_equiv": 0.0,
            "net_notional_inr_equiv": 0.0,
            "net_exposure_pct": 0.0,
            "factor_betas": {"market_beta": 0.0, "brent_beta": 0.0, "fx_inrusd_beta": 0.0, "vix_beta": 0.0},
            "portfolio_vol_ann_pct": None,
            "var_95_1d_pct": None,
            "var_95_1d_inr_equiv": None,
            "avg_pairwise_corr": None,
            "crowding_level": "EMPTY",
            "correlation_matrix": {"symbols": [], "matrix": [], "high_pairs": []},
            "warnings": [],
            "data_note": "Positions have zero notional value.",
        }

    # Signed weights relative to gross notional (tracks factor tilt cleanly even with shorts).
    weights = {sym: n / gross_inr for sym, n in signed_notionals.items()}
    factor_keys = {"market_beta": "market_beta_emp", "brent_beta": "oil_beta_emp",
                   "fx_inrusd_beta": "fx_beta_emp", "vix_beta": "vix_beta_emp"}
    factor_betas: dict[str, float] = {}
    missing_beta_syms = [s for s in weights if s not in empirical_betas]
    for fk, field in factor_keys.items():
        val = 0.0
        for s, w in weights.items():
            fields = empirical_betas.get(s) or {}
            beta = fields.get(field, fields.get(fk))
            val += w * (float(beta) if beta is not None else float(fk == "market_beta"))
        factor_betas[fk] = round(val, 3)

    # Covariance & pairwise correlation from aligned observed returns.
    ret_series: dict[str, pd.Series] = {}
    for sym in sorted(weights):
        rs = _returns_from_ohlcv(ohlcv_map, sym)
        if rs is not None:
            ret_series[sym] = rs

    symbols = list(ret_series.keys())
    matrix: list[list[float | None]] = []
    high_pairs: list[dict[str, Any]] = []
    avg_corr: float | None = None
    vol_ann_pct: float | None = None
    var_95_pct: float | None = None
    var_95_inr: float | None = None
    warnings: list[str] = []

    if len(symbols) >= 1:
        df_ret = pd.concat([ret_series[s].rename(s) for s in symbols], axis=1, join="outer", sort=True).tail(126)
        # Require overlapping days for pairwise stats; fillna(0) only avoided by pairwise cov/corr.
        w_vec = np.array([weights[s] for s in symbols], dtype=float)
        if len(symbols) == 1:
            std_d = float(df_ret[symbols[0]].dropna().std())
            if math.isfinite(std_d) and std_d > 0:
                port_d_vol = abs(w_vec[0]) * std_d
                vol_ann_pct = round(port_d_vol * math.sqrt(252.0) * 100.0, 2)
                var_95_pct = round(1.64485 * port_d_vol * 100.0, 2)
                var_95_inr = round(gross_inr * var_95_pct / 100.0, 0)
            matrix = [[1.0]]
        else:
            corr_df = df_ret.corr(min_periods=20)
            cov_df = df_ret.cov(min_periods=20)
            off_diag: list[float] = []
            for i, si in enumerate(symbols):
                row_out: list[float | None] = []
                for j, sj in enumerate(symbols):
                    cv = corr_df.iloc[i, j]
                    if i == j:
                        row_out.append(1.0)
                    elif cv is not None and math.isfinite(float(cv)):
                        r_val = round(float(cv), 2)
                        row_out.append(r_val)
                        if j > i:
                            off_diag.append(abs(float(cv)))
                            if abs(float(cv)) >= 0.70:
                                high_pairs.append({"a": si, "b": sj, "corr": r_val})
                    else:
                        row_out.append(None)
                matrix.append(row_out)

            if off_diag:
                avg_corr = round(sum(off_diag) / len(off_diag), 2)

            # PSD-safe covariance matrix (missing pairs treated conservatively as 0 covariance).
            cov_mat = cov_df.to_numpy(dtype=float)
            cov_mat = np.where(np.isfinite(cov_mat), cov_mat, 0.0)
            eigvals, eigvecs = np.linalg.eigh(0.5 * (cov_mat + cov_mat.T))
            cov_psd = eigvecs @ np.diag(np.maximum(eigvals, 0.0)) @ eigvecs.T
            port_var_d = float(w_vec @ cov_psd @ w_vec)
            if port_var_d > 0 and math.isfinite(port_var_d):
                port_d_vol = math.sqrt(port_var_d)
                vol_ann_pct = round(port_d_vol * math.sqrt(252.0) * 100.0, 2)
                var_95_pct = round(1.64485 * port_d_vol * 100.0, 2)
                var_95_inr = round(gross_inr * var_95_pct / 100.0, 0)

    high_pairs.sort(key=lambda x: abs(x["corr"]), reverse=True)

    if avg_corr is None:
        crowding = "SINGLE_NAME" if len(weights) == 1 else "INSUFFICIENT_HISTORY"
    elif avg_corr >= 0.65:
        crowding = "HIGH_CROWDING"
        warnings.append(f"High average pairwise correlation ({avg_corr:.2f}) — positions behave like one concentrated bet.")
    elif avg_corr >= 0.45:
        crowding = "MODERATE"
    else:
        crowding = "DIVERSIFIED"

    if high_pairs:
        top = high_pairs[0]
        warnings.append(f"Correlated pair {top['a']} / {top['b']} (r = {top['corr']:+.2f}). Consider trimming or hedging one leg.")
    if abs(factor_betas["brent_beta"]) >= 0.35:
        warnings.append(f"Material crude oil tilt (Brent β = {factor_betas['brent_beta']:+.2f}).")
    if abs(factor_betas["fx_inrusd_beta"]) >= 0.45:
        warnings.append(f"Material USD/INR FX sensitivity (FX β = {factor_betas['fx_inrusd_beta']:+.2f}).")
    if abs(factor_betas["market_beta"]) >= 1.25:
        warnings.append(f"Aggressive net market beta ({factor_betas['market_beta']:+.2f}x).")
    if missing_beta_syms:
        warnings.append(f"Using default market β=1.0 for {len(missing_beta_syms)} symbol(s) outside Core 49 beta table.")

    return {
        "position_count": len(weights),
        "gross_notional_inr_equiv": round(gross_inr, 0),
        "net_notional_inr_equiv": round(net_inr, 0),
        "net_exposure_pct": round((net_inr / gross_inr) * 100.0, 1),
        "factor_betas": factor_betas,
        "portfolio_vol_ann_pct": vol_ann_pct,
        "var_95_1d_pct": var_95_pct,
        "var_95_1d_inr_equiv": var_95_inr,
        "avg_pairwise_corr": avg_corr,
        "crowding_level": crowding,
        "correlation_matrix": {"symbols": symbols, "matrix": matrix, "high_pairs": high_pairs[:8]},
        "warnings": warnings,
        "data_note": "Parametric 1D VaR 95% on INR-normalized gross notional using aligned 126D daily OHLCV (ignores overnight gap risk).",
    }


def compute_portfolio_xray(
    open_positions: list[dict[str, Any]],
    ohlcv_map: dict[str, Any],
    empirical_betas: dict[str, dict[str, Any]],
    *,
    usd_inr_rate: float = 85.0,
) -> dict[str, Any]:
    return _compute_book_metrics(open_positions, ohlcv_map, empirical_betas, usd_inr_rate)


def preview_xray_impact(
    open_positions: list[dict[str, Any]],
    candidate: dict[str, Any],
    ohlcv_map: dict[str, Any],
    empirical_betas: dict[str, dict[str, Any]],
    *,
    usd_inr_rate: float = 85.0,
) -> dict[str, Any]:
    """Compare portfolio factor betas, VaR 95%, and correlation before vs after adding a candidate trade."""
    before = _compute_book_metrics(open_positions, ohlcv_map, empirical_betas, usd_inr_rate)
    after = _compute_book_metrics([*open_positions, candidate], ohlcv_map, empirical_betas, usd_inr_rate)

    # Direct correlation of candidate vs each existing holding
    cand_sym = str(candidate["symbol"]).upper()
    cand_ret = _returns_from_ohlcv(ohlcv_map, cand_sym)
    max_corr: dict[str, Any] | None = None
    if cand_ret is not None:
        for p in open_positions:
            psym = str(p["symbol"]).upper()
            if psym == cand_sym:
                continue
            pr = _returns_from_ohlcv(ohlcv_map, psym)
            if pr is None:
                continue
            aligned = pd.concat([cand_ret.rename("a"), pr.rename("b")], axis=1, join="inner").dropna()
            if len(aligned) >= 20:
                c = float(aligned["a"].corr(aligned["b"]))
                if math.isfinite(c) and (max_corr is None or abs(c) > abs(max_corr["corr"])):
                    max_corr = {"symbol": psym, "corr": round(c, 2)}

    return {
        "before": {
            "factor_betas": before["factor_betas"],
            "var_95_1d_pct": before["var_95_1d_pct"],
            "portfolio_vol_ann_pct": before["portfolio_vol_ann_pct"],
            "avg_pairwise_corr": before["avg_pairwise_corr"],
        },
        "after": {
            "factor_betas": after["factor_betas"],
            "var_95_1d_pct": after["var_95_1d_pct"],
            "portfolio_vol_ann_pct": after["portfolio_vol_ann_pct"],
            "avg_pairwise_corr": after["avg_pairwise_corr"],
        },
        "highest_corr_holding": max_corr,
        "warnings": after["warnings"],
    }
