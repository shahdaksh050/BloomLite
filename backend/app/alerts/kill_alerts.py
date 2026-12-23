"""Deterministic evaluator for kill-criteria exit & earnings blackout alerts."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import desc, select

from app.db.models import PredictionLedgerRow, PredictionOutcomeRow, get_session
from app.schemas.truth import DataStatus, MarketQuote, TradeSignal

DIRECTIONAL_ACTIONS = {"STRONG_BULLISH", "BULLISH", "STRONG_BEARISH", "BEARISH"}
ACTIVE_SIGNAL_ACTIONS = DIRECTIONAL_ACTIONS | {"HEDGE_VOL"}


@dataclass(frozen=True)
class KillAlert:
    kind: str  # STOP_BREACH | EARNINGS_BLACKOUT | CRUDE_SHOCK
    symbol: str
    severity: str  # CRITICAL | HIGH
    dedupe_key: str
    title: str
    description: str
    fields: list[dict[str, Any]] = field(default_factory=list)


def compute_brent_vs_20d_pct(series_map: dict[str, list[Any]]) -> float | None:
    """Return latest Brent crude (BZ=F) % move vs prior 20-session mean, or None if unavailable."""
    bars = series_map.get("BZ=F") or []
    closes: list[float] = []
    for bar in bars:
        raw = bar.get("c") if isinstance(bar, dict) else bar
        try:
            c = float(raw)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            continue
        if math.isfinite(c) and c > 0:
            closes.append(c)
    if len(closes) < 21:
        return None
    baseline = sum(closes[-21:-1]) / 20.0
    if baseline <= 0:
        return None
    return round(((closes[-1] - baseline) / baseline) * 100.0, 2)


def get_open_directional_stops() -> list[dict[str, Any]]:
    """
    Return the latest unresolved directional SIGNAL ledger entry with an invalidation stop
    per (symbol, horizon). If the newest unresolved signal for that pair turned non-directional
    or reversed, older superseded stops are skipped rather than resurrected.
    """
    with get_session() as db:
        resolved_subq = select(PredictionOutcomeRow.prediction_id)
        rows = db.scalars(
            select(PredictionLedgerRow)
            .where(
                PredictionLedgerRow.kind == "SIGNAL",
                PredictionLedgerRow.prediction_id.notin_(resolved_subq),
            )
            .order_by(desc(PredictionLedgerRow.as_of_utc), desc(PredictionLedgerRow.id))
        ).all()
    seen_keys: set[tuple[str, str]] = set()
    active: list[dict[str, Any]] = []
    for row in rows:
        key = (row.symbol, row.horizon)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        if row.signal_action not in DIRECTIONAL_ACTIONS:
            continue
        try:
            feats = json.loads(row.feature_snapshot_json)
        except (TypeError, ValueError):
            continue
        inv = feats.get("invalidation_price") if isinstance(feats, dict) else None
        if isinstance(inv, (int, float)) and math.isfinite(inv) and inv > 0:
            active.append(
                {
                    "prediction_id": row.prediction_id,
                    "symbol": row.symbol,
                    "signal_action": row.signal_action,
                    "reference_price": float(row.reference_price),
                    "invalidation_price": float(inv),
                    "horizon": row.horizon,
                    "as_of_utc": row.as_of_utc.isoformat(),
                }
            )
    return active


def evaluate_kill_criteria_alerts(
    *,
    quotes: list[MarketQuote],
    signals: list[TradeSignal],
    earnings_map: dict[str, dict[str, Any]],
    open_stops: list[dict[str, Any]] | None = None,
    oil_beta_map: dict[str, float] | None = None,
    brent_vs_20d_pct: float | None = None,
    blackout_days: int = 14,
    crude_threshold_pct: float = 8.0,
    now_utc: datetime | None = None,
) -> list[KillAlert]:
    """
    Pure deterministic kill-criteria & earnings blackout alert evaluator.
    Strictly ignores unverified/stale quotes so bad feeds never trigger false exit alerts.
    """
    now = now_utc or datetime.now(UTC)
    day_iso = now.date().isoformat()
    verified_quotes = {
        q.symbol: q
        for q in quotes
        if q.provenance.status == DataStatus.VERIFIED and q.price > 0 and math.isfinite(q.price)
    }
    sig_by_sym = {s.symbol: s for s in signals if s.data_status == DataStatus.VERIFIED}
    beta_map = oil_beta_map or {}
    alerts: list[KillAlert] = []

    # 1. Open directional ledger stop breaches (CRITICAL)
    for stop in open_stops or []:
        sym = str(stop.get("symbol") or "")
        q = verified_quotes.get(sym)
        if not q:
            continue
        action = str(stop.get("signal_action") or "")
        inv = stop.get("invalidation_price")
        if not isinstance(inv, (int, float)) or not math.isfinite(inv) or inv <= 0:
            continue
        is_bull = action.endswith("BULLISH")
        is_bear = action.endswith("BEARISH")
        breached = (is_bull and q.price <= inv) or (is_bear and q.price >= inv)
        if not breached:
            continue
        pred_id = str(stop.get("prediction_id") or "")
        ref_px = float(stop.get("reference_price") or q.price)
        move_pct = ((q.price - ref_px) / ref_px) * 100.0 if ref_px > 0 else 0.0
        direction = "below" if is_bull else "above"
        alerts.append(
            KillAlert(
                kind="STOP_BREACH",
                symbol=sym,
                severity="CRITICAL",
                dedupe_key=f"kill:stop:{sym}:{pred_id}",
                title=f"STOP BREACH: {sym} ({action})",
                description=(
                    f"{sym} traded at {q.price:,.2f} ({move_pct:+.2f}% vs entry ref {ref_px:,.2f}), "
                    f"breaching invalidation stop {inv:,.2f} ({direction}) for open {stop.get('horizon', '21d')} ledger thesis."
                ),
                fields=[
                    {"name": "Last Price", "value": f"{q.price:,.2f}", "inline": True},
                    {"name": "Stop Level", "value": f"{inv:,.2f}", "inline": True},
                    {"name": "Ledger Action", "value": action, "inline": True},
                ],
            )
        )

    # 2. Earnings blackout window <= 14d on active verified signals (HIGH)
    for sym, sig in sig_by_sym.items():
        if sym not in verified_quotes or sig.action.value not in ACTIVE_SIGNAL_ACTIONS:
            continue
        earn = earnings_map.get(sym) or {}
        d_next = earn.get("days_to_next_earnings")
        nxt_date = earn.get("next_earnings_date")
        if isinstance(d_next, int) and not isinstance(d_next, bool) and 0 <= d_next <= blackout_days and nxt_date:
            alerts.append(
                KillAlert(
                    kind="EARNINGS_BLACKOUT",
                    symbol=sym,
                    severity="HIGH",
                    dedupe_key=f"kill:earnings:{sym}:{nxt_date}",
                    title=f"EARNINGS BLACKOUT ({d_next}d): {sym}",
                    description=(
                        f"Active {sig.action.value} signal ({sig.conviction}%) faces a binary earnings event "
                        f"on {nxt_date} ({d_next}d away). Consider sizing down or re-underwriting post-release."
                    ),
                    fields=[
                        {"name": "Signal", "value": f"{sig.action.value} ({sig.conviction}%)", "inline": True},
                        {"name": "Earnings Date", "value": str(nxt_date), "inline": True},
                        {"name": "Days Left", "value": f"{d_next}d", "inline": True},
                    ],
                )
            )

    # 3. Brent crude 20D shock kill-criterion (HIGH)
    if brent_vs_20d_pct is not None and math.isfinite(brent_vs_20d_pct) and abs(brent_vs_20d_pct) >= crude_threshold_pct:
        for sym, sig in sig_by_sym.items():
            if sym not in verified_quotes or sig.action.value not in DIRECTIONAL_ACTIONS:
                continue
            oil_beta = beta_map.get(sym)
            if oil_beta is None or not math.isfinite(oil_beta):
                continue
            is_bull = sig.action.value.endswith("BULLISH")
            if brent_vs_20d_pct >= crude_threshold_pct and oil_beta <= -0.35 and is_bull:
                alerts.append(
                    KillAlert(
                        kind="CRUDE_SHOCK",
                        symbol=sym,
                        severity="HIGH",
                        dedupe_key=f"kill:crude:{sym}:SPIKE:{day_iso}",
                        title=f"CRUDE KILL TRIGGER: {sym} (Brent {brent_vs_20d_pct:+.1f}%)",
                        description=(
                            f"Brent crude is {brent_vs_20d_pct:+.1f}% vs 20D baseline — margin squeeze risk "
                            f"for {sig.action.value} thesis {sym} (oil beta {oil_beta:+.2f})."
                        ),
                        fields=[
                            {"name": "Brent vs 20D", "value": f"{brent_vs_20d_pct:+.1f}%", "inline": True},
                            {"name": "Oil Beta", "value": f"{oil_beta:+.2f}", "inline": True},
                            {"name": "Signal", "value": sig.action.value, "inline": True},
                        ],
                    )
                )
            elif brent_vs_20d_pct <= -crude_threshold_pct and oil_beta >= 0.45 and is_bull:
                alerts.append(
                    KillAlert(
                        kind="CRUDE_SHOCK",
                        symbol=sym,
                        severity="HIGH",
                        dedupe_key=f"kill:crude:{sym}:DROP:{day_iso}",
                        title=f"CRUDE KILL TRIGGER: {sym} (Brent {brent_vs_20d_pct:+.1f}%)",
                        description=(
                            f"Brent crude dropped {brent_vs_20d_pct:+.1f}% vs 20D baseline — beta drag risk "
                            f"for oil-leveraged {sig.action.value} thesis {sym} (oil beta {oil_beta:+.2f})."
                        ),
                        fields=[
                            {"name": "Brent vs 20D", "value": f"{brent_vs_20d_pct:+.1f}%", "inline": True},
                            {"name": "Oil Beta", "value": f"{oil_beta:+.2f}", "inline": True},
                            {"name": "Signal", "value": sig.action.value, "inline": True},
                        ],
                    )
                )

    return alerts
