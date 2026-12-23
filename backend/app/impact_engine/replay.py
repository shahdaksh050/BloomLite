"""Historical macro analogs. Keep the archive independent of the signal universe."""

from datetime import date, timedelta
from threading import Lock
from time import monotonic

import numpy as np
import pandas as pd

from app.adapters.yahoo import yahoo_session

SYMBOLS = ("^VIX", "^INDIAVIX", "BZ=F", "DX-Y.NYB", "^TNX", "SPY", "^NSEI")
HORIZONS = (5, 21, 63)
_lock = Lock()
_archive = pd.DataFrame()
_retry_at = 0.0


def archive() -> pd.DataFrame:
    """One on-demand batch per six hours. Back off on partial responses."""
    global _archive, _retry_at
    with _lock:
        if monotonic() >= _retry_at:
            _retry_at = monotonic() + 900
            try:
                import yfinance as yf

                batch = yf.download(
                    list(SYMBOLS),
                    session=yahoo_session,
                    period="10y",
                    interval="1d",
                    auto_adjust=False,
                    progress=False,
                    threads=False,
                    timeout=8,
                )
                closes = batch["Close"].reindex(columns=SYMBOLS).sort_index()
                if closes.count().min() >= 252:
                    _archive = closes
                    _retry_at = monotonic() + 21600
            except (KeyError, TypeError, ValueError, OSError, AttributeError):
                return _archive
        return _archive


def replay(closes: pd.DataFrame, target: str, as_of: date) -> dict:
    """Rank complete, disjoint episodes using information available by the cutoff."""
    unavailable = {"status": "INSUFFICIENT_DATA", "episodes": [], "fan": []}
    if closes.empty or not set(SYMBOLS).issubset(closes):
        return unavailable
    x = closes.loc[closes.index.date <= as_of, list(SYMBOLS)].replace([np.inf, -np.inf], np.nan)
    x = x.loc[~x.index.duplicated(keep="last")].sort_index()
    x = x.where(x > 0)
    oil, spy = x["BZ=F"].dropna(), x["SPY"].dropna()
    states = pd.DataFrame(
        {
            "VIX": x["^VIX"],
            "India VIX": x["^INDIAVIX"],
            "Brent 20d %": 100 * oil.pct_change(20, fill_method=None),
            "DXY": x["DX-Y.NYB"],
            "US 10Y %": x["^TNX"],
            "SPY drawdown %": 100 * (spy / spy.rolling(252).max() - 1),
        }
    ).dropna()
    # Preserve the target's own exchange calendar for forward returns.
    prices = x[target].dropna()
    states = states.loc[states.index.intersection(prices.index)]
    if len(states) < 100:
        return unavailable
    current = states.index[-1]
    if current.date() < as_of - timedelta(days=5):
        return {**unavailable, "status": "STALE", "date": current.date().isoformat()}
    prices = prices.loc[:current]
    # A US close occurs after that day's NSE close. Enter the Nifty replay at
    # the following local close so no return precedes the completed macro vector.
    lag = int(target == "^NSEI")
    candidates = states.loc[states.index.isin(prices.index[: -(max(HORIZONS) + lag)])]
    if candidates.empty:
        return unavailable
    scale = candidates.std(ddof=0).clip(lower=1e-8)
    distances = (((candidates - states.iloc[-1]) / scale) ** 2).mean(axis=1) ** 0.5
    picks = []
    for stamp in distances.sort_values(kind="stable").index:
        pos = prices.index.get_loc(stamp)
        if all(abs(pos - prior) >= max(HORIZONS) for prior in picks):
            picks.append(pos)
        if len(picks) == 5:
            break
    episodes, fan = [], []
    for pos in picks:
        stamp = prices.index[pos]
        start = pos + lag
        episodes.append(
            {
                "date": stamp.date().isoformat(),
                "entry_date": prices.index[start].date().isoformat(),
                "distance": round(float(distances[stamp]), 3),
                "state": states.loc[stamp].round(2).to_dict(),
                "returns": [
                    round(float((prices.iloc[start + h] / prices.iloc[start] - 1) * 100), 4) for h in HORIZONS
                ],
            }
        )
    for i, h in enumerate(HORIZONS):
        values = np.array([e["returns"][i] for e in episodes])
        fan.append(
            {
                "sessions": h,
                "up_pct": round(float((values > 0).mean() * 100), 1),
                "band": np.percentile(values, [10, 50, 90]).round(2).tolist(),
            }
        )
    return {
        "status": "HISTORICAL",
        "date": current.date().isoformat(),
        "target": target,
        "state": states.iloc[-1].round(2).to_dict(),
        "episodes": episodes,
        "fan": fan,
    }
