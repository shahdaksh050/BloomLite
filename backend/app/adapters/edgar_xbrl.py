"""
Point-in-Time SEC EDGAR XBRL `companyfacts` Adapter (T1_REGULATORY, $0/mo).

Extracts audited annual 10-K / 20-F fundamentals strictly filtered by `filed <= as_of_date`
so downstream factors have ZERO look-ahead bias:
- Novy-Marx (2013) Gross Profitability: GrossProfit / TotalAssets
- True YoY Piotroski (2000) F-Score (0-9) incl. Accruals & Share Dilution
- Sloan (1996) Accrual Ratio: (NetIncome - CFO) / TotalAssets
- Fama-French CMA proxy: Asset Growth YoY %

All HTTP calls route through SSRF-safe `safe_fetch_bytes()` with a compliant SEC User-Agent.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import time
from datetime import date
from typing import Any

from app.core.rate_limit import get_cached_payload, is_rate_limit_error, rate_limits, set_cached_payload
from app.core.reliability import CircuitRegistry
from app.core.security import safe_fetch_bytes
from app.schemas.truth import SourceTier

logger = logging.getLogger(__name__)

_SEC_HEADERS = {
    "User-Agent": "BloomLitePersonalTerminal/1.0 (personal-research@example.com)",
    "Accept": "application/json",
}

_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
_FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"

_TICKER_CIK_CACHE: tuple[float, dict[str, str]] | None = None
_TICKER_TTL_SECONDS = 30 * 24 * 3600.0

_XBRL_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_XBRL_TTL_SECONDS = 30 * 24 * 3600.0

_ANNUAL_FORMS = {"10-K", "10-K/A", "20-F", "20-F/A", "40-F"}

# Multi-tag fallbacks covering standard US-GAAP reporting variations
_TAGS: dict[str, tuple[str, ...]] = {
    "revenue": (
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "Revenues",
        "SalesRevenueNet",
        "SalesRevenueGoodsNet",
        "TotalRevenuesAndOtherIncome",
    ),
    "cogs": (
        "CostOfGoodsAndServicesSold",
        "CostOfRevenue",
        "CostOfGoodsSold",
    ),
    "gross_profit": ("GrossProfit",),
    "net_income": ("NetIncomeLoss", "ProfitLoss", "NetIncomeLossAvailableToCommonStockholdersBasic"),
    "cfo": (
        "NetCashProvidedByUsedInOperatingActivities",
        "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations",
    ),
    "assets": ("Assets",),
    "assets_current": ("AssetsCurrent",),
    "liabilities_current": ("LiabilitiesCurrent",),
    "lt_debt": (
        "LongTermDebtNoncurrent",
        "LongTermDebtAndCapitalLeaseObligations",
        "LongTermDebt",
    ),
    "shares": (
        "WeightedAverageNumberOfDilutedSharesOutstanding",
        "WeightedAverageNumberOfSharesOutstandingBasic",
        "CommonStockSharesOutstanding",
    ),
}


def _clean_finite(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        f = float(val)
        return f if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def _is_full_year_duration(entry: dict[str, Any]) -> bool:
    """Return True if entry is an annual duration (~330-390 days) or instant balance-sheet fact."""
    start = entry.get("start")
    end = entry.get("end")
    if not start:
        return bool(end)  # Instant (balance sheet) fact
    try:
        d_start = date.fromisoformat(str(start))
        d_end = date.fromisoformat(str(end))
        days = (d_end - d_start).days
        return 330 <= days <= 390
    except ValueError:
        return False


def _extract_annual_series(
    us_gaap: dict[str, Any],
    tag_candidates: tuple[str, ...],
    *,
    unit_keys: tuple[str, ...] = ("USD", "shares"),
    as_of_date: date | None = None,
) -> dict[int, dict[str, Any]]:
    """
    Build {period_end_year: latest_entry} strictly respecting `filed <= as_of_date`.
    When multiple filings exist for the same fiscal period end, keeps the latest `filed`
    on or before `as_of_date` (point-in-time accurate).
    """
    cutoff = as_of_date or date.today()
    cutoff_iso = cutoff.isoformat()
    for tag in tag_candidates:
        node = us_gaap.get(tag)
        if not isinstance(node, dict):
            continue
        units = node.get("units") or {}
        entries: list[dict[str, Any]] | None = None
        for uk in unit_keys:
            cand = units.get(uk)
            if isinstance(cand, list) and cand:
                entries = cand
                break
        if not entries:
            continue

        by_year: dict[int, dict[str, Any]] = {}
        for e in entries:
            if not isinstance(e, dict):
                continue
            form = str(e.get("form") or "").upper()
            if form not in _ANNUAL_FORMS:
                continue
            filed = str(e.get("filed") or "")
            end = str(e.get("end") or "")
            if not filed or not end or filed > cutoff_iso:
                continue
            if not _is_full_year_duration(e):
                continue
            val = _clean_finite(e.get("val"))
            if val is None:
                continue
            try:
                end_dt = date.fromisoformat(end)
                # 52/53-week retail/tech fiscal calendars ending Jan 1-15 belong to the prior calendar FY
                year = end_dt.year - 1 if (end_dt.month == 1 and end_dt.day <= 15) else end_dt.year
            except ValueError:
                continue
            prev = by_year.get(year)
            if prev is None or (end, filed) >= (str(prev.get("end")), str(prev.get("filed"))):
                by_year[year] = {**e, "val": val, "tag": tag}
        if by_year:
            return by_year
    return {}


def parse_companyfacts_factors(
    payload: dict[str, Any],
    *,
    symbol: str,
    as_of_date: date | None = None,
) -> dict[str, Any]:
    """Compute point-in-time Novy-Marx, true YoY Piotroski F-Score, Accruals & CMA Asset Growth."""
    empty = {
        "has_xbrl": False,
        "xbrl_source": None,
        "xbrl_source_tier": None,
        "xbrl_fy": None,
        "xbrl_filed_date": None,
        "novy_marx_gross_prof_pct": None,
        "gross_margin_pct": None,
        "gross_margin_yoy_bps": None,
        "accrual_ratio_pct": None,
        "cfo_to_assets_pct": None,
        "asset_growth_yoy_pct": None,
        "share_dilution_yoy_pct": None,
        "piotroski_xbrl_score": None,
        "piotroski_xbrl_checks": 0,
        "piotroski_xbrl_breakdown": {},
    }
    facts = payload.get("facts") if isinstance(payload, dict) else None
    us_gaap = facts.get("us-gaap") if isinstance(facts, dict) else None
    if not isinstance(us_gaap, dict) or not us_gaap:
        return empty

    series = {
        k: _extract_annual_series(
            us_gaap,
            tags,
            unit_keys=("shares",) if k == "shares" else ("USD",),
            as_of_date=as_of_date,
        )
        for k, tags in _TAGS.items()
    }

    assets_s = series["assets"]
    if not assets_s:
        return empty

    latest_yr = max(assets_s.keys())
    prev_yr = latest_yr - 1
    latest_filed = str(assets_s[latest_yr].get("filed") or "")

    def _v(name: str, yr: int) -> float | None:
        rec = series[name].get(yr)
        return float(rec["val"]) if rec else None

    a_cur, a_prev = _v("assets", latest_yr), _v("assets", prev_yr)
    rev_cur, rev_prev = _v("revenue", latest_yr), _v("revenue", prev_yr)
    cogs_cur, cogs_prev = _v("cogs", latest_yr), _v("cogs", prev_yr)
    gp_cur, gp_prev = _v("gross_profit", latest_yr), _v("gross_profit", prev_yr)
    if gp_cur is None and rev_cur is not None and cogs_cur is not None:
        gp_cur = rev_cur - cogs_cur
    if gp_prev is None and rev_prev is not None and cogs_prev is not None:
        gp_prev = rev_prev - cogs_prev

    ni_cur, ni_prev = _v("net_income", latest_yr), _v("net_income", prev_yr)
    cfo_cur = _v("cfo", latest_yr)
    ca_cur, ca_prev = _v("assets_current", latest_yr), _v("assets_current", prev_yr)
    cl_cur, cl_prev = _v("liabilities_current", latest_yr), _v("liabilities_current", prev_yr)
    debt_cur, debt_prev = _v("lt_debt", latest_yr), _v("lt_debt", prev_yr)
    sh_cur, sh_prev = _v("shares", latest_yr), _v("shares", prev_yr)

    # Core ratios
    novy_marx = (
        round((gp_cur / a_cur) * 100.0, 2) if (gp_cur is not None and a_cur and a_cur > 0) else None
    )
    gm_cur = (gp_cur / rev_cur) if (gp_cur is not None and rev_cur and rev_cur > 0) else None
    gm_prev = (gp_prev / rev_prev) if (gp_prev is not None and rev_prev and rev_prev > 0) else None
    gross_margin_pct = round(gm_cur * 100.0, 2) if gm_cur is not None else None
    gross_margin_yoy_bps = round((gm_cur - gm_prev) * 10000.0, 0) if (gm_cur is not None and gm_prev is not None) else None

    roa_cur = (ni_cur / a_cur) if (ni_cur is not None and a_cur and a_cur > 0) else None
    roa_prev = (ni_prev / a_prev) if (ni_prev is not None and a_prev and a_prev > 0) else None
    cfo_a = (cfo_cur / a_cur) if (cfo_cur is not None and a_cur and a_cur > 0) else None

    # Sloan (1996) Accrual Ratio: lower (negative) means earnings strongly backed by cash
    accrual_ratio_pct = (
        round(((ni_cur - cfo_cur) / a_cur) * 100.0, 2)
        if (ni_cur is not None and cfo_cur is not None and a_cur and a_cur > 0)
        else None
    )

    # Fama-French CMA proxy: YoY Asset Growth (conservative lower growth outperforms historically)
    asset_growth_pct = (
        round(((a_cur - a_prev) / a_prev) * 100.0, 2)
        if (a_cur is not None and a_prev is not None and a_prev > 0)
        else None
    )

    share_dilution_pct = (
        round(((sh_cur - sh_prev) / sh_prev) * 100.0, 2)
        if (sh_cur is not None and sh_prev is not None and sh_prev > 0)
        else None
    )

    # True 9-signal Piotroski F-Score (tracks exact denominator so banks/missing tags are honest)
    breakdown: dict[str, bool] = {}
    if roa_cur is not None:
        breakdown["roa_positive"] = roa_cur > 0
    if cfo_cur is not None:
        breakdown["cfo_positive"] = cfo_cur > 0
    if roa_cur is not None and roa_prev is not None:
        breakdown["delta_roa_positive"] = roa_cur > roa_prev
    if cfo_a is not None and roa_cur is not None:
        breakdown["accruals_quality"] = cfo_a > roa_cur
    if debt_cur is not None and debt_prev is not None and a_cur and a_prev and a_cur > 0 and a_prev > 0:
        breakdown["delta_leverage_down"] = (debt_cur / a_cur) <= (debt_prev / a_prev)
    if (
        ca_cur is not None
        and cl_cur is not None
        and ca_prev is not None
        and cl_prev is not None
        and cl_cur > 0
        and cl_prev > 0
    ):
        breakdown["delta_current_ratio_up"] = (ca_cur / cl_cur) >= (ca_prev / cl_prev)
    if sh_cur is not None and sh_prev is not None and sh_prev > 0:
        breakdown["no_share_dilution"] = sh_cur <= sh_prev * 1.005  # allow 0.5% option rounding
    if gm_cur is not None and gm_prev is not None:
        breakdown["delta_gross_margin_up"] = gm_cur > gm_prev
    if (
        rev_cur is not None
        and rev_prev is not None
        and a_cur
        and a_prev
        and a_cur > 0
        and a_prev > 0
    ):
        breakdown["delta_asset_turnover_up"] = (rev_cur / a_cur) > (rev_prev / a_prev)

    checks_n = len(breakdown)
    raw_score = sum(1 for ok in breakdown.values() if ok) if checks_n > 0 else None

    return {
        "symbol": symbol,
        "has_xbrl": True,
        "xbrl_source": "sec_edgar_xbrl",
        "xbrl_source_tier": SourceTier.T1_REGULATORY.value,
        "xbrl_fy": latest_yr,
        "xbrl_filed_date": latest_filed or None,
        "novy_marx_gross_prof_pct": novy_marx,
        "gross_margin_pct": gross_margin_pct,
        "gross_margin_yoy_bps": gross_margin_yoy_bps,
        "accrual_ratio_pct": accrual_ratio_pct,
        "cfo_to_assets_pct": round(cfo_a * 100.0, 2) if cfo_a is not None else None,
        "asset_growth_yoy_pct": asset_growth_pct,
        "share_dilution_yoy_pct": share_dilution_pct,
        "piotroski_xbrl_score": raw_score,
        "piotroski_xbrl_checks": checks_n,
        "piotroski_xbrl_breakdown": breakdown,
    }


async def _get_ticker_cik_map(circuits: CircuitRegistry | None = None) -> dict[str, str]:
    global _TICKER_CIK_CACHE
    now = time.monotonic()
    if _TICKER_CIK_CACHE and (now - _TICKER_CIK_CACHE[0]) < _TICKER_TTL_SECONDS:
        return _TICKER_CIK_CACHE[1]

    cb = circuits.get("sec_tickers", failure_threshold=2, recovery_seconds=300) if circuits else None
    if cb and not cb.allow():
        return {}

    try:
        body, _ = await safe_fetch_bytes(
            _TICKERS_URL, timeout=12.0, max_bytes=8 * 1024 * 1024, headers=_SEC_HEADERS
        )
        raw = json.loads(body.decode("utf-8", errors="replace"))
        mapping: dict[str, str] = {}
        if isinstance(raw, dict):
            for rec in raw.values():
                if not isinstance(rec, dict):
                    continue
                tkr = str(rec.get("ticker") or "").upper().strip()
                cik_raw = rec.get("cik_str")
                if tkr and cik_raw is not None:
                    mapping[tkr] = str(cik_raw).zfill(10)
        if mapping:
            _TICKER_CIK_CACHE = (now, mapping)
            if cb:
                cb.record_success()
        return mapping
    except Exception as exc:  # noqa: BLE001 — third-party boundary
        if cb:
            cb.record_failure(type(exc).__name__)
        logger.debug("SEC company_tickers fetch failed: %s", type(exc).__name__)
        return {}


def _is_us_equity_symbol(symbol: str) -> bool:
    if not symbol:
        return False
    if symbol.startswith("^") or symbol.endswith((".NS", ".BO", "=F", "=X")):
        return False
    # Skip broad index ETFs that do not file corporate 10-K operating financials
    return symbol.upper() not in {
        "SPY", "QQQ", "IWM", "DIA", "XLE", "XLF", "XLK", "XLV", "XLI", "XLB", "XLP", "GLD", "ITA", "JETS", "SOXX", "CARZ",
    }


async def fetch_edgar_xbrl_batch(
    symbols: list[str],
    circuits: CircuitRegistry | None = None,
    *,
    max_concurrency: int = 4,
) -> dict[str, dict[str, Any]]:
    """
    Fetch point-in-time SEC EDGAR XBRL factors for US operating equities.
    Uses gentle concurrency (<=4) to respect SEC rate limits (~10 req/s max).
    """
    targets = [s for s in dict.fromkeys(symbols) if _is_us_equity_symbol(s)]
    if not targets:
        return {}

    now = time.monotonic()
    results: dict[str, dict[str, Any]] = {}
    missing: list[str] = []
    for sym in targets:
        cached = _XBRL_CACHE.get(sym)
        if cached and (now - cached[0]) < _XBRL_TTL_SECONDS:
            results[sym] = cached[1]
            continue
        l2 = get_cached_payload("sec_edgar", sym, "xbrl_parsed")
        if isinstance(l2, dict) and l2.get("has_xbrl"):
            _XBRL_CACHE[sym] = (now, l2)
            results[sym] = l2
        else:
            missing.append(sym)

    if not missing:
        return results

    cb = circuits.get("sec_xbrl", failure_threshold=4, recovery_seconds=300) if circuits else None
    if cb and not cb.allow():
        return results

    cik_map = await _get_ticker_cik_map(circuits)
    if not cik_map:
        return results

    sem = asyncio.Semaphore(max(1, min(4, max_concurrency)))

    bucket = rate_limits.get("sec_edgar")

    async def _one(sym: str) -> tuple[str, dict[str, Any] | None]:
        cik = cik_map.get(sym.upper()) or cik_map.get(sym.upper().replace(".", "-"))
        if not cik:
            return sym, None
        url = _FACTS_URL.format(cik=cik)
        if not await bucket.acquire_async(max_wait_seconds=8.0):
            return sym, None
        async with sem:
            try:
                body, _ = await safe_fetch_bytes(
                    url, timeout=12.0, max_bytes=20 * 1024 * 1024, headers=_SEC_HEADERS
                )
                payload = json.loads(body.decode("utf-8", errors="replace"))
                parsed = parse_companyfacts_factors(payload, symbol=sym)
                if cb:
                    cb.record_success()
                return sym, parsed
            except Exception as exc:  # noqa: BLE001 — optional per-symbol enrichment
                if is_rate_limit_error(exc):
                    bucket.record_rate_limit(60.0)
                if cb:
                    cb.record_failure(type(exc).__name__)
                logger.debug("SEC XBRL unavailable for %s: %s", sym, type(exc).__name__)
                return sym, None

    pairs = await asyncio.gather(*(_one(s) for s in missing))
    for sym, data in pairs:
        if data and data.get("has_xbrl"):
            _XBRL_CACHE[sym] = (now, data)
            set_cached_payload("sec_edgar", sym, "xbrl_parsed", data, ttl_seconds=_XBRL_TTL_SECONDS)
            results[sym] = data
    return results


async def fetch_edgar_companyfacts_raw_batch(
    symbols: list[str],
    circuits: CircuitRegistry | None = None,
    *,
    max_concurrency: int = 4,
) -> dict[str, dict[str, Any]]:
    """
    Fetch raw SEC EDGAR `companyfacts` JSON payloads once per US equity so offline
    point-in-time trainers can evaluate `filed <= as_of_date` across many historical dates
    without repeated HTTP requests.
    """
    targets = [s for s in dict.fromkeys(symbols) if _is_us_equity_symbol(s)]
    if not targets:
        return {}
    cik_map = await _get_ticker_cik_map(circuits)
    if not cik_map:
        return {}

    sem = asyncio.Semaphore(max(1, min(4, max_concurrency)))

    async def _one(sym: str) -> tuple[str, dict[str, Any] | None]:
        cik = cik_map.get(sym.upper()) or cik_map.get(sym.upper().replace(".", "-"))
        if not cik:
            return sym, None
        url = _FACTS_URL.format(cik=cik)
        async with sem:
            try:
                body, _ = await safe_fetch_bytes(
                    url, timeout=15.0, max_bytes=20 * 1024 * 1024, headers=_SEC_HEADERS
                )
                payload = json.loads(body.decode("utf-8", errors="replace"))
                if isinstance(payload, dict) and payload.get("facts"):
                    return sym, payload
                return sym, None
            except Exception as exc:  # noqa: BLE001 — optional per-symbol enrichment
                logger.debug("SEC raw companyfacts unavailable for %s: %s", sym, type(exc).__name__)
                return sym, None

    pairs = await asyncio.gather(*(_one(s) for s in targets))
    return {sym: payload for sym, payload in pairs if payload is not None}


def clear_edgar_xbrl_cache() -> None:
    global _TICKER_CIK_CACHE
    _TICKER_CIK_CACHE = None
    _XBRL_CACHE.clear()
