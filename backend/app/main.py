"""BloomLite FastAPI Server & WebSocket Hub."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import uuid
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel

from app.adapters.india_feeds import fetch_india_option_chain, map_bloomlite_to_nse_symbol
from app.adapters.option_chains import fetch_live_option_chain
from app.adapters.realtime_ws import tick_hub
from app.alerts.dispatcher import get_recent_alert_logs, send_discord_alert, send_email_alert
from app.core.bus import bus
from app.core.config import get_settings
from app.core.sessions import get_market_sessions
from app.db.models import SavedScreenRow, WatchlistRow, get_session, init_db, serialize_writes
from app.derivatives.options_engine import build_options_summary
from app.impact_engine.knowledge_graph import ASSET_MAP, CHOKEPOINTS, GLOBAL_SECTORS
from app.learning_loop.engine import get_calibration_report
from app.screener.engine import (
    FIELD_GLOSSARY,
    SCREENER_PRESETS,
    describe_query_plain_english,
    export_screener_csv,
    filter_and_sort_screener,
)
from app.services.hub import hub
from app.shock_engine.chart_snap import render_shock_chart


async def _background_poller() -> None:
    cfg = get_settings()
    while True:
        await asyncio.sleep(max(30, cfg.poll_interval_market_seconds))
        try:
            await hub.refresh_all(send_alerts=True)
        except Exception:
            logging.getLogger(__name__).exception("Background refresh failed")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    await bus.connect()
    # Warm the snapshot before accepting requests.
    await hub.refresh_all(send_alerts=False)
    await tick_hub.start([q.symbol for q in hub.quotes if q.market == "US"])
    task = asyncio.create_task(_background_poller())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        await tick_hub.stop()
        await bus.close()


settings = get_settings()
app = FastAPI(
    title="BloomLite Personal Super-Terminal API",
    version="0.1.0",
    description="Primary-source-verified global markets, Middle East crisis propagation, bellwether shocks, IPO stress & self-learning signals.",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def api_guard(request: Request, call_next):
    origin = request.headers.get("origin")
    if request.method in {"POST", "PUT", "PATCH", "DELETE"} and origin and origin not in settings.cors_origin_list:
        return JSONResponse({"detail": "Origin is not allowed"}, status_code=403)
    if request.method == "GET" and request.url.path.startswith("/api/"):
        hub.expire_snapshot()
    return await call_next(request)


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok", "service": "bloomlite-backend", "regime": hub.regime}


@app.get("/api/health/deep")
def health_deep() -> dict:
    return hub.get_health_deep()


@app.get("/api/overview")
def overview() -> dict:
    benchmarks = [
        q.model_dump(mode="json")
        for q in hub.quotes
        if q.symbol in ("^NSEI", "^NSEBANK", "SPY", "QQQ", "BZ=F", "GC=F", "INR=X", "^VIX", "^INDIAVIX")
    ]
    top_signals = [s.model_dump(mode="json") for s in hub.signals[:8]]
    return {
        "sessions": get_market_sessions(),
        "regime": hub.regime,
        "middle_east_risk_score": hub.middle_east_risk_score,
        "last_refresh_utc": hub.last_refresh_utc.isoformat() if hub.last_refresh_utc else None,
        "benchmarks": benchmarks,
        "top_signals": top_signals,
        "shocks": [s.model_dump(mode="json") for s in hub.shocks[:6]],
        "events": [e.model_dump(mode="json") for e in hub.events[:12]],
        "sectors": [s.model_dump(mode="json") for s in hub.sectors],
        "open_ipos_count": sum(1 for i in hub.ipos if i.status == "OPEN" and i.freshness_label != "SYNTHETIC_FIXTURE"),
        "official_telemetry": hub.official_telemetry,
        "integrations": {
            "gemini_enabled": settings.has_gemini,
            "fred_enabled": bool(settings.fred_api_key.strip()),
            "eia_enabled": bool(settings.eia_api_key.strip()),
            "nasa_firms_enabled": bool(settings.nasa_firms_map_key.strip()),
            "discord_enabled": settings.has_discord,
            "smtp_enabled": settings.has_smtp,
            "realtime_ticks": tick_hub.status_snapshot(settings),
        },
    }


@app.get("/api/quotes")
def quotes(market: str | None = Query(None)) -> list[dict]:
    rows = hub.quotes if not market else [q for q in hub.quotes if q.market == market.upper()]
    return [
        tick_hub.apply_to_quote(q, max_age_seconds=settings.max_intraday_tick_age_seconds).model_dump(mode="json")
        for q in rows
    ]


@app.get("/api/events")
def events(category: str | None = Query(None), region: str | None = Query(None)) -> list[dict]:
    rows = hub.events
    if category:
        rows = [e for e in rows if e.category == category.upper()]
    if region:
        rows = [e for e in rows if region.lower() in e.region.lower()]
    return [e.model_dump(mode="json") for e in rows]


@app.post("/api/events/simulate-shock")
async def simulate_shock(scenario: Literal["HORMUZ_CRISIS", "RED_SEA_FREIGHT", "TAIWAN_SEMI_SHOCK", "FED_HAWKISH_SURPRISE"] = Query("HORMUZ_CRISIS")) -> dict:
    return await hub.simulate_scenario(scenario)


@app.get("/api/shocks")
def shocks() -> list[dict]:
    return [s.model_dump(mode="json") for s in hub.shocks]


@app.get("/api/charts/{filename}")
def get_chart(filename: str):
    if not re.fullmatch(r"[A-Za-z0-9_&-]+\.png", filename):
        raise HTTPException(status_code=400, detail="Invalid chart filename")
    path = (Path(settings.charts_dir) / filename).resolve()
    base = Path(settings.charts_dir).resolve()
    if path.parent != base or not path.is_file():
        raise HTTPException(status_code=404, detail="Chart not found")
    return FileResponse(path, media_type="image/png")


@app.get("/api/sectors")
def sectors(market: str | None = Query(None)) -> dict:
    rows = hub.sectors if not market else [s for s in hub.sectors if s.market == market.upper()]
    return {
        "taxonomy": [
            {
                "sector_id": s.sector_id,
                "name": s.name,
                "oil_beta": s.oil_beta,
                "rate_beta": s.rate_beta,
                "geopolitical_sensitivity": s.geopolitical_sensitivity,
            }
            for s in GLOBAL_SECTORS
        ],
        "pulses": [r.model_dump(mode="json") for r in rows],
    }


@app.get("/api/macro")
def macro() -> dict:
    return hub.official_telemetry


@app.get("/api/gods-eye")
def gods_eye() -> dict:
    return {
        "regime": hub.regime,
        "middle_east_risk_score": hub.middle_east_risk_score,
        "official_telemetry": hub.official_telemetry,
        "chokepoints": [
            {
                "node_id": cp.node_id,
                "name": cp.name,
                "region": cp.region,
                "lat": cp.lat,
                "lon": cp.lon,
                "daily_oil_share_pct": cp.daily_oil_share_pct,
                "description": cp.description,
                "active_events": sum(1 for e in hub.events if cp.node_id in e.chokepoints and e.provenance.status == "VERIFIED"),
            }
            for cp in CHOKEPOINTS
        ],
        "events": [e.model_dump(mode="json") for e in hub.events],
        "sectors": [s.model_dump(mode="json") for s in hub.sectors],
        "sebi_notices": hub.sebi_notices,
    }


@app.get("/api/ipos")
def ipos(include_sme: bool = Query(True)) -> list[dict]:
    rows = hub.ipos if include_sme else [i for i in hub.ipos if i.board != "SME"]
    return [i.model_dump(mode="json") for i in rows]


@app.get("/api/derivatives/{symbol}")
async def derivatives(symbol: str, days_to_expiry: int = Query(14, ge=1, le=90)) -> dict:
    q = hub.quote_map.get(symbol)
    if not q:
        meta = ASSET_MAP.get(symbol)
        if not meta:
            raise HTTPException(status_code=404, detail=f"Unknown symbol: {symbol}")
        spot = meta.fallback_price
        market = meta.market
        fresh = "SYNTHETIC_FIXTURE"
    else:
        q = tick_hub.apply_to_quote(q, max_age_seconds=settings.max_intraday_tick_age_seconds)
        spot = q.price
        market = q.market
        fresh = q.provenance.freshness_label
    base_iv = 0.27 if hub.regime == "CRISIS" else (0.22 if hub.regime == "ELEVATED" else 0.17)

    live_chain = None
    chain_source = "modeled_fixture"
    if map_bloomlite_to_nse_symbol(symbol):
        live_chain = await fetch_india_option_chain(
            symbol,
            spot,
            preferred_days=days_to_expiry,
            fallback_iv=base_iv,
            circuits=hub.circuits,
        )
        if live_chain:
            chain_source = "nse_live"
            if live_chain.get("underlying_value"):
                spot = float(live_chain["underlying_value"])
    else:
        live_chain = await asyncio.to_thread(
            fetch_live_option_chain,
            symbol,
            spot,
            preferred_days=days_to_expiry,
            fallback_iv=base_iv,
            circuits=hub.circuits,
        )
        if live_chain:
            chain_source = "yfinance_live"

    summary = build_options_summary(
        symbol=symbol,
        market=market,
        spot_price=spot,
        base_iv=base_iv,
        days_to_expiry=live_chain["days_to_expiry"] if live_chain else days_to_expiry,
        oi_rows=live_chain["oi_rows"] if live_chain else None,
        freshness_label=fresh,
        spot_change_pct=q.change_pct if q else 0.0,
        rvol=q.rvol if q else 1.0,
        expiry_date=live_chain["expiry_date"] if live_chain else None,
        chain_vol_oi_ratio=live_chain["vol_oi_ratio"] if live_chain else None,
        atm_iv_override_pct=live_chain["atm_iv_pct"] if live_chain else None,
        real_oi_change_pct=live_chain.get("oi_change_pct") if live_chain else None,
    )
    return {
        **summary.model_dump(mode="json"),
        "spot_status": q.provenance.status.value if q else "DEGRADED",
        "chain_source": chain_source,
        "exchange_timestamp": live_chain.get("exchange_timestamp") if live_chain else None,
        "total_oi_change": live_chain.get("total_oi_change") if live_chain else None,
    }


@app.get("/api/signals")
def signals(market: str | None = Query(None), action: str | None = Query(None)) -> list[dict]:
    rows = hub.signals
    if market:
        rows = [s for s in rows if s.market == market.upper()]
    if action:
        rows = [s for s in rows if s.action.value == action.upper()]
    return [s.model_dump(mode="json") for s in rows]


@app.get("/api/stocks/{symbol}")
def stock_detail(symbol: str) -> dict:
    q = hub.quote_map.get(symbol)
    if not q:
        raise HTTPException(status_code=404, detail=f"Symbol not found: {symbol}")
    sig = next((s for s in hub.signals if s.symbol == symbol), None)
    sym_low = symbol.replace(".NS", "").lower()
    name_tokens = [t for t in re.split(r"[^a-z0-9]+", q.name.lower()) if len(t) >= 4 and t not in ("corp", "inc", "ltd", "limited", "india", "group", "holdings", "company")]

    def _event_relevance(e) -> tuple[int, int, float]:
        txt = f"{e.summary.headline} {e.raw_excerpt}".lower()
        direct = 1 if (re.search(r"\b" + re.escape(sym_low) + r"\b", txt) or any(re.search(r"\b" + re.escape(tok) + r"\b", txt) for tok in name_tokens[:2])) else 0
        has_impact = 1 if any(b.symbol == symbol for b in e.impacts) else 0
        return (direct, has_impact, e.shock_magnitude)

    rel_events = [
        e for e in hub.events
        if _event_relevance(e)[0] == 1 or any(b.symbol == symbol for b in e.impacts) or q.sector in e.affected_sectors
    ]
    rel_events.sort(key=_event_relevance, reverse=True)
    rel_events = rel_events[:10]
    rel_impacts = [b.model_dump(mode="json") for e in hub.events if e.provenance.status == "VERIFIED" for b in e.impacts if b.symbol == symbol][:8]
    opts = build_options_summary(symbol=symbol, market=q.market, spot_price=q.price, freshness_label=q.provenance.freshness_label)
    chart_series = hub.series_map.get(symbol, [q.prev_close, q.price])
    return {
        "quote": q.model_dump(mode="json"),
        "series": chart_series,
        "signal": sig.model_dump(mode="json") if sig else None,
        "events": [e.model_dump(mode="json") for e in rel_events],
        "impacts": rel_impacts,
        "options": opts.model_dump(mode="json"),
        "peers": [peer for peer in ASSET_MAP[symbol].domino_peers if peer in hub.quote_map] if symbol in ASSET_MAP else [],
    }


@app.get("/api/calibration")
def calibration() -> dict:
    return get_calibration_report().model_dump(mode="json")


class SaveScreenBody(BaseModel):
    name: str
    description: str = ""
    query: str = ""
    market: str = "ALL"
    filters: dict = {}


@app.get("/api/screener/presets")
def screener_presets() -> dict:
    rows = hub.get_screener_rows()
    out = []
    for p in SCREENER_PRESETS:
        matched, _, err = filter_and_sort_screener(rows, preset=p.preset_id)
        out.append(
            {
                "preset_id": p.preset_id,
                "name": p.name,
                "group": p.group,
                "query": p.query,
                "description": p.description,
                "eli10": p.eli10,
                "match_count": len(matched) if not err else 0,
            }
        )
    return {
        "presets": out,
        "glossary": FIELD_GLOSSARY,
        "total_universe": len(rows),
    }


@app.get("/api/screener")
def screener(
    market: str = Query("ALL"),
    sector: str = Query("ALL"),
    preset: str | None = Query(None),
    q: str | None = Query(None),
    search: str | None = Query(None),
    hide_unverified: bool = Query(False),
    watchlist_only: bool = Query(False),
    sort_by: str = Query("conviction"),
    sort_dir: str = Query("desc"),
) -> dict:
    rows = hub.get_screener_rows()
    matched, effective_q, err = filter_and_sort_screener(
        rows,
        market=market,
        sector=sector,
        preset=preset,
        query=q,
        search=search,
        hide_unverified=hide_unverified,
        watchlist_only=watchlist_only,
        sort_by=sort_by,
        sort_dir=sort_dir,
    )
    return {
        "total_universe": len(rows),
        "matched_count": len(matched),
        "effective_query": effective_q,
        "plain_english_summary": describe_query_plain_english(effective_q),
        "query_error": err,
        "regime": hub.regime,
        "middle_east_risk_score": hub.middle_east_risk_score,
        "rows": matched,
    }


@app.get("/api/screener/export.csv")
def screener_export_csv(
    market: str = Query("ALL"),
    sector: str = Query("ALL"),
    preset: str | None = Query(None),
    q: str | None = Query(None),
    search: str | None = Query(None),
    hide_unverified: bool = Query(False),
    watchlist_only: bool = Query(False),
    sort_by: str = Query("conviction"),
    sort_dir: str = Query("desc"),
):
    rows = hub.get_screener_rows()
    matched, _, err = filter_and_sort_screener(
        rows,
        market=market,
        sector=sector,
        preset=preset,
        query=q,
        search=search,
        hide_unverified=hide_unverified,
        watchlist_only=watchlist_only,
        sort_by=sort_by,
        sort_dir=sort_dir,
    )
    if err:
        raise HTTPException(status_code=400, detail=err)
    csv_text = export_screener_csv(matched)
    return Response(
        content=csv_text,
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="bloomlite_screener.csv"'},
    )


@app.get("/api/screener/saved")
def list_saved_screens() -> list[dict]:
    with get_session() as db:
        rows = db.query(SavedScreenRow).order_by(SavedScreenRow.created_at_utc.desc()).all()
    return [
        {
            "screen_id": r.screen_id,
            "name": r.name,
            "description": r.description,
            "query": r.query,
            "market": r.market,
            "filters": json.loads(r.filters_json or "{}"),
            "created_at_utc": r.created_at_utc.isoformat(),
        }
        for r in rows
    ]


@app.post("/api/screener/saved")
def save_screen(body: SaveScreenBody) -> dict:
    clean_name = body.name.strip()[:100]
    if not clean_name:
        raise HTTPException(status_code=400, detail="Screen name is required")
    _, _, err = filter_and_sort_screener(hub.get_screener_rows(), query=body.query)
    if err:
        raise HTTPException(status_code=400, detail=err)
    sid = f"scr-{uuid.uuid4().hex[:8]}"
    with get_session() as db:
        row = SavedScreenRow(
            screen_id=sid,
            name=clean_name,
            description=body.description.strip()[:300],
            query=body.query.strip(),
            filters_json=json.dumps(body.filters),
            market=body.market.upper(),
        )
        db.add(row)
        db.commit()
    return {"screen_id": sid, "name": clean_name, "query": body.query.strip()}


@app.delete("/api/screener/saved/{screen_id}")
def delete_saved_screen(screen_id: str) -> dict:
    with get_session() as db:
        row = db.query(SavedScreenRow).filter_by(screen_id=screen_id).first()
        if not row:
            raise HTTPException(status_code=404, detail="Saved screen not found")
        db.delete(row)
        db.commit()
    return {"deleted": screen_id}


@app.get("/api/watchlist")
def get_watchlist() -> list[dict]:
    with get_session() as db:
        rows = db.query(WatchlistRow).order_by(WatchlistRow.added_at_utc.desc()).all()
    return [{"symbol": r.symbol, "note": r.note, "added_at_utc": r.added_at_utc.isoformat()} for r in rows]


@app.post("/api/watchlist/{symbol}")
def add_watchlist(symbol: str, note: str = Query("")) -> dict:
    sym = symbol.strip()
    if not sym or len(sym) > 32:
        raise HTTPException(status_code=400, detail="Invalid symbol")
    with get_session() as db:
        serialize_writes(db, WatchlistRow)
        existing = db.get(WatchlistRow, sym)
        if existing:
            if note:
                existing.note = note[:300]
        else:
            db.add(WatchlistRow(symbol=sym, note=note[:300]))
        db.commit()
    return {"symbol": sym, "in_watchlist": True}


@app.delete("/api/watchlist/{symbol}")
def remove_watchlist(symbol: str) -> dict:
    with get_session() as db:
        serialize_writes(db, WatchlistRow)
        row = db.get(WatchlistRow, symbol.strip())
        if row:
            db.delete(row)
            db.commit()
    return {"symbol": symbol.strip(), "in_watchlist": False}


@app.get("/api/alerts")
def alerts() -> list[dict]:
    return get_recent_alert_logs(40)


@app.post("/api/alerts/test")
async def test_alert(symbol: str = Query("NVDA")) -> dict:
    q = hub.quote_map.get(symbol)
    if not q:
        raise HTTPException(status_code=404, detail="No quotes loaded")
    chart_path = await asyncio.to_thread(
        render_shock_chart,
        shock_id=f"test-{uuid.uuid4().hex}",
        symbol=q.symbol,
        name=q.name,
        currency=q.currency,
        prev_close=q.prev_close,
        current_price=q.price,
        change_pct=q.change_pct,
        rvol=q.rvol,
        vwap=q.vwap,
        direction="SURGE" if q.change_pct >= 0 else "DROP",
        prices=hub.series_map.get(q.symbol),
    )
    disc = await send_discord_alert(
        dedupe_key=f"manual-test-{symbol}",
        title=f"BloomLite Alert Test: {q.symbol} ({q.change_pct:+.2f}%)",
        description=f"{q.provenance.status.value} test snapshot for {q.name}. Price: {q.price:,.2f} {q.currency} | Freshness: {q.provenance.freshness_label.value}",
        severity="MEDIUM",
        chart_path=chart_path,
        is_shock=True,
    )
    mail = await asyncio.to_thread(
        send_email_alert,
        dedupe_key=f"manual-test-{symbol}",
        subject=f"Test Snapshot: {q.symbol}",
        body_text=f"BloomLite test alert for {q.name} ({q.symbol}). Price: {q.price:,.2f} {q.currency}.",
        severity="MEDIUM",
        chart_path=chart_path,
    )
    return {
        "discord": disc,
        "email": mail,
        "chart_url": f"/api/charts/{chart_path.name}" if chart_path else None,
    }


@app.post("/api/refresh")
async def refresh() -> dict:
    return await hub.refresh_all(send_alerts=False)


@app.websocket("/ws/live")
async def ws_live(websocket: WebSocket) -> None:
    origin = websocket.headers.get("origin")
    if origin and origin not in settings.cors_origin_list:
        await websocket.close(code=1008)
        return
    await websocket.accept()
    hub.ws_clients.add(websocket)
    try:
        await websocket.send_json(
            {
                "type": "connected",
                "regime": hub.regime,
                "middle_east_risk_score": hub.middle_east_risk_score,
                "last_refresh_utc": hub.last_refresh_utc.isoformat() if hub.last_refresh_utc else None,
            }
        )
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        return
    finally:
        hub.ws_clients.discard(websocket)
