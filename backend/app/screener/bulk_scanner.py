"""Rate-limit-safe 3-Stage Bulk Screener (Stage 1 chunked bars -> Stage 2 drip L2 cache -> Stage 3 finalists)."""

from __future__ import annotations

import json
import logging
import math
import time
from datetime import UTC, datetime
from typing import Any

import numpy as np
import pandas as pd
from sqlalchemy import desc, select

from app.adapters.earnings_adapter import fetch_earnings_batch
from app.adapters.yahoo import yahoo_session
from app.core.config import get_settings
from app.core.rate_limit import get_cached_payload, is_rate_limit_error, rate_limits
from app.db.models import ScanSnapshotRow, WatchlistRow, get_session
from app.screener.fundamentals import fetch_fundamentals_batch
from app.screener.universe_loader import get_scanner_universe

logger = logging.getLogger(__name__)


def _compute_fast_bar_metrics(closes: pd.Series, volumes: pd.Series | None, *, market: str) -> dict[str, Any] | None:
    """Fast local Stage 1 technical metrics from daily OHLCV bars (zero extra API calls)."""
    c = closes.dropna()
    if len(c) < 120:
        return None
    last = float(c.iloc[-1])
    prev = float(c.iloc[-2]) if len(c) >= 2 else last
    if not (math.isfinite(last) and last > 0 and prev > 0):
        return None

    cfg = get_settings()
    min_px = cfg.scanner_min_price_in if market == "IN" else cfg.scanner_min_price_us
    if last < min_px:
        return None

    ret_1d = ((last - prev) / prev) * 100.0
    mom_12_1 = ((float(c.iloc[-22]) / float(c.iloc[-min(len(c), 252)])) - 1.0) * 100.0 if len(c) >= 60 else 0.0
    mom_1m = ((last / float(c.iloc[-22])) - 1.0) * 100.0 if len(c) >= 23 else 0.0
    ema20 = float(c.ewm(span=20, adjust=False).mean().iloc[-1])
    ema50 = float(c.ewm(span=50, adjust=False).mean().iloc[-1])
    hi52 = float(c.tail(252).max())
    near_52w_pct = ((last / hi52) - 1.0) * 100.0 if hi52 > 0 else 0.0

    # RSI-14
    delta = c.diff().dropna()
    gain = delta.clip(lower=0.0).rolling(14).mean()
    loss = (-delta.clip(upper=0.0)).rolling(14).mean()
    rs_val = float(gain.iloc[-1]) / max(float(loss.iloc[-1]), 1e-8) if len(gain) >= 14 else 1.0
    rsi_14 = 100.0 - (100.0 / (1.0 + rs_val))

    # Annualized realized vol (63d)
    lr = np.log(c.tail(64).values[1:] / np.maximum(c.tail(64).values[:-1], 1e-8))
    vol_ann = float(np.std(lr, ddof=1) * math.sqrt(252.0) * 100.0) if len(lr) >= 15 else 25.0

    rvol = 1.0
    avg_turnover: float | None = None
    if volumes is not None:
        v = volumes.dropna()
        if len(v) >= 21:
            avg20_v = float(v.iloc[-21:-1].mean())
            if avg20_v > 0:
                rvol = float(v.iloc[-1]) / avg20_v
                avg_turnover = round(avg20_v * last, 0)

    # Transparent composite Stage 1 screen score (higher = stronger setup candidate)
    trend_bonus = 18.0 if (last > ema20 > ema50) else (8.0 if last > ema50 else -6.0)
    mom_score = max(-25.0, min(35.0, mom_12_1 * 0.6))
    rsi_bonus = 10.0 if 45.0 <= rsi_14 <= 72.0 else (-8.0 if rsi_14 > 80.0 else 0.0)
    prox_bonus = 12.0 if near_52w_pct >= -10.0 else (4.0 if near_52w_pct >= -20.0 else -4.0)
    vol_pen = max(-15.0, min(8.0, (28.0 - vol_ann) * 0.35))
    rank_score = round(50.0 + trend_bonus + mom_score + rsi_bonus + prox_bonus + vol_pen, 2)

    reasons: list[str] = []
    if last > ema20 > ema50:
        reasons.append("Uptrend EMA20>50")
    if mom_12_1 >= 15.0:
        reasons.append(f"12-1M +{mom_12_1:.0f}%")
    if near_52w_pct >= -8.0:
        reasons.append("Near 52W High")
    if rvol >= 1.5:
        reasons.append(f"RVOL {rvol:.1f}x")

    return {
        "price": round(last, 2),
        "change_1d_pct": round(ret_1d, 2),
        "mom_12_1_pct": round(mom_12_1, 2),
        "mom_1m_pct": round(mom_1m, 2),
        "rsi_14": round(rsi_14, 1),
        "ema20": round(ema20, 2),
        "ema50": round(ema50, 2),
        "near_52w_pct": round(near_52w_pct, 2),
        "vol_ann_pct": round(vol_ann, 1),
        "rvol": round(rvol, 2),
        "avg_turnover": avg_turnover,
        "rank_score": rank_score,
        "pass_reason": " · ".join(reasons) if reasons else "Liquidity & history passed",
    }


def run_bulk_scan(
    *,
    tier: str | None = None,
    chunk_size: int | None = None,
    stage2_limit: int | None = None,
    stage2_drip: int | None = None,
    download_fn: Any | None = None,
) -> dict[str, Any]:
    """
    Execute a rate-limit-safe 3-Stage bulk scan across the configured universe:
    - Stage 1: bulk chunked yfinance.download() with token-bucket pacing (0 per-symbol .info calls)
    - Stage 2: drip-enrich only missing/expired top survivors through L2 SQLite cache
    - Stage 3: persist ranked `ScanSnapshotRow` entries for instant UI queries
    """
    import yfinance as yf  # type: ignore

    cfg = get_settings()
    t_name = tier or cfg.scanner_tier
    c_size = max(10, min(100, chunk_size or cfg.scanner_chunk_size))
    s2_lim = max(10, stage2_limit or cfg.scanner_stage2_limit)
    s2_drip = max(0, stage2_drip if stage2_drip is not None else cfg.scanner_stage2_drip_per_cycle)

    universe = get_scanner_universe(t_name)
    meta = {u["symbol"]: u for u in universe}
    symbols = [u["symbol"] for u in universe]
    if not symbols:
        return {"ok": False, "error": "Empty scanner universe", "tier": t_name}

    t0 = time.perf_counter()
    bucket = rate_limits.get("yfinance_bulk")
    dl = download_fn or (
        lambda syms: yf.download(
            tickers=" ".join(syms),
            period="1y",
            interval="1d",
            auto_adjust=True,
            progress=False,
            group_by="ticker",
            threads=False,
            session=yahoo_session,
        )
    )

    as_of_date = datetime.now(UTC).date().isoformat()
    stage1_results: list[dict[str, Any]] = []
    chunks_ok = 0
    chunks_rate_limited = 0

    for i in range(0, len(symbols), c_size):
        chunk = symbols[i : i + c_size]
        if not bucket.acquire_sync(max_wait_seconds=12.0):
            chunks_rate_limited += 1
            logger.warning("Bulk scanner paused: yfinance_bulk bucket cooling down")
            break
        try:
            raw = dl(chunk)
            if raw is None or getattr(raw, "empty", True):
                continue
            chunks_ok += 1
            for sym in chunk:
                try:
                    if isinstance(raw.columns, pd.MultiIndex):
                        if sym not in raw.columns.get_level_values(0):
                            continue
                        sub = raw[sym]
                    elif len(chunk) == 1:
                        sub = raw
                    else:
                        continue
                    closes = sub["Close"] if "Close" in sub.columns else None
                    vols = sub["Volume"] if "Volume" in sub.columns else None
                    if closes is None:
                        continue
                    metrics = _compute_fast_bar_metrics(closes, vols, market=meta[sym]["market"])
                    if metrics is None:
                        continue
                    stage1_results.append(
                        {
                            "symbol": sym,
                            "company_name": meta[sym]["company_name"],
                            "market": meta[sym]["market"],
                            "sector": meta[sym]["sector"],
                            "index_tag": meta[sym]["index_tag"],
                            "stage": 1,
                            **metrics,
                        }
                    )
                except Exception as exc:  # noqa: BLE001 — isolate bad ticker
                    logger.debug("Stage 1 parse skipped for %s: %s", sym, type(exc).__name__)
        except Exception as exc:  # noqa: BLE001 — protect chunk loop
            if is_rate_limit_error(exc):
                chunks_rate_limited += 1
                bucket.record_rate_limit(60.0)
                logger.warning("Yahoo 429 on bulk chunk %d; cooling down 60s", i // c_size)
                break
            logger.warning("Bulk chunk %d failed: %s", i // c_size, type(exc).__name__)

    stage1_results.sort(key=lambda r: r["rank_score"], reverse=True)

    # Select Stage 2 shortlist: top rankers + CORE + watchlist
    with get_session() as db:
        watchlist = {r.symbol for r in db.scalars(select(WatchlistRow)).all()}

    shortlist: list[str] = []
    seen: set[str] = set()
    for row in stage1_results:
        sym = row["symbol"]
        if sym in watchlist or row["index_tag"] == "CORE":
            shortlist.append(sym)
            seen.add(sym)
    for row in stage1_results:
        if len(shortlist) >= s2_lim:
            break
        if row["symbol"] not in seen:
            shortlist.append(row["symbol"])
            seen.add(row["symbol"])

    # Stage 2 drip: fetch ONLY symbols lacking fresh L2 cache (capped per cycle!)
    to_enrich: list[str] = []
    enriched_cache_hits: dict[str, dict[str, Any]] = {}
    for sym in shortlist:
        cached_f = get_cached_payload("yfinance_info", sym, "fundamentals")
        if isinstance(cached_f, dict) and cached_f:
            enriched_cache_hits[sym] = cached_f
        elif len(to_enrich) < s2_drip:
            to_enrich.append(sym)

    if to_enrich:
        fetched_f = fetch_fundamentals_batch(to_enrich, max_workers=2)
        enriched_cache_hits.update({k: v for k, v in fetched_f.items() if v})
        fetch_earnings_batch(to_enrich, max_workers=2)

    for row in stage1_results:
        sym = row["symbol"]
        info = enriched_cache_hits.get(sym)
        if info:
            row["stage"] = 2
            row["pe_ratio"] = round(float(info["trailingPE"]), 1) if isinstance(info.get("trailingPE"), (int, float)) else None
            row["roe_pct"] = round(float(info["returnOnEquity"]) * 100.0, 1) if isinstance(info.get("returnOnEquity"), (int, float)) else None
            row["market_cap"] = info.get("marketCap")

    # Persist precomputed snapshot for fast <50ms UI queries
    with get_session() as db:
        existing_rows = {
            r.symbol: r
            for r in db.scalars(select(ScanSnapshotRow).where(ScanSnapshotRow.as_of_date == as_of_date)).all()
        }
        for row in stage1_results:
            sym = row["symbol"]
            payload = json.dumps(row, default=str)
            cur = existing_rows.get(sym)
            if cur is None:
                db.add(
                    ScanSnapshotRow(
                        as_of_date=as_of_date,
                        symbol=sym,
                        market=row["market"],
                        stage=row["stage"],
                        rank_score=row["rank_score"],
                        pass_reason=row["pass_reason"][:160],
                        metrics_json=payload,
                    )
                )
            else:
                cur.stage = max(cur.stage, row["stage"])
                cur.rank_score = row["rank_score"]
                cur.pass_reason = row["pass_reason"][:160]
                cur.metrics_json = payload
        db.commit()

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    queue_remaining = max(0, sum(1 for s in shortlist if s not in enriched_cache_hits))
    return {
        "ok": True,
        "tier": t_name,
        "as_of_date": as_of_date,
        "universe_size": len(symbols),
        "chunks_ok": chunks_ok,
        "chunks_rate_limited": chunks_rate_limited,
        "stage1_passed": len(stage1_results),
        "stage2_shortlist": len(shortlist),
        "stage2_enriched_live": len(to_enrich),
        "stage2_cache_hits": len(enriched_cache_hits),
        "queue_depth": queue_remaining,
        "elapsed_ms": elapsed_ms,
        "rate_limits": rate_limits.snapshot(),
    }


def get_latest_scan_snapshot(*, market: str = "ALL", limit: int = 120) -> dict[str, Any]:
    """Read latest persisted bulk-scan snapshot from SQLite (<20ms, zero external requests)."""
    with get_session() as db:
        latest_date = db.scalar(select(ScanSnapshotRow.as_of_date).order_by(desc(ScanSnapshotRow.as_of_date)).limit(1))
        if not latest_date:
            return {"as_of_date": None, "count": 0, "rows": [], "queue_depth": 0, "rate_limits": rate_limits.snapshot()}
        q = select(ScanSnapshotRow).where(ScanSnapshotRow.as_of_date == latest_date)
        if market in ("US", "IN"):
            q = q.where(ScanSnapshotRow.market == market)
        rows = db.scalars(q.order_by(desc(ScanSnapshotRow.rank_score)).limit(max(1, min(500, limit)))).all()
    items = [json.loads(r.metrics_json) for r in rows]
    stage1_only = sum(1 for i in items if i.get("stage", 1) < 2)
    return {
        "as_of_date": latest_date,
        "count": len(items),
        "stage2_count": sum(1 for i in items if i.get("stage", 1) >= 2),
        "queue_depth": stage1_only,
        "rows": items,
        "rate_limits": rate_limits.snapshot(),
    }
