"""Central BloomLite Runtime Hub orchestrating ingestion, verification, shocks, sectors, IPOs, signals & WS push."""

from __future__ import annotations

import asyncio
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect
from sqlalchemy.exc import IntegrityError

from app.adapters.earnings_adapter import fetch_earnings_batch
from app.adapters.edgar_xbrl import fetch_edgar_xbrl_batch
from app.adapters.india_feeds import (
    fetch_nse_delivery_map,
    fetch_nse_fii_dii,
    fetch_nse_live_ipos,
    fetch_sebi_rss_notices,
)
from app.adapters.live_feeds import (
    classify_event_tags,
    fetch_gdelt_middle_east_pulse,
    fetch_market_quotes,
    fetch_rss_and_sec_items,
    headline_cluster_tokens,
    headlines_corroborate,
)
from app.adapters.official_apis import fetch_all_official_telemetry
from app.adapters.option_chains import get_cached_option_chain
from app.adapters.realtime_ws import tick_hub
from app.alerts.dispatcher import get_recent_alert_logs, send_discord_alert, send_email_alert
from app.alerts.kill_alerts import (
    compute_brent_vs_20d_pct,
    evaluate_kill_criteria_alerts,
    get_open_directional_stops,
)
from app.core.bus import bus
from app.core.config import get_settings
from app.core.rate_limit import rate_limits
from app.core.reliability import CircuitRegistry, evaluate_event_status, quote_status
from app.core.security import sha256_hex
from app.core.sessions import get_market_sessions
from app.core.telemetry import telemetry
from app.db.models import RawArtifact, WatchlistRow, get_session
from app.derivatives.options_engine import build_options_summary
from app.impact_engine.empirical_betas import estimate_universe_betas
from app.impact_engine.knowledge_graph import (
    GLOBAL_SECTORS,
    UNIVERSE,
    score_event_impacts,
)
from app.ipo_engine.stress import evaluate_open_ipos
from app.learning_loop.diagnostics import DIAGNOSTIC_FACTORS, compute_factor_diagnostics
from app.learning_loop.engine import (
    CalibrationState,
    calibration_state,
    evaluate_due_predictions,
    get_calibration_report,
    get_ledger_counts_fast,
    get_or_init_source_trust,
    log_signal_to_ledger,
    update_source_trust,
    verify_ledger_chain_integrity,
)
from app.learning_loop.train_recursive import artifact_path, load_verified_challenger_artifact
from app.schemas.truth import (
    BellwetherShock,
    DataStatus,
    FreshnessLabel,
    ImpactBand,
    MarketQuote,
    OpenIPOAssessment,
    ProvenanceEnvelope,
    RegimeCode,
    SectorPulse,
    SourceTier,
    TradeSignal,
    VerifiedEvent,
    VerifiedSummary,
)
from app.screener.bulk_scanner import get_latest_scan_snapshot
from app.screener.engine import attach_signals, build_screener_rows
from app.screener.fundamentals import fetch_fundamentals_batch
from app.screener.universe_loader import get_scanner_universe
from app.shock_engine.detector import detect_bellwether_shocks
from app.signal_engine.alpha_combiner import AlphaProfile, compute_universe_alphas
from app.signal_engine.recommender import generate_trade_signal
from app.signal_engine.regime_hmm import RegimePosteriors, compute_regime_posteriors
from app.truth_engine.llm_router import build_deterministic_summary, summarize_with_gemini_guarded


async def _gather_feeds(*feeds):
    """Cancel sibling requests on failure and propagate the original provider error."""
    tasks = [asyncio.create_task(feed) for feed in feeds]
    try:
        return await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


class BloomLiteHub:
    def __init__(self) -> None:
        self.circuits = CircuitRegistry()
        self.quotes: list[MarketQuote] = []
        self.quote_map: dict[str, MarketQuote] = {}
        self.series_map: dict[str, list[float]] = {}
        self.ohlcv_map: dict[str, Any] = {}
        self.fundamentals_map: dict[str, dict[str, Any]] = {}
        self.edgar_xbrl_map: dict[str, dict[str, Any]] = {}
        self.earnings_map: dict[str, dict[str, Any]] = {}
        self.nse_delivery_map: dict[str, dict[str, Any]] = {}
        self.nse_fii_dii: dict[str, Any] = {"available": False, "flow_regime": "UNKNOWN"}
        self.empirical_betas: dict[str, dict[str, Any]] = {}
        self.alpha_profiles: dict[str, AlphaProfile] = {}
        self.regime_posteriors: RegimePosteriors = compute_regime_posteriors()
        self._regime_prior: dict[RegimeCode, float] | None = None
        self.challenger_21d: dict[str, Any] | None = None
        self._factor_baseline_dists: dict[str, list[float]] = {}
        self.factor_diagnostics: dict[str, Any] = {}
        self._cached_chain_ok: bool | None = None
        self._cached_chain_checked_at: float = -float("inf")
        self.screener_rows: list[dict[str, Any]] = []
        self.official_telemetry: dict[str, Any] = {"fred": [], "eia": [], "firms": {"enabled": False, "total_detections": 0, "high_frp_count": 0, "zones": {}, "hotspots": []}}
        self.events: list[VerifiedEvent] = []
        self.event_comparisons: dict[str, list[ImpactBand]] = {}
        self.shocks: list[BellwetherShock] = []
        self.sectors: list[SectorPulse] = []
        self.ipos: list[OpenIPOAssessment] = []
        self.india_ipos: list[dict[str, Any]] = []
        self.sebi_notices: list[dict[str, Any]] = []
        self.signals: list[TradeSignal] = []
        self.regime: RegimeCode = "ELEVATED"
        self.middle_east_risk_score: float = 58.0
        self.last_refresh_utc: datetime | None = None
        self.ws_clients: set[WebSocket] = set()
        self._summary_cache: dict[str, VerifiedSummary] = {}
        self._lock = asyncio.Lock()
        self.last_refresh_failed = False
        self._shock_times: dict[str, float] = {}

    async def broadcast(self, msg_type: str, payload: dict) -> None:
        data = {"type": msg_type, "timestamp_utc": datetime.now(UTC).isoformat(), "data": payload}
        await bus.publish("live", msg_type, payload)

        async def send(ws: WebSocket) -> None:
            try:
                await asyncio.wait_for(ws.send_json(data), timeout=3)
            except (OSError, RuntimeError, WebSocketDisconnect):
                self.ws_clients.discard(ws)

        await asyncio.gather(*(send(ws) for ws in list(self.ws_clients)))

    def _vault_raw_artifact(
        self,
        *,
        raw_sha256: str,
        source_id: str,
        source_tier: SourceTier,
        source_url: str,
        published_at_utc: datetime,
        raw_text: str,
    ) -> None:
        if sha256_hex(raw_text) != raw_sha256:
            raise ValueError("Raw artifact digest mismatch")
        try:
            with get_session() as db:
                if db.query(RawArtifact).filter_by(raw_sha256=raw_sha256).first() is None:
                    db.add(
                        RawArtifact(
                            raw_sha256=raw_sha256,
                            source_id=source_id,
                            source_tier=source_tier.value,
                            source_url=source_url,
                            published_at_utc=published_at_utc,
                            raw_text=raw_text,
                        )
                    )
                    db.commit()
        except IntegrityError:
            with get_session() as db:
                if not db.query(RawArtifact).filter_by(raw_sha256=raw_sha256).first():
                    raise

    def _compute_regime(self) -> tuple[RegimeCode, float]:
        us_vix = self.quote_map.get("^VIX")
        in_vix = self.quote_map.get("^INDIAVIX")
        v_us = us_vix.price if us_vix and quote_status(us_vix) == DataStatus.VERIFIED else 17.0
        v_in = in_vix.price if in_vix and quote_status(in_vix) == DataStatus.VERIFIED else 14.5
        me_events = [e for e in self.events if e.provenance.status == DataStatus.VERIFIED and (
            "Middle East" in e.region or any(cp in ("STRAIT_OF_HORMUZ", "RED_SEA_BAB_EL_MANDEB", "SUEZ_CANAL") for cp in e.chokepoints)
        )]
        me_score = min(98.0, max(20.0, 38.0 + len(me_events) * 7.5 + max(0.0, v_us - 16.0) * 1.4))
        post = compute_regime_posteriors(
            vix_us=v_us,
            vix_in=v_in,
            me_risk_score=me_score,
            prev_probs=self._regime_prior,
        )
        self.regime_posteriors = post
        self.official_telemetry["regime_posteriors"] = {
            **post.to_dict(),
            "status": "VERIFIED" if all(
                q and quote_status(q) == DataStatus.VERIFIED for q in (us_vix, in_vix)
            ) else "DEGRADED",
        }
        return post.dominant, round(me_score, 1)

    def _build_sector_pulses(self) -> list[SectorPulse]:
        pulses: list[SectorPulse] = []
        for market in ("IN", "US"):
            for sec in GLOBAL_SECTORS:
                members = [q for q in self.quotes if q.market == market and q.sector == sec.sector_id and not q.symbol.startswith("^") and quote_status(q) == DataStatus.VERIFIED]
                if not members:
                    continue
                avg_chg = sum(m.change_pct for m in members) / len(members)
                ranked = sorted(members, key=lambda x: x.change_pct, reverse=True)
                mom = round(max(-100.0, min(100.0, avg_chg * 16.0)), 1)
                if mom >= 18:
                    rot = "LEADING"
                elif mom >= 0:
                    rot = "IMPROVING"
                elif mom >= -18:
                    rot = "WEAKENING"
                else:
                    rot = "LAGGING"
                cat_count = sum(1 for e in self.events if sec.sector_id in e.affected_sectors and e.provenance.status == DataStatus.VERIFIED)
                pulses.append(
                    SectorPulse(
                        sector_id=sec.sector_id,
                        sector_name=sec.name,
                        market=market,
                        proxy_symbol=sec.in_proxy if market == "IN" else sec.us_proxy,
                        change_pct=round(avg_chg, 2),
                        momentum_score=mom,
                        rotation_state=rot,
                        top_gainer=f"{ranked[0].symbol} ({ranked[0].change_pct:+.1f}%)",
                        top_loser=f"{ranked[-1].symbol} ({ranked[-1].change_pct:+.1f}%)",
                        active_catalysts=cat_count,
                        geopolitical_sensitivity=sec.geopolitical_sensitivity,
                        oil_beta=sec.oil_beta,
                        rate_beta=sec.rate_beta,
                        freshness_label=members[0].provenance.freshness_label,
                    )
                )
        return pulses

    def _rebuild_signals(self, state: CalibrationState | None = None) -> list[TradeSignal]:
        state = state or CalibrationState()
        vol_map = {r["symbol"]: r.get("ewma_vol_ann_pct") for r in self.screener_rows}
        signals = []
        for quote in self.quotes:
            if quote.symbol.startswith("^") or quote.symbol.endswith(("=F", "=X")):
                continue
            impacts = []
            tiers = []
            blocked = set()
            for event in self.events:
                bands = [band for band in event.impacts if band.symbol == quote.symbol]
                if not bands:
                    continue
                source = event.provenance
                if source.status in (DataStatus.STALE, DataStatus.CONFLICTING, DataStatus.DEGRADED):
                    blocked.add(source.status)
                elif source.freshness_label in (FreshnessLabel.SYNTHETIC_FIXTURE, FreshnessLabel.UNKNOWN):
                    blocked.add(DataStatus.DEGRADED)
                elif source.status == DataStatus.VERIFIED and source.source_tier != SourceTier.T4_UNVERIFIED:
                    impacts.extend(bands)
                    tiers.append(source.source_tier)
                else:
                    blocked.add(DataStatus.CORROBORATING)
            if impacts:
                blocked.discard(DataStatus.CORROBORATING)
            priority = (DataStatus.CONFLICTING, DataStatus.STALE, DataStatus.DEGRADED, DataStatus.CORROBORATING)
            status = next((item for item in priority if item in blocked), DataStatus.VERIFIED)
            opt_summary = None
            if quote.market == "US":
                cached_chain = get_cached_option_chain(quote.symbol, preferred_days=14)
                if cached_chain and cached_chain.get("oi_rows"):
                    try:
                        opt_summary = build_options_summary(
                            symbol=quote.symbol,
                            market=quote.market,
                            spot_price=quote.price,
                            days_to_expiry=int(cached_chain.get("days_to_expiry") or 14),
                            oi_rows=cached_chain["oi_rows"],
                            freshness_label=FreshnessLabel.DELAYED_15M,
                            spot_change_pct=quote.change_pct,
                            realized_vol_pct=vol_map.get(quote.symbol),
                            rvol=quote.rvol,
                            expiry_date=cached_chain.get("expiry_date"),
                            chain_vol_oi_ratio=cached_chain.get("vol_oi_ratio"),
                            atm_iv_override_pct=cached_chain.get("atm_iv_pct"),
                        )
                    except (KeyError, TypeError, ValueError):
                        opt_summary = None
            signals.append(generate_trade_signal(
                quote=quote, impacts=impacts, options=opt_summary, source_tiers=tiers, evidence_status=status, regime=self.regime,
                model_version="champion-v1.1" if state.promoted else "champion-v1.0",
                interval_scale=state.scale if state.promoted else 1.0,
                alpha_profile=self.alpha_profiles.get(quote.symbol),
                ewma_vol_ann_pct=vol_map.get(quote.symbol),
                regime_damp_override=self.regime_posteriors.regime_damp,
                vol_target_pct=self.regime_posteriors.vol_target_pct,
                factor_horizon="21d",
                scale_lo_override=self.challenger_21d.get("selected_scale_lo") if self.challenger_21d else None,
                scale_hi_override=self.challenger_21d.get("selected_scale_hi") if self.challenger_21d else None,
            ))
        signals.sort(key=lambda signal: signal.conviction, reverse=True)
        return signals

    def expire_snapshot(self) -> None:
        """Recheck time limits while serving cached data, including after poll failures."""
        changed = False
        for quote in self.quotes:
            if quote.provenance.status != DataStatus.VERIFIED:
                continue
            status = DataStatus.STALE if self.last_refresh_failed else quote_status(quote)
            if status != DataStatus.VERIFIED:
                quote.provenance.status = status
                changed = True
        now = datetime.now(UTC)
        for event in self.events:
            if event.provenance.status not in (DataStatus.VERIFIED, DataStatus.CORROBORATING):
                continue
            if self.last_refresh_failed or (now - event.provenance.published_at_utc).total_seconds() > 86400:
                event.provenance.status = DataStatus.STALE
                changed = True
        if changed:
            self.shocks = [s for s in self.shocks if self.quote_map[s.symbol].provenance.status == DataStatus.VERIFIED]
            self.regime, self.middle_east_risk_score = self._compute_regime()
            self.sectors = self._build_sector_pulses()
            self.signals = self._rebuild_signals(calibration_state())
            self.ipos = evaluate_open_ipos(
                sector_pulses=self.sectors, vix_regime=self.regime,
                middle_east_risk_score=self.middle_east_risk_score, include_sme=True,
                sec_s1_events=self.events,
                india_ipo_rows=self.india_ipos,
            )
            self.screener_rows = []

    async def refresh_all(self, *, send_alerts: bool = False) -> dict:
        async with self._lock:
            staged = BloomLiteHub()
            staged.circuits = self.circuits
            staged._summary_cache = self._summary_cache.copy()
            staged.regime = self.regime
            # The HMM transition matrix is daily. Repeated syncs must not compound evidence.
            staged._regime_prior = self._regime_prior
            if self.last_refresh_utc and self.last_refresh_utc.date() < datetime.now(UTC).date():
                staged._regime_prior = self.regime_posteriors.probs
            t0 = time.perf_counter()
            try:
                await staged._load_snapshot()
            except Exception:
                telemetry.record_refresh(time.perf_counter() - t0, ok=False)
                self.last_refresh_failed = True
                self.expire_snapshot()
                await self.broadcast("refresh", {"status": "STALE"})
                raise
            self.last_refresh_failed = False
            for name in (
                "quotes", "quote_map", "series_map", "ohlcv_map", "fundamentals_map",
                "edgar_xbrl_map", "earnings_map", "nse_delivery_map", "nse_fii_dii",
                "empirical_betas", "alpha_profiles", "regime_posteriors", "_regime_prior", "challenger_21d", "screener_rows",
                "official_telemetry", "events", "event_comparisons", "shocks", "sectors", "ipos", "india_ipos", "sebi_notices",
                "signals", "regime", "middle_east_risk_score", "last_refresh_utc", "_summary_cache",
            ):
                setattr(self, name, getattr(staged, name))

            if self.screener_rows:
                if not self._factor_baseline_dists:
                    self._factor_baseline_dists = {
                        lbl: [
                            float(r[fld]) for r in self.screener_rows
                            if isinstance(r.get(fld), (int, float)) and not isinstance(r.get(fld), bool)
                        ]
                        for lbl, fld in DIAGNOSTIC_FACTORS
                    }
                self.factor_diagnostics = compute_factor_diagnostics(
                    self.screener_rows,
                    baseline_distributions=self._factor_baseline_dists,
                )
                telemetry.update_factor_psi(
                    {k: float(v["psi"]) for k, v in self.factor_diagnostics.get("psi_drift", {}).items()}
                )

            if send_alerts:
                await self._dispatch_top_alerts()

            elapsed_s = time.perf_counter() - t0
            self._cached_chain_ok = verify_ledger_chain_integrity()
            self._cached_chain_checked_at = time.monotonic()
            telemetry.record_refresh(elapsed_s, ok=True)
            elapsed_ms = int(elapsed_s * 1000)
            await self.broadcast(
                "refresh",
                {
                    "regime": self.regime,
                    "middle_east_risk_score": self.middle_east_risk_score,
                    "events_count": len(self.events),
                    "shocks_count": len(self.shocks),
                    "signals_count": len(self.signals),
                    "elapsed_ms": elapsed_ms,
                },
            )
            return {
                "ok": True,
                "elapsed_ms": elapsed_ms,
                "quotes": len(self.quotes),
                "events": len(self.events),
                "shocks": len(self.shocks),
                "signals": len(self.signals),
                "regime": self.regime,
            }

    async def _load_market_data(self) -> None:
        raw_quotes, series_map, ohlcv_map = await fetch_market_quotes(self.circuits)
        cfg = get_settings()
        quotes = [tick_hub.apply_to_quote(q, max_age_seconds=cfg.max_intraday_tick_age_seconds) for q in raw_quotes]
        self.quotes = quotes
        self.quote_map = {q.symbol: q for q in quotes}
        self.series_map = series_map
        self.ohlcv_map = ohlcv_map
        verified = [
            q.symbol for q in quotes if q.provenance.status == DataStatus.VERIFIED and q.sector != "INDEX"
        ]
        self.fundamentals_map, self.earnings_map, self.empirical_betas = await _gather_feeds(
            asyncio.to_thread(fetch_fundamentals_batch, verified),
            asyncio.to_thread(fetch_earnings_batch, verified),
            asyncio.to_thread(estimate_universe_betas, self.ohlcv_map),
        )

    async def _load_snapshot(self) -> None:
        t0 = time.perf_counter()
        # SEC and NSE reports are indexed by symbol and can download alongside prices.
        india = [a.symbol for a in UNIVERSE if a.market == "IN" and a.symbol.endswith(".NS")]
        (
            _, self.nse_fii_dii, rss_items, gdelt_items, official, self.india_ipos, self.sebi_notices,
            filings, self.nse_delivery_map,
        ) = await _gather_feeds(
            self._load_market_data(),
            fetch_nse_fii_dii(self.circuits),
            fetch_rss_and_sec_items(self.circuits, max_per_feed=15),
            fetch_gdelt_middle_east_pulse(self.circuits, max_records=12),
            fetch_all_official_telemetry(self.circuits),
            fetch_nse_live_ipos(self.circuits),
            fetch_sebi_rss_notices(self.circuits, max_items=8),
            fetch_edgar_xbrl_batch([a.symbol for a in UNIVERSE], self.circuits),
            fetch_nse_delivery_map(self.circuits, symbols=india),
        )
        self.edgar_xbrl_map = {
            q.symbol: filings[q.symbol] for q in self.quotes
            if q.symbol in filings and q.provenance.status == DataStatus.VERIFIED
        }
        official["nse_fii_dii"] = self.nse_fii_dii
        chal_21d_path = artifact_path(21)
        self.challenger_21d = load_verified_challenger_artifact(chal_21d_path, expected_horizon=21)
        official["offline_challenger_21d"] = (
            {
                "status": self.challenger_21d["status"],
                "horizon_days": self.challenger_21d["horizon_days"],
                "scale_lo": self.challenger_21d["selected_scale_lo"],
                "scale_hi": self.challenger_21d["selected_scale_hi"],
                "cpcv_mean_ic": self.challenger_21d["cpcv_mean_ic"],
                "artifact_sha256_short": self.challenger_21d["artifact_sha256"][:12],
            }
            if self.challenger_21d
            else None
        )
        self.official_telemetry = official
        sebi_items: list[dict[str, Any]] = []
        for sn in self.sebi_notices[:4]:
            from email.utils import parsedate_to_datetime
            try:
                pub_dt = parsedate_to_datetime(sn["published_raw"]).astimezone(UTC) if sn.get("published_raw") else None
            except (TypeError, ValueError):
                pub_dt = None
            raw_txt = f"{sn['title']}. Official SEBI regulatory notice."
            sebi_items.append({
                "source_id": "sebi_rss",
                "source_name": "SEBI Official Notices (India)",
                "source_tier": SourceTier.T1_REGULATORY,
                "region": "India",
                "category": "IPO" if sn.get("is_ipo_filing") else "REGULATORY",
                "title": sn["title"],
                "raw_text": raw_txt,
                "raw_sha256": sha256_hex(raw_txt),
                "source_url": sn["url"],
                "domain": "sebi.gov.in",
                "published_at_utc": pub_dt,
            })
        raw_items = rss_items + gdelt_items + sebi_items

        # Conservative cross-publisher clustering: independent domains sharing story tokens within +-12h
        now = datetime.now(UTC)
        eligible_items: list[tuple[dict, set[str], datetime]] = []
        for item in raw_items:
            published = item["published_at_utc"]
            if published is None or not 0 <= (now - published).total_seconds() <= 86400:
                continue
            if item["source_tier"] != SourceTier.T4_UNVERIFIED and not item.get("has_contradiction"):
                cluster_txt = f"{item['title']} {item['raw_text'][:220]}"
                eligible_items.append((item, headline_cluster_tokens(cluster_txt), published))

        def _corroborating_domains(item: dict) -> set[str]:
            cluster_txt = f"{item['title']} {item['raw_text'][:220]}"
            toks = headline_cluster_tokens(cluster_txt)
            pub = item["published_at_utc"] or now
            domains = {item["domain"]} if item["source_tier"] != SourceTier.T4_UNVERIFIED else set()
            for other, other_toks, other_pub in eligible_items:
                if other["domain"] == item["domain"]:
                    continue
                if abs((pub - other_pub).total_seconds()) > 12 * 3600:
                    continue
                if other["title"].casefold().strip() == item["title"].casefold().strip() or headlines_corroborate(toks, other_toks):
                    domains.add(other["domain"])
            return domains

        # Dedupe by raw hash
        seen_hashes: set[str] = set()
        built_events: list[VerifiedEvent] = []
        event_trust = {}
        gemini_budget = 4  # Protects free-tier Gemini RPM limits per refresh cycle
        def reserve_call() -> bool:
            nonlocal gemini_budget
            if not gemini_budget:
                return False
            gemini_budget -= 1
            return True

        for item in raw_items:
            h = item["raw_sha256"]
            if h in seen_hashes:
                continue
            seen_hashes.add(h)
            cps, tags, secs, mag, lat, lon = classify_event_tags(item["raw_text"])
            cluster_domains = _corroborating_domains(item)
            promoted_tier, ev_status = evaluate_event_status(
                [item["source_tier"]], len(cluster_domains), has_contradiction=item.get("has_contradiction", False)
            )
            published = item["published_at_utc"]
            if published is None or published > now:
                ev_status = DataStatus.DEGRADED
            elif (now - published).total_seconds() > 86400:
                ev_status = DataStatus.STALE
            self._vault_raw_artifact(
                raw_sha256=h,
                source_id=item["source_id"],
                source_tier=item["source_tier"],
                source_url=item["source_url"],
                published_at_utc=published or now,
                raw_text=item["raw_text"],
            )
            # IMPORTANT: Only update Beta-Binomial trust on VERIFIED confirmations or TRUE contradictions!
            # Never punish uncorroborated single-source stories as retracted lies.
            if ev_status == DataStatus.VERIFIED:
                trust_row = update_source_trust(item["source_id"], item["source_tier"], confirmed=True, artifact_hash=h)
            elif ev_status == DataStatus.CONFLICTING:
                trust_row = update_source_trust(item["source_id"], item["source_tier"], confirmed=False, artifact_hash=h)
            else:
                trust_row = get_or_init_source_trust(item["source_id"], item["source_tier"])

            ev_id = f"evt-{h[:10]}"
            event_trust[ev_id] = trust_row.posterior_trust
            sev = "CRITICAL" if mag >= 0.80 else ("HIGH" if mag >= 0.62 else ("MEDIUM" if mag >= 0.42 else "LOW"))

            if ev_status == DataStatus.VERIFIED and h in self._summary_cache:
                summ = self._summary_cache[h]
            elif ev_status == DataStatus.VERIFIED and sev in ("CRITICAL", "HIGH") and gemini_budget > 0:
                summ = await asyncio.to_thread(
                    summarize_with_gemini_guarded,
                    reserve_call=reserve_call,
                    title=item["title"],
                    raw_text=item["raw_text"],
                    raw_sha256=h,
                    source_name=item["source_name"],
                    category=item["category"],
                    region=item["region"],
                    affected_sectors=secs,
                )
                self._summary_cache[h] = summ
            else:
                summ = build_deterministic_summary(
                    title=item["title"],
                    raw_text=item["raw_text"],
                    raw_sha256=h,
                    source_name=item["source_name"],
                    category=item["category"],
                    region=item["region"],
                    affected_sectors=secs,
                )

            built_events.append(
                VerifiedEvent(
                    event_id=ev_id,
                    category=item["category"],
                    region=item["region"],
                    severity=sev,
                    affected_sectors=secs,
                    affected_symbols=[],
                    chokepoints=cps,
                    shock_tags=tags,
                    shock_magnitude=mag,
                    summary=summ,
                    provenance=ProvenanceEnvelope(
                        source_id=item["source_id"],
                        source_name=item["source_name"],
                        source_tier=promoted_tier,
                        source_url=item["source_url"],
                        raw_sha256=h,
                        published_at_utc=published or now,
                        fetched_at_utc=datetime.now(UTC),
                        freshness_label=FreshnessLabel.DELAYED_15M if published else FreshnessLabel.UNKNOWN,
                        status=ev_status,
                        corroborating_sources=sorted(cluster_domains)[:5],
                    ),
                    lat=lat,
                    lon=lon,
                    raw_excerpt=item["raw_text"][:400],
                    latency_ms=int((time.perf_counter() - t0) * 1000),
                )
            )

        self._summary_cache = {k: v for k, v in self._summary_cache.items() if k in seen_hashes}

        built_events.sort(
            key=lambda e: ({"CRITICAL": 3, "HIGH": 2, "MEDIUM": 1, "LOW": 0}[e.severity], e.shock_magnitude),
            reverse=True,
        )
        self.events = built_events
        self.regime, self.middle_east_risk_score = self._compute_regime()
        for event in self.events:
            bands = score_event_impacts(
                event_id=event.event_id, chokepoints=event.chokepoints, shock_tags=event.shock_tags,
                shock_magnitude=event.shock_magnitude, affected_sectors=event.affected_sectors,
                affected_symbols=[], regime=self.regime, source_trust=event_trust[event.event_id],
                max_results=len(UNIVERSE),
                empirical_betas=self.empirical_betas,
            )
            # Comparisons cover all mapped names. Keep the original signal candidate limit.
            self.event_comparisons[event.event_id] = bands
            event.impacts = bands[:12]
            event.affected_symbols = [band.symbol for band in event.impacts[:6]]
        self.sectors = self._build_sector_pulses()
        self.shocks = await asyncio.to_thread(
            detect_bellwether_shocks,
            self.quotes,
            intraday_series_map=self.series_map,
            render_charts=True,
            empirical_ripple_map=self.empirical_betas,
        )
        self.ipos = evaluate_open_ipos(
            sector_pulses=self.sectors,
            vix_regime=self.regime,
            middle_east_risk_score=self.middle_east_risk_score,
            include_sme=True,
            sec_s1_events=self.events,
            india_ipo_rows=self.india_ipos,
        )
        # Two-pass synthesis: build observed screener features -> compute orthogonalized alphas -> emit final signals
        await asyncio.to_thread(self.rebuild_screener_cache)
        verified_rows = [row for row in self.screener_rows if row["quote_status"] == DataStatus.VERIFIED]
        self.alpha_profiles = await asyncio.to_thread(
            compute_universe_alphas,
            verified_rows,
            eff_ic_override=(self.challenger_21d or {}).get("selected_eff_ic"),
        )
        state = calibration_state()
        self.signals = self._rebuild_signals(state)
        attach_signals(self.screener_rows, self.signals)
        verified = [q for q in self.quotes if quote_status(q) == DataStatus.VERIFIED]
        verified_symbols = {q.symbol for q in verified}
        bench_series = {}
        for mkt_key, bsym in (("US", "SPY"), ("IN", "^NSEI")):
            df_b = self.ohlcv_map.get(bsym)
            if bsym in verified_symbols and df_b is not None and not df_b.empty and "Close" in df_b:
                bench_series[mkt_key] = df_b["Close"].dropna()
        beta_map = {
            sym: float(b["market_beta_emp"])
            for sym, b in self.empirical_betas.items()
            if isinstance(b, dict) and isinstance(b.get("market_beta_emp"), (int, float))
        }
        for signal in self.signals:
            log_signal_to_ledger(
                signal, shadow_scale=None if state.promoted else state.scale,
                entry_beta=beta_map.get(signal.symbol, 1.0), session_clock=True,
            )
        evaluate_due_predictions(
            {q.symbol: q.price for q in verified},
            observed_at={q.symbol: q.provenance.published_at_utc for q in verified},
            benchmark_series=bench_series,
            price_series={s: f["Close"].dropna() for s, f in self.ohlcv_map.items()
                          if s in verified_symbols and "Close" in f},
            betas=beta_map,
        )
        self.last_refresh_utc = datetime.now(UTC)

    async def _dispatch_top_alerts(self) -> None:
        cfg = get_settings()
        for shock in self.shocks:
            key = f"shock:{shock.symbol}:{shock.direction}"
            now = time.monotonic()
            if now - self._shock_times.get(key, -float("inf")) >= cfg.alert_cooldown_seconds:
                await self.broadcast("shock", shock.model_dump(mode="json"))
                self._shock_times[key] = now
            chart_path = Path(cfg.charts_dir) / Path(shock.chart_url).name if shock.chart_url else None
            await send_discord_alert(
                dedupe_key=key,
                title=f"{shock.direction} SHOCK: {shock.symbol} ({shock.change_pct:+.2f}%)",
                description=shock.eli10_explanation,
                severity=shock.severity,
                fields=[
                    {"name": "Price", "value": f"{shock.price:,.2f} (Prev {shock.prev_close:,.2f})", "inline": True},
                    {"name": "RVOL / Z", "value": f"{shock.rvol:.1f}x / {shock.z_score:+.1f}σ", "inline": True},
                    {"name": "Domino Watch", "value": ", ".join(d["symbol"] for d in shock.domino_impacts[:4]) or "—", "inline": False},
                ],
                chart_path=chart_path,
                is_shock=True,
            )
            if shock.severity == "CRITICAL":
                await asyncio.to_thread(
                    send_email_alert,
                    dedupe_key=key,
                    subject=f"{shock.direction} SHOCK: {shock.symbol} {shock.change_pct:+.2f}%",
                    body_text=f"{shock.eli10_explanation}\n\nTrigger: {shock.trigger_reason}",
                    severity=shock.severity,
                    chart_path=chart_path,
                )

        for signal in self.signals:
            if signal.conviction >= 75 and signal.action.value.startswith("STRONG_"):
                await asyncio.to_thread(
                    send_email_alert,
                    dedupe_key=f"signal:{signal.symbol}:{signal.action.value}",
                    subject=f"{signal.symbol} · {signal.action.value} · {signal.conviction}%",
                    body_text="\n".join([signal.freshness_label.value, *signal.key_drivers, *signal.key_risks]),
                    severity="HIGH",
                )

        # Kill-criteria exit triggers (ledger stop breaches, <=14d earnings blackout, Brent 20D shock)
        oil_beta_map = {
            r["symbol"]: float(r["oil_beta"])
            for r in self.screener_rows
            if r.get("symbol") and isinstance(r.get("oil_beta"), (int, float))
        }
        open_stops = await asyncio.to_thread(get_open_directional_stops)
        kill_alerts = evaluate_kill_criteria_alerts(
            quotes=self.quotes,
            signals=self.signals,
            earnings_map=self.earnings_map,
            open_stops=open_stops,
            oil_beta_map=oil_beta_map,
            brent_vs_20d_pct=compute_brent_vs_20d_pct(self.series_map),
        )
        for alert in kill_alerts:
            now = time.monotonic()
            if now - self._shock_times.get(alert.dedupe_key, -float("inf")) >= cfg.alert_cooldown_seconds:
                telemetry.record_kill_alert(alert.kind)
                await self.broadcast(
                    "kill_alert",
                    {
                        "kind": alert.kind,
                        "symbol": alert.symbol,
                        "severity": alert.severity,
                        "title": alert.title,
                        "description": alert.description,
                        "fields": alert.fields,
                    },
                )
                self._shock_times[alert.dedupe_key] = now
            await send_discord_alert(
                dedupe_key=alert.dedupe_key,
                title=alert.title,
                description=alert.description,
                severity=alert.severity,
                fields=alert.fields,
                is_shock=alert.severity == "CRITICAL",
            )
            if alert.severity == "CRITICAL":
                await asyncio.to_thread(
                    send_email_alert,
                    dedupe_key=alert.dedupe_key,
                    subject=alert.title,
                    body_text=alert.description,
                    severity=alert.severity,
                )

    async def simulate_scenario(self, scenario_key: str) -> dict:
        """
        Return a labeled stress projection isolated from the live event stream and ledger.
        """
        scenarios = {
            "HORMUZ_CRISIS": {
                "title": "SIMULATED STRESS TEST: Strait of Hormuz shipping disruption spikes Brent crude",
                "raw_text": (
                    "Scenario Drill: A temporary Strait of Hormuz disruption restricts 21% of global seaborne oil "
                    "transit, spiking tanker insurance, Brent crude oil prices, gold safe-haven flows, and defense "
                    "restocking demand while pressuring aviation fuel and paint chemical margins."
                ),
                "region": "Middle East",
                "category": "GEOPOLITICS",
                "mag": 0.90,
                "numbers": [21],
            },
            "TAIWAN_SEMI_SHOCK": {
                "title": "SIMULATED STRESS TEST: Taiwan Strait semiconductor export halt impacts AI supply chain",
                "raw_text": (
                    "Scenario Drill: Escalation in the Taiwan Strait threatens TSMC wafer shipments and leading-edge "
                    "semiconductor export equipment, lifting global VIX fear, defense spend, and gold hedges while "
                    "pressuring AI chips, tech multiples, and EV auto electronics."
                ),
                "region": "East Asia",
                "category": "GEOPOLITICS",
                "mag": 0.88,
                "numbers": [],
            },
            "RED_SEA_FREIGHT": {
                "title": "SIMULATED STRESS TEST: Red Sea / Bab el-Mandeb rerouting doubles container transit costs",
                "raw_text": (
                    "Scenario Drill: Continued vessel attacks in the Red Sea force tankers and container freight "
                    "around the Cape of Good Hope, elevating oil, shipping insurance, and inflation expectations."
                ),
                "region": "Middle East",
                "category": "COMMODITY",
                "mag": 0.74,
                "numbers": [],
            },
            "FED_HAWKISH_SURPRISE": {
                "title": "SIMULATED STRESS TEST: Federal Reserve signals higher-for-longer interest rate path",
                "raw_text": (
                    "Scenario Drill: Surprise hawkish Federal Reserve inflation commentary pushes US rate expectations "
                    "higher, strengthening USD-INR pressure while testing tech, semiconductor, and gold valuations."
                ),
                "region": "United States",
                "category": "MACRO",
                "mag": 0.76,
                "numbers": [],
            },
        }
        sc = scenarios[scenario_key.upper()]
        now = datetime.now(UTC)
        h = sha256_hex(sc["raw_text"])
        cps, tags, secs, _, lat, lon = classify_event_tags(sc["raw_text"])
        # Scenario descriptions mention downstream effects, not independent shocks.
        if scenario_key.upper() == "FED_HAWKISH_SURPRISE":
            tags = ["RATE_EXPECTATIONS", "USD_STRENGTH"]
        elif cps:
            tags = []
        ev_id = f"sim-{uuid.uuid4().hex[:8]}"
        summ = build_deterministic_summary(
            title=sc["title"],
            raw_text=sc["raw_text"],
            raw_sha256=h,
            source_name="BloomLite Scenario Simulator",
            category=sc["category"],
            region=sc["region"],
            affected_sectors=secs,
            fact_numbers=sc["numbers"],
        )
        impacts = score_event_impacts(
            event_id=ev_id,
            chokepoints=cps,
            shock_tags=tags,
            shock_magnitude=sc["mag"],
            affected_sectors=secs,
            affected_symbols=[],
            regime="CRISIS" if sc["mag"] >= 0.85 else "ELEVATED",
            horizon="5d",
            source_trust=0.90,
            max_results=len(UNIVERSE),
        )
        ev = VerifiedEvent(
            event_id=ev_id,
            category=sc["category"],
            region=sc["region"],
            severity="CRITICAL" if sc["mag"] >= 0.82 else "HIGH",
            affected_sectors=secs,
            affected_symbols=[b.symbol for b in impacts[:8]],
            chokepoints=cps,
            shock_tags=tags,
            shock_magnitude=sc["mag"],
            summary=summ,
            provenance=ProvenanceEnvelope(
                source_id="scenario_simulator",
                source_name="BloomLite Stress Simulator (Drill)",
                source_tier=SourceTier.T4_UNVERIFIED,
                source_url="https://www.eia.gov",
                raw_sha256=h,
                published_at_utc=now,
                fetched_at_utc=now,
                freshness_label=FreshnessLabel.SYNTHETIC_FIXTURE,
                status=DataStatus.DEGRADED,
            ),
            impacts=impacts,
            lat=lat,
            lon=lon,
            raw_excerpt=sc["raw_text"],
            latency_ms=8,
        )
        await self.broadcast("scenario", {"event_id": ev.event_id, "scenario": scenario_key, "title": sc["title"]})
        return {
            "event": ev.model_dump(mode="json"),
            "top_positive": [b.model_dump(mode="json") for b in impacts if b.direction_bias == "POSITIVE"][:4],
            "top_negative": [b.model_dump(mode="json") for b in impacts if b.direction_bias == "NEGATIVE"][:4],
        }

    def get_watchlist_symbols(self) -> set[str]:
        with get_session() as db:
            return {r.symbol for r in db.query(WatchlistRow).all()}

    def rebuild_screener_cache(self) -> list[dict[str, Any]]:
        self.screener_rows = build_screener_rows(
            quotes=self.quotes,
            ohlcv_map=self.ohlcv_map,
            fundamentals_map=self.fundamentals_map,
            signals=self.signals,
            events=[e for e in self.events if e.provenance.status == DataStatus.VERIFIED],
            shocks_symbols={s.symbol for s in self.shocks},
            regime=self.regime,
            watchlist_symbols=self.get_watchlist_symbols(),
            edgar_xbrl_map=self.edgar_xbrl_map,
            earnings_map=self.earnings_map,
            nse_delivery_map=self.nse_delivery_map,
            empirical_betas_map=self.empirical_betas,
        )
        return self.screener_rows

    def get_screener_rows(self) -> list[dict[str, Any]]:
        if not self.screener_rows and self.quotes:
            return self.rebuild_screener_cache()
        wl = self.get_watchlist_symbols()
        return [{**row, "in_watchlist": row["symbol"] in wl} for row in self.screener_rows]

    def get_health_deep(self) -> dict:
        cfg = get_settings()
        cal = get_calibration_report()
        return {
            "status": "STALE" if self.last_refresh_failed else "ok",
            "sessions": get_market_sessions(),
            "regime": self.regime,
            "middle_east_risk_score": self.middle_east_risk_score,
            "last_refresh_utc": self.last_refresh_utc.isoformat() if self.last_refresh_utc else None,
            "integrations": {
                "gemini_enabled": cfg.has_gemini,
                "gemini_model": cfg.gemini_model,
                "fred_enabled": bool(cfg.fred_api_key.strip()),
                "eia_enabled": bool(cfg.eia_api_key.strip()),
                "nasa_firms_enabled": bool(cfg.nasa_firms_map_key.strip()),
                "discord_enabled": cfg.has_discord,
                "smtp_enabled": cfg.has_smtp,
                "realtime_us_key": bool(cfg.alpaca_api_key or cfg.finnhub_api_key),
                "realtime_india_key": bool(cfg.angel_api_key or cfg.fyers_app_id or cfg.dhan_access_token),
            },
            "ledger_chain_integrity_ok": cal.chain_integrity_ok,
            "realtime_ticks": tick_hub.status_snapshot(cfg),
            "event_bus": bus.status(),
            "circuits": self.circuits.all_snapshots(),
            "recent_alerts": get_recent_alert_logs(10),
        }

    def get_runtime_gauges(self) -> dict[str, Any]:
        """Lightweight bounded gauges for Prometheus /metrics and /api/observability (<10ms)."""
        cfg = get_settings()
        resolved, pending = get_ledger_counts_fast()
        mono = time.monotonic()
        if self._cached_chain_ok is None or (mono - self._cached_chain_checked_at) >= 300.0:
            self._cached_chain_ok = verify_ledger_chain_integrity()
            self._cached_chain_checked_at = mono
        age_s = (
            max(0.0, (datetime.now(UTC) - self.last_refresh_utc).total_seconds())
            if self.last_refresh_utc
            else 0.0
        )
        ticks = tick_hub.status_snapshot(cfg)
        return {
            "snapshot_age_seconds": round(age_s, 1),
            "ws_clients": len(self.ws_clients),
            "quotes_verified": sum(1 for q in self.quotes if q.provenance.status == DataStatus.VERIFIED),
            "quotes_total": len(self.quotes),
            "events_verified": sum(1 for e in self.events if e.provenance.status == DataStatus.VERIFIED),
            "signals_actionable": sum(
                1 for s in self.signals if s.data_status == DataStatus.VERIFIED and s.action.value not in ("INSUFFICIENT_DATA", "NEUTRAL_WATCH")
            ),
            "signals_withheld": sum(1 for s in self.signals if s.action.value == "INSUFFICIENT_DATA"),
            "chain_integrity_ok": bool(self._cached_chain_ok),
            "ledger_resolved": resolved,
            "ledger_pending": pending,
            "daytrading_gate": ticks.get("daytrading_gate", "EOD_FALLBACK"),
            "circuit_breakers": self.circuits.all_snapshots(),
            **rate_limits.snapshot(),
            "universe_symbols_total": len(get_scanner_universe(cfg.scanner_tier)),
            "scan_queue_depth": get_latest_scan_snapshot(limit=200).get("queue_depth", 0),
        }


hub = BloomLiteHub()
