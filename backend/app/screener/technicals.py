"""
Deterministic Multi-Horizon Technical & Momentum Indicator Engine.
Reverse-engineered from TradingView Screener 2.0, Finviz Elite, Chartink & StockEdge.
Pure numpy/pandas — zero external C++ TA-Lib requirement, zero LLM math.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd


def _ema(series: pd.Series, span: int) -> pd.Series:
    return series.ewm(span=span, adjust=False).mean()


def _sma(series: pd.Series, window: int) -> pd.Series:
    return series.rolling(window=window, min_periods=max(1, min(window, len(series)))).mean()


def _compute_rsi(close: pd.Series, period: int = 14) -> float:
    if len(close) < 3:
        return 50.0
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)
    avg_gain = gain.ewm(alpha=1 / period, min_periods=min(period, len(close) - 1), adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / period, min_periods=min(period, len(close) - 1), adjust=False).mean()
    last_gain = float(avg_gain.iloc[-1])
    last_loss = float(avg_loss.iloc[-1])
    if last_loss <= 1e-12:
        return 100.0 if last_gain > 0 else 50.0
    rs = last_gain / last_loss
    return round(100.0 - (100.0 / (1.0 + rs)), 1)


def _compute_atr_series(high: pd.Series, low: pd.Series, close: pd.Series, period: int = 14) -> pd.Series:
    prev_close = close.shift(1)
    tr = pd.concat(
        [
            high - low,
            (high - prev_close).abs(),
            (low - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return tr.ewm(alpha=1 / period, min_periods=min(period, len(tr)), adjust=False).mean()


def _compute_adx(high: pd.Series, low: pd.Series, close: pd.Series, period: int = 14) -> tuple[float, float, float]:
    if len(close) < 6:
        return 18.0, 20.0, 20.0
    up_move = high.diff()
    down_move = -low.diff()
    plus_dm = pd.Series(np.where((up_move > down_move) & (up_move > 0), up_move, 0.0), index=close.index)
    minus_dm = pd.Series(np.where((down_move > up_move) & (down_move > 0), down_move, 0.0), index=close.index)
    atr = _compute_atr_series(high, low, close, period).replace(0, np.nan)
    plus_di = 100.0 * (plus_dm.ewm(alpha=1 / period, adjust=False).mean() / atr)
    minus_di = 100.0 * (minus_dm.ewm(alpha=1 / period, adjust=False).mean() / atr)
    denom = (plus_di + minus_di).replace(0, np.nan)
    dx = 100.0 * (plus_di - minus_di).abs() / denom
    adx = dx.ewm(alpha=1 / period, adjust=False).mean().fillna(18.0)
    return (
        round(float(adx.iloc[-1]), 1),
        round(float(plus_di.fillna(0).iloc[-1]), 1),
        round(float(minus_di.fillna(0).iloc[-1]), 1),
    )


def _pct_return(close: pd.Series, lookback: int) -> float | None:
    if len(close) <= lookback:
        return None
    base = float(close.iloc[-1 - lookback])
    last = float(close.iloc[-1])
    if base <= 0:
        return None
    return round((last - base) / base * 100.0, 2)


def _skip_month_momentum(close: pd.Series, total_lookback: int, skip_days: int = 21) -> float | None:
    """Jegadeesh-Titman momentum skipping recent 1M (~21 trading days) to avoid short-term reversal."""
    if len(close) <= total_lookback or len(close) <= skip_days + 1:
        return None
    end_px = float(close.iloc[-1 - skip_days])
    start_px = float(close.iloc[-1 - total_lookback])
    if start_px <= 0 or end_px <= 0:
        return None
    return round((end_px - start_px) / start_px * 100.0, 2)


def _compute_ewma_vol_ann(log_ret: pd.Series, lam: float = 0.94) -> float:
    """RiskMetrics lambda=0.94 exponentially weighted annualized volatility (%)."""
    if len(log_ret) < 5:
        return 22.0
    r2 = (log_ret.astype(float).values) ** 2
    var = float(r2[: min(10, len(r2))].mean())
    for val in r2:
        var = lam * var + (1.0 - lam) * float(val)
    return round(max(4.0, math.sqrt(max(var, 0.0) * 252.0) * 100.0), 1)


def _compute_frac_diff_z(close: pd.Series, d: float = 0.4, max_window: int = 40) -> float:
    """
    Fixed-window fractional differentiation (Lopez de Prado, d=0.4) Z-score of log close.
    Preserves long-range trend memory while stripping non-stationary unit-root drift.
    """
    n = len(close)
    if n < 25:
        return 0.0
    log_c = np.log(close.astype(float).values)
    w = [1.0]
    for k in range(1, min(max_window, n)):
        wk = -w[-1] * (d - k + 1.0) / k
        if abs(wk) < 1e-3:
            break
        w.append(wk)
    weights = np.array(w[::-1], dtype=float)
    win = len(weights)
    if n < win + 5:
        return 0.0
    fd = np.convolve(log_c, weights[::-1], mode="valid")
    if len(fd) < 5:
        return 0.0
    tail = fd[-min(60, len(fd)) :]
    sd = float(np.std(tail))
    if sd <= 1e-8 or not math.isfinite(sd):
        return 0.0
    return round(max(-4.0, min(4.0, float((fd[-1] - np.mean(tail)) / sd))), 2)


def compute_technicals(
    ohlcv: pd.DataFrame | None,
    *,
    bench_ret_3m: float | None = None,
    fallback_price: float = 0.0,
    fallback_change_pct: float = 0.0,
    fallback_rvol: float = 1.0,
) -> dict[str, Any]:
    """Compute complete TradingView / Finviz / Chartink / Minervini technical snapshot."""
    if ohlcv is not None and "Close" in ohlcv:
        ohlcv = ohlcv.replace([np.inf, -np.inf], np.nan)
        ohlcv = ohlcv.loc[ohlcv["Close"] > 0].sort_index()
    if ohlcv is None or ohlcv.empty or "Close" not in ohlcv:
        px = fallback_price
        return {
            "ema_9": px,
            "ema_20": px,
            "ema_50": px,
            "ema_200": px,
            "sma_50": px,
            "sma_150": px,
            "sma_200": px,
            "ema_stack": "MIXED",
            "golden_death_cross": "NONE",
            "dist_ema20_pct": 0.0,
            "dist_ema50_pct": 0.0,
            "dist_ema200_pct": 0.0,
            "rsi_14": 50.0,
            "rsi_zone": "NEUTRAL",
            "macd_line": 0.0,
            "macd_signal": 0.0,
            "macd_hist": 0.0,
            "macd_state": "NEUTRAL",
            "adx_14": 18.0,
            "plus_di": 20.0,
            "minus_di": 20.0,
            "adx_regime": "CHOP",
            "bb_width_pct": 6.0,
            "squeeze_on": False,
            "atr_14": 0.0,
            "atr_pct": 1.8,
            "atr_ratio_14_50": 1.0,
            "gap_pct": 0.0,
            "dist_52w_high_pct": 0.0,
            "dist_52w_low_pct": 0.0,
            "perf_1d_pct": fallback_change_pct,
            "perf_1w_pct": None,
            "perf_1m_pct": None,
            "perf_3m_pct": None,
            "perf_6m_pct": None,
            "perf_1y_pct": None,
            "mom_6_1_pct": None,
            "mom_12_1_pct": None,
            "idio_mom_3m_pct": None,
            "rs_vs_bench_3m": None,
            "rs_rank": 50,
            "z_score_20": 0.0,
            "frac_diff_z": 0.0,
            "max_drawdown_90d_pct": 0.0,
            "annualized_vol_pct": 22.0,
            "ewma_vol_ann_pct": 22.0,
            "vol_scale_factor": 0.91,
            "minervini_score": 0,
            "minervini_pass": False,
            "rvol": fallback_rvol,
            "tech_score": 0,
            "technical_rating": "NEUTRAL",
            "sparkline_20d": [px, px] if px > 0 else [],
            "bars_count": 0,
        }

    df = ohlcv.dropna(subset=["Close"]).copy()
    close = df["Close"].astype(float)
    open_s = df["Open"].astype(float).fillna(close) if "Open" in df else close
    high = df["High"].astype(float).fillna(close) if "High" in df else close
    low = df["Low"].astype(float).fillna(close) if "Low" in df else close
    vol = df["Volume"].astype(float).fillna(0.0) if "Volume" in df else pd.Series(np.zeros(len(df)), index=df.index)

    n = len(close)
    last = float(close.iloc[-1])
    prev = float(close.iloc[-2]) if n >= 2 else last

    ema9 = float(_ema(close, 9).iloc[-1])
    ema20 = float(_ema(close, 20).iloc[-1])
    ema50 = float(_ema(close, 50).iloc[-1])
    ema200 = float(_ema(close, 200).iloc[-1])

    sma50_s = _sma(close, 50)
    sma150_s = _sma(close, 150)
    sma200_s = _sma(close, 200)
    sma50 = float(sma50_s.iloc[-1])
    sma150 = float(sma150_s.iloc[-1])
    sma200 = float(sma200_s.iloc[-1])

    if last > ema9 > ema20 > ema50 > ema200:
        ema_stack = "BULL_STACK"
    elif last < ema9 < ema20 < ema50 < ema200:
        ema_stack = "BEAR_STACK"
    elif last > ema50 > ema200:
        ema_stack = "BULL_BIAS"
    elif last < ema50 < ema200:
        ema_stack = "BEAR_BIAS"
    else:
        ema_stack = "MIXED"

    # Golden / Death Cross (within last 5 bars)
    gdc = "NONE"
    if n >= 205:
        diff = sma50_s - sma200_s
        for k in range(1, min(6, n - 1)):
            if diff.iloc[-k] > 0 and diff.iloc[-k - 1] <= 0:
                gdc = "GOLDEN_CROSS"
                break
            if diff.iloc[-k] < 0 and diff.iloc[-k - 1] >= 0:
                gdc = "DEATH_CROSS"
                break

    rsi = _compute_rsi(close, 14)
    if rsi < 30:
        rsi_zone = "OVERSOLD"
    elif rsi < 45:
        rsi_zone = "BEARISH"
    elif rsi <= 55:
        rsi_zone = "NEUTRAL"
    elif rsi <= 70:
        rsi_zone = "BULLISH"
    else:
        rsi_zone = "OVERBOUGHT"

    # MACD (12, 26, 9)
    macd_s = _ema(close, 12) - _ema(close, 26)
    sig_s = _ema(macd_s, 9)
    hist_s = macd_s - sig_s
    macd_val = float(macd_s.iloc[-1])
    sig_val = float(sig_s.iloc[-1])
    hist_val = float(hist_s.iloc[-1])
    if n >= 2 and macd_s.iloc[-1] > sig_s.iloc[-1] and macd_s.iloc[-2] <= sig_s.iloc[-2]:
        macd_state = "BULL_CROSS"
    elif n >= 2 and macd_s.iloc[-1] < sig_s.iloc[-1] and macd_s.iloc[-2] >= sig_s.iloc[-2]:
        macd_state = "BEAR_CROSS"
    elif macd_val > 0 and hist_val >= 0:
        macd_state = "ABOVE_ZERO"
    elif macd_val < 0 and hist_val <= 0:
        macd_state = "BELOW_ZERO"
    else:
        macd_state = "NEUTRAL"

    adx, plus_di, minus_di = _compute_adx(high, low, close, 14)
    if adx < 20:
        adx_regime = "CHOP"
    elif adx < 25:
        adx_regime = "EMERGING"
    elif adx <= 50:
        adx_regime = "STRONG_TREND"
    else:
        adx_regime = "EXHAUSTION"

    # Bollinger (20, 2) vs Keltner (20, 1.5) Squeeze
    sma20_s = _sma(close, 20)
    std20_s = close.rolling(20, min_periods=min(20, n)).std().fillna(0.0)
    bb_upper = float(sma20_s.iloc[-1] + 2.0 * std20_s.iloc[-1])
    bb_lower = float(sma20_s.iloc[-1] - 2.0 * std20_s.iloc[-1])
    bb_mid = max(float(sma20_s.iloc[-1]), 1e-6)
    bb_width_pct = round((bb_upper - bb_lower) / bb_mid * 100.0, 2)

    atr14_s = _compute_atr_series(high, low, close, 14)
    atr50_s = _compute_atr_series(high, low, close, 50)
    atr14 = float(atr14_s.iloc[-1])
    atr50 = float(atr50_s.iloc[-1]) if float(atr50_s.iloc[-1]) > 0 else max(atr14, 1e-6)
    atr_pct = round(atr14 / max(last, 1e-6) * 100.0, 2)
    atr_ratio = round(atr14 / max(atr50, 1e-6), 2)

    kc_upper = bb_mid + 1.5 * atr14
    kc_lower = bb_mid - 1.5 * atr14
    squeeze_on = bool(n >= 20 and bb_upper < kc_upper and bb_lower > kc_lower)

    # Gap % & 52W High/Low
    gap_pct = round((float(open_s.iloc[-1]) - prev) / prev * 100.0, 2) if n >= 2 and prev > 0 else 0.0
    win_252 = close.iloc[-min(n, 252) :]
    high_252 = float(high.iloc[-min(n, 252) :].max())
    low_252 = float(low.iloc[-min(n, 252) :].min())
    dist_52h = round((last - high_252) / max(high_252, 1e-6) * 100.0, 2)
    dist_52l = round((last - low_252) / max(low_252, 1e-6) * 100.0, 2)

    # Returns & volatility
    perf_1d = _pct_return(close, 1)
    perf_1w = _pct_return(close, 5)
    perf_1m = _pct_return(close, 21)
    perf_3m = _pct_return(close, 63)
    perf_6m = _pct_return(close, 126)
    perf_1y = _pct_return(close, 252) if n >= 253 else _pct_return(close, max(1, n - 1))
    # Institutional skip-month momentum (avoids 1M short-term reversal)
    mom_6_1 = _skip_month_momentum(close, 126, skip_days=21)
    mom_12_1 = _skip_month_momentum(close, 252 if n >= 253 else max(42, n - 1), skip_days=21) if n >= 180 else None

    rs_vs_bench = round(perf_3m - bench_ret_3m, 2) if (perf_3m is not None and bench_ret_3m is not None) else None

    std20_val = float(std20_s.iloc[-1])
    z20 = round((last - float(sma20_s.iloc[-1])) / std20_val, 2) if std20_val > 1e-6 else 0.0
    frac_diff_z = _compute_frac_diff_z(close, d=0.4)

    # 90-day Max Drawdown & Annualized Volatility
    win_90 = win_252.iloc[-min(len(win_252), 90) :]
    peaks = win_90.cummax()
    dd = ((win_90 - peaks) / peaks.replace(0, np.nan) * 100.0).min()
    max_dd = round(float(dd) if not math.isnan(dd) else 0.0, 2)

    log_ret = np.log(close / close.shift(1)).dropna()
    ann_vol = round(float(log_ret.tail(63).std() * math.sqrt(252) * 100.0), 1) if len(log_ret) >= 5 else 22.0
    ewma_vol = _compute_ewma_vol_ann(log_ret, lam=0.94)
    # AQR / Barroso-Santa-Clara volatility-target scalar (target 20% annualized vol)
    vol_scale = round(max(0.25, min(2.0, 20.0 / max(ewma_vol, 4.0))), 2)

    # RVOL (latest vs 20D avg volume)
    vol_avg20 = float(vol.iloc[:-1].tail(20).mean()) if len(vol) >= 2 else 0.0
    rvol = round(max(0.2, min(10.0, float(vol.iloc[-1]) / vol_avg20)), 2) if vol_avg20 > 0 else fallback_rvol

    # Minervini Trend Template (8 rules — RS Rank evaluated later in cross-section)
    sma200_rising = bool(n >= 22 and sma200_s.iloc[-1] > sma200_s.iloc[-22])
    m_rules = [
        last > sma150 and last > sma200,
        sma150 > sma200,
        sma200_rising,
        sma50 > sma150 and sma50 > sma200,
        last > sma50,
        last >= 1.30 * low_252 if low_252 > 0 else False,
        last >= 0.75 * high_252 if high_252 > 0 else False,
    ]
    minervini_base = sum(1 for ok in m_rules if ok)

    # Composite TradingView-style Technical Rating (-100..+100)
    score = 0.0
    score += 22 if ema_stack == "BULL_STACK" else (12 if ema_stack == "BULL_BIAS" else (-22 if ema_stack == "BEAR_STACK" else (-12 if ema_stack == "BEAR_BIAS" else 0)))
    score += 18 if macd_state == "BULL_CROSS" else (10 if macd_state == "ABOVE_ZERO" else (-18 if macd_state == "BEAR_CROSS" else (-10 if macd_state == "BELOW_ZERO" else 0)))
    if 52 <= rsi <= 68:
        score += 12
    elif rsi < 30:
        score += 6  # mean-reversion bounce potential
    elif rsi > 75:
        score -= 4
    elif rsi < 45:
        score -= 12
    if adx >= 25:
        score += 12 if plus_di > minus_di else -12
    if dist_52h >= -5:
        score += 10
    elif dist_52h <= -25:
        score -= 10
    if rs_vs_bench is not None:
        score += max(-15.0, min(15.0, rs_vs_bench * 0.8))
    if gdc == "GOLDEN_CROSS":
        score += 12
    elif gdc == "DEATH_CROSS":
        score -= 12
    tech_score = int(max(-100, min(100, round(score))))

    if tech_score >= 45:
        rating = "STRONG_BUY"
    elif tech_score >= 16:
        rating = "BUY"
    elif tech_score <= -45:
        rating = "STRONG_SELL"
    elif tech_score <= -16:
        rating = "SELL"
    else:
        rating = "NEUTRAL"

    spark = [round(float(x), 2) for x in close.tail(20).tolist()]

    return {
        "ema_9": round(ema9, 2),
        "ema_20": round(ema20, 2),
        "ema_50": round(ema50, 2),
        "ema_200": round(ema200, 2),
        "sma_50": round(sma50, 2),
        "sma_150": round(sma150, 2),
        "sma_200": round(sma200, 2),
        "ema_stack": ema_stack,
        "golden_death_cross": gdc,
        "dist_ema20_pct": round((last - ema20) / max(ema20, 1e-6) * 100.0, 2),
        "dist_ema50_pct": round((last - ema50) / max(ema50, 1e-6) * 100.0, 2),
        "dist_ema200_pct": round((last - ema200) / max(ema200, 1e-6) * 100.0, 2),
        "rsi_14": rsi,
        "rsi_zone": rsi_zone,
        "macd_line": round(macd_val, 3),
        "macd_signal": round(sig_val, 3),
        "macd_hist": round(hist_val, 3),
        "macd_state": macd_state,
        "adx_14": adx,
        "plus_di": plus_di,
        "minus_di": minus_di,
        "adx_regime": adx_regime,
        "bb_width_pct": bb_width_pct,
        "squeeze_on": squeeze_on,
        "atr_14": round(atr14, 2),
        "atr_pct": atr_pct,
        "atr_ratio_14_50": atr_ratio,
        "gap_pct": gap_pct,
        "dist_52w_high_pct": dist_52h,
        "dist_52w_low_pct": dist_52l,
        "perf_1d_pct": perf_1d if perf_1d is not None else fallback_change_pct,
        "perf_1w_pct": perf_1w,
        "perf_1m_pct": perf_1m,
        "perf_3m_pct": perf_3m,
        "perf_6m_pct": perf_6m,
        "perf_1y_pct": perf_1y,
        "mom_6_1_pct": mom_6_1,
        "mom_12_1_pct": mom_12_1,
        "idio_mom_3m_pct": rs_vs_bench,
        "rs_vs_bench_3m": rs_vs_bench,
        "rs_rank": 50,
        "z_score_20": z20,
        "frac_diff_z": frac_diff_z,
        "max_drawdown_90d_pct": max_dd,
        "annualized_vol_pct": ann_vol,
        "ewma_vol_ann_pct": ewma_vol,
        "vol_scale_factor": vol_scale,
        "minervini_score": minervini_base,
        "minervini_pass": False,
        "rvol": rvol,
        "tech_score": tech_score,
        "technical_rating": rating,
        "sparkline_20d": spark,
        "bars_count": n,
    }
