"""
Free PEAD / SUE & Analyst EPS Revision Momentum Adapter (US + India via yfinance).

Computes strictly point-in-time historical earnings surprises (reported date <= today)
without leaking future announcements into signals:
- SUE (Standardized Unexpected Earnings): (Actual - Estimate) / std(prior errors)
- Active PEAD window flag (0 <= days_since_earnings <= 60)
- Next upcoming earnings date (binary event-risk / blackout warning)
- 30-day Analyst Revision Breadth: (Up - Down) / (Up + Down) in [-1, +1]
- 30-day Consensus EPS Trend change %
"""

from __future__ import annotations

import logging
import math
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any

import pandas as pd

from app.adapters.yahoo import yahoo_session
from app.core.rate_limit import get_cached_payload, is_rate_limit_error, rate_limits, set_cached_payload

logger = logging.getLogger(__name__)

_EARNINGS_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_CACHE_TTL_SECONDS = 24 * 3600.0


def _clean_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        f = float(val)
        return f if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def _normalize_dt_utc(idx_val: Any) -> datetime | None:
    try:
        ts = pd.Timestamp(idx_val)
        if ts.tzinfo is None:
            return ts.to_pydatetime().replace(tzinfo=UTC)
        return ts.to_pydatetime().astimezone(UTC)
    except Exception:  # noqa: BLE001
        return None


def parse_earnings_payload(
    *,
    earnings_dates: pd.DataFrame | None,
    eps_revisions: pd.DataFrame | None,
    eps_trend: pd.DataFrame | None,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Pure deterministic parser for PEAD/SUE, revision breadth & upcoming earnings risk."""
    now = now_utc or datetime.now(UTC)
    out: dict[str, Any] = {
        "has_earnings_data": False,
        "last_earnings_date": None,
        "days_since_earnings": None,
        "in_pead_window": False,
        "next_earnings_date": None,
        "days_to_next_earnings": None,
        "last_eps_estimate": None,
        "last_eps_actual": None,
        "eps_surprise_pct": None,
        "sue_score": None,
        "eps_rev_up_30d": None,
        "eps_rev_down_30d": None,
        "eps_rev_breadth_30d": None,
        "eps_trend_30d_pct": None,
        "pead_signal": "NO_DATA",
    }

    # --- 1. Historical Surprise & SUE + Next Earnings Date ---
    if earnings_dates is not None and not earnings_dates.empty:
        past_rows: list[tuple[datetime, float, float, float | None]] = []
        future_dates: list[datetime] = []
        for idx, row in earnings_dates.iterrows():
            dt = _normalize_dt_utc(idx)
            if dt is None:
                continue
            est = _clean_float(row.get("EPS Estimate"))
            act = _clean_float(row.get("Reported EPS"))
            surp = _clean_float(row.get("Surprise(%)"))
            if dt > now:
                future_dates.append(dt)
            elif est is not None and act is not None:
                past_rows.append((dt, est, act, surp))

        if future_dates:
            nxt = min(future_dates)
            out["next_earnings_date"] = nxt.date().isoformat()
            out["days_to_next_earnings"] = max(0, (nxt - now).days)

        if past_rows:
            past_rows.sort(key=lambda r: r[0], reverse=True)
            last_dt, last_est, last_act, last_surp = past_rows[0]
            days_since = max(0, (now - last_dt).days)
            errors = [act - est for _, est, act, _ in past_rows[:8]]
            sue: float | None = None
            if len(errors) >= 3:
                s = pd.Series(errors, dtype=float)
                std_err = float(s.std(ddof=1))
                if math.isfinite(std_err) and std_err > 1e-6:
                    sue = round(max(-5.0, min(5.0, errors[0] / std_err)), 2)

            if last_surp is None and abs(last_est) > 1e-4:
                last_surp = round(((last_act - last_est) / abs(last_est)) * 100.0, 2)
            elif last_surp is not None:
                last_surp = round(last_surp, 2)

            out.update(
                {
                    "has_earnings_data": True,
                    "last_earnings_date": last_dt.date().isoformat(),
                    "days_since_earnings": days_since,
                    "in_pead_window": days_since <= 60,
                    "last_eps_estimate": round(last_est, 3),
                    "last_eps_actual": round(last_act, 3),
                    "eps_surprise_pct": last_surp,
                    "sue_score": sue,
                }
            )

    # --- 2. Analyst Revision Breadth (prefer current-year '0y' row, fallback '0q') ---
    def _pick_period(df: pd.DataFrame | None) -> pd.Series | None:
        if df is None or df.empty:
            return None
        for key in ("0y", "+1y", "0q"):
            if key in df.index:
                return df.loc[key]
        return df.iloc[0]

    rev_row = _pick_period(eps_revisions)
    if rev_row is not None:
        up30 = _clean_float(rev_row.get("upLast30days"))
        dn30 = _clean_float(rev_row.get("downLast30days"))
        if up30 is not None or dn30 is not None:
            u = int(max(0, round(up30 or 0)))
            d = int(max(0, round(dn30 or 0)))
            total = u + d
            out["has_earnings_data"] = True
            out["eps_rev_up_30d"] = u
            out["eps_rev_down_30d"] = d
            out["eps_rev_breadth_30d"] = round((u - d) / total, 2) if total > 0 else 0.0

    # --- 3. Consensus EPS Trend (30D drift %) ---
    trend_row = _pick_period(eps_trend)
    if trend_row is not None:
        cur = _clean_float(trend_row.get("current"))
        ago30 = _clean_float(trend_row.get("30daysAgo"))
        if cur is not None and ago30 is not None and abs(ago30) > 1e-4:
            out["has_earnings_data"] = True
            out["eps_trend_30d_pct"] = round(max(-100.0, min(100.0, (cur - ago30) / abs(ago30) * 100.0)), 2)

    # --- 4. Classify PEAD Signal ---
    if out["has_earnings_data"]:
        sue = out["sue_score"]
        surp = out["eps_surprise_pct"]
        breadth = out["eps_rev_breadth_30d"]
        in_win = bool(out["in_pead_window"])
        pos_surp = (sue is not None and sue >= 0.8) or (surp is not None and surp >= 5.0)
        neg_surp = (sue is not None and sue <= -0.8) or (surp is not None and surp <= -5.0)
        if (pos_surp and in_win and (breadth is None or breadth >= 0)) or (breadth is not None and breadth >= 0.5):
            out["pead_signal"] = "POSITIVE_DRIFT"
        elif (neg_surp and in_win and (breadth is None or breadth <= 0)) or (breadth is not None and breadth <= -0.5):
            out["pead_signal"] = "NEGATIVE_DRIFT"
        else:
            out["pead_signal"] = "NEUTRAL"

    return out


def _fetch_one_earnings(symbol: str) -> dict[str, Any]:
    if symbol.startswith("^") or symbol.endswith(("=F", "=X")):
        return {}
    now = time.monotonic()
    cached = _EARNINGS_CACHE.get(symbol)
    if cached and (now - cached[0]) < _CACHE_TTL_SECONDS:
        return cached[1]
    l2 = get_cached_payload("yfinance_info", symbol, "earnings")
    if isinstance(l2, dict) and l2.get("has_earnings_data"):
        _EARNINGS_CACHE[symbol] = (now, l2)
        return l2
    bucket = rate_limits.get("yfinance_info")
    if not bucket.acquire_sync(max_wait_seconds=6.0):
        stale = get_cached_payload("yfinance_info", symbol, "earnings", allow_stale=True)
        return stale if isinstance(stale, dict) else {}
    try:
        import yfinance as yf  # type: ignore

        tk = yf.Ticker(symbol, session=yahoo_session)
        ed = None
        revs = None
        trend = None
        try:
            ed = tk.get_earnings_dates(limit=12)
        except Exception:  # noqa: BLE001
            ed = None
        try:
            revs = tk.eps_revisions
        except Exception:  # noqa: BLE001
            revs = None
        try:
            trend = tk.eps_trend
        except Exception:  # noqa: BLE001
            trend = None

        parsed = parse_earnings_payload(earnings_dates=ed, eps_revisions=revs, eps_trend=trend)
        if parsed.get("has_earnings_data"):
            _EARNINGS_CACHE[symbol] = (now, parsed)
            set_cached_payload("yfinance_info", symbol, "earnings", parsed, ttl_seconds=_CACHE_TTL_SECONDS)
        return parsed
    except Exception as exc:  # noqa: BLE001
        if is_rate_limit_error(exc):
            bucket.record_rate_limit(60.0)
        logger.debug("Earnings/PEAD unavailable for %s: %s", symbol, type(exc).__name__)
        stale = get_cached_payload("yfinance_info", symbol, "earnings", allow_stale=True)
        return stale if isinstance(stale, dict) else {}


def fetch_earnings_batch(symbols: list[str], *, max_workers: int = 2) -> dict[str, dict[str, Any]]:
    """Rate-limited L1/L2 cached fetch of PEAD/SUE & analyst revision signals for equities."""
    eq_syms = [s for s in dict.fromkeys(symbols) if not (s.startswith("^") or s.endswith(("=F", "=X")))]
    if not eq_syms:
        return {}
    with ThreadPoolExecutor(max_workers=max(1, min(4, max_workers))) as pool:
        return dict(zip(eq_syms, pool.map(_fetch_one_earnings, eq_syms), strict=True))


def compute_pit_sue_at_date(
    history: list[tuple[str, float, float]] | None,
    as_of_date: Any,
    *,
    pead_window_days: int = 60,
) -> float:
    """
    Strictly point-in-time PEAD/SUE score evaluated at `as_of_date`.
    `history` items are `(reported_date_iso, eps_estimate, eps_actual)`.
    Ignores any release strictly after `as_of_date` and decays linearly to 0 outside `pead_window_days`.
    """
    if not history:
        return float("nan")
    try:
        ref = pd.Timestamp(as_of_date).date()
    except Exception:  # noqa: BLE001
        return float("nan")

    eligible: list[tuple[Any, float, float]] = []
    for dt_str, est, act in history:
        try:
            d = pd.Timestamp(dt_str).date()
        except (TypeError, ValueError):
            logger.debug("Skipping unparseable earnings date %r", dt_str)
            continue
        if d <= ref and math.isfinite(est) and math.isfinite(act):
            eligible.append((d, float(est), float(act)))

    if not eligible:
        return float("nan")

    eligible.sort(key=lambda r: r[0], reverse=True)
    last_d = eligible[0][0]
    days_since = (ref - last_d).days
    if days_since > pead_window_days:
        return 0.0

    errors = [act - est for _, est, act in eligible[:9]]
    # Use strictly prior surprises as the volatility denominator once >=4 releases exist (Bernard-Thomas SUE)
    denom_errors = errors[1:9] if len(errors) >= 4 else errors
    if len(denom_errors) < 3:
        return float("nan")
    std_err = float(pd.Series(denom_errors, dtype=float).std(ddof=1))
    if not math.isfinite(std_err) or std_err <= 1e-6:
        return float("nan")
    raw_sue = max(-5.0, min(5.0, errors[0] / std_err))
    decay = max(0.0, 1.0 - (days_since / max(1, pead_window_days)))
    return round(raw_sue * decay, 4)


def fetch_earnings_history_batch(
    symbols: list[str],
    *,
    limit: int = 24,
    max_workers: int = 6,
) -> dict[str, list[tuple[str, float, float]]]:
    """Fetch historical `(reported_date_iso, eps_est, eps_act)` tuples for offline PIT training."""
    import yfinance as yf  # type: ignore

    eq_syms = [s for s in dict.fromkeys(symbols) if not (s.startswith("^") or s.endswith(("=F", "=X")))]
    if not eq_syms:
        return {}

    def _one(sym: str) -> list[tuple[str, float, float]]:
        try:
            ed = yf.Ticker(sym, session=yahoo_session).get_earnings_dates(limit=limit)
            if ed is None or ed.empty:
                return []
            rows: list[tuple[str, float, float]] = []
            for idx, row in ed.iterrows():
                dt = _normalize_dt_utc(idx)
                est = _clean_float(row.get("EPS Estimate"))
                act = _clean_float(row.get("Reported EPS"))
                if dt is not None and est is not None and act is not None:
                    rows.append((dt.date().isoformat(), est, act))
            return rows
        except Exception as exc:  # noqa: BLE001
            logger.debug("Earnings history unavailable for %s: %s", sym, type(exc).__name__)
            return []

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        pairs = zip(eq_syms, pool.map(_one, eq_syms), strict=True)
        return {sym: rows for sym, rows in pairs if rows}


def clear_earnings_cache() -> None:
    _EARNINGS_CACHE.clear()
