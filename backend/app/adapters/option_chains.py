"""
Live Option Chain Adapter (yfinance for US/ADR equities & ETFs).
Caches chains for 15 minutes with circuit-breaker protection.
Returns None honestly for unsupported markets (e.g. NSE .NS) or upstream errors so
options_engine.py falls back transparently to SYNTHETIC_FIXTURE.
"""

from __future__ import annotations

import math
import time
from datetime import datetime
from typing import Any

from app.adapters.yahoo import yahoo_session
from app.core.reliability import CircuitRegistry
from app.core.sessions import ET

_CHAIN_CACHE: dict[str, tuple[float, dict[str, Any] | None]] = {}
_CHAIN_TTL_SECONDS = 900.0  # 15 min cache respects Yahoo rate limits


def _safe_int(val: Any) -> int:
    try:
        f = float(val)
        return int(f) if math.isfinite(f) and f > 0 else 0
    except (TypeError, ValueError):
        return 0


def _clean_iv(val: Any, fallback: float) -> float:
    try:
        f = float(val)
        # Yahoo emits 1e-5 / 0.03125 / 0.0625 placeholder IV on illiquid or after-hours contracts
        if math.isfinite(f) and 0.10 <= f <= 3.0:
            return f
    except (TypeError, ValueError):
        pass
    return fallback


def _safe_price(last_val: Any, bid_val: Any = None, ask_val: Any = None) -> float | None:
    try:
        bid = float(bid_val) if bid_val is not None else 0.0
        ask = float(ask_val) if ask_val is not None else 0.0
        if math.isfinite(bid) and math.isfinite(ask) and bid > 0 and ask >= bid:
            return round((bid + ask) / 2.0, 2)
    except (TypeError, ValueError):
        pass
    try:
        last = float(last_val)
        if math.isfinite(last) and last > 0:
            return round(last, 2)
    except (TypeError, ValueError):
        pass
    return None


def _pick_expiry(expirations: tuple[str, ...], preferred_days: int = 14) -> tuple[str, int] | None:
    if not expirations:
        return None
    today = datetime.now(ET).date()
    scored: list[tuple[int, int, str]] = []
    for exp in expirations:
        try:
            d = datetime.strptime(exp, "%Y-%m-%d").date()
        except ValueError:
            continue
        dte = (d - today).days
        if dte < 1:
            continue
        scored.append((abs(dte - preferred_days), dte, exp))
    if not scored:
        return None
    scored.sort(key=lambda x: x[0])
    _, best_dte, best_exp = scored[0]
    return best_exp, best_dte


def get_cached_option_chain(symbol: str, *, preferred_days: int = 14) -> dict[str, Any] | None:
    """Zero-network lookup returning a fresh cached US option chain if already fetched."""
    if not symbol:
        return None
    cached = _CHAIN_CACHE.get(f"{symbol}:{preferred_days}")
    if cached and (time.monotonic() - cached[0]) < _CHAIN_TTL_SECONDS:
        return cached[1]
    return None


def fetch_live_option_chain(
    symbol: str,
    spot_price: float,
    *,
    preferred_days: int = 14,
    fallback_iv: float = 0.25,
    circuits: CircuitRegistry | None = None,
) -> dict[str, Any] | None:
    """
    Fetch real US option chain OI/IV/volume around spot via yfinance.
    Returns dict with oi_rows, expiry_date, days_to_expiry, vol_oi_ratio, atm_iv_pct — or None.
    """
    if (
        not symbol
        or symbol.endswith((".NS", ".BO", "=F", "=X"))
        or symbol.startswith("^")
        or spot_price <= 0
    ):
        return None

    cache_key = f"{symbol}:{preferred_days}"
    now = time.monotonic()
    cached = _CHAIN_CACHE.get(cache_key)
    if cached and (now - cached[0]) < _CHAIN_TTL_SECONDS:
        return cached[1]

    cb = circuits.get("yfinance_options", failure_threshold=4, recovery_seconds=180) if circuits else None
    if cb and not cb.allow():
        return None

    try:
        import yfinance as yf  # type: ignore

        ticker = yf.Ticker(symbol, session=yahoo_session)
        exps = tuple(ticker.options or ())
        picked = _pick_expiry(exps, preferred_days=preferred_days)
        if not picked:
            _CHAIN_CACHE[cache_key] = (now, None)
            return None
        expiry_str, dte = picked
        chain = ticker.option_chain(expiry_str)
        calls_df = chain.calls
        puts_df = chain.puts
        if calls_df is None or puts_df is None or (calls_df.empty and puts_df.empty):
            _CHAIN_CACHE[cache_key] = (now, None)
            return None

        strike_map: dict[float, dict[str, Any]] = {}
        total_vol = 0
        total_oi = 0

        for row in calls_df.itertuples(index=False):
            k = float(getattr(row, "strike", 0.0))
            if not math.isfinite(k) or k <= 0:
                continue
            oi = _safe_int(getattr(row, "openInterest", 0))
            vol = _safe_int(getattr(row, "volume", 0))
            iv = _clean_iv(getattr(row, "impliedVolatility", None), 0.0)
            last_px = _safe_price(getattr(row, "lastPrice", None), getattr(row, "bid", None), getattr(row, "ask", None))
            total_oi += oi
            total_vol += vol
            entry = strike_map.setdefault(k, {"strike": k, "call_oi": 0, "put_oi": 0, "call_iv": fallback_iv, "put_iv": fallback_iv, "call_iv_observed": False, "put_iv_observed": False, "call_vol": 0, "put_vol": 0, "call_last": None, "put_last": None})
            entry["call_oi"] = oi
            entry["call_vol"] = vol
            entry["call_iv"] = iv or fallback_iv
            entry["call_iv_observed"] = iv > 0
            entry["call_last"] = last_px

        for row in puts_df.itertuples(index=False):
            k = float(getattr(row, "strike", 0.0))
            if not math.isfinite(k) or k <= 0:
                continue
            oi = _safe_int(getattr(row, "openInterest", 0))
            vol = _safe_int(getattr(row, "volume", 0))
            iv = _clean_iv(getattr(row, "impliedVolatility", None), 0.0)
            last_px = _safe_price(getattr(row, "lastPrice", None), getattr(row, "bid", None), getattr(row, "ask", None))
            total_oi += oi
            total_vol += vol
            entry = strike_map.setdefault(k, {"strike": k, "call_oi": 0, "put_oi": 0, "call_iv": fallback_iv, "put_iv": fallback_iv, "call_iv_observed": False, "put_iv_observed": False, "call_vol": 0, "put_vol": 0, "call_last": None, "put_last": None})
            entry["put_oi"] = oi
            entry["put_vol"] = vol
            entry["put_iv"] = iv or fallback_iv
            entry["put_iv_observed"] = iv > 0
            entry["put_last"] = last_px

        if total_oi <= 0 or not strike_map:
            _CHAIN_CACHE[cache_key] = (now, None)
            return None

        # Keep the 19 strikes closest to spot so walls/Max Pain/charts stay crisp & focused
        ordered = sorted(strike_map.values(), key=lambda x: abs(x["strike"] - spot_price))[:19]
        ordered.sort(key=lambda x: x["strike"])

        # Compute ATM IV from the 2 strikes closest to spot
        nearest = sorted(ordered, key=lambda x: abs(x["strike"] - spot_price))[:2]
        iv_samples = [r[key] for r in nearest for key in ("call_iv", "put_iv") if r.get(key + "_observed")]
        atm_iv_pct = round(sum(iv_samples) / len(iv_samples) * 100.0, 2) if iv_samples else None
        vol_oi_ratio = round(min(10.0, total_vol / max(total_oi, 1)), 2)

        result = {
            "oi_rows": ordered,
            "expiry_date": expiry_str,
            "days_to_expiry": dte,
            "atm_iv_pct": atm_iv_pct,
            "vol_oi_ratio": vol_oi_ratio,
            "total_oi": total_oi,
            "total_vol": total_vol,
        }
        _CHAIN_CACHE[cache_key] = (now, result)
        if cb:
            cb.record_success()
        return result
    except Exception as exc:  # noqa: BLE001 — third-party network/parser boundary
        if cb:
            cb.record_failure(type(exc).__name__)
        _CHAIN_CACHE[cache_key] = (now, None)
        return None
