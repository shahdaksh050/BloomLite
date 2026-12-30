"""
Master Single-Stock Analysis Service — Custom Ticker Support + Unified Master Conviction.

Combines EVERY tool in BloomLite's arsenal for ANY equity ticker (Core 49, 139 scanner pool,
or an arbitrary user-entered US/India symbol like `AAPL`, `TSLA`, `TCS.NS`, `ZOMATO.NS`):
  1. Trend & Momentum (1Y OHLCV technicals, EMA stack, RSI-14, MACD, ADX, Minervini, Squeeze, 12-1M)
  2. Business Health & Value (Yahoo fundamentals + SEC EDGAR XBRL Novy-Marx/Accruals/Piotroski)
  3. Earnings & Smart Money (PEAD/SUE, 30D EPS revision breadth, earnings blackout, NSE Delivery %)
  4. Options & Market Mood (Live US yfinance / India NSE v3 chain, ATM IV, PCR, Skew, VRP, Gamma Flip)
  5. Macro, Risk & Geopolitics (HMM Regime, shrunk Market/Oil/FX/VIX betas, Already Priced-In, Event links)

Outputs ONE deterministic Master Conviction (0-100) with transparent pillar weights renormalized
strictly across observed data (never fabricates missing pillars), a plain-English verdict for
non-traders, and a complete Trade Plan (Entry Zone, Stop-Loss, Profit Target, Net R:R, Size %).
"""

from __future__ import annotations

import asyncio
import logging
import math
import re
import threading
import time
from collections import OrderedDict
from datetime import UTC, datetime
from typing import Any, Literal

import numpy as np
import pandas as pd

from app.adapters.earnings_adapter import fetch_earnings_batch
from app.adapters.edgar_xbrl import fetch_edgar_xbrl_batch
from app.adapters.india_feeds import fetch_india_option_chain, map_bloomlite_to_nse_symbol
from app.adapters.option_chains import fetch_live_option_chain
from app.adapters.yahoo import yahoo_session
from app.core.reliability import quote_status
from app.derivatives.options_engine import build_options_summary
from app.impact_engine.empirical_betas import estimate_shrunk_beta
from app.impact_engine.knowledge_graph import ASSET_MAP
from app.impact_engine.priced_in import compute_priced_in_analysis
from app.schemas.truth import DataStatus, FreshnessLabel
from app.screener.fundamentals import compute_fundamentals_snapshot, fetch_fundamentals_batch
from app.screener.technicals import compute_technicals
from app.signal_engine.recommender import ROUND_TRIP_COST_BPS

logger = logging.getLogger(__name__)

_SYMBOL_RE = re.compile(r"^[A-Za-z0-9.\-^=]{1,20}$")
_CACHE_LOCK = threading.Lock()
_MAX_CACHE_ENTRIES = 64
_CUSTOM_OHLCV_CACHE: OrderedDict[str, tuple[float, pd.DataFrame, dict[str, Any]]] = OrderedDict()
_INTRADAY_CACHE: OrderedDict[str, tuple[float, pd.DataFrame | None]] = OrderedDict()
_CACHE_TTL_S = 300.0
_INTRADAY_TTL_S = 120.0
_MAX_DAILY_STALE_DAYS = 5


def _cache_get(cache: OrderedDict[str, Any], key: str, ttl: float) -> tuple[bool, Any]:
    now = time.monotonic()
    with _CACHE_LOCK:
        item = cache.get(key)
        if item is None:
            return False, None
        if (now - item[0]) >= ttl:
            cache.pop(key, None)
            return False, None
        cache.move_to_end(key)
        return True, item


def _cache_set(cache: OrderedDict[str, Any], key: str, value: tuple[Any, ...]) -> None:
    with _CACHE_LOCK:
        cache[key] = value
        cache.move_to_end(key)
        while len(cache) > _MAX_CACHE_ENTRIES:
            cache.popitem(last=False)


def normalize_symbol(raw: str) -> str:
    sym = raw.strip().upper()
    if not _SYMBOL_RE.fullmatch(sym):
        raise ValueError("Invalid ticker symbol format. Use letters, numbers, '.', '-', '^', or '='.")
    return sym


def _clamp(val: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, val))


def _fetch_custom_ohlcv(symbol: str) -> tuple[pd.DataFrame | None, dict[str, Any]]:
    hit, cached = _cache_get(_CUSTOM_OHLCV_CACHE, symbol, _CACHE_TTL_S)
    if hit and cached is not None:
        return cached[1], cached[2]

    import yfinance as yf  # type: ignore

    tk = yf.Ticker(symbol, session=yahoo_session)
    hist = tk.history(period="1y", interval="1d", auto_adjust=True)
    if hist is None or hist.empty or "Close" not in hist or len(hist) < 5:
        return None, {}
    hist = hist.dropna(subset=["Close"])
    if hist.empty:
        return None, {}
    meta: dict[str, Any] = {}
    try:
        fast = getattr(tk, "fast_info", None)
        if fast is not None:
            meta["currency"] = getattr(fast, "currency", None)
    except Exception as exc:  # noqa: BLE001 — optional metadata
        logger.debug("fast_info unavailable for %s: %s", symbol, type(exc).__name__)
        meta = {}
    _cache_set(_CUSTOM_OHLCV_CACHE, symbol, (time.monotonic(), hist, meta))
    return hist, meta


def _fetch_intraday_ohlcv(symbol: str) -> pd.DataFrame | None:
    """Fetch 5-minute intraday OHLCV bars over 5 trading days via SSRF-safe yahoo_session (2m bounded LRU cache)."""
    hit, cached = _cache_get(_INTRADAY_CACHE, symbol, _INTRADAY_TTL_S)
    if hit and cached is not None:
        return cached[1]

    import yfinance as yf  # type: ignore

    try:
        hist = yf.Ticker(symbol, session=yahoo_session).history(period="5d", interval="5m", auto_adjust=True)
        if hist is None or hist.empty or "Close" not in hist or len(hist) < 6:
            _cache_set(_INTRADAY_CACHE, symbol, (time.monotonic(), None))
            return None
        hist = hist.dropna(subset=["Close"])
        result = hist if not hist.empty else None
        _cache_set(_INTRADAY_CACHE, symbol, (time.monotonic(), result))
        return result
    except Exception as exc:  # noqa: BLE001 — optional intraday enrichment
        logger.debug("Intraday OHLCV unavailable for %s: %s", symbol, type(exc).__name__)
        _cache_set(_INTRADAY_CACHE, symbol, (time.monotonic(), None))
        return None


def compute_support_resistance(
    ohlcv: pd.DataFrame | None,
    *,
    spot: float,
    mode: Literal["swing", "intraday"] = "swing",
    vwap: float | None = None,
) -> dict[str, Any]:
    """
    Deterministic Support & Resistance engine using:
      - Local swing-high / swing-low pivot clustering (multi-touch price levels)
      - Classic Floor Pivot Points (P, S1, S2, R1, R2) from the prior completed bar/session
      - Chart series prepared cleanly for the visual SupportResistanceChart component
    """
    empty: dict[str, Any] = {
        "available": False,
        "pivot": None,
        "supports": [],
        "resistances": [],
        "nearest_support": None,
        "nearest_resistance": None,
        "range_position_pct": None,
        "position_label": "INSUFFICIENT_DATA",
        "chart_bars": [],
    }
    if ohlcv is None or ohlcv.empty or "Close" not in ohlcv or spot <= 0:
        return empty

    df = ohlcv.dropna(subset=["Close"]).copy()
    if len(df) < 10:
        return empty

    closes = df["Close"].astype(float).to_numpy()
    highs = df["High"].astype(float).to_numpy() if "High" in df else closes
    lows = df["Low"].astype(float).to_numpy() if "Low" in df else closes

    # Limit chart window for clean readability
    chart_slice = df.tail(78 if mode == "intraday" else 90)
    chart_bars: list[dict[str, Any]] = []
    for idx, row in chart_slice.iterrows():
        c_val = float(row["Close"])
        if not math.isfinite(c_val):
            continue
        o_val = float(row["Open"]) if "Open" in row and math.isfinite(float(row["Open"])) else c_val
        h_val = float(row["High"]) if "High" in row and math.isfinite(float(row["High"])) else max(o_val, c_val)
        l_val = float(row["Low"]) if "Low" in row and math.isfinite(float(row["Low"])) else min(o_val, c_val)
        if mode == "intraday":
            lbl = idx.strftime("%H:%M") if hasattr(idx, "strftime") else str(idx)
        else:
            lbl = idx.strftime("%b %d") if hasattr(idx, "strftime") else str(idx)
        chart_bars.append({
            "label": lbl,
            "price": round(c_val, 2),
            "open": round(o_val, 2),
            "high": round(h_val, 2),
            "low": round(l_val, 2),
            "close": round(c_val, 2),
        })

    # Classic Floor Pivots from previous completed session (20D swing range for daily, prior bar for intraday)
    pivot = r1 = s1 = r2 = s2 = None
    if len(df) >= 2:
        if mode == "swing":
            look = min(len(highs), 21)
            h_slice = highs[-look:-1]
            l_slice = lows[-look:-1]
        else:
            h_slice = highs[-2:-1]
            l_slice = lows[-2:-1]
        h_fin = h_slice[np.isfinite(h_slice)]
        l_fin = l_slice[np.isfinite(l_slice)]
        pc = float(closes[-2])
        if len(h_fin) > 0 and len(l_fin) > 0 and math.isfinite(pc) and pc > 0:
            ph = float(np.max(h_fin))
            pl = float(np.min(l_fin))
            if ph > 0 and pl > 0:
                pivot = (ph + pl + pc) / 3.0
                r1 = 2.0 * pivot - pl
                s1 = 2.0 * pivot - ph
                r2 = pivot + (ph - pl)
                s2 = pivot - (ph - pl)

    # Detect local swing highs / lows across lookback window
    w = 2 if mode == "intraday" else 3
    look_start = max(w, len(closes) - (78 if mode == "intraday" else 140))
    raw_levels: list[tuple[float, str]] = []
    for i in range(look_start, len(closes) - w):
        h_win = highs[i - w : i + w + 1]
        l_win = lows[i - w : i + w + 1]
        h_ok = h_win[np.isfinite(h_win)]
        l_ok = l_win[np.isfinite(l_win)]
        if len(h_ok) > 0 and math.isfinite(highs[i]) and highs[i] >= float(np.max(h_ok)):
            raw_levels.append((float(highs[i]), "swing_high"))
        if len(l_ok) > 0 and math.isfinite(lows[i]) and lows[i] <= float(np.min(l_ok)):
            raw_levels.append((float(lows[i]), "swing_low"))

    for val, kind in ((r1, "pivot_r1"), (r2, "pivot_r2"), (s1, "pivot_s1"), (s2, "pivot_s2")):
        if val is not None and math.isfinite(val) and val > 0:
            raw_levels.append((float(val), kind))

    # Cluster nearby levels within tolerance (0.45% intraday / 1.4% swing)
    tol = 0.0045 if mode == "intraday" else 0.014
    raw_levels.sort(key=lambda x: x[0])
    clusters: list[dict[str, Any]] = []
    for lv, kind in raw_levels:
        if clusters and abs(lv - clusters[-1]["sum"] / clusters[-1]["count"]) / max(spot, 1e-6) <= tol:
            c = clusters[-1]
            c["sum"] += lv
            c["count"] += 1
            c["kinds"].add(kind)
        else:
            clusters.append({"sum": lv, "count": 1, "kinds": {kind}})

    supports: list[dict[str, Any]] = []
    resistances: list[dict[str, Any]] = []
    for c in clusters:
        price = round(c["sum"] / c["count"], 2)
        if price <= 0:
            continue
        dist_pct = round(((price - spot) / spot) * 100.0, 2)
        # Keep only levels inside a practical visual window around current price
        max_dist = 12.0 if mode == "intraday" else 30.0
        if abs(dist_pct) > max_dist:
            continue
        strength = "STRONG" if c["count"] >= 3 else ("MODERATE" if c["count"] == 2 else "MINOR")
        entry = {"price": price, "distance_pct": dist_pct, "touches": c["count"], "strength": strength}
        if price < spot * 0.9985:
            supports.append(entry)
        elif price > spot * 1.0015:
            resistances.append(entry)

    # Nearest 2 supports (descending) and nearest 2 resistances (ascending)
    supports.sort(key=lambda x: x["price"], reverse=True)
    resistances.sort(key=lambda x: x["price"])
    sup_top = supports[:2]
    res_top = resistances[:2]
    for i, s in enumerate(sup_top, start=1):
        s["label"] = f"S{i}"
    for i, r in enumerate(res_top, start=1):
        r["label"] = f"R{i}"

    near_sup = sup_top[0]["price"] if sup_top else (round(s1, 2) if s1 else None)
    near_res = res_top[0]["price"] if res_top else (round(r1, 2) if r1 else None)
    range_pos = None
    pos_label = "MID_RANGE"
    if near_sup is not None and near_res is not None and near_res > near_sup:
        range_pos = round(max(0.0, min(100.0, ((spot - near_sup) / (near_res - near_sup)) * 100.0)), 1)
        if range_pos <= 22:
            pos_label = "NEAR_SUPPORT"
        elif range_pos >= 78:
            pos_label = "NEAR_RESISTANCE"
        else:
            pos_label = "MID_RANGE"

    return {
        "available": True,
        "pivot": round(pivot, 2) if pivot else None,
        "vwap": round(vwap, 2) if vwap else None,
        "supports": sup_top,
        "resistances": res_top,
        "nearest_support": near_sup,
        "nearest_resistance": near_res,
        "range_position_pct": range_pos,
        "position_label": pos_label,
        "chart_bars": chart_bars,
    }


def compute_intraday_metrics(intraday_df: pd.DataFrame | None, *, spot: float) -> dict[str, Any]:
    """Compute real 5m/15m intraday indicators (VWAP, Opening Range Breakout, EMA 9/21, RSI-14, ATR%)."""
    if intraday_df is None or intraday_df.empty or "Close" not in intraday_df or len(intraday_df) < 6:
        return {"available": False, "note": "Intraday bars unavailable for this ticker right now."}

    df = intraday_df.dropna(subset=["Close"]).sort_index()
    # Focus on the most recent trading session date inside the 5-day intraday window
    try:
        last_day = df.index[-1].date()
        session = df.loc[[i.date() == last_day for i in df.index]]
        if len(session) < 3:
            session = df.tail(30)
    except Exception:  # noqa: BLE001
        session = df.tail(30)

    c_s = session["Close"].astype(float)
    h_s = session["High"].astype(float) if "High" in session else c_s
    l_s = session["Low"].astype(float) if "Low" in session else c_s
    v_s = session["Volume"].astype(float).clip(lower=0.0) if "Volume" in session else pd.Series(0.0, index=session.index)

    # Session VWAP
    tp = (h_s + l_s + c_s) / 3.0
    vol_sum = float(v_s.sum())
    vwap = float((tp * v_s).sum() / vol_sum) if vol_sum > 0 else float(tp.mean())
    vwap_dist_pct = ((spot - vwap) / max(vwap, 1e-6)) * 100.0 if vwap > 0 else 0.0
    vwap_state = "ABOVE_VWAP" if spot >= vwap else "BELOW_VWAP"

    # Opening Range Breakout (first 30 min ≈ first 6 five-minute bars)
    orb_bars = session.head(min(6, len(session)))
    orb_high = float(orb_bars["High"].max()) if "High" in orb_bars else float(orb_bars["Close"].max())
    orb_low = float(orb_bars["Low"].min()) if "Low" in orb_bars else float(orb_bars["Close"].min())
    if spot > orb_high:
        orb_state = "BREAKOUT_ABOVE"
    elif spot < orb_low:
        orb_state = "BREAKDOWN_BELOW"
    else:
        orb_state = "INSIDE_RANGE"

    # EMA 9/21 & RSI-14 across the full 5d intraday stream (smoother warm-up)
    c_all = df["Close"].astype(float)
    ema9 = float(c_all.ewm(span=9, adjust=False).mean().iloc[-1])
    ema21 = float(c_all.ewm(span=21, adjust=False).mean().iloc[-1])
    ema_bias = "BULLISH" if ema9 > ema21 else ("BEARISH" if ema9 < ema21 else "FLAT")

    delta = c_all.diff()
    gain = delta.clip(lower=0.0).rolling(14, min_periods=5).mean().iloc[-1]
    loss = (-delta.clip(upper=0.0)).rolling(14, min_periods=5).mean().iloc[-1]
    rsi_14 = 100.0 - (100.0 / (1.0 + float(gain) / max(float(loss), 1e-6))) if math.isfinite(float(loss)) else 50.0

    # Intraday ATR% (5m bar range normalized by spot)
    tr = (h_s - l_s).abs()
    atr_5m = float(tr.tail(14).mean()) if len(tr) >= 1 else spot * 0.004
    atr_pct = (atr_5m / max(spot, 1e-6)) * 100.0

    # Session change & high/low
    sess_open = float(session["Open"].iloc[0]) if "Open" in session else float(c_s.iloc[0])
    sess_high = float(h_s.max())
    sess_low = float(l_s.min())
    sess_chg_pct = ((spot - sess_open) / max(sess_open, 1e-6)) * 100.0

    # RVOL comparing latest 5m bar vs session median bar volume
    med_vol = float(v_s.median()) if len(v_s) >= 3 else 0.0
    intraday_rvol = (float(v_s.iloc[-1]) / med_vol) if med_vol > 0 else 1.0

    return {
        "available": True,
        "session_date": str(df.index[-1].date()) if hasattr(df.index[-1], "date") else None,
        "bars_count": len(session),
        "vwap": round(vwap, 2),
        "vwap_dist_pct": round(vwap_dist_pct, 2),
        "vwap_state": vwap_state,
        "orb_high": round(orb_high, 2),
        "orb_low": round(orb_low, 2),
        "orb_state": orb_state,
        "ema_9": round(ema9, 2),
        "ema_21": round(ema21, 2),
        "ema_bias": ema_bias,
        "rsi_14": round(max(0.0, min(100.0, rsi_14)), 1),
        "atr_5m_pct": round(atr_pct, 3),
        "session_high": round(sess_high, 2),
        "session_low": round(sess_low, 2),
        "session_change_pct": round(sess_chg_pct, 2),
        "intraday_rvol": round(max(0.1, min(10.0, intraday_rvol)), 2),
    }


def _score_intraday_pillar(intra: dict[str, Any], sr: dict[str, Any]) -> tuple[float | None, str]:
    if not intra.get("available"):
        return None, "Intraday 5m candles are unavailable for this symbol right now."
    score = 50.0
    score += 12.0 if intra["vwap_state"] == "ABOVE_VWAP" else -12.0
    if intra["orb_state"] == "BREAKOUT_ABOVE":
        score += 14.0
    elif intra["orb_state"] == "BREAKDOWN_BELOW":
        score -= 14.0
    if intra["ema_bias"] == "BULLISH":
        score += 8.0
    elif intra["ema_bias"] == "BEARISH":
        score -= 8.0
    rsi = float(intra.get("rsi_14") or 50.0)
    if rsi >= 76:
        score -= 9.0
    elif rsi <= 24:
        score += 8.0
    if sr.get("position_label") == "NEAR_SUPPORT":
        score += 7.0
    elif sr.get("position_label") == "NEAR_RESISTANCE":
        score -= 7.0
    score = round(_clamp(score, 8.0, 94.0), 1)
    note = (
        f"Price is {'above' if intra['vwap_state'] == 'ABOVE_VWAP' else 'below'} VWAP ({intra['vwap_dist_pct']:+.2f}%), "
        f"ORB: {intra['orb_state'].replace('_', ' ').lower()}, EMA 9/21 {intra['ema_bias'].lower()}."
    )
    return score, note


def _safe_returns(df: pd.DataFrame | None) -> pd.Series | None:
    if df is None or df.empty or "Close" not in df:
        return None
    s = df["Close"].astype(float).dropna().copy()
    if len(s) < 25:
        return None
    # Normalize tz-aware (Ticker.history) vs tz-naive (yf.download) indexes to naive dates for clean joins
    try:
        idx = pd.to_datetime(s.index)
        if getattr(idx, "tz", None) is not None:
            idx = idx.tz_localize(None)
        s.index = idx.normalize()
        s = s[~s.index.duplicated(keep="last")]
    except (TypeError, ValueError):
        return None
    return s.pct_change().dropna()


def _score_technicals_pillar(tech: dict[str, Any]) -> tuple[float | None, str]:
    ts = tech.get("tech_score")
    bars_count = int(tech.get("bars_count") or 0)
    if ts is None or bars_count <= 0:
        return None, "Not enough price history to score trend."
    # technicals.tech_score is on [-100, +100] with 0 = neutral; rescale to [0, 100] with 50 = neutral.
    ts_0_100 = 50.0 + float(ts) * 0.5
    score = ts_0_100
    minervini = tech.get("minervini_score")
    if isinstance(minervini, (int, float)) and bars_count >= 50:
        score = 0.65 * ts_0_100 + 0.35 * (float(minervini) / 8.0 * 100.0)
    rsi = tech.get("rsi_14")
    if isinstance(rsi, (int, float)):
        if rsi >= 78:
            score -= 8.0
        elif rsi <= 28:
            score += 6.0  # oversold bounce tilt
    stack = str(tech.get("ema_stack") or "MIXED")
    if stack == "BULLISH":
        note = "Price is riding a clean upward trend across short and long averages."
    elif stack == "BEARISH":
        note = "Price sits below key moving averages — downward trend pressure."
    else:
        note = "Price trend is mixed / sideways — waiting for a clear breakout."
    if isinstance(rsi, (int, float)) and rsi >= 75:
        note += " Momentum is stretched (overbought)."
    elif isinstance(rsi, (int, float)) and rsi <= 30:
        note += " Selling looks stretched (oversold)."
    return round(_clamp(score), 1), note


def _score_fundamentals_pillar(fund: dict[str, Any], xbrl: dict[str, Any] | None) -> tuple[float | None, str]:
    parts: list[float] = []
    q_score = fund.get("quality_score")
    if fund.get("has_fundamentals") and isinstance(q_score, (int, float)):
        parts.append(float(q_score))
    pio = fund.get("piotroski_score")
    if isinstance(pio, (int, float)):
        parts.append(float(pio) / 9.0 * 100.0)
    if xbrl and xbrl.get("has_xbrl"):
        xp = xbrl.get("piotroski_xbrl_score")
        xc = xbrl.get("piotroski_xbrl_checks") or 0
        if isinstance(xp, (int, float)) and xc >= 4:
            parts.append(float(xp) / float(xc) * 100.0)
        gp = xbrl.get("novy_marx_gross_prof_pct")
        if isinstance(gp, (int, float)):
            parts.append(_clamp(50.0 + float(gp) * 0.9, 10.0, 95.0))
        acc = xbrl.get("accrual_ratio_pct")
        if isinstance(acc, (int, float)):
            parts.append(_clamp(60.0 - float(acc) * 3.0, 10.0, 95.0))
    if not parts:
        return None, "Company financial ratios are unavailable for this symbol."
    score = round(_clamp(sum(parts) / len(parts)), 1)
    if score >= 68:
        note = "Strong profitability and healthy balance sheet."
    elif score >= 48:
        note = "Decent business health with mixed valuation or margin traits."
    else:
        note = "Weak quality or stretched financial metrics — extra caution advised."
    return score, note


def _score_earnings_pillar(earn: dict[str, Any], delivery_pct: float | None) -> tuple[float | None, str]:
    parts: list[float] = []
    sue = earn.get("sue_score")
    if isinstance(sue, (int, float)):
        parts.append(_clamp(50.0 + float(sue) * 14.0, 10.0, 95.0))
    breadth = earn.get("eps_rev_breadth_30d")
    if isinstance(breadth, (int, float)):
        parts.append(_clamp(50.0 + float(breadth) * 38.0, 10.0, 95.0))
    if isinstance(delivery_pct, (int, float)):
        # Higher India demat delivery % signals real accumulation instead of intraday churn
        parts.append(_clamp(35.0 + float(delivery_pct) * 0.75, 15.0, 90.0))
    if not parts:
        return None, "No recent earnings surprise or revision data available."
    score = round(_clamp(sum(parts) / len(parts)), 1)
    pead_sig = str(earn.get("pead_signal") or "NO_DATA")
    if pead_sig == "POSITIVE_DRIFT":
        note = "Recent earnings beat and/or analyst upgrades are supporting upside drift."
    elif pead_sig == "NEGATIVE_DRIFT":
        note = "Earnings miss or analyst downgrades are creating near-term drag."
    else:
        note = "Earnings surprises and analyst revisions look broadly balanced."
    d_next = earn.get("days_to_next_earnings")
    if isinstance(d_next, int) and 0 <= d_next <= 14:
        note += f" Heads up: next earnings report in {d_next}d (big gap risk)."
    return score, note


def _score_options_pillar(opts: dict[str, Any] | None, spot: float) -> tuple[float | None, str]:
    if not opts or opts.get("chain_source") == "modeled_fixture":
        return None, "No live option chain available for this ticker."
    score = 50.0
    pcr = opts.get("pcr_oi")
    if isinstance(pcr, (int, float)):
        if pcr >= 1.15:
            score += 12.0
        elif pcr <= 0.72:
            score -= 12.0
    gf = opts.get("gamma_flip")
    if isinstance(gf, (int, float)) and gf > 0:
        score += 10.0 if spot > gf else -10.0
    vanna = opts.get("vanna_regime")
    if vanna == "SUPPORTIVE_VANNA":
        score += 6.0
    elif vanna == "PRESSURE_VANNA":
        score -= 6.0
    skew = opts.get("skew_25d_pct")
    if isinstance(skew, (int, float)):
        if skew >= 8.0:
            score -= 8.0  # expensive downside puts
        elif skew <= 1.0:
            score += 5.0
    score = round(_clamp(score, 10.0, 92.0), 1)
    dealer = str(opts.get("dealer_regime") or "")
    if dealer == "NEGATIVE_GAMMA_AMPLIFYING":
        note = "Options dealers are positioned for faster, sharper swings."
    elif score >= 60:
        note = "Options positioning leans supportive with put protection below."
    elif score <= 40:
        note = "Options traders are paying up for downside protection."
    else:
        note = "Options positioning looks neutral / range-bound."
    return score, note


def _score_macro_geo_pillar(
    *,
    regime: str,
    event_impacts: list[dict[str, Any]],
    priced_in: dict[str, Any],
    oil_beta: float | None,
) -> tuple[float, str]:
    score = {"CALM": 60.0, "ELEVATED": 48.0, "CRISIS": 34.0}.get(regime, 48.0)
    if event_impacts:
        avg_p50 = sum(float(b.get("p50_pct") or 0.0) for b in event_impacts) / len(event_impacts)
        score += max(-22.0, min(22.0, avg_p50 * 4.5))
    verdict = str(priced_in.get("verdict") or "")
    if verdict == "ALREADY_PRICED_IN":
        score -= 10.0
    elif verdict == "FRESH_CATALYST":
        score += 5.0
    score = round(_clamp(score, 10.0, 92.0), 1)
    parts = [f"Market mood is {regime.lower()}"]
    if event_impacts:
        parts.append(f"{len(event_impacts)} verified world-news link(s) mapped")
    if verdict == "ALREADY_PRICED_IN":
        parts.append("recent price move already looks stretched")
    if isinstance(oil_beta, (int, float)) and abs(oil_beta) >= 0.4:
        parts.append(f"{'benefits from' if oil_beta > 0 else 'hurt by'} oil spikes (β={oil_beta:+.2f})")
    return score, "; ".join(parts) + "."


def _build_master_action(
    *,
    score: float,
    coverage_count: int,
    regime: str,
    priced_in_verdict: str,
    is_stale: bool,
) -> tuple[str, str]:
    if is_stale or coverage_count == 0:
        return "INSUFFICIENT_DATA", "Not Enough Fresh Data"
    if regime == "CRISIS" and 40 <= score <= 60 and priced_in_verdict == "ALREADY_PRICED_IN":
        return "HEDGE_VOL", "High Risk — Hedge / Wait"
    if score >= 70:
        return "STRONG_BULLISH", "Strong Buy Lean"
    if score >= 58:
        return "BULLISH", "Bullish Lean"
    if score <= 30:
        return "STRONG_BEARISH", "Strong Avoid / Short Lean"
    if score <= 42:
        return "BEARISH", "Bearish Lean"
    return "NEUTRAL_WATCH", "Wait & Watch"


async def build_master_analysis(
    hub: Any,
    raw_symbol: str,
    *,
    mode: Literal["swing", "intraday"] = "swing",
) -> dict[str, Any]:
    """Build complete multi-pillar Master Analysis & single Master Conviction for ANY equity ticker."""
    symbol = normalize_symbol(raw_symbol)
    is_intraday = mode == "intraday"
    in_core = symbol in hub.quote_map
    asset_meta = ASSET_MAP.get(symbol)
    market = "IN" if (symbol.endswith((".NS", ".BO")) or (asset_meta and asset_meta.market == "IN")) else "US"
    currency = "INR" if market == "IN" else "USD"
    # Phase 1 empirical sweet spot: 15d swing for US, 21d positional for India (covers STT); same-day for intraday
    horizon_days = 1 if is_intraday else (21 if market == "IN" else 15)
    horizon_label = "Same-day intraday" if is_intraday else f"{horizon_days}-day swing"

    # --- 1. Price & OHLCV (reuse hub cache if in Core 49, else live SSRF-safe Yahoo fetch) ---
    ohlcv: pd.DataFrame | None = None
    company_name = symbol
    sector = asset_meta.sector if asset_meta else "CUSTOM"
    is_stale = False
    freshness = FreshnessLabel.EOD.value
    source_tag = "hub_cache" if in_core else "yahoo_on_demand"

    if in_core:
        q = hub.quote_map[symbol]
        ohlcv = hub.ohlcv_map.get(symbol)
        if ohlcv is None or ohlcv.empty:
            ohlcv, _ = await asyncio.to_thread(_fetch_custom_ohlcv, symbol)
        company_name = q.name
        sector = q.sector
        currency = q.currency
        market = "IN" if q.market == "IN" else "US"
        spot = float(q.price)
        prev_close = float(q.prev_close)
        change_pct = float(q.change_pct)
        rvol = float(q.rvol)
        freshness = q.provenance.freshness_label.value
        is_stale = quote_status(q) != DataStatus.VERIFIED
        as_of_utc = q.provenance.published_at_utc.isoformat()
    else:
        ohlcv, fast_meta = await asyncio.to_thread(_fetch_custom_ohlcv, symbol)
        if ohlcv is None or ohlcv.empty:
            raise LookupError(f"Could not find historical price data for '{symbol}'. Check the ticker (use .NS for NSE India stocks).")
        closes = ohlcv["Close"].astype(float).dropna()
        spot = round(float(closes.iloc[-1]), 2)
        prev_close = round(float(closes.iloc[-2]), 2) if len(closes) >= 2 else spot
        change_pct = round(((spot - prev_close) / max(prev_close, 1e-6)) * 100.0, 2)
        rvol = 1.0
        if "Volume" in ohlcv and len(ohlcv["Volume"]) >= 21:
            vols = ohlcv["Volume"].astype(float).dropna()
            avg20 = float(vols.iloc[-21:-1].mean()) if len(vols) >= 21 else 0.0
            if avg20 > 0:
                rvol = round(float(vols.iloc[-1]) / avg20, 2)
        if fast_meta.get("currency"):
            currency = str(fast_meta["currency"])
        as_of_idx = ohlcv.index[-1]
        if hasattr(as_of_idx, "to_pydatetime"):
            as_of_dt = as_of_idx.to_pydatetime()
            if as_of_dt.tzinfo is None:
                as_of_dt = as_of_dt.replace(tzinfo=UTC)
            else:
                as_of_dt = as_of_dt.astimezone(UTC)
            as_of_utc = as_of_dt.isoformat()
            if (datetime.now(UTC) - as_of_dt).days > _MAX_DAILY_STALE_DAYS:
                is_stale = True
        else:
            as_of_utc = datetime.now(UTC).isoformat()

    # --- 2. Technicals ---
    bench_sym = "^NSEI" if market == "IN" else "SPY"
    bench_df = hub.ohlcv_map.get(bench_sym)
    bench_ret_3m: float | None = None
    if bench_df is not None and "Close" in bench_df and len(bench_df) >= 64:
        bc = bench_df["Close"].astype(float).dropna()
        if len(bc) >= 64 and float(bc.iloc[-64]) > 0:
            bench_ret_3m = round(((float(bc.iloc[-1]) / float(bc.iloc[-64])) - 1.0) * 100.0, 2)

    tech = compute_technicals(
        ohlcv,
        bench_ret_3m=bench_ret_3m,
        fallback_price=spot,
        fallback_change_pct=change_pct,
        fallback_rvol=rvol,
    )

    # --- 3. Fundamentals, Earnings/PEAD, SEC XBRL, Live Options (parallel where needed) ---
    async def _get_info() -> dict[str, Any]:
        if in_core and symbol in hub.fundamentals_map:
            return hub.fundamentals_map[symbol]
        res = await asyncio.to_thread(fetch_fundamentals_batch, [symbol], max_workers=1)
        return res.get(symbol) or {}

    async def _get_earn() -> dict[str, Any]:
        if in_core and symbol in hub.earnings_map:
            return hub.earnings_map[symbol]
        res = await asyncio.to_thread(fetch_earnings_batch, [symbol], max_workers=1)
        return res.get(symbol) or {}

    async def _get_xbrl() -> dict[str, Any] | None:
        if market != "US":
            return None
        if in_core and symbol in hub.edgar_xbrl_map:
            return hub.edgar_xbrl_map[symbol]
        res = await fetch_edgar_xbrl_batch([symbol], hub.circuits, max_concurrency=1)
        return res.get(symbol)

    async def _get_options() -> dict[str, Any] | None:
        if spot <= 0 or symbol.startswith("^") or symbol.endswith(("=F", "=X")):
            return None
        base_iv = 0.27 if hub.regime == "CRISIS" else (0.22 if hub.regime == "ELEVATED" else 0.17)
        chain_source = "modeled_fixture"
        live_chain = None
        if map_bloomlite_to_nse_symbol(symbol):
            live_chain = await fetch_india_option_chain(
                symbol, spot, preferred_days=14, fallback_iv=base_iv, circuits=hub.circuits
            )
            if live_chain:
                chain_source = "nse_live"
        else:
            live_chain = await asyncio.to_thread(
                fetch_live_option_chain, symbol, spot, preferred_days=14, fallback_iv=base_iv, circuits=hub.circuits
            )
            if live_chain:
                chain_source = "yfinance_live"
        if not live_chain:
            return None
        summary = build_options_summary(
            symbol=symbol,
            market=market,
            spot_price=spot,
            base_iv=base_iv,
            days_to_expiry=int(live_chain.get("days_to_expiry") or 14),
            oi_rows=live_chain["oi_rows"],
            freshness_label=FreshnessLabel.DELAYED_15M,
            spot_change_pct=change_pct,
            realized_vol_pct=tech.get("ewma_vol_ann_pct"),
            rvol=rvol,
            expiry_date=live_chain.get("expiry_date"),
            chain_vol_oi_ratio=live_chain.get("vol_oi_ratio"),
            atm_iv_override_pct=live_chain.get("atm_iv_pct"),
            real_oi_change_pct=live_chain.get("oi_change_pct"),
        )
        return {**summary.model_dump(mode="json"), "chain_source": chain_source}

    info, earn, xbrl, opts, intraday_df = await asyncio.gather(
        _get_info(),
        _get_earn(),
        _get_xbrl(),
        _get_options(),
        asyncio.to_thread(_fetch_intraday_ohlcv, symbol) if is_intraday else asyncio.sleep(0, result=None),
    )

    if is_intraday and intraday_df is not None and not intraday_df.empty:
        intra_last = float(intraday_df["Close"].dropna().iloc[-1])
        if math.isfinite(intra_last) and intra_last > 0:
            spot = round(intra_last, 2)
            if prev_close > 0:
                change_pct = round(((spot - prev_close) / prev_close) * 100.0, 2)
            idx_last = intraday_df.index[-1]
            if hasattr(idx_last, "to_pydatetime"):
                idt = idx_last.to_pydatetime()
                as_of_utc = (idt.replace(tzinfo=UTC) if idt.tzinfo is None else idt.astimezone(UTC)).isoformat()

    intraday_metrics = compute_intraday_metrics(intraday_df, spot=spot) if is_intraday else {"available": False}
    sr_source = intraday_df if (is_intraday and intraday_df is not None and len(intraday_df) >= 12) else ohlcv
    sr_mode: Literal["swing", "intraday"] = "intraday" if (is_intraday and sr_source is intraday_df) else "swing"
    support_resistance = compute_support_resistance(
        sr_source,
        spot=spot,
        mode=sr_mode,
        vwap=intraday_metrics.get("vwap") if intraday_metrics.get("available") else None,
    )

    if not in_core:
        company_name = str(info.get("longName") or info.get("shortName") or symbol)
        if info.get("sector"):
            sector = str(info["sector"]).upper().replace(" ", "_")

    fund = compute_fundamentals_snapshot(
        symbol,
        info,
        spot_price=spot,
        currency=currency,
        tech_score=int(tech.get("tech_score") or 0),
        market=market,
    )

    delivery_row = hub.nse_delivery_map.get(symbol) if market == "IN" else None
    delivery_pct = delivery_row.get("delivery_pct") if isinstance(delivery_row, dict) else None

    # --- 4. Empirical Betas & Priced-In Analysis ---
    if in_core and symbol in hub.empirical_betas:
        eb = hub.empirical_betas[symbol]
        market_beta = eb.get("market_beta_emp")
        oil_beta = eb.get("oil_beta_emp")
        fx_beta = eb.get("fx_beta_emp")
        vix_beta = eb.get("vix_beta_emp")
    else:
        asset_r = _safe_returns(ohlcv)
        market_beta = estimate_shrunk_beta(asset_r, _safe_returns(bench_df), prior_beta=1.0)[0]
        oil_beta = estimate_shrunk_beta(asset_r, _safe_returns(hub.ohlcv_map.get("BZ=F")), prior_beta=0.0, shrinkage_k=80.0)[0]
        fx_beta = estimate_shrunk_beta(asset_r, _safe_returns(hub.ohlcv_map.get("INR=X")), prior_beta=0.0, shrinkage_k=80.0)[0]
        vix_sym = "^INDIAVIX" if market == "IN" else "^VIX"
        vix_beta = estimate_shrunk_beta(asset_r, _safe_returns(hub.ohlcv_map.get(vix_sym)), prior_beta=-0.05, shrinkage_k=80.0)[0]

    implied_move_pct: float | None = None
    if opts and isinstance(opts.get("atm_iv_pct"), (int, float)) and opts["atm_iv_pct"] > 0:
        dte = max(1, int(opts.get("days_to_expiry") or 14))
        implied_move_pct = round(0.8 * float(opts["atm_iv_pct"]) * math.sqrt(dte / 365.0), 2)

    priced_in = compute_priced_in_analysis(symbol, ohlcv, earnings_info=earn, implied_move_pct=implied_move_pct)

    # Mapped verified geopolitical events (Core 49 graph)
    event_impacts: list[dict[str, Any]] = []
    related_events: list[dict[str, Any]] = []
    for ev in hub.events:
        if ev.provenance.status != DataStatus.VERIFIED:
            continue
        matched = [b for b in ev.impacts if b.symbol == symbol]
        if matched:
            related_events.append(
                {
                    "event_id": ev.event_id,
                    "headline": ev.summary.headline,
                    "severity": ev.severity,
                    "region": ev.region,
                    "p50_pct": matched[0].p50_pct,
                }
            )
            event_impacts.extend(b.model_dump(mode="json") for b in matched)

    # --- 5. Score All 5 Pillars & Synthesize Single Master Conviction ---
    s_tech, n_tech = _score_technicals_pillar(tech)
    s_intra, n_intra = _score_intraday_pillar(intraday_metrics, support_resistance)
    s_fund, n_fund = _score_fundamentals_pillar(fund, xbrl)
    s_earn, n_earn = _score_earnings_pillar(earn, delivery_pct)
    s_opts, n_opts = _score_options_pillar(opts, spot)
    s_mac, n_mac = _score_macro_geo_pillar(
        regime=hub.regime,
        event_impacts=event_impacts,
        priced_in=priced_in,
        oil_beta=oil_beta,
    )

    if is_intraday:
        # Intraday focuses heavily on live price action (VWAP/ORB/S&R), volume/flow, options & macro — drops slow 10-K ratios
        raw_pillars = [
            {"id": "intraday_action", "label": "VWAP, ORB & Levels", "weight_base": 0.40, "score": s_intra, "note": n_intra},
            {"id": "technicals", "label": "Trend Backdrop", "weight_base": 0.15, "score": s_tech, "note": n_tech},
            {"id": "options", "label": "Options & Gamma Mood", "weight_base": 0.20, "score": s_opts, "note": n_opts},
            {"id": "earnings", "label": "Flow & Catalyst Alert", "weight_base": 0.10, "score": s_earn, "note": n_earn},
            {"id": "macro_geo", "label": "Macro, Fear & News", "weight_base": 0.15, "score": s_mac, "note": n_mac},
        ]
    else:
        raw_pillars = [
            {"id": "technicals", "label": "Trend & Momentum", "weight_base": 0.25, "score": s_tech, "note": n_tech},
            {"id": "fundamentals", "label": "Business Health & Value", "weight_base": 0.25, "score": s_fund, "note": n_fund},
            {"id": "earnings", "label": "Earnings & Smart Money", "weight_base": 0.20, "score": s_earn, "note": n_earn},
            {"id": "options", "label": "Options & Market Mood", "weight_base": 0.15, "score": s_opts, "note": n_opts},
            {"id": "macro_geo", "label": "Macro, Risk & World News", "weight_base": 0.15, "score": s_mac, "note": n_mac},
        ]

    active_weight = sum(p["weight_base"] for p in raw_pillars if p["score"] is not None)
    pillars_out: list[dict[str, Any]] = []
    weighted_sum = 0.0
    for p in raw_pillars:
        eff_w = (p["weight_base"] / active_weight) if (p["score"] is not None and active_weight > 0) else 0.0
        if p["score"] is not None:
            weighted_sum += float(p["score"]) * eff_w
        pillars_out.append(
            {
                "id": p["id"],
                "label": p["label"],
                "score": p["score"],
                "effective_weight_pct": round(eff_w * 100.0, 1),
                "available": p["score"] is not None,
                "note": p["note"],
            }
        )

    coverage_count = sum(1 for p in raw_pillars if p["score"] is not None)
    base_score = weighted_sum if coverage_count > 0 else 50.0
    # Smoothly damp extreme confidence toward neutral 50 when data coverage is thin or regime is stressed
    coverage_damp = 0.72 + 0.28 * (coverage_count / 5.0)
    regime_damp = float(hub.regime_posteriors.regime_damp)
    master_score = round(_clamp(50.0 + (base_score - 50.0) * coverage_damp * regime_damp), 1)
    master_conviction = round(master_score)

    action, plain_action = _build_master_action(
        score=master_score,
        coverage_count=coverage_count,
        regime=hub.regime,
        priced_in_verdict=str(priced_in.get("verdict") or ""),
        is_stale=is_stale,
    )

    # --- 6. Complete Plain-English Trade Plan (Entry Zone, Stop-Loss, Profit Target, R:R, Size) ---
    ewma_ann = float(tech.get("ewma_vol_ann_pct") or tech.get("annualized_vol_pct") or 24.0)
    daily_vol_pct = ewma_ann / math.sqrt(252.0)
    if is_intraday:
        # Tighter intraday stop/target scaled from 5m ATR% (or daily vol fraction fallback)
        atr_5m = float(intraday_metrics.get("atr_5m_pct") or (daily_vol_pct * 0.25))
        stop_dist_pct = round(max(0.6, min(2.8, atr_5m * 3.2)), 2)
        target_mid_pct = round(max(stop_dist_pct * 1.65, min(5.5, atr_5m * 5.6)), 2)
        target_lo_pct = round(target_mid_pct * 0.72, 2)
        target_hi_pct = round(target_mid_pct * 1.25, 2)
    else:
        h_vol_pct = daily_vol_pct * math.sqrt(horizon_days)
        # Conservative crash-tail floor: downside stop never tighter than 2.0% or wider than 10%
        stop_dist_pct = round(max(2.0, min(10.0, h_vol_pct * 1.15)), 2)
        target_mid_pct = round(max(stop_dist_pct * 1.6, min(22.0, h_vol_pct * 1.95)), 2)
        target_lo_pct = round(target_mid_pct * 0.72, 2)
        target_hi_pct = round(target_mid_pct * 1.28, 2)
    cost_bps = ROUND_TRIP_COST_BPS.get(market, 15.0)
    cost_abs = spot * (cost_bps / 10000.0)

    is_short = action in ("BEARISH", "STRONG_BEARISH")
    is_long = action in ("BULLISH", "STRONG_BULLISH")
    plan_side = "SHORT" if (is_short and market == "US") else "LONG"

    if is_short and market == "US":
        entry_lo = round(spot * 0.994, 2)
        entry_hi = round(spot * 1.008, 2)
        stop_px = round(spot * (1.0 + stop_dist_pct / 100.0), 2)
        tgt_lo = round(spot * (1.0 - target_hi_pct / 100.0), 2)
        tgt_mid = round(spot * (1.0 - target_mid_pct / 100.0), 2)
        tgt_hi = round(spot * (1.0 - target_lo_pct / 100.0), 2)
        reward = max(0.01, spot - tgt_mid - cost_abs)
        risk = max(0.01, stop_px - spot + cost_abs)
    else:
        entry_lo = round(spot * 0.992, 2)
        entry_hi = round(spot * 1.006, 2)
        stop_px = round(spot * (1.0 - stop_dist_pct / 100.0), 2)
        tgt_lo = round(spot * (1.0 + target_lo_pct / 100.0), 2)
        tgt_mid = round(spot * (1.0 + target_mid_pct / 100.0), 2)
        tgt_hi = round(spot * (1.0 + target_hi_pct / 100.0), 2)
        reward = max(0.01, tgt_mid - spot - cost_abs)
        risk = max(0.01, spot - stop_px + cost_abs)

    net_rr = round(reward / risk, 2)
    # Volatility-targeted Quarter-Kelly sizing (0% when Wait/Insufficient/India Bearish Cash)
    if (is_long or (is_short and market == "US")) and net_rr > 0.25:
        edge_strength = abs(master_score - 50.0) / 50.0
        p_win = min(0.63, 0.48 + edge_strength * 0.16)
        kelly_raw = p_win - (1.0 - p_win) / net_rr
        vol_scale = max(0.30, min(1.30, float(hub.regime_posteriors.vol_target_pct) / max(ewma_ann, 10.0)))
        max_cap = 4.0 if is_intraday else 8.0
        suggested_pct = round(max(0.5, min(max_cap, 0.25 * max(0.0, kelly_raw) * 100.0 * vol_scale)), 2) if kelly_raw > 0 else 0.0
    else:
        suggested_pct = 0.0

    # --- 7. Plain-English Takeaway, Agree / Disagree / Reassess ---
    if is_stale:
        verdict = f"Price data for {symbol} is currently stale. Refresh or verify with your broker before taking action."
    elif is_long:
        verdict = (
            f"{company_name} scores {master_conviction}/100 ({plain_action}). "
            f"Combined signals point up over the next {horizon_label}, with a safety stop at {stop_px:,.2f} {currency} "
            f"and a profit target near {tgt_mid:,.2f} {currency}."
        )
    elif is_short:
        if market == "IN":
            verdict = (
                f"{company_name} scores {master_conviction}/100 ({plain_action}). "
                f"Risk outweighs reward right now — consider avoiding fresh buys (or using F&O hedges if you already own it)."
            )
        else:
            verdict = (
                f"{company_name} scores {master_conviction}/100 ({plain_action}). "
                f"Multiple signals lean negative over the next {horizon_label}. If shorting, keep a strict stop above {stop_px:,.2f} {currency}."
            )
    else:
        verdict = (
            f"{company_name} scores {master_conviction}/100 ({plain_action}). "
            f"Bullish and bearish signals roughly cancel out right now — waiting for a cleaner setup usually beats forcing a trade."
        )

    strongest = sorted([p for p in pillars_out if p["available"]], key=lambda x: x["score"], reverse=True)
    why_agree = [f"{p['label']} ({p['score']:.0f}/100): {p['note']}" for p in strongest[:3] if p["score"] >= 50]
    if not why_agree:
        why_agree = ["No pillar is strongly bullish yet — patience protects capital."]
    why_against = [f"{p['label']} ({p['score']:.0f}/100): {p['note']}" for p in reversed(strongest) if p["score"] < 55][:3]
    if not why_against:
        why_against = ["Even strong setups can drop suddenly on broad market sell-offs."]

    reassess = [f"Price closes {'above' if plan_side == 'SHORT' else 'below'} safety stop {stop_px:,.2f} {currency}."]
    d_earn = earn.get("days_to_next_earnings")
    if isinstance(d_earn, int) and 0 <= d_earn <= 21:
        reassess.append(f"Upcoming earnings report in {d_earn} days — re-check after results.")
    if isinstance(oil_beta, (int, float)) and abs(oil_beta) >= 0.45:
        reassess.append("Sharp >8% move in Brent crude oil changes the thesis.")
    if hub.regime == "CRISIS":
        reassess.append("Market fear is elevated — stick to smaller position sizes.")

    # Sparkline (last 30 closing prices)
    closes_list = ohlcv["Close"].astype(float).dropna().tail(30).round(2).tolist()

    return {
        "mode": mode,
        "symbol": symbol,
        "company_name": company_name,
        "market": market,
        "currency": currency,
        "sector": sector,
        "source": source_tag,
        "in_core_universe": in_core,
        "as_of_utc": as_of_utc,
        "freshness_label": freshness,
        "intraday_gate": "DELAYED_PUBLIC_FEED" if is_intraday else None,
        "data_status": DataStatus.STALE.value if is_stale else DataStatus.VERIFIED.value,
        "price": spot,
        "prev_close": prev_close,
        "change_pct": change_pct,
        "rvol": rvol,
        "series": closes_list,
        "support_resistance": support_resistance,
        "intraday": intraday_metrics,
        "master": {
            "conviction": master_conviction,
            "score": master_score,
            "action": action,
            "plain_action": plain_action,
            "verdict": verdict,
            "pillars_available": coverage_count,
            "pillars_total": 5,
            "regime": hub.regime,
            "regime_damp": round(regime_damp, 3),
            "pillars": pillars_out,
        },
        "trade_plan": {
            "side": plan_side,
            "eligible": bool(not is_stale and (is_long or (is_short and market == "US"))),
            "india_cash_warning": bool(is_short and market == "IN"),
            "horizon_days": horizon_days,
            "horizon_label": horizon_label,
            "entry_zone_low": entry_lo,
            "entry_zone_high": entry_hi,
            "stop_loss_price": stop_px,
            "stop_loss_pct": round(-stop_dist_pct if plan_side == "LONG" else stop_dist_pct, 2),
            "target_low": tgt_lo,
            "target_mid": tgt_mid,
            "target_high": tgt_hi,
            "target_mid_pct": round(target_mid_pct if plan_side == "LONG" else -target_mid_pct, 2),
            "net_rr_ratio": net_rr,
            "suggested_position_pct": suggested_pct,
            "cost_round_trip_bps": cost_bps,
        },
        "checklist": {
            "why_agree": why_agree,
            "why_against": why_against,
            "when_to_reassess": reassess,
        },
        "arsenal": {
            "technicals": tech,
            "fundamentals": fund,
            "xbrl": xbrl if (xbrl and xbrl.get("has_xbrl")) else None,
            "earnings": earn if earn.get("has_earnings_data") else None,
            "india_delivery_pct": delivery_pct,
            "options": opts,
            "betas": {
                "market_beta": market_beta,
                "oil_beta": oil_beta,
                "fx_beta": fx_beta,
                "vix_beta": vix_beta,
            },
            "priced_in": priced_in,
            "related_events": related_events[:6],
        },
        "disclaimer": "Personal Research Signal — Not SEBI/SEC Registered Advice",
    }
