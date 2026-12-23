"""
Resilient Free-First Live Data Adapters (SSRF-safe, Circuit-Breaker Protected, Honest Freshness Tags).

Adapters included:
1. Markets: yfinance batch quotes (+ intraday sparkline) with honest DELAYED_15M / DEGRADED tagging
2. US SEC EDGAR (T1_REGULATORY): Live 8-K & S-1 Atom feeds from sec.gov
3. Global Geopolitics & Middle East Crisis (T2/T3): GDELT DOC 2.0 + USGS + UN/BBC/WorldMonitor-style RSS feeds
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import math
import re
from datetime import UTC, datetime, time
from typing import Any
from urllib.parse import urlparse

import feedparser
import httpx

from app.adapters.yahoo import yahoo_session
from app.core.reliability import CircuitRegistry, quote_status
from app.core.security import safe_fetch_bytes, sanitize_untrusted_text, sha256_hex, validate_external_url
from app.core.sessions import ET, IST
from app.impact_engine.knowledge_graph import UNIVERSE
from app.schemas.truth import DataStatus, FreshnessLabel, MarketQuote, ProvenanceEnvelope, SourceTier

# Curated public RSS feeds (adapted taxonomy inspired by koala73/worldmonitor — AGPL-3.0 attributed)
PUBLIC_NEWS_FEEDS: list[dict] = [
    {
        "source_id": "sec_edgar_8k",
        "name": "SEC EDGAR 8-K (Official)",
        "url": "https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&type=8-K&company=&dateb=&owner=include&count=10&output=atom",
        "tier": SourceTier.T1_REGULATORY,
        "region": "United States",
        "category": "REGULATORY",
    },
    {
        "source_id": "sec_edgar_s1",
        "name": "SEC EDGAR S-1 IPOs (Official)",
        "url": "https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&type=S-1&company=&dateb=&owner=include&count=10&output=atom",
        "tier": SourceTier.T1_REGULATORY,
        "region": "United States",
        "category": "IPO",
    },
    {
        "source_id": "bbc_world_me",
        "name": "BBC World / Middle East",
        "url": "https://feeds.bbci.co.uk/news/world/middle_east/rss.xml",
        "tier": SourceTier.T3_CORROBORATED_WIRE,
        "region": "Middle East",
        "category": "GEOPOLITICS",
    },
    {
        "source_id": "aljazeera_world",
        "name": "Al Jazeera World / ME",
        "url": "https://www.aljazeera.com/xml/rss/all.xml",
        "tier": SourceTier.T3_CORROBORATED_WIRE,
        "region": "Middle East",
        "category": "GEOPOLITICS",
    },
    {
        "source_id": "guardian_me",
        "name": "The Guardian Middle East",
        "url": "https://www.theguardian.com/world/middleeast/rss",
        "tier": SourceTier.T3_CORROBORATED_WIRE,
        "region": "Middle East",
        "category": "GEOPOLITICS",
    },
    {
        "source_id": "bbc_business",
        "name": "BBC Business Global",
        "url": "https://feeds.bbci.co.uk/news/business/rss.xml",
        "tier": SourceTier.T3_CORROBORATED_WIRE,
        "region": "Global",
        "category": "MACRO",
    },
    {
        "source_id": "et_markets_in",
        "name": "Economic Times Markets (India)",
        "url": "https://economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms",
        "tier": SourceTier.T3_CORROBORATED_WIRE,
        "region": "India",
        "category": "MACRO",
    },
    {
        "source_id": "cnbc_markets",
        "name": "CNBC Top News",
        "url": "https://www.cnbc.com/id/100003114/device/rss/rss.html",
        "tier": SourceTier.T3_CORROBORATED_WIRE,
        "region": "Global",
        "category": "MACRO",
    },
    {
        "source_id": "fed_press_releases",
        "name": "Federal Reserve Press Releases",
        "url": "https://www.federalreserve.gov/feeds/press_all.xml",
        "tier": SourceTier.T1_REGULATORY,
        "region": "United States",
        "category": "MACRO",
    },
    {
        "source_id": "dw_world",
        "name": "DW World News",
        "url": "https://rss.dw.com/rdf/rss-en-world",
        "tier": SourceTier.T3_CORROBORATED_WIRE,
        "region": "Global",
        "category": "GEOPOLITICS",
    },
    {
        "source_id": "france24_me",
        "name": "France 24 Middle East",
        "url": "https://www.france24.com/en/middle-east/rss",
        "tier": SourceTier.T3_CORROBORATED_WIRE,
        "region": "Middle East",
        "category": "GEOPOLITICS",
    },
    {
        "source_id": "npr_world",
        "name": "NPR World News",
        "url": "https://feeds.npr.org/1004/rss.xml",
        "tier": SourceTier.T3_CORROBORATED_WIRE,
        "region": "Global",
        "category": "GEOPOLITICS",
    },
    {
        "source_id": "livemint_markets",
        "name": "LiveMint Markets (India)",
        "url": "https://www.livemint.com/rss/markets",
        "tier": SourceTier.T3_CORROBORATED_WIRE,
        "region": "India",
        "category": "MACRO",
    },
    {
        "source_id": "business_standard_mkts",
        "name": "Business Standard Markets",
        "url": "https://www.business-standard.com/rss/markets-106.rss",
        "tier": SourceTier.T3_CORROBORATED_WIRE,
        "region": "India",
        "category": "MACRO",
    },
]


CHOKEPOINT_KEYWORDS: dict[str, tuple[str, ...]] = {
    "STRAIT_OF_HORMUZ": ("hormuz", "persian gulf"),
    "RED_SEA_BAB_EL_MANDEB": ("red sea", "bab el-mandeb", "bab al-mandab", "bab al-mandeb"),
    "SUEZ_CANAL": ("suez", "egypt canal"),
    "STRAIT_OF_MALACCA": ("malacca",),
    "TAIWAN_STRAIT": ("taiwan strait",),
}

SHOCK_TAG_KEYWORDS: dict[str, tuple[str, ...]] = {
    "BRENT_CRUDE": ("oil", "crude", "brent", "opec", "petroleum", "refinery", "pipeline", "hormuz"),
    "CONTAINER_FREIGHT": ("shipping", "freight", "container", "vessel", "red sea", "suez", "port strike"),
    "DEFENSE_SPEND": ("missile", "airstrike", "military", "defense", "defence", "nato", "drone", "air force", "defense bill", "weapons"),
    "GOLD_SAFE_HAVEN": ("gold", "bullion", "safe haven", "sanction", "tariff"),
    "RISK_OFF_VOL": ("market crash", "market selloff", "risk-off", "vix", "financial crisis", "tariff"),
    "RATE_EXPECTATIONS": ("interest rate", "inflation", "cpi", "rate cut", "rate hike", "bond yield", "treasury yield", "hawkish", "dovish"),
    "SEMI_SUPPLY": ("chip", "semiconductor", "nvidia", "tsmc", "asml", "export control", "ai ban", "export restriction"),
}

_STOP_WORDS = {
    "the", "and", "for", "with", "that", "this", "from", "into", "over", "after",
    "about", "amid", "says", "said", "will", "would", "could", "have", "has", "been",
    "more", "than", "new", "their", "they", "what", "when", "where", "who", "why",
    "how", "are", "was", "were", "not", "but", "its", "his", "her", "our", "you",
    "report", "reports", "update", "news", "latest", "breaking",
}


def headline_cluster_tokens(title: str) -> set[str]:
    """Extract lightly stemmed content tokens for conservative cross-publisher corroboration."""
    tokens: set[str] = set()
    for raw in re.findall(r"[a-z0-9]{3,}", (title or "").lower()):
        if raw in _STOP_WORDS:
            continue
        stem = raw
        if len(stem) > 5 and stem.endswith("ing"):
            stem = stem[:-3]
        elif len(stem) > 4 and stem.endswith(("ed", "es")):
            stem = stem[:-2]
        elif len(stem) > 3 and stem.endswith("s") and not stem.endswith("ss"):
            stem = stem[:-1]
        if len(stem) >= 3 and stem not in _STOP_WORDS:
            tokens.add(stem)
    return tokens


def headlines_corroborate(tokens_a: set[str], tokens_b: set[str]) -> bool:
    """True when two independent publisher headlines/excerpts describe the same story."""
    if len(tokens_a) < 3 or len(tokens_b) < 3:
        return False
    overlap = len(tokens_a & tokens_b)
    if overlap < 3:
        return False
    jaccard = overlap / len(tokens_a | tokens_b)
    return jaccard >= 0.30 or (overlap >= 4 and overlap / min(len(tokens_a), len(tokens_b)) >= 0.6)


def classify_event_tags(text: str) -> tuple[list[str], list[str], list[str], float, float | None, float | None]:
    """Deterministically extract chokepoints, macro shock tags, sectors, severity magnitude & map coords."""
    low = re.sub(r"\b(?:west bank|river bank|food bank|blood bank)\b", " ", text.lower())

    def matches(keyword: str) -> bool:
        return bool(re.search(r"\b" + re.escape(keyword.strip()) + r"(?:s|es|ed|ing|ion)?\b", low))

    # Route names take precedence. A generic tanker, chip company or country is not a route.
    cps = [cp for cp, kws in CHOKEPOINT_KEYWORDS.items() if any(matches(k) for k in kws)]
    if not cps and any(matches(k) for k in ("tanker", "ship", "shipping", "vessel", "naval blockade")):
        if matches("houthi") or matches("yemen"):
            cps.append("RED_SEA_BAB_EL_MANDEB")
        elif matches("iran") and any(matches(k) for k in ("strait", "blockade", "gulf")):
            cps.append("STRAIT_OF_HORMUZ")
        elif matches("taiwan") and matches("blockade"):
            cps.append("TAIWAN_STRAIT")

    tags = [tg for tg, kws in SHOCK_TAG_KEYWORDS.items() if any(matches(k) for k in kws)]
    # If Hormuz/Red Sea genuinely triggered with maritime/energy context, ensure oil/freight tag exists
    if "STRAIT_OF_HORMUZ" in cps and "BRENT_CRUDE" not in tags:
        tags.append("BRENT_CRUDE")
    if "RED_SEA_BAB_EL_MANDEB" in cps and "CONTAINER_FREIGHT" not in tags:
        tags.append("CONTAINER_FREIGHT")
    if "TAIWAN_STRAIT" in cps and "SEMI_SUPPLY" not in tags:
        tags.append("SEMI_SUPPLY")

    sectors: list[str] = []
    if "BRENT_CRUDE" in tags:
        sectors.extend(["ENERGY", "AVIATION", "CHEMICALS_PAINTS"])
    if "DEFENSE_SPEND" in tags:
        sectors.append("DEFENSE")
    if "SEMI_SUPPLY" in tags:
        sectors.extend(["SEMICONDUCTORS", "TECH_IT"])
    if "RATE_EXPECTATIONS" in tags:
        sectors.extend(["BANKING", "TECH_IT", "AUTO_EV"])
    if "GOLD_SAFE_HAVEN" in tags:
        sectors.append("SAFE_HAVEN_GOLD")
    if any(matches(k) for k in ("pharma", "fda", "drug approval", "hospital stock")):
        sectors.append("PHARMA")
    if any(matches(k) for k in ("bank", "rbi", "jpmorgan", "hdfc", "credit", "loan")):
        sectors.append("BANKING")
    if any(matches(k) for k in ("automaker", "ev", "tesla", "car sales", "auto industry", "battery")):
        sectors.append("AUTO_EV")
    sectors = list(dict.fromkeys(sectors))

    # Severity heuristic magnitude (0.25..0.95)
    hits = len(cps) * 2 + len(tags)
    high_words = sum(1 for w in ("strike", "attack", "blockade", "crisis", "halt", "emergency", "war", "surge", "plunge", "crash", "sanction") if matches(w))
    mag = min(0.95, max(0.25, 0.25 + hits * 0.08 + high_words * 0.12))

    # Anchor coordinates for God's Eye map
    lat, lon = None, None
    if "STRAIT_OF_HORMUZ" in cps:
        lat, lon = 26.56, 56.25
    elif "RED_SEA_BAB_EL_MANDEB" in cps:
        lat, lon = 12.58, 43.33
    elif "SUEZ_CANAL" in cps:
        lat, lon = 30.58, 32.27
    elif "TAIWAN_STRAIT" in cps:
        lat, lon = 24.5, 119.5
    elif "india" in low or "nse" in low or "sebi" in low or "rbi" in low:
        lat, lon = 19.07, 72.87
    elif any(matches(k) for k in ("sec ", "fed ", "wall street", "nasdaq", "nyse", "us ")):
        lat, lon = 40.71, -74.00
    return cps, tags, sectors, round(mag, 2), lat, lon


def _fetch_yfinance_sync(symbols: list[str]) -> tuple[dict[str, dict], dict[str, list[float]], dict[str, Any]]:
    """Batch-fetch 1-year daily OHLCV for real technical indicators, sparklines & live delayed quotes."""
    import yfinance as yf  # type: ignore

    results: dict[str, dict] = {}
    series_map: dict[str, list[float]] = {}
    ohlcv_map: dict[str, Any] = {}
    try:
        df = yf.download(
            tickers=symbols,
            session=yahoo_session,
            period="1y",
            interval="1d",
            group_by="ticker",
            threads=True,
            progress=False,
            auto_adjust=False,
        )
        for sym in symbols:
            try:
                sub = df[sym].copy() if df.columns.nlevels > 1 else df.copy()
                sub = sub.dropna(subset=["Close"]).sort_index()
                closes = sub["Close"].dropna()
                vols = sub["Volume"].dropna() if "Volume" in sub else None
                if len(closes) < 2:
                    continue
                price = float(closes.iloc[-1])
                prev = float(closes.iloc[-2])
                vol = float(vols.iloc[-1]) if vols is not None and len(vols) and vols.index[-1] == closes.index[-1] else 0.0
                avg_vol = float(vols.iloc[:-1].tail(20).mean()) if vols is not None and len(vols) >= 2 else max(vol, 1.0)
                chg = ((price - prev) / prev * 100.0) if prev > 0 else 0.0
                rvol = (vol / avg_vol) if avg_vol > 0 else 1.0
                high = float(sub["High"].dropna().iloc[-1]) if "High" in sub and len(sub["High"].dropna()) else price
                low = float(sub["Low"].dropna().iloc[-1]) if "Low" in sub and len(sub["Low"].dropna()) else price
                if not all(math.isfinite(v) for v in (price, prev, vol, avg_vol, high, low)) or min(price, prev) <= 0:
                    continue
                results[sym] = {
                    "bar_date": closes.index[-1].date(),
                    "price": round(price, 2),
                    "prev_close": round(prev, 2),
                    "change_pct": round(chg, 2),
                    "volume": vol,
                    "avg_volume": avg_vol,
                    "rvol": round(rvol, 2),
                    "day_high": round(high, 2),
                    "day_low": round(low, 2),
                    "vwap": None,
                }
                series_map[sym] = [float(v) for v in closes.tail(30).tolist()]
                ohlcv_map[sym] = sub
            except (KeyError, IndexError, ValueError, TypeError, AttributeError):
                logging.getLogger(__name__).warning("Invalid Yahoo bars for %s", sym)
    except Exception:
        logging.getLogger(__name__).exception("Yahoo batch failed")
        return {}, {}, {}
    return results, series_map, ohlcv_map


async def fetch_market_quotes(circuits: CircuitRegistry) -> tuple[list[MarketQuote], dict[str, list[float]], dict[str, Any]]:
    """Fetch quotes & 1Y OHLCV for the full US/India/Global bellwether universe with graceful fallback."""
    cb = circuits.get("yfinance_markets", failure_threshold=3, recovery_seconds=90)
    symbols = [a.symbol for a in UNIVERSE]
    live_data: dict[str, dict] = {}
    series_map: dict[str, list[float]] = {}
    ohlcv_map: dict[str, Any] = {}

    if cb.allow():
        try:
            live_data, series_map, ohlcv_map = await asyncio.wait_for(asyncio.to_thread(_fetch_yfinance_sync, symbols), timeout=28.0)
            if live_data:
                cb.record_success()
            else:
                cb.record_failure("Empty yfinance batch response")
        except (ValueError, OSError, httpx.HTTPError, TypeError, AttributeError) as exc:
            cb.record_failure(type(exc).__name__)

    now = datetime.now(UTC)
    quotes: list[MarketQuote] = []
    for meta in UNIVERSE:
        row = live_data.get(meta.symbol)
        if row:
            close = {"IN": time(15, 30, tzinfo=IST), "US": time(16, tzinfo=ET)}.get(meta.market)
            published = datetime.combine(row["bar_date"], close or time(0, tzinfo=UTC)).astimezone(UTC)
            if close and published > now and published.date() == now.date():
                # Today's still-forming bar only establishes the session, not an intraday tick time.
                published = datetime.combine(row["bar_date"], time(0, tzinfo=UTC))
            raw_sig = sha256_hex(json.dumps([meta.symbol, row], sort_keys=True, default=str))
            quotes.append(
                MarketQuote(
                    symbol=meta.symbol,
                    name=meta.name,
                    market=meta.market,
                    sector=meta.sector,
                    currency=meta.currency,
                    price=row["price"],
                    prev_close=row["prev_close"],
                    change_pct=row["change_pct"],
                    change_5m_pct=None,
                    volume=row["volume"],
                    avg_volume=row["avg_volume"],
                    rvol=row["rvol"],
                    vwap=row["vwap"],
                    day_high=row["day_high"],
                    day_low=row["day_low"],
                    is_bellwether=meta.is_bellwether,
                    provenance=ProvenanceEnvelope(
                        source_id="yfinance_public",
                        source_name="Yahoo Finance Public Feed",
                        source_tier=SourceTier.T3_CORROBORATED_WIRE,
                        source_url=f"https://finance.yahoo.com/quote/{meta.symbol}",
                        raw_sha256=raw_sig,
                        published_at_utc=published,
                        fetched_at_utc=now,
                        freshness_label=FreshnessLabel.EOD,
                        status=DataStatus.VERIFIED,
                    ),
                )
            )
            quotes[-1].provenance.status = quote_status(quotes[-1])
        else:
            # Explicit honest fallback tagged DEGRADED / SYNTHETIC_FIXTURE so UI never fakes live prices!
            px = meta.fallback_price
            raw_sig = sha256_hex(f"fallback|{meta.symbol}|{px}")
            quotes.append(
                MarketQuote(
                    symbol=meta.symbol,
                    name=meta.name,
                    market=meta.market,
                    sector=meta.sector,
                    currency=meta.currency,
                    price=px,
                    prev_close=px,
                    change_pct=0.0,
                    change_5m_pct=None,
                    rvol=1.0,
                    vwap=None,
                    day_high=px,
                    day_low=px,
                    is_bellwether=meta.is_bellwether,
                    provenance=ProvenanceEnvelope(
                        source_id="baseline_fallback",
                        source_name="Offline Baseline Fixture",
                        source_tier=SourceTier.T4_UNVERIFIED,
                        source_url="https://finance.yahoo.com",
                        raw_sha256=raw_sig,
                        published_at_utc=now,
                        fetched_at_utc=now,
                        freshness_label=FreshnessLabel.SYNTHETIC_FIXTURE,
                        status=DataStatus.DEGRADED,
                    ),
                )
            )
    return quotes, series_map, ohlcv_map


async def fetch_rss_and_sec_items(circuits: CircuitRegistry, *, max_per_feed: int = 5) -> list[dict]:
    """Fetch official SEC EDGAR Atom feeds + global/Middle East/India public RSS feeds safely."""
    items: list[dict] = []

    async def _pull(feed: dict) -> list[dict]:
        cb = circuits.get(f"rss_{feed['source_id']}", failure_threshold=2, recovery_seconds=180)
        if not cb.allow():
            return []
        try:
            body, final_url = await safe_fetch_bytes(feed["url"], timeout=10.0)
            parsed = feedparser.parse(io.BytesIO(body))
            if not parsed.entries:
                cb.record_failure("Empty feed")
                return []
            out: list[dict] = []
            for entry in parsed.entries[:max_per_feed]:
                title = sanitize_untrusted_text(str(entry.get("title", "")), max_chars=240)
                if not title:
                    continue
                summary = sanitize_untrusted_text(str(entry.get("summary", entry.get("description", title))), max_chars=1800)
                link = str(entry.get("link", final_url))
                try:
                    validate_external_url(link, resolve_dns=False)
                except ValueError:
                    link = final_url
                domain = (urlparse(feed["url"]).hostname or "").removeprefix("www.")
                stamp = entry.get("published_parsed") or entry.get("updated_parsed")
                published = datetime(*stamp[:6], tzinfo=UTC) if stamp else None
                raw_text = f"{title}. {summary}"
                out.append(
                    {
                        "source_id": feed["source_id"],
                        "source_name": feed["name"],
                        "source_tier": feed["tier"],
                        "region": feed["region"],
                        "category": feed["category"],
                        "title": title,
                        "raw_text": raw_text,
                        "source_url": link,
                        "domain": domain,
                        "raw_sha256": sha256_hex(raw_text),
                        "published_at_utc": published,
                    }
                )
            cb.record_success()
            return out
        except (ValueError, OSError, httpx.HTTPError, TypeError, AttributeError) as exc:
            cb.record_failure(type(exc).__name__)
            return []

    batches = await asyncio.gather(*[_pull(f) for f in PUBLIC_NEWS_FEEDS], return_exceptions=False)
    for b in batches:
        items.extend(b)
    return items


async def fetch_gdelt_middle_east_pulse(circuits: CircuitRegistry, *, max_records: int = 8) -> list[dict]:
    """Query free GDELT DOC 2.0 API for live Middle East crisis, Hormuz, Red Sea & oil shock stories."""
    cb = circuits.get("gdelt_me_crisis", failure_threshold=2, recovery_seconds=180)
    if not cb.allow():
        return []
    url = (
        "https://api.gdeltproject.org/api/v2/doc/doc"
        "?query=(Hormuz%20OR%20%22Red%20Sea%22%20OR%20OPEC%20OR%20Iran%20oil%20OR%20Israel%20strike)"
        "&mode=ArtList&maxrecords=8&format=json&sort=DateDesc"
    )
    try:
        body, _ = await safe_fetch_bytes(url, timeout=5.0)
        data = json.loads(body)
        out: list[dict] = []
        for art in (data.get("articles") or [])[:max_records]:
            title = sanitize_untrusted_text(str(art.get("title", "")), max_chars=240)
            link = str(art.get("url", ""))
            if not title or not link:
                continue
            try:
                validate_external_url(link, resolve_dns=False)
                published = datetime.strptime(art["seendate"], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
            except (ValueError, KeyError, TypeError):
                continue
            domain = sanitize_untrusted_text((urlparse(link).hostname or "").removeprefix("www."))
            raw_text = f"{title}. Reported via {domain} (GDELT Global Crisis Index)."
            out.append(
                {
                    "source_id": "gdelt_doc_v2",
                    "source_name": f"GDELT / {domain}",
                    "source_tier": SourceTier.T3_CORROBORATED_WIRE,
                    "region": "Middle East",
                    "category": "GEOPOLITICS",
                    "title": title,
                    "raw_text": raw_text,
                    "source_url": link,
                    "domain": domain,
                    "raw_sha256": sha256_hex(raw_text),
                    "published_at_utc": published,
                }
            )
        cb.record_success()
        return out
    except (ValueError, OSError, httpx.HTTPError, TypeError, AttributeError) as exc:
        cb.record_failure(type(exc).__name__)
        return []
