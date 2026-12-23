"""
Deterministic Fundamental, Valuation, Safety, Composite Scores & Plain-English ELI10 Checklist.
Reverse-engineered from Screener.in, Koyfin, Tickertape, Trendlyne & Simply Wall St.
Fetches cached live Yahoo Finance .info snapshots (6h TTL). Returns None honestly when unavailable.
"""

from __future__ import annotations

import logging
import math
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from app.adapters.yahoo import yahoo_session
from app.core.rate_limit import get_cached_payload, is_rate_limit_error, rate_limits, set_cached_payload

# In-memory L1 hot cache on top of persistent SQLite L2 cache (7d TTL)
_FUND_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_CACHE_TTL_SECONDS = 7 * 24 * 3600


def _clean_num(val: Any, *, scale: float = 1.0, positive_only: bool = False) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        f = float(val) * scale
        if not math.isfinite(f):
            return None
        if positive_only and f <= 0:
            return None
        return round(f, 2)
    except (TypeError, ValueError):
        return None


def _fetch_one_info(symbol: str) -> dict[str, Any]:
    if symbol.startswith("^") or symbol.endswith(("=F", "=X")):
        return {}
    now = time.time()
    cached = _FUND_CACHE.get(symbol)
    if cached and (now - cached[0]) < _CACHE_TTL_SECONDS:
        return cached[1]
    l2 = get_cached_payload("yfinance_info", symbol, "fundamentals")
    if isinstance(l2, dict) and l2:
        _FUND_CACHE[symbol] = (now, l2)
        return l2
    bucket = rate_limits.get("yfinance_info")
    if not bucket.acquire_sync(max_wait_seconds=6.0):
        stale = get_cached_payload("yfinance_info", symbol, "fundamentals", allow_stale=True)
        return stale if isinstance(stale, dict) else {}
    try:
        import yfinance as yf  # type: ignore

        info = yf.Ticker(symbol, session=yahoo_session).info or {}
        if info:
            _FUND_CACHE[symbol] = (now, info)
            set_cached_payload("yfinance_info", symbol, "fundamentals", info, ttl_seconds=_CACHE_TTL_SECONDS)
        return info
    except Exception as exc:  # noqa: BLE001 — third-party boundary
        if is_rate_limit_error(exc):
            bucket.record_rate_limit(60.0)
            logging.getLogger(__name__).warning("Yahoo 429 on fundamentals %s; cooling down 60s", symbol)
        else:
            logging.getLogger(__name__).debug("Yahoo fundamentals unavailable for %s: %s", symbol, type(exc).__name__)
        stale = get_cached_payload("yfinance_info", symbol, "fundamentals", allow_stale=True)
        return stale if isinstance(stale, dict) else {}


def fetch_fundamentals_batch(symbols: list[str], *, max_workers: int = 2) -> dict[str, dict[str, Any]]:
    """Rate-limited L1/L2 cached fetch of fundamental info dicts for equities."""
    eq_syms = [s for s in symbols if not (s.startswith("^") or s.endswith(("=F", "=X")))]
    with ThreadPoolExecutor(max_workers=max(1, min(4, max_workers))) as pool:
        return dict(zip(eq_syms, pool.map(_fetch_one_info, eq_syms), strict=True))


def compute_fundamentals_snapshot(
    symbol: str,
    info: dict[str, Any] | None,
    *,
    spot_price: float,
    currency: str,
    tech_score: int = 0,
    market: str = "US",
) -> dict[str, Any]:
    """Build Screener.in / Koyfin / Tickertape / SWS fundamental & plain-English verdict snapshot."""
    d = info or {}
    has_data = bool(d and (d.get("marketCap") or d.get("trailingPE") or d.get("priceToBook")))

    mkt_cap_raw = _clean_num(d.get("marketCap"), positive_only=True)
    # Friendly base unit: USD B for US/Global, INR Cr (approx 1e7) for India
    mkt_cap_unit = "Cr" if currency == "INR" else "B"
    mkt_cap_display = (
        round(mkt_cap_raw / 1e7, 0) if (mkt_cap_raw and currency == "INR") else (round(mkt_cap_raw / 1e9, 2) if mkt_cap_raw else None)
    )

    pe_ttm = _clean_num(d.get("trailingPE"), positive_only=True)
    forward_pe = _clean_num(d.get("forwardPE"), positive_only=True)
    peg = _clean_num(d.get("pegRatio"), positive_only=True)
    pb = _clean_num(d.get("priceToBook"), positive_only=True)
    ps = _clean_num(d.get("priceToSalesTrailing12Months"), positive_only=True)
    ev_ebitda = _clean_num(d.get("enterpriseToEbitda"), positive_only=True)
    eps = _clean_num(d.get("trailingEps"))
    bvps = _clean_num(d.get("bookValue"))
    fcf_raw = _clean_num(d.get("freeCashflow"))
    fcf_yield_pct = (
        round((fcf_raw / mkt_cap_raw) * 100.0, 2) if (fcf_raw is not None and mkt_cap_raw and mkt_cap_raw > 0) else None
    )

    div_raw = _clean_num(d.get("dividendYield"))
    dividend = _clean_num(d.get("dividendRate"))
    # Prefer a direct ratio to guessing the units of a small yield.
    if dividend is not None and spot_price > 0:
        div_yield_pct = round(dividend / spot_price * 100, 2)
    elif div_raw is not None and div_raw < 0.25:
        div_yield_pct = _clean_num(d.get("dividendYield"), scale=100.0)
    else:
        div_yield_pct = div_raw

    roe_pct = _clean_num(d.get("returnOnEquity"), scale=100.0)
    roa_pct = _clean_num(d.get("returnOnAssets"), scale=100.0)
    opm_pct = _clean_num(d.get("operatingMargins"), scale=100.0)
    net_margin_pct = _clean_num(d.get("profitMargins"), scale=100.0)

    # Yahoo returns debtToEquity in percentage (e.g. 42.5 means 0.425x)
    de_raw = _clean_num(d.get("debtToEquity"))
    debt_to_equity = round(de_raw / 100.0, 2) if de_raw is not None else None
    current_ratio = _clean_num(d.get("currentRatio"), positive_only=True)
    beta = _clean_num(d.get("beta"))
    rev_growth_pct = _clean_num(d.get("revenueGrowth"), scale=100.0)
    earn_growth_pct = _clean_num(d.get("earningsGrowth"), scale=100.0)
    short_pct_float = _clean_num(d.get("shortPercentOfFloat"), scale=100.0)
    inst_own_pct = _clean_num(d.get("heldPercentInstitutions"), scale=100.0)
    insider_own_pct = _clean_num(d.get("heldPercentInsiders"), scale=100.0)
    payout_ratio_pct = _clean_num(d.get("payoutRatio"), scale=100.0)
    target_mean = _clean_num(d.get("targetMeanPrice"), positive_only=True)
    analyst_upside_pct = (
        round((target_mean - spot_price) / spot_price * 100.0, 1) if (target_mean and spot_price > 0) else None
    )

    # Graham Number: sqrt(22.5 * EPS * BVPS)
    graham_number = (
        round(math.sqrt(22.5 * eps * bvps), 2) if (eps and bvps and eps > 0 and bvps > 0) else None
    )
    graham_discount_pct = (
        round((graham_number - spot_price) / graham_number * 100.0, 1) if (graham_number and graham_number > 0) else None
    )

    # Piotroski-style Health Score (0-9 based on available live checks)
    p_checks = [
        (roa_pct is not None and roa_pct > 0),
        (fcf_raw is not None and fcf_raw > 0),
        (roe_pct is not None and roe_pct > 10),
        (opm_pct is not None and opm_pct > 10),
        (debt_to_equity is not None and debt_to_equity < 0.8),
        (current_ratio is not None and current_ratio >= 1.2),
        (rev_growth_pct is not None and rev_growth_pct > 0),
        (earn_growth_pct is not None and earn_growth_pct > 0),
        (net_margin_pct is not None and net_margin_pct > 8),
    ]
    piotroski_score = sum(1 for x in p_checks if x) if has_data else None

    # 5-Axis Simply Wall St style Snowflake + Trendlyne DVM (0-100)
    def _clamp(v: float) -> int:
        return int(max(10, min(98, round(v))))

    val_score = 50
    if has_data:
        vs = 55.0
        if pe_ttm is not None:
            vs += 22 if pe_ttm < 18 else (10 if pe_ttm < 28 else (-15 if pe_ttm > 50 else -5))
        if fcf_yield_pct is not None:
            vs += 15 if fcf_yield_pct > 4 else (-10 if fcf_yield_pct < 0 else 0)
        if peg is not None and peg < 1.3:
            vs += 12
        val_score = _clamp(vs)

    growth_score = 50
    if has_data:
        gs = 45.0
        if rev_growth_pct is not None:
            gs += max(-25, min(30, rev_growth_pct * 1.1))
        if earn_growth_pct is not None:
            gs += max(-20, min(25, earn_growth_pct * 0.6))
        growth_score = _clamp(gs)

    prof_score = 50
    if has_data:
        ps_v = 40.0
        if roe_pct is not None:
            ps_v += max(-20, min(35, roe_pct * 1.1))
        if opm_pct is not None:
            ps_v += max(-15, min(25, opm_pct * 0.9))
        prof_score = _clamp(ps_v)

    health_score = 50
    if has_data:
        hs = 60.0
        if debt_to_equity is not None:
            hs += 22 if debt_to_equity < 0.2 else (10 if debt_to_equity < 0.6 else (-22 if debt_to_equity > 1.5 else -5))
        if current_ratio is not None:
            hs += 14 if current_ratio >= 1.5 else (-14 if current_ratio < 1.0 else 0)
        if fcf_raw is not None and fcf_raw > 0:
            hs += 10
        health_score = _clamp(hs)

    mom_score = _clamp(50 + tech_score * 0.45)
    quality_score = _clamp(prof_score * 0.35 + health_score * 0.35 + growth_score * 0.30) if has_data else 0

    # Traffic-light Checklists (Tickertape / Simply Wall St style)
    checks: list[dict[str, str]] = []
    if has_data:
        checks.append({
            "label": "Valuation",
            "status": "PASS" if (pe_ttm and pe_ttm < 25) else ("FLAG" if (pe_ttm and pe_ttm > 55) else "WATCH"),
            "detail": f"P/E {pe_ttm:.1f}x" if pe_ttm else "N/M (negative or ETF)",
        })
        checks.append({
            "label": "Profitability",
            "status": "PASS" if (roe_pct and roe_pct >= 15) else ("FLAG" if (roe_pct is not None and roe_pct < 5) else "WATCH"),
            "detail": f"ROE {roe_pct:.1f}%" if roe_pct is not None else "No ROE reported",
        })
        checks.append({
            "label": "Debt Safety",
            "status": "PASS" if (debt_to_equity is not None and debt_to_equity < 0.5) else ("FLAG" if (debt_to_equity is not None and debt_to_equity > 1.5) else "WATCH"),
            "detail": f"D/E {debt_to_equity:.2f}x" if debt_to_equity is not None else "N/A",
        })
        checks.append({
            "label": "Cash Flow",
            "status": "PASS" if (fcf_raw and fcf_raw > 0) else ("FLAG" if (fcf_raw is not None and fcf_raw < 0) else "WATCH"),
            "detail": f"FCF Yield {fcf_yield_pct:.1f}%" if fcf_yield_pct is not None else "Not reported",
        })
        checks.append({
            "label": "Momentum",
            "status": "PASS" if tech_score >= 20 else ("FLAG" if tech_score <= -25 else "WATCH"),
            "detail": f"Tech score {tech_score:+d}",
        })
    else:
        checks.append({"label": "Data Mode", "status": "WATCH", "detail": "Fundamental feed unavailable (ETF/cached)"})
        checks.append({
            "label": "Momentum",
            "status": "PASS" if tech_score >= 20 else ("FLAG" if tech_score <= -25 else "WATCH"),
            "detail": f"Tech score {tech_score:+d}",
        })

    # Deterministic Plain-English Pros & Cons (ZERO LLM!)
    pros: list[str] = []
    cons: list[str] = []
    if debt_to_equity is not None and debt_to_equity <= 0.1:
        pros.append(f"Virtually debt-free balance sheet (Debt/Equity {debt_to_equity:.2f}x).")
    elif debt_to_equity is not None and debt_to_equity >= 1.5:
        cons.append(f"Elevated leverage (Debt/Equity {debt_to_equity:.2f}x) — sensitive to higher interest rates.")
    if roe_pct is not None and roe_pct >= 18:
        pros.append(f"Strong shareholder returns (ROE {roe_pct:.1f}%).")
    elif roe_pct is not None and roe_pct < 6:
        cons.append(f"Weak return on equity (ROE {roe_pct:.1f}%).")
    if fcf_yield_pct is not None and fcf_yield_pct >= 3.5:
        pros.append(f"Healthy cash generation (FCF yield {fcf_yield_pct:.1f}%).")
    elif fcf_raw is not None and fcf_raw < 0:
        cons.append("Negative free cash flow over trailing twelve months.")
    if rev_growth_pct is not None and rev_growth_pct >= 15:
        pros.append(f"Strong revenue expansion ({rev_growth_pct:+.1f}% YoY).")
    elif rev_growth_pct is not None and rev_growth_pct < 0:
        cons.append(f"Revenue contracting ({rev_growth_pct:+.1f}% YoY).")
    if pe_ttm is not None and pe_ttm > 50:
        cons.append(f"Rich valuation multiple (P/E {pe_ttm:.1f}x) leaves less room for disappointment.")
    if graham_discount_pct is not None and graham_discount_pct > 10:
        pros.append(f"Trading {graham_discount_pct:.0f}% below conservative Graham intrinsic value ({graham_number:,.2f}).")
    if div_yield_pct is not None and div_yield_pct >= 2.5:
        pros.append(f"Meaningful dividend yield ({div_yield_pct:.2f}%).")
    if short_pct_float is not None and short_pct_float >= 8:
        cons.append(f"Elevated short interest ({short_pct_float:.1f}% of float) — high squeeze/volatility risk.")
    if market == "IN" and not has_data:
        cons.append("Detailed SEBI/Yahoo ratio snapshot pending next refresh.")

    return {
        "has_fundamentals": has_data,
        "market_cap_raw": mkt_cap_raw,
        "market_cap_display": mkt_cap_display,
        "market_cap_unit": mkt_cap_unit,
        "pe_ttm": pe_ttm,
        "forward_pe": forward_pe,
        "peg": peg,
        "pb": pb,
        "ps": ps,
        "ev_ebitda": ev_ebitda,
        "fcf_yield_pct": fcf_yield_pct,
        "dividend_yield_pct": div_yield_pct,
        "payout_ratio_pct": payout_ratio_pct,
        "roe_pct": roe_pct,
        "roa_pct": roa_pct,
        "opm_pct": opm_pct,
        "net_margin_pct": net_margin_pct,
        "debt_to_equity": debt_to_equity,
        "current_ratio": current_ratio,
        "beta": beta,
        "rev_growth_pct": rev_growth_pct,
        "earn_growth_pct": earn_growth_pct,
        "short_pct_float": short_pct_float,
        "inst_own_pct": inst_own_pct,
        "insider_own_pct": insider_own_pct,
        "analyst_target": target_mean,
        "analyst_upside_pct": analyst_upside_pct,
        "graham_number": graham_number,
        "graham_discount_pct": graham_discount_pct,
        "piotroski_score": piotroski_score,
        "dvm_durability": health_score,
        "dvm_valuation": val_score,
        "dvm_momentum": mom_score,
        "quality_score": quality_score,
        "snowflake": {
            "valuation": val_score,
            "growth": growth_score,
            "profitability": prof_score,
            "health": health_score,
            "momentum": mom_score,
        },
        "checks": checks,
        "pros": pros,
        "cons": cons,
    }
