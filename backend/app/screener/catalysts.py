"""Dated calendar snapshot and descriptive same-market hedge comparisons."""

from collections import defaultdict
from datetime import date, timedelta

import numpy as np
import pandas as pd

# Scheduled decision/release dates as published on 2026-12-23. Never project recurrences.
SCHEDULE = {
    "FOMC": (
        "https://www.federalreserve.gov/newsevents/pressreleases/monetary20261112a.htm",
        "01-27 03-17 04-28 06-09 07-28 09-15 11-17",
    ),
    "US CPI": (
        "https://www.bls.gov/schedule/news_release/cpi.htm",
        "01-13 02-11 03-10 04-13 05-12 06-10 07-14 08-11 09-14 10-14 11-10",
    ),
    "RBI": ("https://www.rbi.org.in/Scripts/FS_PressRelease.aspx?prid=62422", "02-05"),
    "OPEC+": ("https://www.opec.org/pr-detail/628-29-november-2026.html", "06-06"),
    "US OPEX": (
        "https://infomemo.theocc.com/infomemos?number=60537",
        "01-15 02-19 03-19 04-16 05-21 06-17 07-16 08-20 09-17 10-15 11-19 12-17",
    ),
}


def catalyst_calendar(earnings: dict, today: date, days: int, expiries: list[date] | None = None) -> dict:
    lanes = defaultdict(list)
    for stamp in sorted(set(expiries or [])):
        lanes[stamp].append("Nifty OPEX")
    for lane, (_, dates) in SCHEDULE.items():
        for stamp in dates.split():
            lanes[date.fromisoformat("2027-" + stamp)].append(lane)
    for symbol, data in sorted(earnings.items()):
        try:
            stamp = date.fromisoformat(data.get("next_earnings_date"))
        except (ValueError, TypeError):
            continue
        lanes[stamp].append(symbol)
    rows = [
        {"date": stamp.isoformat(), "events": items, "collision": len(items) > 1}
        for stamp, items in sorted(lanes.items())
        if today <= stamp < today + timedelta(days=days)
    ]
    return {
        "rows": rows,
        "sources": {**{lane: url for lane, (url, _) in SCHEDULE.items()},
                    "Nifty OPEX": "https://www.nseindia.com/option-chain"},
        "nifty_available": bool(expiries),
        "snapshot": "2026-12-23",
        "earnings_available": any(r.get("next_earnings_date") for r in earnings.values()),
    }


def hedge_pairs(symbol: str, frames: dict, benchmark: str) -> list[dict]:
    """Hedge one unit of notional by beta ratio using common observed dates."""
    if symbol not in frames or benchmark not in frames or symbol == benchmark:
        return []
    candidates = []
    for peer in sorted(set(frames) - {symbol, benchmark}):
        series = [frames[s]["Close"] for s in (symbol, peer, benchmark)]
        prices = pd.concat(series, axis=1, join="inner").sort_index().tail(127)
        if len(prices) < 64 or any(s.index.max() != prices.index[-1] for s in series):
            continue
        if not np.isfinite(prices.values).all() or (prices.values <= 0).any():
            continue
        logs = np.log(prices.values)
        returns = np.diff(logs, axis=0)
        cov = np.cov(returns.T)
        if np.min(np.diag(cov)) <= 1e-12:
            continue
        left, right = cov[:2, 2] / cov[2, 2]
        corr = cov[0, 1] / np.sqrt(cov[0, 0] * cov[1, 1])
        if min(left, right) < 0.1 or corr <= 0:
            continue
        ratio = left / right
        spread = logs[:, 0] - ratio * logs[:, 1]
        std = spread.std(ddof=1)
        if std < 1e-8 or np.var(spread[:-1]) < 1e-12:
            continue
        phi = np.cov(spread[:-1], spread[1:], ddof=0)[0, 1] / np.var(spread[:-1])
        half = float(np.log(0.5) / np.log(phi)) if 0 < phi < 1 else None
        candidates.append(
            {
                "symbol": peer,
                "ratio": round(float(ratio), 3),
                "correlation": round(float(corr), 3),
                "spread_z": round(float((spread[-1] - spread.mean()) / std), 2),
                "half_life": round(half, 1) if half is not None else None,
                "sessions": len(returns),
                "date": prices.index[-1].date().isoformat(),
            }
        )
    return sorted(candidates, key=lambda r: (-r["correlation"], abs(r["ratio"] - 1)))[:5]
