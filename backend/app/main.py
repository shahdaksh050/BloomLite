"""BloomLite FastAPI Server & WebSocket Hub."""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import math
import re
import statistics
import time as _time
import uuid
from contextlib import asynccontextmanager, suppress
from datetime import date, datetime, timedelta
from itertools import pairwise
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field

from app.adapters.india_feeds import fetch_india_option_chain, map_bloomlite_to_nse_symbol, nifty_expiries
from app.adapters.option_chains import fetch_live_option_chain
from app.adapters.realtime_ws import tick_hub
from app.alerts.dispatcher import get_recent_alert_logs, send_discord_alert, send_email_alert
from app.core.bus import bus
from app.core.config import get_settings
from app.core.rate_limit import rate_limits
from app.core.reliability import quote_status
from app.core.sessions import ET, IST, get_market_sessions
from app.core.telemetry import telemetry
from app.db.models import (
    PredictionLedgerRow,
    PredictionOutcomeRow,
    SavedScreenRow,
    WatchlistRow,
    get_session,
    init_db,
    serialize_writes,
)
from app.derivatives.options_engine import build_options_summary
from app.derivatives.research import TENORS, Payoff, payoff, skew_rank, treasury_rate
from app.impact_engine.knowledge_graph import ASSET_MAP, CHOKEPOINTS, GLOBAL_SECTORS
from app.impact_engine.priced_in import compute_priced_in_analysis
from app.impact_engine.replay import archive, replay
from app.learning_loop.diagnostics import compute_calibration_diagnostics, compute_factor_diagnostics
from app.learning_loop.engine import get_calibration_report
from app.learning_loop.forensics import compute_forensics_report
from app.portfolio.engine import (
    close_paper_position,
    get_portfolio_summary,
    open_paper_position,
    preview_position_size,
)
from app.portfolio.engine import update_settings as update_portfolio_settings
from app.portfolio.xray import compute_portfolio_xray, preview_xray_impact
from app.screener.bulk_scanner import get_latest_scan_snapshot, run_bulk_scan
from app.screener.catalysts import catalyst_calendar, hedge_pairs
from app.screener.engine import (
    FIELD_GLOSSARY,
    SCREENER_PRESETS,
    describe_query_plain_english,
    export_screener_csv,
    filter_and_sort_screener,
)
from app.screener.internals import compute_market_internals
from app.screener.universe_loader import get_scanner_universe
from app.services.hub import hub
from app.services.master_analysis import build_master_analysis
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


_ALLOWED_HOSTS: set[str] = {"127.0.0.1", "localhost", "::1", "testserver", "backend"}
for _u in (*settings.cors_origin_list, settings.bloomlite_public_url):
    _h = (urlparse(_u).hostname or "").lower()
    if _h:
        _ALLOWED_HOSTS.add(_h)

_MUTATION_LAST_CALL: dict[str, float] = {}


def _check_host_allowed(host_header: str | None) -> bool:
    if not host_header:
        return True
    raw = host_header.strip().lower()
    host = raw[1:].split("]", 1)[0] if raw.startswith("[") else raw.split(":", 1)[0]
    return host in _ALLOWED_HOSTS


def _check_api_token(header_val: str | None) -> bool:
    expected = settings.bloomlite_api_token.strip()
    if not expected:
        return True
    return bool(header_val) and hmac.compare_digest(header_val.strip(), expected)


@app.middleware("http")
async def api_guard(request: Request, call_next):
    if not _check_host_allowed(request.headers.get("host")):
        return JSONResponse({"detail": "Host header is not allowed"}, status_code=403)
    origin = request.headers.get("origin")
    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        if origin and origin not in settings.cors_origin_list:
            return JSONResponse({"detail": "Origin is not allowed"}, status_code=403)
        if not _check_api_token(request.headers.get("x-bloomlite-token")):
            return JSONResponse({"detail": "Missing or invalid API token"}, status_code=401)
    if request.method == "GET" and request.url.path.startswith("/api/"):
        hub.expire_snapshot()
    t0 = _time.perf_counter()
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if request.url.path.startswith("/api/") or request.url.path == "/metrics":
        telemetry.record_request(request.method, request.url.path, response.status_code, _time.perf_counter() - t0)
    return response


@app.get("/metrics")
def prometheus_metrics() -> Response:
    body = telemetry.render_prometheus(runtime_gauges=hub.get_runtime_gauges())
    return Response(content=body, media_type="text/plain; version=0.0.4; charset=utf-8")


@app.get("/api/observability")
def observability_snapshot() -> dict:
    return telemetry.snapshot_json(runtime_gauges=hub.get_runtime_gauges())


@app.get("/api/diagnostics")
def quant_diagnostics() -> dict:
    factor_diag = hub.factor_diagnostics or compute_factor_diagnostics(hub.get_screener_rows())
    with get_session() as db:
        rows_pair = db.query(PredictionLedgerRow, PredictionOutcomeRow).join(
            PredictionOutcomeRow, PredictionOutcomeRow.prediction_id == PredictionLedgerRow.prediction_id
        ).all()
    prob_up = [float(p.prob_up) for p, _ in rows_pair]
    realized_up = [1 if o.realized_return_pct > 0 else 0 for _, o in rows_pair]
    cal_diag = compute_calibration_diagnostics(prob_up, realized_up)
    ic_decay = (hub.challenger_21d or {}).get("ic_decay_profile") if hub.challenger_21d else None
    return {
        "factors": factor_diag,
        "calibration": cal_diag,
        "ic_decay_profile": ic_decay,
    }


@app.get("/api/scanner/status")
def scanner_status(market: str = Query("ALL"), limit: int = Query(120, ge=1, le=500)) -> dict:
    cfg = get_settings()
    uni = get_scanner_universe(cfg.scanner_tier)
    snap = get_latest_scan_snapshot(market=market, limit=limit)
    return {"tier": cfg.scanner_tier, "universe_size": len(uni), **snap}


def _enforce_cooldown(key: str, min_seconds: float) -> None:
    now = _time.monotonic()
    last = _MUTATION_LAST_CALL.get(key, -float("inf"))
    if now - last < min_seconds:
        raise HTTPException(status_code=429, detail=f"Rate limited — wait {int(min_seconds - (now - last)) + 1}s")
    _MUTATION_LAST_CALL[key] = now


@app.post("/api/scanner/run")
async def scanner_run(tier: str | None = Query(None)) -> dict:
    _enforce_cooldown("scanner_run", 15.0)
    return await asyncio.to_thread(run_bulk_scan, tier=tier)


class PortfolioSettingsIn(BaseModel):
    base_currency: Literal["INR", "USD"] | None = None
    starting_capital_inr: float | None = None
    starting_capital_usd: float | None = None
    max_risk_per_trade_pct: float | None = None
    max_portfolio_heat_pct: float | None = None
    max_sector_weight_pct: float | None = None
    max_single_position_pct: float | None = None


class SizePreviewIn(BaseModel):
    symbol: str
    market: Literal["US", "IN"] = "US"
    sector: str = "OTHER"
    side: Literal["LONG", "SHORT"] = "LONG"
    entry_price: float
    stop_price: float
    target_price: float | None = None


class ThesisIn(BaseModel):
    premise: str = Field("", max_length=500)
    failure_case: str = Field("", max_length=500)
    risk_checked: bool = False
    catalysts_checked: bool = False


class OpenPositionIn(BaseModel):
    thesis: ThesisIn | None = None
    symbol: str
    company_name: str = ""
    market: Literal["US", "IN"] = "US"
    sector: str = "OTHER"
    side: Literal["LONG", "SHORT"] = "LONG"
    qty: float
    entry_price: float
    stop_price: float
    target_price: float | None = None
    signal_id: str | None = None
    notes: str = ""


class ClosePositionIn(BaseModel):
    exit_price: float


@app.get("/api/portfolio")
def portfolio_get() -> dict:
    prices = {q.symbol: q.price for q in hub.quotes}
    # Fall back to latest bulk-scan close prices for expanded scanner stocks outside CORE 49
    for r in get_latest_scan_snapshot(limit=500).get("rows", []):
        if r.get("symbol") and r["symbol"] not in prices and isinstance(r.get("price"), (int, float)):
            prices[r["symbol"]] = float(r["price"])
    fx = prices.get("INR=X")
    return get_portfolio_summary(
        prices,
        earnings_map=hub.earnings_map,
        usd_inr_rate=fx,
        nifty_price=prices.get("^NSEI"),
        spy_price=prices.get("SPY"),
    )


@app.put("/api/portfolio/settings")
def portfolio_update_settings(payload: PortfolioSettingsIn) -> dict:
    return update_portfolio_settings(payload.model_dump(exclude_none=True))


@app.post("/api/portfolio/size-preview")
def portfolio_size_preview(payload: SizePreviewIn) -> dict:
    earn = hub.earnings_map.get(payload.symbol.upper()) or {}
    try:
        return preview_position_size(
            symbol=payload.symbol.upper(),
            market=payload.market,
            sector=payload.sector,
            side=payload.side,
            entry_price=payload.entry_price,
            stop_price=payload.stop_price,
            target_price=payload.target_price,
            days_to_next_earnings=earn.get("days_to_next_earnings"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/portfolio/positions")
def portfolio_open_position(payload: OpenPositionIn) -> dict:
    try:
        return open_paper_position(**payload.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/portfolio/positions/{position_id}/close")
def portfolio_close_position(position_id: str, payload: ClosePositionIn) -> dict:
    try:
        return close_paper_position(position_id, payload.exit_price)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/portfolio/xray")
def portfolio_xray() -> dict:
    prices = {q.symbol: q.price for q in hub.quotes}
    fx = float(prices.get("INR=X") or 85.0)
    port = get_portfolio_summary(
        prices,
        earnings_map=hub.earnings_map,
        usd_inr_rate=fx,
        nifty_price=prices.get("^NSEI"),
        spy_price=prices.get("SPY"),
    )
    return compute_portfolio_xray(
        port["open_positions"],
        hub.ohlcv_map,
        hub.empirical_betas,
        usd_inr_rate=fx,
    )


@app.post("/api/portfolio/xray-preview")
def portfolio_xray_preview(payload: OpenPositionIn) -> dict:
    prices = {q.symbol: q.price for q in hub.quotes}
    fx = float(prices.get("INR=X") or 85.0)
    port = get_portfolio_summary(
        prices,
        earnings_map=hub.earnings_map,
        usd_inr_rate=fx,
        nifty_price=prices.get("^NSEI"),
        spy_price=prices.get("SPY"),
    )
    cand = {
        "symbol": payload.symbol.upper(),
        "market": payload.market,
        "sector": payload.sector,
        "side": payload.side,
        "qty": payload.qty,
        "last_price": payload.entry_price,
        "avg_entry": payload.entry_price,
    }
    return preview_xray_impact(
        port["open_positions"],
        cand,
        hub.ohlcv_map,
        hub.empirical_betas,
        usd_inr_rate=fx,
    )


@app.get("/api/internals")
def market_internals() -> dict:
    crisis_p = float(hub.regime_posteriors.probs.get("CRISIS", 0.0))
    return compute_market_internals(
        hub.ohlcv_map,
        ASSET_MAP,
        regime=hub.regime,
        crisis_prob=crisis_p,
    )


@app.get("/api/replay")
def crisis_replay(target: Literal["SPY", "^NSEI"] = "SPY", as_of: date | None = None) -> dict:
    cutoff = datetime.now(ET).date() - timedelta(days=1)
    return replay(archive(), target, min(as_of or cutoff, cutoff))


@app.get("/api/catalysts")
async def catalysts(days: int = Query(60, ge=1, le=366)) -> dict:
    return catalyst_calendar(hub.earnings_map, datetime.now(IST).date(), days, await nifty_expiries())


@app.get("/api/stock/{symbol}/hedges")
def hedges(symbol: str) -> dict:
    q = hub.quote_map.get(symbol)
    if not q:
        raise HTTPException(404, "Unknown symbol")
    benchmark = "^NSEI" if q.market == "IN" else "SPY"
    frames = {s: frame for s, frame in hub.ohlcv_map.items()
              if s in hub.quote_map and hub.quote_map[s].market == q.market
              and quote_status(hub.quote_map[s]) == "VERIFIED"
              and (s == benchmark or hub.quote_map[s].sector != "VOLATILITY") and "Close" in frame}
    rows = hedge_pairs(symbol, frames, benchmark)
    return {"benchmark": benchmark, "rows": rows,
            "status": "EOD" if rows else "INSUFFICIENT_DATA", "spot_status": quote_status(q).value}


@app.get("/api/forensics")
def post_trade_forensics() -> dict:
    return compute_forensics_report(hub.ohlcv_map)


@app.get("/api/stock/{symbol}/priced-in")
async def stock_priced_in(symbol: str) -> dict:
    sym = symbol.upper()
    ohlcv = hub.ohlcv_map.get(sym)
    earn = hub.earnings_map.get(sym)
    implied_move: float | None = None
    # Derive 1-sigma straddle-proxy implied move only when live options quote & spot exist
    q = hub.quote_map.get(sym)
    if q is not None and q.price > 0:
        try:
            opt = (
                await fetch_india_option_chain(sym, q.price)
                if sym.endswith(".NS") or sym in ("^NSEI", "^NSEBANK")
                else await asyncio.to_thread(fetch_live_option_chain, sym, q.price)
            )
            if opt and isinstance(opt.get("atm_iv_pct"), (int, float)) and opt["atm_iv_pct"] > 0:
                dte = max(1, int(opt.get("days_to_expiry") or 14))
                # Standard lognormal ATM straddle approximation: ~0.8 * IV * sqrt(T)
                implied_move = 0.8 * float(opt["atm_iv_pct"]) * math.sqrt(dte / 365.0)
        except (KeyError, TypeError, ValueError):
            implied_move = None
    return compute_priced_in_analysis(sym, ohlcv, earnings_info=earn, implied_move_pct=implied_move)


@app.get("/api/playbook")
def todays_playbook() -> dict:
    """Plain-English daily briefing combining verified signals, bulk-scan leaders & open-position alerts."""
    cfg = get_settings()
    prices = {q.symbol: q.price for q in hub.quotes}
    snap = get_latest_scan_snapshot(limit=200)
    for r in snap.get("rows", []):
        if r.get("symbol") and r["symbol"] not in prices and isinstance(r.get("price"), (int, float)):
            prices[r["symbol"]] = float(r["price"])
    port = get_portfolio_summary(
        prices,
        earnings_map=hub.earnings_map,
        usd_inr_rate=prices.get("INR=X"),
        nifty_price=prices.get("^NSEI"),
        spy_price=prices.get("SPY"),
    )
    ideas: list[dict] = []
    for sig in hub.signals:
        if sig.action.value == "INSUFFICIENT_DATA" or sig.data_status.value != "VERIFIED":
            continue
        earn = hub.earnings_map.get(sig.symbol) or {}
        ideas.append(
            {
                "symbol": sig.symbol,
                "company_name": sig.company_name,
                "market": sig.market,
                "sector": sig.sector,
                "action": sig.action.value,
                "conviction": sig.conviction,
                "price": sig.reference_price,
                "stop_price": sig.invalidation_price,
                "target_pct_hi": sig.expected_range_pct[1],
                "why": sig.key_drivers[0] if sig.key_drivers else "Verified factor & regime screen",
                "main_risk": sig.key_risks[0] if sig.key_risks else "Broad market volatility",
                "days_to_next_earnings": earn.get("days_to_next_earnings"),
                "signal_id": sig.signal_id,
            }
        )
        if len(ideas) >= 5:
            break
    return {
        "regime": hub.regime,
        "regime_damp": hub.regime_posteriors.regime_damp,
        "vol_target_pct": hub.regime_posteriors.vol_target_pct,
        "weather": (
            "Defensive — keep sizes smaller and stick to high-conviction setups."
            if hub.regime == "CRISIS"
            else "Cautious — use normal-to-reduced sizing and respect stops."
            if hub.regime == "ELEVATED"
            else "Constructive — standard 1% risk-per-trade sizing applies."
        ),
        "ideas": ideas,
        "top_scanned": snap.get("rows", [])[:6],
        "scan_as_of_date": snap.get("as_of_date"),
        "scanned_count": snap.get("count", 0),
        "position_alerts": port["alerts"],
        "alert_health": {
            "discord": "CONFIGURED" if cfg.has_discord else "DRY_RUN",
            "smtp": "CONFIGURED" if cfg.has_smtp else "DRY_RUN",
            "gemini": "CONFIGURED" if cfg.has_gemini else "FALLBACK",
            "realtime_us": "CONFIGURED" if (cfg.alpaca_api_key or cfg.finnhub_api_key) else "EOD_FALLBACK",
            "realtime_india": "CONFIGURED" if (cfg.angel_api_key or cfg.fyers_app_id or cfg.dhan_access_token) else "EOD_FALLBACK",
        },
        "rate_limits": rate_limits.snapshot(),
    }


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok", "service": "bloomlite-backend", "regime": hub.regime}


@app.get("/api/health/deep")
def health_deep() -> dict:
    return hub.get_health_deep()


def _flow_status(flow: dict, today: date) -> str:
    try:
        day = date.fromisoformat(flow["trade_date"])
    except (ValueError, TypeError, KeyError):
        return "DEGRADED"
    if not flow.get("available") or day > today or day.weekday() >= 5:
        return "DEGRADED"
    previous = today - timedelta(days=1)
    while previous.weekday() >= 5:
        previous -= timedelta(days=1)
    if day < previous:
        return "STALE"
    return "VERIFIED" if flow.get("combined_net_cr") is not None else "DEGRADED"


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
        "official_telemetry": {
            **hub.official_telemetry,
            "nse_fii_dii": {
                **hub.nse_fii_dii,
                "status": "STALE" if hub.last_refresh_failed else _flow_status(
                    hub.nse_fii_dii, datetime.now(IST).date()
                ),
            },
        },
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
def gods_eye(comparison: bool = False) -> dict:
    events = []
    for event in hub.events:
        if not comparison:
            events.append(event.model_dump(mode="json"))
            continue
        report = event.model_dump(mode="json", exclude={"impacts"})
        p = event.provenance
        mapped = hub.event_comparisons.get(event.event_id, event.impacts)
        eligible = (
            p.status == "VERIFIED" and p.source_tier != "T4_UNVERIFIED"
            and p.freshness_label not in ("UNKNOWN", "SYNTHETIC_FIXTURE")
        )
        report["impacts"] = [band.model_dump(mode="json") for band in mapped] if eligible else []
        if p.status == "CORROBORATING" and p.freshness_label not in ("UNKNOWN", "SYNTHETIC_FIXTURE"):
            # Report potential connections only, without projected values or directional ranking.
            report["exposures"] = [
                band.model_dump(mode="json", include={"symbol", "company_name", "market", "sector", "causal_path"})
                for band in sorted(mapped, key=lambda b: b.symbol)
            ]
        events.append(report)
    moves = {}
    if comparison:
        for q in hub.quotes:
            status = quote_status(q)
            moves[q.symbol] = {
                "change_pct": q.change_pct if status == "VERIFIED" else None,
                "status": status.value, "freshness": q.provenance.freshness_label.value,
                "as_of": q.provenance.published_at_utc.isoformat(),
            }
    return {
        **({"market_moves": moves} if comparison else {}),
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
        "events": events,
        "sectors": [s.model_dump(mode="json") for s in hub.sectors],
        "sebi_notices": hub.sebi_notices,
    }


@app.get("/api/ipos")
def ipos(include_sme: bool = Query(True)) -> list[dict]:
    rows = hub.ipos if include_sme else [i for i in hub.ipos if i.board != "SME"]
    return [i.model_dump(mode="json") for i in rows]


def _realized_volatility(symbol: str) -> float | None:
    """Annualize the last 63 daily log returns without substituting fallback prices."""
    frame = hub.ohlcv_map.get(symbol)
    if frame is None or "Close" not in frame or len(frame) < 64:
        return None
    closes = frame["Close"].tail(64).tolist()
    if not all(math.isfinite(p) and p > 0 for p in closes):
        return None
    returns = [math.log(b / a) for a, b in pairwise(closes)]
    return round(statistics.stdev(returns) * math.sqrt(252) * 100, 2)


@app.post("/api/derivatives/payoff")
def payoff_preview(data: Payoff) -> dict:
    try:
        return payoff(data)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.get("/api/derivatives/{symbol}/curve")
async def term_structure(symbol: str) -> dict:
    # Sequential requests reuse the adapters' expiry caches and circuit breakers.
    points = {}
    for tenor in TENORS:
        result = await derivatives(symbol, tenor)
        if result["spot_status"] != "VERIFIED":
            return {"status": result["spot_status"], "points": []}
        if result["atm_iv_observed"] and result["chain_source"] != "modeled_fixture":
            points[result["expiry"]] = {k: result[k] for k in (
                "expiry", "days_to_expiry", "atm_iv_pct", "skew_25d_pct", "risk_free_rate", "rate_source",
            )}
            points[result["expiry"]]["tenor"] = tenor
    return {"status": "OBSERVED" if len(points) >= 2 else "INSUFFICIENT_DATA",
            "points": [points[key] for key in sorted(points)]}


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

    realized = _realized_volatility(symbol)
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

    status = quote_status(q).value if q else "DEGRADED"
    chain_status = "OBSERVED" if live_chain else "SYNTHETIC_FIXTURE"
    if q and live_chain and chain_source == "nse_live":
        try:
            chain_day = datetime.strptime(live_chain["exchange_timestamp"], "%d-%b-%Y %H:%M:%S").date()
            if chain_day != q.provenance.published_at_utc.date():
                chain_status = "STALE"
        except (KeyError, TypeError, ValueError):
            chain_status = "DEGRADED"
    observed_iv = live_chain.get("atm_iv_pct") if live_chain else None
    if chain_status != "OBSERVED":
        observed_iv = None
    if status != "VERIFIED":
        realized = None
    dte = live_chain["days_to_expiry"] if live_chain else days_to_expiry
    rate, rate_source = (treasury_rate(hub.official_telemetry.get("fred", []), dte, datetime.now(ET).date())
                         if market == "US" else (None, "Estimated"))
    dividend = next((r.get("dividend_yield_pct") for r in hub.screener_rows if r["symbol"] == symbol), None)
    if dividend is not None and not 0 <= dividend <= 100:
        dividend = None
    summary = build_options_summary(
        risk_free_rate=rate,
        dividend_yield=(dividend or 0) / 100,
        realized_vol_pct=realized if observed_iv is not None else None,
        symbol=symbol,
        market=market,
        spot_price=spot,
        base_iv=base_iv,
        days_to_expiry=dte,
        oi_rows=live_chain["oi_rows"] if live_chain else None,
        freshness_label=fresh,
        spot_change_pct=q.change_pct if q else 0.0,
        rvol=q.rvol if q else 1.0,
        expiry_date=live_chain["expiry_date"] if live_chain else None,
        chain_vol_oi_ratio=live_chain["vol_oi_ratio"] if live_chain else None,
        atm_iv_override_pct=live_chain["atm_iv_pct"] if live_chain else None,
        real_oi_change_pct=live_chain.get("oi_change_pct") if live_chain else None,
    )
    rank = None
    if (q and status == "VERIFIED" and live_chain and observed_iv is not None
            and summary.skew_25d_pct is not None):
        session = q.provenance.published_at_utc.date()
        rank = await asyncio.to_thread(skew_rank, symbol, session, summary.expiry, dte, summary.skew_25d_pct)
    modeled_prices = not live_chain or any(
        not row.get("call_last") or not row.get("put_last") for row in live_chain["oi_rows"]
    )
    return {
        **summary.model_dump(mode="json"),
        "days_to_expiry": dte,
        "rate_source": rate_source,
        "dividend_yield_pct": dividend,
        "skew_rank": rank,
        "chain_status": chain_status,
        "modeled_prices": modeled_prices,
        "spot_status": status,
        "realized_vol_63d_pct": realized,
        "atm_iv_observed": observed_iv is not None,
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


@app.get("/api/master-analysis/{symbol}")
async def master_analysis(symbol: str, mode: Literal["swing", "intraday"] = Query("swing")) -> dict:
    try:
        return await build_master_analysis(hub, symbol, mode=mode)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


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
    benchmarks = {
        market: hub.ohlcv_map[symbol]["Close"].dropna()
        for market, symbol in (("US", "SPY"), ("IN", "^NSEI"))
        if symbol in hub.ohlcv_map and symbol in hub.quote_map and quote_status(hub.quote_map[symbol]) == "VERIFIED"
    }
    return {
        **get_calibration_report(benchmarks).model_dump(mode="json"),
        "offline_challenger_21d": hub.official_telemetry.get("offline_challenger_21d"),
    }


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
    _enforce_cooldown("alerts_test", 10.0)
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
    if not _check_host_allowed(websocket.headers.get("host")) or (origin and origin not in settings.cors_origin_list):
        await websocket.close(code=1008)
        return
    if not _check_api_token(websocket.headers.get("x-bloomlite-token") or websocket.query_params.get("token")):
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
