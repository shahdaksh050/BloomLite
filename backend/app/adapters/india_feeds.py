"""
Live India Market Data Adapters (NSE India public JSON + SEBI RSS).
All external requests route through safe_fetch_bytes() (SSRF-safe, redirect-checked,
size-capped) and untrusted text is sanitized. Returns empty/None on upstream failure
so callers fail closed or fall back honestly to labeled fixtures.
"""

from __future__ import annotations

import asyncio
import csv
import io
import json
import math
import re
import time
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta
from typing import Any
from urllib.parse import quote as url_quote

from app.core.reliability import CircuitRegistry
from app.core.security import safe_fetch_bytes, sanitize_untrusted_text
from app.schemas.truth import FreshnessLabel, SourceTier

_NSE_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json,text/plain,*/*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.nseindia.com/market-data/all-upcoming-issues-ipo",
}

_NSE_OPT_HEADERS = {
    **_NSE_HEADERS,
    "Referer": "https://www.nseindia.com/option-chain",
}

_IPO_CACHE: tuple[float, list[dict[str, Any]]] | None = None
_IPO_TTL_SECONDS = 600.0  # 10 min cache

_OPT_CACHE: dict[str, tuple[float, dict[str, Any] | None]] = {}
_OPT_TTL_SECONDS = 900.0  # 15 min cache
_EXPIRY_CACHE: dict[str, tuple[float, list[str]]] = {}

_SEBI_CACHE: tuple[float, list[dict[str, Any]]] | None = None
_SEBI_TTL_SECONDS = 900.0

_FII_DII_CACHE: tuple[float, dict[str, Any]] | None = None
_FII_DII_TTL_SECONDS = 900.0  # 15 min cache

_DELIVERY_CACHE: tuple[float, dict[str, dict[str, Any]]] | None = None
_DELIVERY_TTL_SECONDS = 6 * 3600.0  # 6h cache (published nightly)


def _safe_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        f = float(str(val).replace(",", "").strip())
        return round(f, 2) if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def _safe_int(val: Any) -> int:
    try:
        f = float(val)
        return int(f) if math.isfinite(f) and f > 0 else 0
    except (TypeError, ValueError):
        return 0


def _clean_iv(val: Any, fallback: float) -> float:
    try:
        f = float(val)
        if math.isfinite(f) and 5.0 <= f <= 300.0:
            return f / 100.0
    except (TypeError, ValueError):
        pass
    return fallback


def _parse_nse_date(raw: Any) -> str:
    s = str(raw or "").strip()
    for fmt in ("%d-%b-%Y", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue
    return s or "TBD"


def _format_issue_size(raw_shares: Any, price_band: str) -> str:
    shares = _safe_float(raw_shares)
    if not shares or shares <= 0:
        return "See RHP filing"
    # Estimate upper-band INR Cr only if price band explicitly contains numbers
    nums = []
    for tok in price_band.replace("Rs.", " ").replace("₹", " ").replace(",", "").split():
        try:
            nums.append(float(tok))
        except ValueError:
            continue
    if nums:
        est_cr = (shares * max(nums)) / 1e7
        return f"₹{est_cr:,.0f} Cr"
    return f"{int(shares):,} sh"


def _guess_india_sector(name: str) -> str:
    low = name.lower()

    def has_any(*patterns: str) -> bool:
        return any(re.search(p, low) for p in patterns)

    if has_any(r"\blab(tech|orator)?\b", r"\bpharma\b", r"\bbio(tech|pharma)?\b", r"\bhealth\b", r"\bhosp(ital)?\b", r"\bmed(ical|tech)?\b", r"\bclinic\b", r"\bdiagnost"):
        return "PHARMA"
    if has_any(r"\bsolar\b", r"\bpower\b", r"\benergy\b", r"\bfuel\b", r"\bhydro\b", r"\boil\b", r"\bpetro", r"\bgas\b"):
        return "ENERGY"
    if has_any(r"\bdefen[cs]e\b", r"\baerospace\b", r"\bmissile\b", r"\bdrone\b", r"\barmaments?\b"):
        return "DEFENSE"
    if has_any(r"\bbuildspace\b", r"\brealty\b", r"\breal estate\b", r"\binfra\b", r"\bconstruct", r"\bsteel\b", r"\bmetal\b", r"\balum", r"\biron\b", r"\bmining\b", r"\balloy\b", r"\buranium\b"):
        return "METALS_INFRA"
    if has_any(r"\bchem(ical)?s?\b", r"\bpaints?\b", r"\bresins?\b", r"\bpoly(mer)?\b", r"\bplast"):
        return "CHEMICALS_PAINTS"
    if has_any(r"\bbank\b", r"\bfinanc", r"\bcapital\b", r"\binvest", r"\binsur", r"\binvit\b", r"\breit\b", r"\bfund\b"):
        return "BANKING"
    if has_any(r"\bauto\b", r"\bmotors?\b", r"\bev\b", r"\btyre\b", r"\bmobility\b"):
        return "AUTO_EV"
    if has_any(r"\bair(lines?|ways?)?\b", r"\bcargo\b", r"\blogistics\b", r"\baviation\b", r"\bshipping\b", r"\bports?\b"):
        return "AVIATION"
    if has_any(r"\bfood\b", r"\bagro\b", r"\bfmcg\b", r"\bbeverag", r"\bconsumer\b", r"\bretail\b", r"\bbeauty\b", r"\bcosmetic"):
        return "FMCG"
    if has_any(r"\btech(nolog(y|ies))?\b", r"\bsoft(ware)?\b", r"\bcloud\b", r"\bsemiconductor\b", r"\bcyber\b", r"\binfotech\b", r"\bdigital\b"):
        return "TECH_IT"
    return "GENERAL"


def parse_nse_category_breakdown(payload: dict[str, Any]) -> dict[str, float | None]:
    """Extract real QIB / NII / Retail / Total oversubscription multiples from NSE JSON."""
    out: dict[str, float | None] = {
        "qib": None,
        "nii": None,
        "retail": None,
        "total": None,
    }
    for row in payload.get("dataList", []) or []:
        sr = str(row.get("srNo") or "").strip()
        cat = str(row.get("category") or "").strip().lower()
        val = _safe_float(row.get("noOfTotalMeant"))
        if val is None:
            continue
        if sr == "1" or "qualified institutional" in cat:
            out["qib"] = val
        elif sr == "2" or cat == "non institutional investors":
            out["nii"] = val
        elif sr == "3" or "retail individual" in cat:
            out["retail"] = val
        elif cat == "total" and sr in ("", "None"):
            out["total"] = val
    return out


def parse_nse_ipo_rows(
    current_items: list[dict[str, Any]],
    upcoming_items: list[dict[str, Any]],
    category_map: dict[str, dict[str, float | None]] | None = None,
) -> list[dict[str, Any]]:
    """Normalize NSE current + upcoming IPO payloads without fabricating missing metrics."""
    cat_map = category_map or {}
    results: list[dict[str, Any]] = []
    seen_symbols: set[str] = set()

    for raw, default_status in [(r, "OPEN") for r in current_items] + [(r, "UPCOMING") for r in upcoming_items]:
        if not isinstance(raw, dict):
            continue
        symbol = sanitize_untrusted_text(str(raw.get("symbol") or ""), max_chars=32).strip()
        name = sanitize_untrusted_text(str(raw.get("companyName") or ""), max_chars=120).strip()
        if not name or (symbol and symbol in seen_symbols):
            continue
        # Skip debt/InvIT trusts so the IPO board focuses on operating equity listings
        seg = str(raw.get("segment") or "").strip().lower()
        series = str(raw.get("series") or "").strip().upper()
        if seg in ("invit", "reit", "debt") or series in ("IV", "RR", "GB", "SG"):
            continue
        if symbol:
            seen_symbols.add(symbol)

        price_band = sanitize_untrusted_text(str(raw.get("issuePrice") or "See RHP"), max_chars=60).replace("Rs.", "₹").replace(" to ", " – ")
        issue_size = _format_issue_size(raw.get("issueSize"), str(raw.get("issuePrice") or ""))
        board = "SME" if series == "SM" else "MAINBOARD"
        cats = cat_map.get(symbol, {})
        total_x = cats.get("total")
        if total_x is None:
            total_x = _safe_float(raw.get("noOfTotalMeantcons")) or _safe_float(raw.get("noOfTime"))

        status_raw = str(raw.get("status") or "").strip().lower()
        status = "OPEN" if (default_status == "OPEN" or status_raw == "active") else "UPCOMING"
        freshness = FreshnessLabel.DELAYED_15M if status == "OPEN" else FreshnessLabel.EOD

        results.append(
            {
                "ipo_id": f"nse-ipo-{(symbol or name).lower().replace(' ', '-')[:40]}",
                "company_name": name,
                "market": "IN",
                "board": board,
                "sector": _guess_india_sector(name),
                "status": status,
                "price_band": price_band or "See RHP",
                "issue_size": issue_size,
                "open_date": _parse_nse_date(raw.get("issueStartDate")),
                "close_date": _parse_nse_date(raw.get("issueEndDate")),
                "listing_date": "TBD",
                "subscription_total_x": total_x,
                "subscription_qib_x": cats.get("qib"),
                "subscription_nii_x": cats.get("nii"),
                "subscription_retail_x": cats.get("retail"),
                "unofficial_gmp_pct": None,  # Never fabricate grey-market premium
                "filing_url": "https://www.nseindia.com/market-data/all-upcoming-issues-ipo",
                "source_tier": SourceTier.T1_REGULATORY,
                "freshness_label": freshness,
            }
        )
    return results


async def _fetch_nse_category(symbol: str) -> tuple[str, dict[str, float | None]]:
    url = f"https://www.nseindia.com/api/ipo-active-category?symbol={url_quote(symbol, safe='')}"
    try:
        body, _ = await safe_fetch_bytes(url, timeout=8.0, headers=_NSE_HEADERS)
        data = json.loads(body.decode("utf-8", errors="replace"))
        return symbol, parse_nse_category_breakdown(data)
    except Exception:  # noqa: BLE001 — optional enrichment boundary
        return symbol, {}


async def fetch_nse_live_ipos(circuits: CircuitRegistry | None = None) -> list[dict[str, Any]]:
    """Fetch live active & upcoming India IPOs with QIB/NII/Retail multiples from NSE."""
    global _IPO_CACHE
    now = time.monotonic()
    if _IPO_CACHE and (now - _IPO_CACHE[0]) < _IPO_TTL_SECONDS:
        return _IPO_CACHE[1]

    cb = circuits.get("nse_ipo", failure_threshold=3, recovery_seconds=180) if circuits else None
    if cb and not cb.allow():
        return []

    try:
        cur_bytes, up_bytes = await asyncio.gather(
            safe_fetch_bytes("https://www.nseindia.com/api/ipo-current-issue", timeout=10.0, headers=_NSE_HEADERS),
            safe_fetch_bytes("https://www.nseindia.com/api/all-upcoming-issues?category=ipo", timeout=10.0, headers=_NSE_HEADERS),
        )
        cur_data = json.loads(cur_bytes[0].decode("utf-8", errors="replace"))
        up_data = json.loads(up_bytes[0].decode("utf-8", errors="replace"))
        current_items = cur_data if isinstance(cur_data, list) else []
        upcoming_items = up_data if isinstance(up_data, list) else []

        active_symbols = [
            str(r.get("symbol") or "").strip()
            for r in current_items[:6]
            if isinstance(r, dict)
            and str(r.get("symbol") or "").strip()
            and str(r.get("segment") or "").strip().lower() not in ("invit", "reit", "debt")
        ]
        cat_pairs = await asyncio.gather(*(_fetch_nse_category(sym) for sym in active_symbols))
        cat_map = {sym: data for sym, data in cat_pairs if data}

        rows = parse_nse_ipo_rows(current_items, upcoming_items, cat_map)
        _IPO_CACHE = (now, rows)
        if cb:
            cb.record_success()
        return rows
    except Exception as exc:  # noqa: BLE001 — third-party network/parser boundary
        if cb:
            cb.record_failure(type(exc).__name__)
        return []


async def fetch_sebi_rss_notices(
    circuits: CircuitRegistry | None = None,
    *,
    max_items: int = 8,
) -> list[dict[str, Any]]:
    """Fetch official SEBI RSS regulatory notices (filters safely via sanitize_untrusted_text)."""
    global _SEBI_CACHE
    now = time.monotonic()
    if _SEBI_CACHE and (now - _SEBI_CACHE[0]) < _SEBI_TTL_SECONDS:
        return _SEBI_CACHE[1]

    cb = circuits.get("sebi_rss", failure_threshold=3, recovery_seconds=300) if circuits else None
    if cb and not cb.allow():
        return []

    try:
        body, _ = await safe_fetch_bytes("https://www.sebi.gov.in/sebirss.xml", timeout=10.0, headers=_NSE_HEADERS)
        # Block DTD/ENTITY declarations before stdlib XML parsing (prevents entity-expansion DoS).
        low_head = body.lower()
        if b"<!doctype" in low_head or b"<!entity" in low_head:
            raise ValueError("Rejected XML containing DTD/ENTITY declaration")
        root = ET.fromstring(body)
        items: list[dict[str, Any]] = []
        for it in root.findall(".//item")[:max_items]:
            title = sanitize_untrusted_text(it.findtext("title") or "", max_chars=240)
            link = (it.findtext("link") or "").strip()
            pub_raw = (it.findtext("pubDate") or "").strip()
            if not title or not link.startswith("https://"):
                continue
            items.append(
                {
                    "title": title,
                    "url": link,
                    "published_raw": pub_raw,
                    "is_ipo_filing": any(k in title.lower() for k in ("drhp", "rhp", "ipo", "public issue", "offer document")),
                    "source_tier": SourceTier.T1_REGULATORY.value,
                }
            )
        _SEBI_CACHE = (now, items)
        if cb:
            cb.record_success()
        return items
    except Exception as exc:  # noqa: BLE001
        if cb:
            cb.record_failure(type(exc).__name__)
        return []


def map_bloomlite_to_nse_symbol(symbol: str) -> tuple[str, str] | None:
    """Return (nse_symbol, option_chain_type) for supported India symbols."""
    if not symbol:
        return None
    up = symbol.upper()
    if up == "^NSEI":
        return "NIFTY", "Indices"
    if up == "^NSEBANK":
        return "BANKNIFTY", "Indices"
    if up.endswith(".NS"):
        return up[:-3], "Equity"
    return None


def _pick_nse_expiry(expiries: list[str], preferred_days: int = 14) -> tuple[str, int] | None:
    today = date.today()
    scored: list[tuple[int, int, str]] = []
    for raw in expiries:
        try:
            d = datetime.strptime(raw.strip(), "%d-%b-%Y").date()
        except ValueError:
            continue
        dte = (d - today).days
        if dte < 1:
            continue
        scored.append((abs(dte - preferred_days), dte, raw.strip()))
    if not scored:
        return None
    scored.sort(key=lambda x: x[0])
    _, best_dte, best_exp = scored[0]
    return best_exp, best_dte


def parse_nse_option_chain_v3(
    payload: dict[str, Any],
    *,
    spot_fallback: float,
    expiry_str: str,
    dte: int,
    fallback_iv: float = 0.22,
) -> dict[str, Any] | None:
    """Parse NSE option-chain-v3 JSON payload into BloomLite's normalized oi_rows schema."""
    records = payload.get("records") if isinstance(payload, dict) else None
    if not isinstance(records, dict):
        return None
    data = records.get("data") or []
    if not data:
        return None

    underlying = _safe_float(records.get("underlyingValue")) or spot_fallback
    if not underlying or underlying <= 0:
        return None

    strike_map: dict[float, dict[str, Any]] = {}
    total_oi = 0
    total_vol = 0
    total_oi_chg = 0

    for item in data:
        if not isinstance(item, dict):
            continue
        k = _safe_float(item.get("strikePrice"))
        if k is None or k <= 0:
            continue
        ce = item.get("CE") if isinstance(item.get("CE"), dict) else {}
        pe = item.get("PE") if isinstance(item.get("PE"), dict) else {}
        c_oi = _safe_int(ce.get("openInterest"))
        p_oi = _safe_int(pe.get("openInterest"))
        c_vol = _safe_int(ce.get("totalTradedVolume"))
        p_vol = _safe_int(pe.get("totalTradedVolume"))
        if c_oi == 0 and p_oi == 0:
            continue
        c_iv = _clean_iv(ce.get("impliedVolatility"), 0.0)
        p_iv = _clean_iv(pe.get("impliedVolatility"), 0.0)
        c_last = _safe_float(ce.get("lastPrice"))
        p_last = _safe_float(pe.get("lastPrice"))
        total_oi += c_oi + p_oi
        total_vol += c_vol + p_vol
        try:
            total_oi_chg += int(float(ce.get("changeinOpenInterest") or 0)) + int(float(pe.get("changeinOpenInterest") or 0))
        except (TypeError, ValueError):
            pass

        strike_map[k] = {
            "strike": k,
            "call_oi": c_oi,
            "put_oi": p_oi,
            "call_iv": c_iv or fallback_iv,
            "put_iv": p_iv or fallback_iv,
            "call_iv_observed": c_iv > 0,
            "put_iv_observed": p_iv > 0,
            "call_vol": c_vol,
            "put_vol": p_vol,
            "call_last": c_last if c_last and c_last > 0 else None,
            "put_last": p_last if p_last and p_last > 0 else None,
        }

    if total_oi <= 0 or not strike_map:
        return None

    ordered = sorted(strike_map.values(), key=lambda x: abs(x["strike"] - underlying))[:19]
    ordered.sort(key=lambda x: x["strike"])

    nearest = sorted(ordered, key=lambda x: abs(x["strike"] - underlying))[:2]
    iv_samples = [r[key] for r in nearest for key in ("call_iv", "put_iv") if r[key + "_observed"]]
    atm_iv_pct = round(sum(iv_samples) / len(iv_samples) * 100.0, 2) if iv_samples else None
    vol_oi_ratio = round(min(10.0, total_vol / max(total_oi, 1)), 2)

    try:
        iso_expiry = datetime.strptime(expiry_str, "%d-%b-%Y").date().isoformat()
    except ValueError:
        iso_expiry = expiry_str

    prev_oi = total_oi - total_oi_chg
    oi_change_pct = round(total_oi_chg / prev_oi * 100.0, 2) if prev_oi > 0 and total_oi_chg != 0 else None

    return {
        "oi_rows": ordered,
        "expiry_date": iso_expiry,
        "days_to_expiry": dte,
        "atm_iv_pct": atm_iv_pct,
        "vol_oi_ratio": vol_oi_ratio,
        "total_oi": total_oi,
        "total_vol": total_vol,
        "total_oi_change": total_oi_chg,
        "oi_change_pct": oi_change_pct,
        "underlying_value": underlying,
        "exchange_timestamp": str(records.get("timestamp") or ""),
        "source": "nse_live",
        "freshness_label": FreshnessLabel.DELAYED_15M.value,
    }


async def _listed_expiries(nse_sym: str) -> list[str]:
    now = time.monotonic()
    cached = _EXPIRY_CACHE.get(nse_sym)
    if cached and now - cached[0] < _OPT_TTL_SECONDS:
        return cached[1]
    url = "https://www.nseindia.com/api/option-chain-contract-info?symbol=" + url_quote(nse_sym, safe="")
    raw, _ = await safe_fetch_bytes(url, timeout=6.0, headers=_NSE_OPT_HEADERS)
    payload = json.loads(raw)
    expiries = [s for s in payload.get("expiryDates") or [] if isinstance(s, str)]
    _EXPIRY_CACHE[nse_sym] = now, expiries
    return expiries


async def nifty_expiries() -> list[date]:
    try:
        dates = await _listed_expiries("NIFTY")
    except Exception:  # noqa: BLE001 — optional NSE data must not suppress other calendar lanes
        _EXPIRY_CACHE["NIFTY"] = time.monotonic(), []
        return []
    result = set()
    for raw in dates:
        try:
            result.add(datetime.strptime(raw.strip(), "%d-%b-%Y").date())
        except ValueError:
            continue
    return sorted(result)


async def fetch_india_option_chain(
    symbol: str,
    spot_price: float,
    *,
    preferred_days: int = 14,
    fallback_iv: float = 0.22,
    circuits: CircuitRegistry | None = None,
) -> dict[str, Any] | None:
    """Fetch real NSE India option chain v3 OI/IV/volume for NIFTY, BANKNIFTY, and .NS equities."""
    mapped = map_bloomlite_to_nse_symbol(symbol)
    if not mapped or spot_price <= 0:
        return None
    nse_sym, opt_type = mapped
    cache_key = f"{nse_sym}:{preferred_days}"
    now = time.monotonic()
    cached = _OPT_CACHE.get(cache_key)
    if cached and (now - cached[0]) < _OPT_TTL_SECONDS:
        return cached[1]

    cb = circuits.get("nse_options", failure_threshold=4, recovery_seconds=180) if circuits else None
    if cb and not cb.allow():
        return None

    try:
        enc_sym = url_quote(nse_sym, safe="")
        picked = _pick_nse_expiry(await _listed_expiries(nse_sym), preferred_days=preferred_days)
        if not picked:
            _OPT_CACHE[cache_key] = (now, None)
            return None
        expiry_str, dte = picked

        chain_url = (
            f"https://www.nseindia.com/api/option-chain-v3"
            f"?type={opt_type}&symbol={enc_sym}&expiry={url_quote(expiry_str, safe='')}"
        )
        chain_bytes, _ = await safe_fetch_bytes(chain_url, timeout=12.0, headers=_NSE_OPT_HEADERS)
        chain_data = json.loads(chain_bytes.decode("utf-8", errors="replace"))
        result = parse_nse_option_chain_v3(
            chain_data,
            spot_fallback=spot_price,
            expiry_str=expiry_str,
            dte=dte,
            fallback_iv=fallback_iv,
        )
        _OPT_CACHE[cache_key] = (now, result)
        if cb:
            if result:
                cb.record_success()
            else:
                cb.record_failure("EmptyNSEOptionChain")
        return result
    except Exception as exc:  # noqa: BLE001 — third-party boundary
        if cb:
            cb.record_failure(type(exc).__name__)
        _OPT_CACHE[cache_key] = (now, None)
        return None


def parse_nse_fii_dii(payload: Any) -> dict[str, Any]:
    """Parse NSE /api/fiidiiTradeReact cash-market institutional flow table (INR Cr)."""
    empty: dict[str, Any] = {
        "available": False,
        "source": "nse_live",
        "trade_date": None,
        "fii_buy_cr": None,
        "fii_sell_cr": None,
        "fii_net_cr": None,
        "dii_buy_cr": None,
        "dii_sell_cr": None,
        "dii_net_cr": None,
        "combined_net_cr": None,
        "flow_regime": "UNKNOWN",
    }
    if not isinstance(payload, list) or not payload:
        return empty

    out = dict(empty)
    for row in payload:
        if not isinstance(row, dict):
            continue
        cat = str(row.get("category") or "").upper()
        buy = _safe_float(row.get("buyValue"))
        sell = _safe_float(row.get("sellValue"))
        net = _safe_float(row.get("netValue"))
        if net is None and buy is not None and sell is not None:
            net = round(buy - sell, 2)
        d_raw = row.get("date")
        if not any(key in cat for key in ("FII", "FPI", "DII")):
            continue
        day = _parse_nse_date(d_raw) if d_raw else None
        if not day or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) or (out["trade_date"] and out["trade_date"] != day):
            return empty
        out["trade_date"] = day
        if "FII" in cat or "FPI" in cat:
            out["fii_buy_cr"] = buy
            out["fii_sell_cr"] = sell
            out["fii_net_cr"] = net
        elif "DII" in cat:
            out["dii_buy_cr"] = buy
            out["dii_sell_cr"] = sell
            out["dii_net_cr"] = net

    fii_n = out["fii_net_cr"]
    dii_n = out["dii_net_cr"]
    if fii_n is None and dii_n is None:
        return empty

    out["available"] = True
    if fii_n is not None and dii_n is not None:
        out["combined_net_cr"] = round(fii_n + dii_n, 2)
        if fii_n > 0 and dii_n > 0:
            out["flow_regime"] = "RISK_ON_DUAL_BUY"
        elif fii_n < 0 and dii_n > 0:
            out["flow_regime"] = "DII_ABSORBING_FII"
        elif fii_n > 0 and dii_n < 0:
            out["flow_regime"] = "FII_LED_RALLY"
        elif fii_n < 0 and dii_n < 0:
            out["flow_regime"] = "RISK_OFF_DUAL_SELL"
    return out


async def fetch_nse_fii_dii(circuits: CircuitRegistry | None = None) -> dict[str, Any]:
    """Fetch latest daily FII/FPI vs DII cash-market net flows from NSE India."""
    global _FII_DII_CACHE
    now = time.monotonic()
    if _FII_DII_CACHE and (now - _FII_DII_CACHE[0]) < _FII_DII_TTL_SECONDS:
        return _FII_DII_CACHE[1]

    cb = circuits.get("nse_fii_dii", failure_threshold=3, recovery_seconds=180) if circuits else None
    if cb and not cb.allow():
        return parse_nse_fii_dii([])

    try:
        headers = {**_NSE_HEADERS, "Referer": "https://www.nseindia.com/reports/fii-dii"}
        body, _ = await safe_fetch_bytes(
            "https://www.nseindia.com/api/fiidiiTradeReact", timeout=10.0, headers=headers
        )
        data = json.loads(body.decode("utf-8", errors="replace"))
        parsed = parse_nse_fii_dii(data)
        if parsed["available"]:
            _FII_DII_CACHE = (now, parsed)
            if cb:
                cb.record_success()
        elif cb:
            cb.record_failure("EmptyFIIDII")
        return parsed
    except Exception as exc:  # noqa: BLE001 — third-party boundary
        if cb:
            cb.record_failure(type(exc).__name__)
        return parse_nse_fii_dii([])


def parse_nse_bhavcopy_delivery(
    csv_text: str,
    *,
    symbols_filter: set[str] | None = None,
) -> dict[str, dict[str, Any]]:
    """Parse NSE sec_bhavdata_full CSV for EQ-series delivery quantity and delivery %."""
    if not csv_text or "SYMBOL" not in csv_text or "DELIV_PER" not in csv_text:
        return {}
    out: dict[str, dict[str, Any]] = {}
    reader = csv.DictReader(io.StringIO(csv_text))
    for raw_row in reader:
        if not isinstance(raw_row, dict):
            continue
        row = {str(k).strip().upper(): str(v).strip() for k, v in raw_row.items() if k is not None}
        if row.get("SERIES") != "EQ":
            continue
        sym = row.get("SYMBOL", "").upper()
        if not sym:
            continue
        bloom_sym = f"{sym}.NS"
        if symbols_filter is not None and bloom_sym not in symbols_filter and sym not in symbols_filter:
            continue
        deliv_pct = _safe_float(row.get("DELIV_PER"))
        if deliv_pct is None or not (0.0 <= deliv_pct <= 100.0):
            continue
        deliv_qty = _safe_int(row.get("DELIV_QTY"))
        traded_qty = _safe_int(row.get("TTL_TRD_QNTY"))
        trade_date = _parse_nse_date(row.get("DATE1"))
        out[bloom_sym] = {
            "delivery_pct": round(deliv_pct, 2),
            "delivery_qty": deliv_qty,
            "traded_qty": traded_qty,
            "delivery_date": trade_date,
            "delivery_source": "nse_bhavcopy",
        }
    return out


async def fetch_nse_delivery_map(
    circuits: CircuitRegistry | None = None,
    *,
    symbols: list[str] | None = None,
    max_lookback_days: int = 5,
) -> dict[str, dict[str, Any]]:
    """Download latest NSE Full Bhavcopy CSV (walking back over weekends/holidays)."""
    global _DELIVERY_CACHE
    now = time.monotonic()
    if _DELIVERY_CACHE and (now - _DELIVERY_CACHE[0]) < _DELIVERY_TTL_SECONDS:
        cached = _DELIVERY_CACHE[1]
        if symbols:
            filt = {s.upper() for s in symbols}
            return {k: v for k, v in cached.items() if k in filt}
        return cached

    cb = circuits.get("nse_bhavcopy", failure_threshold=3, recovery_seconds=300) if circuits else None
    if cb and not cb.allow():
        return {}

    sym_filter = {s.upper() for s in symbols if s.upper().endswith(".NS")} if symbols else None
    headers = {
        "User-Agent": _NSE_HEADERS["User-Agent"],
        "Accept": "text/csv,text/plain,*/*",
        "Referer": "https://www.nseindia.com/all-reports",
    }
    today = date.today()
    for offset in range(max_lookback_days + 1):
        d = today - timedelta(days=offset)
        if d.weekday() >= 5:
            continue
        url = f"https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_{d.strftime('%d%m%Y')}.csv"
        try:
            body, _ = await safe_fetch_bytes(
                url, timeout=12.0, max_bytes=10 * 1024 * 1024, headers=headers
            )
            text = body.decode("utf-8", errors="replace")
            # Parse full map once and cache so all future queries are instant
            parsed = parse_nse_bhavcopy_delivery(text, symbols_filter=None)
            if parsed:
                _DELIVERY_CACHE = (now, parsed)
                if cb:
                    cb.record_success()
                if sym_filter:
                    return {k: v for k, v in parsed.items() if k in sym_filter}
                return parsed
        except Exception as exc:  # noqa: BLE001 — try previous trading day on 404/holiday
            _ = type(exc).__name__
            continue
    if cb:
        cb.record_failure("NoBhavcopyFound")
    return {}


def clear_india_caches() -> None:
    """Reset in-memory caches (used by tests)."""
    global _IPO_CACHE, _SEBI_CACHE, _FII_DII_CACHE, _DELIVERY_CACHE
    _IPO_CACHE = None
    _SEBI_CACHE = None
    _FII_DII_CACHE = None
    _DELIVERY_CACHE = None
    _OPT_CACHE.clear()
    _EXPIRY_CACHE.clear()
