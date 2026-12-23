"""Price-First Bellwether Shock Detector & Reverse Domino Ripple Engine."""

from __future__ import annotations

from datetime import UTC, datetime

from app.core.config import get_settings
from app.core.reliability import quote_status
from app.core.security import sha256_hex
from app.impact_engine.knowledge_graph import ASSET_MAP
from app.schemas.truth import BellwetherShock, DataStatus, MarketQuote
from app.shock_engine.chart_snap import render_shock_chart


def compute_zscore(move_pct: float, typical_daily_vol_pct: float = 1.15) -> float:
    if typical_daily_vol_pct <= 0.05:
        return 0.0
    return round(move_pct / typical_daily_vol_pct, 2)


def detect_bellwether_shocks(
    quotes: list[MarketQuote],
    *,
    intraday_series_map: dict[str, list[float]] | None = None,
    render_charts: bool = True,
    empirical_ripple_map: dict[str, dict] | None = None,
) -> list[BellwetherShock]:
    """
    Detect abnormal surges/drops in renowned US, India & Global bellwether stocks
    BEFORE news even hits wire, attach domino ripple stocks & generate a PNG chart.
    """
    cfg = get_settings()
    shocks: list[BellwetherShock] = []

    for q in quotes:
        if not q.is_bellwether or quote_status(q) != DataStatus.VERIFIED:
            continue
        vol_est = 0.85 if q.symbol in ("^NSEI", "^NSEBANK", "SPY", "QQQ") else 1.35
        z = compute_zscore(q.change_pct, vol_est)

        burst = q.change_5m_pct or 0.0
        reasons: list[str] = []
        if abs(burst) >= cfg.shock_pct_5m_threshold:
            reasons.append(f"5m burst {q.change_5m_pct:+.2f}%")
        if abs(q.change_pct) >= cfg.shock_pct_1d_threshold:
            reasons.append(f"Day move {q.change_pct:+.2f}%")
        if q.rvol >= cfg.shock_rvol_threshold:
            reasons.append(f"RVOL {q.rvol:.1f}x")
        if abs(z) >= cfg.shock_zscore_threshold:
            reasons.append(f"Z-score {z:+.1f}σ")

        if not reasons:
            continue

        use_burst = abs(burst) >= cfg.shock_pct_5m_threshold and abs(burst) > abs(q.change_pct)
        move = burst if use_burst else q.change_pct
        if not move:
            continue
        direction = "SURGE" if move > 0 else "DROP"
        severity = (
            "CRITICAL"
            if abs(q.change_pct) >= 4.5 or abs(z) >= 3.8 or q.rvol >= 3.5
            else ("HIGH" if abs(q.change_pct) >= 2.8 or abs(burst) >= 2.0 else "MEDIUM")
        )

        vwap_break = None
        if q.vwap and q.vwap > 0:
            if q.price > q.vwap * 1.004 and direction == "SURGE":
                vwap_break = "BREAK_ABOVE_VWAP"
            elif q.price < q.vwap * 0.996 and direction == "DROP":
                vwap_break = "BREAK_BELOW_VWAP"

        meta = ASSET_MAP.get(q.symbol)
        domino_peers = list(meta.domino_peers) if meta else []
        emp_peer_map = ((empirical_ripple_map or {}).get(q.symbol) or {}).get("peer_ripples") or {}
        domino_impacts = []
        for peer in domino_peers[:5]:
            pmeta = ASSET_MAP.get(peer)
            pname = pmeta.name if pmeta else peer
            if peer in emp_peer_map:
                ripple_beta = float(emp_peer_map[peer])
                est_ripple = round(move * ripple_beta, 2)
                is_inverse = ripple_beta < 0
                beta_source = "EMPIRICAL_SHRUNK_OLS"
            else:
                # Reverse ripple prior: crude surge hurts airlines/paints; peer move echoes positively
                sign = 1.0
                if q.symbol in ("BZ=F", "CL=F") and peer in ("INDIGO.NS", "ASIANPAINT.NS", "DAL", "BPCL.NS") or q.symbol in ("^VIX", "^INDIAVIX") or q.symbol == "INR=X" and peer in ("INDIGO.NS", "BPCL.NS"):
                    sign = -1.0
                est_ripple = round(move * 0.35 * sign, 2)
                is_inverse = sign < 0
                beta_source = "STRUCTURAL_PRIOR"
            domino_impacts.append(
                {
                    "symbol": peer,
                    "name": pname,
                    "market": pmeta.market if pmeta else "GLOBAL",
                    "estimated_ripple_pct": est_ripple,
                    "relation": "INVERSE_COST_SHOCK" if is_inverse else "SECTOR_BELLWETHER_ECHO",
                    "beta_source": beta_source,
                }
            )

        snapshot = f"{q.symbol}|{q.provenance.raw_sha256}|{move}|{q.rvol}|{q.vwap}"
        shock_id = f"shock-{sha256_hex(snapshot)[:24]}"
        chart_url = None
        if render_charts:
            series = (intraday_series_map or {}).get(q.symbol)
            chart_path = render_shock_chart(
                shock_id=shock_id,
                symbol=q.symbol,
                name=q.name,
                currency=q.currency,
                prev_close=q.prev_close,
                current_price=q.price,
                change_pct=move,
                rvol=q.rvol,
                vwap=q.vwap,
                direction=direction,
                prices=series,
            )
            if chart_path:
                chart_url = f"/api/charts/{chart_path.name}"

        verb = "jumped" if direction == "SURGE" else "dropped"
        peer_str = ", ".join(domino_peers[:3]) if domino_peers else "related stocks"
        if q.symbol in ("^VIX", "^INDIAVIX"):
            impact_line = f"Big spikes in the fear/volatility index usually pressure equities such as {peer_str}."
        elif q.symbol in ("BZ=F", "CL=F"):
            impact_line = f"Sharp crude oil moves ripple directly into energy, airline & paint stocks like {peer_str}."
        elif q.symbol == "GC=F":
            impact_line = f"Safe-haven gold moves often echo into {peer_str}."
        elif q.symbol == "INR=X":
            impact_line = f"Currency swings shift margins for IT exporters and fuel importers like {peer_str}."
        elif q.symbol in ("^NSEI", "^NSEBANK", "SPY", "QQQ"):
            impact_line = f"Broad index moves typically pull heavyweight constituents like {peer_str}."
        else:
            impact_line = f"Big moves in {q.sector.lower().replace('_', ' ')} leaders often ripple into {peer_str}."
        eli10 = (
            f"{q.name} ({q.symbol}) {verb} {abs(move):.2f}% "
            f"{'in five minutes' if use_burst else 'versus the previous close'} ({q.provenance.freshness_label.value}) on {q.rvol:.1f}x normal volume! "
            f"{impact_line}"
        )

        shocks.append(
            BellwetherShock(
                shock_id=shock_id,
                symbol=q.symbol,
                company_name=q.name,
                market=q.market,
                sector=q.sector,
                direction=direction,
                severity=severity,
                price=q.price,
                prev_close=q.prev_close,
                change_pct=round(move, 2),
                change_5m_pct=round(burst, 2) if q.change_5m_pct is not None else None,
                rvol=round(q.rvol, 2),
                z_score=z,
                vwap_break=vwap_break,
                trigger_reason=" • ".join(reasons),
                eli10_explanation=eli10,
                domino_impacts=domino_impacts,
                chart_url=chart_url,
                detected_at_utc=datetime.now(UTC),
                freshness_label=q.provenance.freshness_label,
            )
        )

    shocks.sort(key=lambda s: ({"CRITICAL": 3, "HIGH": 2, "MEDIUM": 1, "LOW": 0}[s.severity], abs(s.change_pct)), reverse=True)
    return shocks
