"""'Already Priced In?' Event Reaction, Pre/Post Shock Drift & Implied-vs-Realized Move."""

from __future__ import annotations

import math
from typing import Any

import numpy as np


def compute_priced_in_analysis(
    symbol: str,
    ohlcv: Any,
    *,
    earnings_info: dict[str, Any] | None = None,
    implied_move_pct: float | None = None,
) -> dict[str, Any]:
    """
    Evaluate whether a stock has already moved ahead of a catalyst or earnings event:
    - Trailing T-1 / T-5 / T-10 / T-20 move vs its own realized 20D volatility
    - Empirical post-shock drift (T+5, T+21) following >= 2.2-sigma 1D gaps in trailing 1Y OHLCV
    - Options-implied move vs average absolute historical shock move (when live options exist)
    - Verdict: ALREADY_PRICED_IN | PARTIALLY_PRICED_IN | FRESH_CATALYST | INSUFFICIENT_DATA
    """
    earn = earnings_info or {}
    if ohlcv is None or getattr(ohlcv, "empty", True) or "Close" not in ohlcv:
        return {
            "symbol": symbol,
            "verdict": "INSUFFICIENT_DATA",
            "reason": "Missing historical OHLCV bars.",
            "pre_event_moves": {},
            "shock_events_count": 0,
            "avg_abs_shock_move_pct": None,
            "avg_post_5d_drift_pct": None,
            "avg_post_21d_drift_pct": None,
            "implied_move_pct": implied_move_pct,
            "implied_vs_realized_ratio": None,
            "days_to_next_earnings": earn.get("days_to_next_earnings"),
            "days_since_earnings": earn.get("days_since_earnings"),
            "eps_surprise_pct": earn.get("eps_surprise_pct"),
            "drift_note": "Historical OHLCV unavailable.",
        }

    closes = ohlcv["Close"].astype(float).replace([np.inf, -np.inf], np.nan).dropna().to_numpy()
    if len(closes) < 40:
        return {
            "symbol": symbol,
            "verdict": "INSUFFICIENT_DATA",
            "reason": "Fewer than 40 observed daily bars.",
            "pre_event_moves": {},
            "shock_events_count": 0,
            "avg_abs_shock_move_pct": None,
            "avg_post_5d_drift_pct": None,
            "avg_post_21d_drift_pct": None,
            "implied_move_pct": implied_move_pct,
            "implied_vs_realized_ratio": None,
            "days_to_next_earnings": earn.get("days_to_next_earnings"),
            "days_since_earnings": earn.get("days_since_earnings"),
            "eps_surprise_pct": earn.get("eps_surprise_pct"),
            "drift_note": "Insufficient bar history.",
        }

    rets = np.diff(closes) / np.maximum(closes[:-1], 1e-8)
    sigma_d = float(np.std(rets[-126:])) if len(rets) >= 20 else float(np.std(rets))
    sigma_d = max(sigma_d, 1e-4)

    def _ret_back(days: int) -> float | None:
        if len(closes) <= days or closes[-1 - days] <= 0:
            return None
        return round(((closes[-1] - closes[-1 - days]) / closes[-1 - days]) * 100.0, 2)

    r1 = _ret_back(1)
    r5 = _ret_back(5)
    r10 = _ret_back(10)
    r20 = _ret_back(20)

    # Identify empirical catalyst-like shocks (|1d ret| >= 2.2 * daily sigma) with forward window
    shock_abs: list[float] = []
    drift_5: list[float] = []
    drift_21: list[float] = []
    for i in range(max(10, len(rets) - 252), len(rets) - 1):
        if abs(rets[i]) >= 2.2 * sigma_d:
            shock_abs.append(abs(rets[i]) * 100.0)
            sgn = 1.0 if rets[i] >= 0 else -1.0
            base_idx = i + 1
            if base_idx + 5 < len(closes):
                d5 = sgn * ((closes[base_idx + 5] - closes[base_idx]) / max(closes[base_idx], 1e-8)) * 100.0
                drift_5.append(d5)
            if base_idx + 21 < len(closes):
                d21 = sgn * ((closes[base_idx + 21] - closes[base_idx]) / max(closes[base_idx], 1e-8)) * 100.0
                drift_21.append(d21)

    avg_shock = round(sum(shock_abs) / len(shock_abs), 2) if shock_abs else None
    avg_d5 = round(sum(drift_5) / len(drift_5), 2) if drift_5 else None
    avg_d21 = round(sum(drift_21) / len(drift_21), 2) if drift_21 else None

    # Normalized pre-move z-score over last 10 sessions (vs sqrt(10) * daily sigma)
    move_10_z = abs((r10 or 0.0) / 100.0) / (sigma_d * math.sqrt(10.0))
    ratio_imp = (
        round(float(implied_move_pct) / avg_shock, 2)
        if (implied_move_pct is not None and implied_move_pct > 0 and avg_shock and avg_shock > 0)
        else None
    )

    if move_10_z >= 1.8 or (ratio_imp is not None and ratio_imp >= 1.35):
        verdict = "ALREADY_PRICED_IN"
        reason = (
            f"Trailing 10D move ({r10:+.2f}%) is {move_10_z:.1f}σ"
            + (f" and options price {ratio_imp:.2f}x typical shock." if ratio_imp is not None else " — high chase risk.")
        )
    elif move_10_z >= 1.0 or (ratio_imp is not None and ratio_imp >= 1.1):
        verdict = "PARTIALLY_PRICED_IN"
        reason = f"Moderate run-up ({r10:+.2f}% / {move_10_z:.1f}σ) — prefer defined-risk entries or pullbacks."
    else:
        verdict = "FRESH_CATALYST"
        reason = f"Contained 10D move ({r10:+.2f}% / {move_10_z:.1f}σ) — catalyst not yet stretched."

    return {
        "symbol": symbol,
        "verdict": verdict,
        "reason": reason,
        "move_10d_zscore": round(move_10_z, 2),
        "daily_vol_pct": round(sigma_d * 100.0, 2),
        "pre_event_moves": {"t_1d_pct": r1, "t_5d_pct": r5, "t_10d_pct": r10, "t_20d_pct": r20},
        "shock_events_count": len(shock_abs),
        "avg_abs_shock_move_pct": avg_shock,
        "avg_post_5d_drift_pct": avg_d5,
        "avg_post_21d_drift_pct": avg_d21,
        "implied_move_pct": round(float(implied_move_pct), 2) if implied_move_pct is not None else None,
        "implied_vs_realized_ratio": ratio_imp,
        "days_to_next_earnings": earn.get("days_to_next_earnings"),
        "days_since_earnings": earn.get("days_since_earnings"),
        "eps_surprise_pct": earn.get("eps_surprise_pct"),
        "drift_note": "Post-shock drift measured on trailing 1Y >=2.2σ daily moves (positive = continuation, negative = fade).",
    }
