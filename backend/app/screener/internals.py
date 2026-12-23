"""Market Internals: Breadth (% > 20/50/200 DMA), Pairwise Correlation Regime, Sector RRG & Risk Posture."""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd


def _close_series(df: Any) -> pd.Series | None:
    if df is None or getattr(df, "empty", True) or "Close" not in df:
        return None
    s = df["Close"].astype(float).replace([np.inf, -np.inf], np.nan).dropna()
    return s if len(s) >= 22 else None


def _rrg_point(asset_close: pd.Series, bench_close: pd.Series) -> dict[str, Any] | None:
    """Compute JdK-style simplified Relative Strength (RS-Ratio & RS-Momentum) centered at 100."""
    aligned = pd.concat([asset_close.rename("a"), bench_close.rename("b")], axis=1, join="inner").dropna()
    if len(aligned) < 65:
        return None
    rs = (aligned["a"] / aligned["b"]).replace([np.inf, -np.inf], np.nan).dropna()
    if len(rs) < 65:
        return None
    rs_ma = rs.rolling(60).mean()
    rs_std = rs.rolling(60).std().replace(0, np.nan)
    rs_ratio = (100.0 + ((rs - rs_ma) / rs_std) * 2.0).dropna()
    if len(rs_ratio) < 12:
        return None
    mom_base = rs_ratio.rolling(10).mean()
    mom_std = rs_ratio.rolling(10).std().replace(0, np.nan)
    rs_mom = (100.0 + ((rs_ratio - mom_base) / mom_std) * 2.0).dropna()
    if rs_mom.empty:
        return None
    x = float(rs_ratio.iloc[-1])
    y = float(rs_mom.iloc[-1])
    if not (math.isfinite(x) and math.isfinite(y)):
        return None
    x = max(92.0, min(108.0, x))
    y = max(92.0, min(108.0, y))
    if x >= 100 and y >= 100:
        quad = "LEADING"
    elif x >= 100 and y < 100:
        quad = "WEAKENING"
    elif x < 100 and y < 100:
        quad = "LAGGING"
    else:
        quad = "IMPROVING"
    # Tail of last 5 weekly-ish observations (step 5) for trajectory context
    common = pd.concat([rs_ratio.rename("x"), rs_mom.rename("y")], axis=1, join="inner").dropna()
    tail = [
        {"x": round(max(92.0, min(108.0, float(r.x))), 2), "y": round(max(92.0, min(108.0, float(r.y))), 2)}
        for r in common.iloc[::5].tail(5).itertuples()
    ]
    return {"rs_ratio": round(x, 2), "rs_momentum": round(y, 2), "quadrant": quad, "tail": tail}


def compute_market_internals(
    ohlcv_map: dict[str, Any],
    asset_map: dict[str, Any],
    *,
    regime: str = "ELEVATED",
    crisis_prob: float = 0.0,
) -> dict[str, Any]:
    """
    Compute live market internals strictly from observed daily OHLCV bars:
    - Breadth (% equities > 20 / 50 / 200 DMA, Advance/Decline 1D, 52W High/Low balance)
    - Rolling 21D average pairwise stock correlation (macro vs stock-picker regime)
    - Relative Rotation Graph (RRG) coordinates per sector vs SPY / NIFTY
    - Risk Posture throttle (`FULL 1.0x`, `REDUCED 0.5x`, `DEFENSIVE 0.25x`)
    """
    equity_syms: list[str] = []
    returns_by_mkt: dict[str, dict[str, pd.Series]] = {"US": {}, "IN": {}}
    sector_closes: dict[tuple[str, str], list[pd.Series]] = {}

    above_20 = above_50 = above_200 = 0
    count_20 = count_50 = count_200 = 0
    adv = dec = new_hi = new_lo = 0

    for sym, df in ohlcv_map.items():
        if sym.startswith("^") or sym.endswith(("=F", "=X")):
            continue
        meta = asset_map.get(sym)
        if meta is None:
            continue
        s = _close_series(df)
        if s is None:
            continue
        equity_syms.append(sym)
        last = float(s.iloc[-1])
        prev = float(s.iloc[-2]) if len(s) >= 2 else last
        if last > prev:
            adv += 1
        elif last < prev:
            dec += 1

        if len(s) >= 20:
            count_20 += 1
            if last > float(s.tail(20).mean()):
                above_20 += 1
        if len(s) >= 50:
            count_50 += 1
            if last > float(s.tail(50).mean()):
                above_50 += 1
        if len(s) >= 200:
            count_200 += 1
            if last > float(s.tail(200).mean()):
                above_200 += 1
        if len(s) >= 220:
            win = s.tail(252)
            if last >= float(win.max()) * 0.98:
                new_hi += 1
            elif last <= float(win.min()) * 1.02:
                new_lo += 1

        r = s.pct_change().replace([np.inf, -np.inf], np.nan).dropna().tail(25)
        if len(r) >= 18:
            mkt = "IN" if meta.market == "IN" else "US"
            returns_by_mkt[mkt][sym] = r
            sector_closes.setdefault((mkt, str(meta.sector)), []).append(s)

    def _pct(num: int, den: int) -> float | None:
        return round((num / den) * 100.0, 1) if den > 0 else None

    # Average 21D pairwise stock correlation across domestic peers.
    avg_corr_all: list[float] = []
    corr_by_market: dict[str, float | None] = {}
    for mkt in ("US", "IN"):
        bucket = returns_by_mkt[mkt]
        if len(bucket) >= 4:
            df_r = pd.concat([v.rename(k) for k, v in bucket.items()], axis=1, join="outer").tail(21)
            cm = df_r.corr(min_periods=15).to_numpy(dtype=float)
            tri = cm[np.triu_indices_from(cm, k=1)]
            valid = tri[np.isfinite(tri)]
            if len(valid) >= 3:
                m_val = round(float(np.mean(valid)), 3)
                corr_by_market[mkt] = m_val
                avg_corr_all.append(m_val)
            else:
                corr_by_market[mkt] = None
        else:
            corr_by_market[mkt] = None

    avg_corr = round(sum(avg_corr_all) / len(avg_corr_all), 3) if avg_corr_all else None
    if avg_corr is None:
        corr_regime = "UNKNOWN"
    elif avg_corr >= 0.65:
        corr_regime = "MACRO_CORRELATION"
    elif avg_corr >= 0.45:
        corr_regime = "MIXED_DISPERSION"
    else:
        corr_regime = "STOCK_PICKERS_MARKET"

    # Sector Relative Rotation Graph (equal-weighted sector basket vs domestic benchmark).
    rrg_points: list[dict[str, Any]] = []
    benches = {"US": _close_series(ohlcv_map.get("SPY")), "IN": _close_series(ohlcv_map.get("^NSEI"))}
    for (mkt, sec), series_list in sorted(sector_closes.items()):
        bench = benches.get(mkt)
        if bench is None or not series_list:
            continue
        normed = pd.concat([sc / max(float(sc.iloc[0]), 1e-6) for sc in series_list], axis=1, join="inner").dropna()
        if normed.empty:
            continue
        basket = normed.mean(axis=1)
        pt = _rrg_point(basket, bench)
        if pt is not None:
            rrg_points.append({"market": mkt, "sector": sec, "count": len(series_list), **pt})

    pct_50 = _pct(above_50, count_50)
    # Composite Risk Posture throttle combining HMM regime, breadth, and pairwise correlation.
    score = 0
    if regime == "CRISIS" or crisis_prob >= 0.55:
        score += 2
    elif regime == "ELEVATED":
        score += 1
    if pct_50 is not None and pct_50 < 35.0:
        score += 2
    elif pct_50 is not None and pct_50 < 55.0:
        score += 1
    if avg_corr is not None and avg_corr >= 0.65:
        score += 1

    if score >= 4:
        posture, mult, guidance = (
            "DEFENSIVE",
            0.25,
            "Defensive — weak breadth / high macro correlation. Cut size to 0.25x or hold cash/hedges.",
        )
    elif score >= 2:
        posture, mult, guidance = (
            "REDUCED",
            0.50,
            "Selective — mixed internals or elevated stress. Half-size (0.5x) and avoid crowded beta.",
        )
    else:
        posture, mult, guidance = (
            "FULL",
            1.00,
            "Constructive — healthy breadth & dispersion favor normal 1.0x stock-picking risk budget.",
        )

    return {
        "sample_size": len(equity_syms),
        "breadth": {
            "pct_above_20dma": _pct(above_20, count_20),
            "pct_above_50dma": pct_50,
            "pct_above_200dma": _pct(above_200, count_200),
            "advancers": adv,
            "decliners": dec,
            "near_52w_high": new_hi,
            "near_52w_low": new_lo,
        },
        "correlation": {
            "avg_pairwise_21d": avg_corr,
            "us_21d": corr_by_market.get("US"),
            "in_21d": corr_by_market.get("IN"),
            "regime": corr_regime,
        },
        "risk_posture": {
            "label": posture,
            "size_multiplier": mult,
            "guidance": guidance,
            "inputs_score": score,
        },
        "rrg": rrg_points,
    }
