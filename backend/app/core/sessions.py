"""Market session clock for India (IST), US (EST/EDT), and 24/7 Global/Crypto."""

from __future__ import annotations

from datetime import UTC, datetime, time
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
ET = ZoneInfo("America/New_York")


def _session_india(now_utc: datetime) -> dict:
    local = now_utc.astimezone(IST)
    t = local.time()
    weekday = local.weekday()  # 0=Mon .. 6=Sun
    if weekday >= 5:
        phase = "CLOSED_WEEKEND"
        is_live = False
    elif time(9, 0) <= t < time(9, 15):
        phase = "PRE_OPEN"
        is_live = True
    elif time(9, 15) <= t <= time(15, 30):
        phase = "REGULAR_TRADING"
        is_live = True
    elif time(15, 30) < t <= time(16, 0):
        phase = "POST_CLOSE"
        is_live = False
    else:
        phase = "CLOSED"
        is_live = False
    return {
        "market": "IN",
        "exchange": "NSE/BSE",
        "local_time": local.strftime("%H:%M:%S IST"),
        "phase": phase,
        "is_live": is_live,
    }


def _session_us(now_utc: datetime) -> dict:
    local = now_utc.astimezone(ET)
    t = local.time()
    weekday = local.weekday()
    if weekday >= 5:
        phase = "CLOSED_WEEKEND"
        is_live = False
    elif time(4, 0) <= t < time(9, 30):
        phase = "PRE_MARKET"
        is_live = True
    elif time(9, 30) <= t <= time(16, 0):
        phase = "REGULAR_TRADING"
        is_live = True
    elif time(16, 0) < t <= time(20, 0):
        phase = "AFTER_HOURS"
        is_live = True
    else:
        phase = "CLOSED"
        is_live = False
    return {
        "market": "US",
        "exchange": "NYSE/NASDAQ",
        "local_time": local.strftime("%H:%M:%S ET"),
        "phase": phase,
        "is_live": is_live,
    }


def get_market_sessions(now_utc: datetime | None = None) -> dict:
    ref = now_utc or datetime.now(UTC)
    india = _session_india(ref)
    us = _session_us(ref)
    overlap = india["phase"] == "REGULAR_TRADING" and us["phase"] in ("PRE_MARKET", "REGULAR_TRADING")
    return {
        "utc_time": ref.isoformat(),
        "india": india,
        "us": us,
        "global_macro": {
            "market": "GLOBAL",
            "exchange": "CME/FX/CRUDE/GOLD",
            "phase": "CONTINUOUS" if ref.weekday() < 5 else "LIMITED_WEEKEND",
            "is_live": ref.weekday() < 5,
        },
        "overlap_active": overlap,
    }
