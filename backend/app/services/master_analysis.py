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
import math
import re
import time
from datetime import UTC, datetime
from typing import Any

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

_SYMBOL_RE = re.compile(r"^[A-Za-z0-9.\-^=]{1,20}$")
_CUSTOM_OHLCV_CACHE: dict[str, tuple[float, pd.DataFrame, dict[str, Any]]] = {}
_CACHE_TTL_S = 300.0


def normalize_symbol(raw: str) -> str:
    sym = raw.strip().upper()
    if not _SYMBOL_RE.fullmatch(sym):
        raise ValueError("Invalid ticker symbol format. Use letters, numbers, '.', '-', '^', or '='.")
    return sym


def _clamp(val: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, val))


def _fetch_custom_ohlcv(symbol: str) -> tuple[pd.DataFrame | None, dict[str, Any]]:
    now = time.monotonic()
    cached = _CUSTOM_OHLCV_CACHE.get(symbol)
    if cached and (now - cached[0]) < _CACHE_TTL_S:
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
    except Exception:  # noqa: BLE001 — optional metadata
        meta = {}
    _CUSTOM_OHLCV_CACHE[symbol] = (now, hist, meta)
    return hist, meta


def _safe_returns(df: pd.DataFrame | None) -> pd.Series | None:
    if df is None or df.empty or "Close" not in df:
        return None
    s = df["Close"].astype(float).dropna()
    if len(s) < 25:
        return None
    return s.pct_change().dropna()


def _score_technicals_pillar(tech: dict[str, Any]) -> tuple[float | None, str]:
    ts = tech.get("tech_score")
    if ts is None:
        return None, "Not enough price history to score trend."
    # tech_score is typically 0..100; blend with RSI sweet spot and Minervini trend template
    score = float(ts)
    minervini = tech.get("minervini_score")
    if isinstance(minervini, (int, float)):
        score = 0.65 * score + 0.35 * (float(minervini) / 8.0 * 100.0)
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
    if isinstance(q_score, (int, float)):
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


async def build_master_analysis(hub: Any, raw_symbol: str) -> dict[str, Any]:
    """Build complete multi-pillar Master Analysis & single Master Conviction for ANY equity ticker."""
    symbol = normalize_symbol(raw_symbol)
    in_core = symbol in hub.quote_map
    asset_meta = ASSET_MAP.get(symbol)
    market = "IN" if (symbol.endswith((".NS", ".BO")) or (asset_meta and asset_meta.market == "IN")) else "US"
    currency = "INR" if market == "IN" else "USD"
    # Phase 1 empirical sweet spot: 15d swing for US, 21d positional for India (covers STT)
    horizon_days = 21 if market == "IN" else 15
    horizon_label = f"{horizon_days}-day swing"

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
        as_of_utc = (
            as_of_idx.to_pydatetime().replace(tzinfo=UTC).isoformat()
            if hasattr(as_of_idx, "to_pydatetime")
            else datetime.now(UTC).isoformat()
        )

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

    info, earn, xbrl, opts = await asyncio.gather(_get_info(), _get_earn(), _get_xbrl(), _get_options())

    if not in_core:
        company_name = str(info.get("longName") or info.get("shortName") or symbol)
        if info.get("sector"):
            sector = str(info["sector"]).upper().replace(" ", "_")

    fund = compute_fundamentals_snapshot(
        symbol,
        info,
        spot_price=spot,
        currency=currency,
        tech_score=int(tech.get("tech_score") or 50),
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
    s_fund, n_fund = _score_fundamentals_pillar(fund, xbrl)
    s_earn, n_earn = _score_earnings_pillar(earn, delivery_pct)
    s_opts, n_opts = _score_options_pillar(opts, spot)
    s_mac, n_mac = _score_macro_geo_pillar(
        regime=hub.regime,
        event_impacts=event_impacts,
        priced_in=priced_in,
        oil_beta=oil_beta,
    )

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
        suggested_pct = round(max(0.5, min(8.0, 0.25 * max(0.0, kelly_raw) * 100.0 * vol_scale)), 2) if kelly_raw > 0 else 0.0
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
        "symbol": symbol,
        "company_name": company_name,
        "market": market,
        "currency": currency,
        "sector": sector,
        "source": source_tag,
        "in_core_universe": in_core,
        "as_of_utc": as_of_utc,
        "freshness_label": freshness,
        "data_status": DataStatus.STALE.value if is_stale else DataStatus.VERIFIED.value,
        "price": spot,
        "prev_close": prev_close,
        "change_pct": change_pct,
        "rvol": rvol,
        "series": closes_list,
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
