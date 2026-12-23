"""
Official Government & Satellite API Adapters (SSRF-safe, key-redacted provenance, circuit-breaker protected):
- FRED (St. Louis Fed — T1_REGULATORY): US 10Y yield, Fed Funds, 10Y Breakeven Inflation, USD Index
- EIA v2 (U.S. Energy Info Admin — T1_REGULATORY): Brent/WTI spot crude & weekly US crude inventories
- NASA FIRMS (VIIRS_SNPP_NRT Satellite — Official Earth Telemetry): Middle East / Hormuz / Red Sea thermal anomalies

SECURITY INVARIANT: API keys are NEVER stored in ProvenanceEnvelope.source_url, logs, or API responses.
"""

from __future__ import annotations

import asyncio
import csv
import io
import json
import math
from datetime import UTC, datetime
from typing import Any

import httpx

from app.core.config import get_settings
from app.core.reliability import CircuitRegistry
from app.core.security import safe_fetch_bytes, sanitize_untrusted_text, sha256_hex

# --- FRED (Federal Reserve Economic Data) ---
FRED_SERIES: list[tuple[str, str, str]] = [
    ("DGS1MO", "US 1M Treasury Yield", "%"),
    ("DGS2MO", "US 2M Treasury Yield", "%"),
    ("DGS3MO", "US 3M Treasury Yield", "%"),
    ("DGS10", "US 10Y Treasury Yield", "%"),
    ("DFF", "Fed Funds Rate", "%"),
    ("T10YIE", "10Y Breakeven Inflation", "%"),
    ("DTWEXBGS", "Trade-Weighted USD Index", "idx"),
]


async def fetch_fred_macro(circuits: CircuitRegistry) -> list[dict[str, Any]]:
    cfg = get_settings()
    key = cfg.fred_api_key.strip()
    if not key:
        return []
    cb = circuits.get("fred_api", failure_threshold=2, recovery_seconds=180)
    if not cb.allow():
        return []

    async def _one(series_id: str, label: str, unit: str) -> dict[str, Any] | None:
        url = (
            f"https://api.stlouisfed.org/fred/series/observations"
            f"?series_id={series_id}&api_key={key}&file_type=json&sort_order=desc&limit=5"
        )
        body, _ = await safe_fetch_bytes(url, timeout=10.0)
        data = json.loads(body.decode("utf-8"))
        obs = [o for o in (data.get("observations") or []) if o.get("value") not in (None, ".", "")]
        if not obs:
            return None
        latest = float(obs[0]["value"])
        prev = float(obs[1]["value"]) if len(obs) >= 2 else latest
        delta = round(latest - prev, 4)
        raw_hash = sha256_hex(f"fred|{series_id}|{obs[0]['date']}|{latest}|{prev}")
        return {
            "provider": "FRED",
            "series_id": series_id,
            "label": label,
            "value": round(latest, 3),
            "prev_value": round(prev, 3),
            "delta": round(delta, 3),
            "unit": unit,
            "as_of_date": obs[0]["date"],
            "source_tier": "T1_REGULATORY",
            "source_url": f"https://fred.stlouisfed.org/series/{series_id}",  # clean public URL (no key!)
            "raw_sha256": raw_hash,
            "fetched_at_utc": datetime.now(UTC).isoformat(),
        }

    try:
        res = await asyncio.gather(*[_one(sid, lbl, u) for sid, lbl, u in FRED_SERIES], return_exceptions=True)
        out = [r for r in res if isinstance(r, dict) and all(math.isfinite(r[k]) for k in ("value", "prev_value", "delta"))]
        if out:
            cb.record_success()
        else:
            cb.record_failure("FRED returned no valid observations")
        return out
    except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError, csv.Error) as exc:
        cb.record_failure(type(exc).__name__)
        return []


# --- EIA v2 (U.S. Energy Information Administration) ---
async def fetch_eia_energy(circuits: CircuitRegistry) -> list[dict[str, Any]]:
    cfg = get_settings()
    key = cfg.eia_api_key.strip()
    if not key:
        return []
    cb = circuits.get("eia_api", failure_threshold=2, recovery_seconds=180)
    if not cb.allow():
        return []

    async def _spot(series_code: str, label: str) -> dict[str, Any] | None:
        url = (
            f"https://api.eia.gov/v2/petroleum/pri/spt/data/"
            f"?api_key={key}&frequency=daily&data[0]=value&facets[series][]={series_code}"
            f"&sort[0][column]=period&sort[0][direction]=desc&offset=0&length=5"
        )
        body, _ = await safe_fetch_bytes(url, timeout=12.0)
        rows = (json.loads(body.decode("utf-8")).get("response") or {}).get("data") or []
        valid = [r for r in rows if r.get("value") is not None]
        if not valid:
            return None
        latest = float(valid[0]["value"])
        prev = float(valid[1]["value"]) if len(valid) >= 2 else latest
        pct = round(((latest - prev) / prev * 100.0) if prev > 0 else 0.0, 2)
        return {
            "provider": "EIA",
            "series_id": series_code,
            "label": label,
            "value": round(latest, 2),
            "prev_value": round(prev, 2),
            "delta": round(latest - prev, 2),
            "change_pct": pct,
            "unit": "USD/bbl",
            "as_of_date": str(valid[0].get("period", "")),
            "source_tier": "T1_REGULATORY",
            "source_url": "https://www.eia.gov/dnav/pet/pet_pri_spt_s1_d.htm",  # clean public URL
            "raw_sha256": sha256_hex(f"eia|{series_code}|{valid[0].get('period')}|{latest}"),
            "fetched_at_utc": datetime.now(UTC).isoformat(),
        }

    async def _stocks() -> dict[str, Any] | None:
        url = (
            f"https://api.eia.gov/v2/petroleum/stoc/wstk/data/"
            f"?api_key={key}&frequency=weekly&data[0]=value&facets[series][]=WCESTUS1"
            f"&sort[0][column]=period&sort[0][direction]=desc&offset=0&length=5"
        )
        body, _ = await safe_fetch_bytes(url, timeout=12.0)
        rows = (json.loads(body.decode("utf-8")).get("response") or {}).get("data") or []
        valid = [r for r in rows if r.get("value") is not None]
        if not valid:
            return None
        latest = float(valid[0]["value"])  # thousand barrels
        prev = float(valid[1]["value"]) if len(valid) >= 2 else latest
        delta_mbbl = round((latest - prev) / 1000.0, 2)
        return {
            "provider": "EIA",
            "series_id": "WCESTUS1",
            "label": "US Crude Stocks (Ex-SPR)",
            "value": round(latest / 1000.0, 2),
            "prev_value": round(prev / 1000.0, 2),
            "delta": delta_mbbl,
            "change_pct": round(((latest - prev) / prev * 100.0) if prev > 0 else 0.0, 2),
            "unit": "M bbl",
            "as_of_date": str(valid[0].get("period", "")),
            "source_tier": "T1_REGULATORY",
            "source_url": "https://www.eia.gov/petroleum/supply/weekly/",
            "raw_sha256": sha256_hex(f"eia|WCESTUS1|{valid[0].get('period')}|{latest}"),
            "fetched_at_utc": datetime.now(UTC).isoformat(),
        }

    try:
        res = await asyncio.gather(
            _spot("RBRTE", "Brent Crude Spot (EIA)"),
            _spot("RWTC", "WTI Crude Spot (EIA)"),
            _stocks(),
            return_exceptions=True,
        )
        out = [r for r in res if isinstance(r, dict) and all(math.isfinite(r[k]) for k in ("value", "prev_value", "delta"))]
        if out:
            cb.record_success()
        else:
            cb.record_failure("EIA returned no valid series")
        return out
    except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError, csv.Error) as exc:
        cb.record_failure(type(exc).__name__)
        return []


# --- NASA FIRMS (Satellite Thermal Anomalies — Middle East / Hormuz / Red Sea) ---
def _classify_me_zone(lat: float, lon: float) -> str:
    if 24.0 <= lat <= 28.5 and 52.0 <= lon <= 59.0:
        return "STRAIT_OF_HORMUZ"
    if 12.0 <= lat <= 20.5 and 38.0 <= lon <= 45.5:
        return "RED_SEA_BAB_EL_MANDEB"
    if 29.0 <= lat <= 32.0 and 31.5 <= lon <= 34.0:
        return "SUEZ_CANAL"
    return "MIDDLE_EAST_CORE"


async def fetch_nasa_firms_me(circuits: CircuitRegistry) -> dict[str, Any]:
    cfg = get_settings()
    key = cfg.nasa_firms_map_key.strip()
    if not key:
        return {"enabled": False, "total_detections": 0, "high_frp_count": 0, "zones": {}, "hotspots": []}
    cb = circuits.get("nasa_firms", failure_threshold=2, recovery_seconds=240)
    if not cb.allow():
        return {"enabled": True, "status": "CIRCUIT_OPEN", "total_detections": 0, "high_frp_count": 0, "zones": {}, "hotspots": []}

    # Bounding box covering Red Sea / Suez / Persian Gulf / Strait of Hormuz / Iran / Iraq / Levant
    bbox = "32,11,62,38"
    datasets = ("VIIRS_NOAA20_NRT", "MODIS_NRT", "VIIRS_SNPP_NRT")
    try:
        rows: list[dict[str, str]] = []
        used_satellite = "VIIRS_NOAA20_NRT"
        for ds in datasets:
            url = f"https://firms.modaps.eosdis.nasa.gov/api/area/csv/{key}/{ds}/{bbox}/1"
            body, _ = await safe_fetch_bytes(url, timeout=15.0, max_bytes=8 * 1024 * 1024)
            text = body.decode("utf-8", errors="replace")
            parsed = list(csv.DictReader(io.StringIO(text)))
            if parsed and {"latitude", "longitude", "frp"} <= parsed[0].keys():
                rows = parsed
                used_satellite = ds
                break
        if not rows:
            raise ValueError("Missing FIRMS data")
        zones: dict[str, int] = {}
        high_frp: list[dict[str, Any]] = []
        for r in rows:
            try:
                lat = float(r.get("latitude", 0))
                lon = float(r.get("longitude", 0))
                frp = float(r.get("frp", 0) or 0)
            except (TypeError, ValueError):
                continue
            if not (11 <= lat <= 38 and 32 <= lon <= 62 and math.isfinite(frp)):
                continue
            zone = _classify_me_zone(lat, lon)
            zones[zone] = zones.get(zone, 0) + 1
            if frp >= 25.0:
                high_frp.append(
                    {
                        "lat": round(lat, 3),
                        "lon": round(lon, 3),
                        "frp_mw": round(frp, 1),
                        "confidence": sanitize_untrusted_text(str(r.get("confidence", "")), max_chars=20),
                        "zone": zone,
                        "acq_date": sanitize_untrusted_text(str(r.get("acq_date", "")), max_chars=20),
                        "acq_time": sanitize_untrusted_text(str(r.get("acq_time", "")), max_chars=20),
                    }
                )
        total = sum(zones.values())
        if not total:
            raise ValueError("No valid FIRMS observations")
        high_frp.sort(key=lambda x: x["frp_mw"], reverse=True)
        cb.record_success()
        return {
            "enabled": True,
            "status": "VERIFIED",
            "satellite": used_satellite,
            "window": "24h",
            "bbox": bbox,
            "total_detections": total,
            "high_frp_count": len(high_frp),
            "zones": zones,
            "hotspots": high_frp[:12],
            "raw_sha256": sha256_hex(body),
            "source_url": "https://firms.modaps.eosdis.nasa.gov/map/",
            "fetched_at_utc": datetime.now(UTC).isoformat(),
        }
    except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError, csv.Error) as exc:
        cb.record_failure(type(exc).__name__)
        return {
            "enabled": True,
            "status": "DEGRADED",
            "error": type(exc).__name__,
            "total_detections": 0,
            "high_frp_count": 0,
            "zones": {},
            "hotspots": [],
        }


async def fetch_all_official_telemetry(circuits: CircuitRegistry) -> dict[str, Any]:
    fred, eia, firms = await asyncio.gather(
        fetch_fred_macro(circuits),
        fetch_eia_energy(circuits),
        fetch_nasa_firms_me(circuits),
    )
    return {"fred": fred, "eia": eia, "firms": firms}
