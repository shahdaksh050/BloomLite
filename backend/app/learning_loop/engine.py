"""
Closed-Loop Self-Learning Engine:
- Hash-chained append-only prediction & signal ledger (zero look-ahead)
- Realized abnormal return & signal PnL evaluator
- Bayesian Beta-Binomial source reliability tracker
- Champion-vs-Challenger promotion gate (paired bootstrap p < 0.05 + 80% coverage check)
"""

from __future__ import annotations

import json
import math
from bisect import bisect_right
from dataclasses import dataclass
from datetime import UTC, datetime, time
from typing import Any

import numpy as np
import pandas as pd
from sqlalchemy import desc, func, select

from app.core.sessions import ET, IST
from app.db.models import (
    PredictionLedgerRow,
    PredictionOutcomeRow,
    SourceObservation,
    SourceTrustRecord,
    compute_ledger_row_hash,
    get_session,
    serialize_writes,
)
from app.impact_engine.empirical_betas import estimate_shrunk_beta
from app.learning_loop.quant_validation import compute_deflated_sharpe_ratio, run_asaci_update_sequence
from app.schemas.truth import (
    CalibrationReport,
    DataStatus,
    FreshnessLabel,
    SourceTier,
    SourceTrustRow,
    TradeSignal,
)
from app.signal_engine.recommender import ROUND_TRIP_COST_BPS

GENESIS_HASH = "0" * 64
HORIZON_SECONDS = {"1h": 3600, "1d": 86400, "5d": 5 * 86400, "21d": 21 * 86400, "30d": 30 * 86400}


def _utc(ts: datetime) -> datetime:
    return ts.astimezone(UTC) if ts.tzinfo else ts.replace(tzinfo=UTC)



def pinball_loss(y: float, q: float, tau: float) -> float:
    diff = y - q
    return max(tau * diff, (tau - 1.0) * diff)


def append_prediction(
    *,
    prediction_id: str,
    kind: str,
    symbol: str,
    market: str,
    horizon: str,
    model_version: str,
    reference_price: float,
    p10_pct: float,
    p50_pct: float,
    p90_pct: float,
    signal_action: str = "NEUTRAL_WATCH",
    conviction: int = 50,
    features: dict | None = None,
    as_of_utc: datetime | None = None,
) -> PredictionLedgerRow:
    """Append an immutable, SHA-256 hash-chained prediction/signal record."""
    ts = _utc(as_of_utc or datetime.now(UTC))
    if horizon not in HORIZON_SECONDS or ts > datetime.now(UTC):
        raise ValueError("Invalid prediction time or horizon")
    values = (reference_price, p10_pct, p50_pct, p90_pct)
    if not all(math.isfinite(v) for v in values) or reference_price <= 0 or not p10_pct <= p50_pct <= p90_pct:
        raise ValueError("Invalid prediction price or quantiles")
    reference_price, p10_pct, p50_pct, p90_pct = (float(v) or 0.0 for v in values)
    prob_up = max(0.05, min(0.95, 0.5 + p50_pct / max(abs(p90_pct - p10_pct), 2.5)))
    feat_json = json.dumps(features or {}, sort_keys=True, default=str)

    with get_session() as db:
        serialize_writes(db, PredictionLedgerRow)
        existing = db.scalar(select(PredictionLedgerRow).where(PredictionLedgerRow.prediction_id == prediction_id))
        if existing:
            if (existing.symbol, existing.market, existing.kind, existing.horizon, existing.model_version) != (
                symbol, market, kind, horizon, model_version
            ):
                raise ValueError("Prediction identifier already used for different inputs")
            return existing
        last = db.scalar(select(PredictionLedgerRow).order_by(desc(PredictionLedgerRow.id)).limit(1))
        prev_hash = last.row_hash if last else GENESIS_HASH
        payload = {
            "prediction_id": prediction_id,
            "kind": kind,
            "symbol": symbol,
            "market": market,
            "horizon": horizon,
            "model_version": model_version,
            "as_of_utc": ts.isoformat(),
            "reference_price": round(reference_price, 4),
            "p10_pct": round(p10_pct, 4),
            "p50_pct": round(p50_pct, 4),
            "p90_pct": round(p90_pct, 4),
            "prob_up": round(prob_up, 4),
            "signal_action": signal_action,
            "conviction": conviction,
            "feature_snapshot_json": feat_json,
        }
        row_hash = compute_ledger_row_hash(prev_hash, payload)
        row = PredictionLedgerRow(
            prediction_id=prediction_id,
            kind=kind,
            symbol=symbol,
            market=market,
            horizon=horizon,
            model_version=model_version,
            as_of_utc=ts,
            reference_price=reference_price,
            p10_pct=p10_pct,
            p50_pct=p50_pct,
            p90_pct=p90_pct,
            prob_up=prob_up,
            signal_action=signal_action,
            conviction=conviction,
            feature_snapshot_json=feat_json,
            prev_row_hash=prev_hash,
            row_hash=row_hash,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return row


def log_signal_to_ledger(sig: TradeSignal, *, shadow_scale: float | None = None,
                         entry_beta: float | None = None, session_clock: bool = False) -> None:
    if (sig.action.value == "INSUFFICIENT_DATA" or sig.data_status != DataStatus.VERIFIED
            or sig.freshness_label in (FreshnessLabel.UNKNOWN, FreshnessLabel.SYNTHETIC_FIXTURE)):
        return
    p10, p90 = sig.expected_range_pct
    p50 = sig.median_return_pct if sig.median_return_pct is not None else (p10 + p90) / 2.0
    append_prediction(
        prediction_id=sig.signal_id,
        kind="SIGNAL",
        symbol=sig.symbol,
        market=sig.market,
        horizon=sig.horizon,
        model_version=sig.model_version,
        reference_price=sig.reference_price,
        p10_pct=p10,
        p50_pct=p50,
        p90_pct=p90,
        signal_action=sig.action.value,
        conviction=sig.conviction,
        features={
            "session_clock": session_clock and sig.market in ("US", "IN") and sig.horizon.endswith("d"),
            "entry_beta": entry_beta,
            "roundtrip_bps": sig.cost_round_trip_bps,
            "orthogonalization": "symmetric_lowdin",
            "regime": sig.regime,
            "freshness": sig.freshness_label.value,
            "evidence_events": sig.evidence_event_ids,
            "invalidation_price": sig.invalidation_price,
            "shadow_scale": shadow_scale,
            "shadow_band": [
                round(p50 - (p50 - p10) * shadow_scale, 4),
                round(p50 + (p90 - p50) * shadow_scale, 4),
            ] if shadow_scale is not None else None,
        },
        as_of_utc=sig.created_at_utc,
    )


def get_ledger_counts_fast() -> tuple[int, int]:
    """Return (resolved_count, pending_count) via cheap SQL COUNT(*) without walking the hash chain."""
    with get_session() as db:
        total = int(db.scalar(select(func.count()).select_from(PredictionLedgerRow)) or 0)
        resolved = int(db.scalar(select(func.count()).select_from(PredictionOutcomeRow)) or 0)
    return resolved, max(0, total - resolved)


def verify_ledger_chain_integrity() -> bool:
    """Walk the entire hash chain and verify no row has been tampered with."""
    with get_session() as db:
        rows = list(db.scalars(select(PredictionLedgerRow).order_by(PredictionLedgerRow.id.asc())))
    prev = GENESIS_HASH
    for r in rows:
        if r.prev_row_hash != prev:
            return False
        as_of = r.as_of_utc if r.as_of_utc.tzinfo else r.as_of_utc.replace(tzinfo=UTC)
        # Stored naive/aware normalization check
        candidates = [as_of.isoformat(), r.as_of_utc.isoformat()]
        matched = False
        for ts_str in candidates:
            payload = {
                "prediction_id": r.prediction_id,
                "kind": r.kind,
                "symbol": r.symbol,
                "market": r.market,
                "horizon": r.horizon,
                "model_version": r.model_version,
                "as_of_utc": ts_str,
                "reference_price": round(r.reference_price, 4),
                "p10_pct": round(r.p10_pct, 4),
                "p50_pct": round(r.p50_pct, 4),
                "p90_pct": round(r.p90_pct, 4),
                "prob_up": round(r.prob_up, 4),
                "signal_action": r.signal_action,
                "conviction": r.conviction,
                "feature_snapshot_json": r.feature_snapshot_json,
            }
            if compute_ledger_row_hash(prev, payload) == r.row_hash:
                matched = True
                break
        if not matched:
            return False
        prev = r.row_hash
    return True


def record_outcome(
    *,
    prediction_id: str,
    realized_price: float,
    benchmark_return_pct: float = 0.0,
    beta: float = 1.0,
    observed_at: datetime | None = None,
    session_closes: list[datetime] | None = None,
) -> PredictionOutcomeRow | None:
    """Evaluate a logged prediction once its horizon closes."""
    with get_session() as db:
        serialize_writes(db, PredictionOutcomeRow)
        pred = db.scalar(select(PredictionLedgerRow).where(PredictionLedgerRow.prediction_id == prediction_id))
        if not pred:
            return None
        existing = db.scalar(select(PredictionOutcomeRow).where(PredictionOutcomeRow.prediction_id == prediction_id))
        if existing:
            return existing

        now = datetime.now(UTC)
        observed = _utc(observed_at or now)
        snapshot = json.loads(pred.feature_snapshot_json)
        if (pred.horizon not in HORIZON_SECONDS or observed > now
                or not all(math.isfinite(v) for v in (realized_price, beta, benchmark_return_pct))
                or realized_price <= 0):
            return None
        if snapshot.get("session_clock") or session_closes is not None:
            window = _session_window(pred, session_closes or [])
            if not window or observed != window[1]:
                return None
        elif (observed - _utc(pred.as_of_utc)).total_seconds() < HORIZON_SECONDS[pred.horizon]:
            return None
        ret_pct = (realized_price - pred.reference_price) / max(pred.reference_price, 1e-4) * 100.0
        abnormal = ret_pct - beta * benchmark_return_pct
        inside = pred.p10_pct <= ret_pct <= pred.p90_pct
        actual_up = 1.0 if ret_pct >= 0 else 0.0
        pred_up = 1.0 if pred.p50_pct >= 0 else 0.0
        brier = (pred.prob_up - actual_up) ** 2
        pb = (
            pinball_loss(ret_pct, pred.p10_pct, 0.10)
            + pinball_loss(ret_pct, pred.p50_pct, 0.50)
            + pinball_loss(ret_pct, pred.p90_pct, 0.90)
        ) / 3.0

        # Realized directional PnL for actionable signals
        if pred.signal_action in ("STRONG_BULLISH", "BULLISH"):
            pnl = ret_pct
        elif pred.signal_action in ("STRONG_BEARISH", "BEARISH"):
            pnl = -ret_pct
        else:
            pnl = 0.0
        if pred.signal_action in ("STRONG_BULLISH", "BULLISH", "STRONG_BEARISH", "BEARISH"):
            fee = snapshot.get("roundtrip_bps")
            pnl -= (fee if fee is not None else ROUND_TRIP_COST_BPS.get(pred.market, 15.0)) / 100

        out = PredictionOutcomeRow(
            prediction_id=prediction_id,
            evaluated_at_utc=datetime.now(UTC),
            realized_price=round(realized_price, 4),
            realized_return_pct=round(ret_pct, 4),
            abnormal_return_pct=round(abnormal, 4),
            inside_80_band=inside,
            direction_correct=(actual_up == pred_up),
            brier_error=round(brier, 5),
            pinball_loss=round(pb, 5),
            signal_pnl_pct=round(pnl, 4),
        )
        db.add(out)
        db.commit()
        db.refresh(out)
        return out


def _horizon_bench_return_pct(series: Any, start_dt: datetime, end_dt: datetime) -> float | None:
    """Return % change of benchmark close series between the last bar <= start_dt and <= end_dt."""
    if series is None or getattr(series, "empty", True):
        return None
    try:
        idx = series.index
        s_day = start_dt.date()
        e_day = end_dt.date()
        dates = [d.date() if hasattr(d, "date") else d for d in idx]
        start_vals = [float(series.iloc[i]) for i, d in enumerate(dates) if d <= s_day]
        end_vals = [float(series.iloc[i]) for i, d in enumerate(dates) if d <= e_day]
        if not start_vals or not end_vals or start_vals[-1] <= 0 or not math.isfinite(end_vals[-1]):
            return None
        return ((end_vals[-1] - start_vals[-1]) / start_vals[-1]) * 100.0
    except (AttributeError, IndexError, TypeError, ValueError):
        return None


def _session_window(pred: PredictionLedgerRow, closes: list[datetime]) -> tuple[datetime, datetime] | None:
    """Use actual benchmark sessions, excluding weekends, holidays and still-forming bars."""
    issued = _utc(pred.as_of_utc)
    start = bisect_right(closes, issued) - 1
    if start < 0 or not pred.horizon.endswith("d"):
        return None
    end = start + int(pred.horizon[:-1])
    return (closes[start], closes[end]) if end < len(closes) else None


def _dated_bars(series: Any, market: str, ref: datetime) -> dict[datetime, float]:
    close = time(15, 30, tzinfo=IST) if market == "IN" else time(16, tzinfo=ET)
    bars = {}
    for day, price in series.items():
        stamp = datetime.combine(day, close).astimezone(UTC)
        if stamp <= ref and math.isfinite(price) and price > 0:
            bars[stamp] = float(price)
    return bars


def evaluate_due_predictions(
    live_prices: dict[str, float],
    *,
    now: datetime | None = None,
    observed_at: dict[str, datetime] | None = None,
    benchmark_returns: dict[str, float] | None = None,
    benchmark_series: dict[str, Any] | None = None,
    price_series: dict[str, Any] | None = None,
    betas: dict[str, float] | None = None,
) -> int:
    """Score only verified observations at or after the horizon and available as of now."""
    ref = _utc(now or datetime.now(UTC))
    scored = 0
    with get_session() as db:
        unresolved = select(PredictionLedgerRow).where(
            PredictionLedgerRow.symbol.in_(live_prices.keys()),
            ~PredictionLedgerRow.prediction_id.in_(select(PredictionOutcomeRow.prediction_id)),
        )
        preds = list(db.scalars(unresolved))
    benchmarks = {m: _dated_bars(s, m, ref) for m, s in (benchmark_series or {}).items() if s is not None}
    calendars = {m: sorted(bars) for m, bars in benchmarks.items()}
    histories = {}
    legacy_betas = {}
    for pred in preds:
        stamp = observed_at.get(pred.symbol) if observed_at is not None else ref
        if stamp is None or _utc(stamp) > ref or pred.horizon not in HORIZON_SECONDS:
            continue
        snapshot = json.loads(pred.feature_snapshot_json)
        beta = snapshot.get("entry_beta")
        if beta is None:
            beta = float((betas or {}).get(pred.symbol, 1.0))
        price = live_prices[pred.symbol]
        sessions = None
        bench_ret: float | None = None
        if snapshot.get("session_clock") or (
            benchmark_series is not None and pred.market in ("US", "IN") and pred.horizon.endswith("d")
        ):
            sessions = calendars.get(pred.market, [])
            window = _session_window(pred, sessions)
            if not window or window[1] > _utc(stamp):
                continue
            start, end = window
            if price_series is not None:
                if pred.symbol not in price_series:
                    continue
                if pred.symbol not in histories:
                    histories[pred.symbol] = _dated_bars(price_series[pred.symbol], pred.market, ref)
                if end not in histories[pred.symbol]:
                    continue
                price = histories[pred.symbol][end]
                # Earlier ledger versions did not save the issue-time beta.
                # Reconstruct it once per symbol and anchor using only pre-forecast returns.
                if snapshot.get("entry_beta") is None:
                    key = (pred.symbol, pred.market, start)
                    if key not in legacy_betas:
                        dates = sessions[:bisect_right(sessions, start)][-127:]
                        asset = pd.Series(histories[pred.symbol]).reindex(dates)
                        index = pd.Series(benchmarks[pred.market]).reindex(dates)
                        legacy_betas[key] = estimate_shrunk_beta(
                            asset.pct_change(fill_method=None), index.pct_change(fill_method=None),
                            prior_beta=1.0,
                        )[0]
                    beta = legacy_betas[key]
            elif end != _utc(stamp):
                continue
            stamp = end
            bench = benchmarks[pred.market]
            bench_ret = (bench[end] / bench[start] - 1) * 100
        elif (_utc(stamp) - _utc(pred.as_of_utc)).total_seconds() < HORIZON_SECONDS[pred.horizon]:
            continue
        elif benchmark_series and pred.market in benchmark_series:
            bench_ret = _horizon_bench_return_pct(benchmark_series[pred.market], _utc(pred.as_of_utc), _utc(stamp))
        if bench_ret is None:
            bench_ret = float((benchmark_returns or {}).get(pred.symbol, (benchmark_returns or {}).get(pred.market, 0.0)))
        outcome = record_outcome(
            prediction_id=pred.prediction_id,
            realized_price=price,
            session_closes=sessions,
            benchmark_return_pct=bench_ret,
            beta=beta,
            observed_at=stamp,
        )
        if outcome:
            scored += 1
    return scored


def get_or_init_source_trust(source_id: str, source_tier: SourceTier) -> SourceTrustRow:
    return update_source_trust(source_id, source_tier, confirmed=None)


def update_source_trust(
    source_id: str, source_tier: SourceTier, *, confirmed: bool | None, artifact_hash: str | None = None
) -> SourceTrustRow:
    priors = {
        SourceTier.T1_REGULATORY: (18.0, 2.0),
        SourceTier.T2_COMPANY_IR: (14.0, 3.0),
        SourceTier.T3_CORROBORATED_WIRE: (10.0, 3.0),
        SourceTier.T4_UNVERIFIED: (4.0, 6.0),
    }
    with get_session() as db:
        serialize_writes(db, SourceTrustRecord)
        rec = db.get(SourceTrustRecord, source_id)
        if not rec:
            alpha, beta = priors[source_tier]
            rec = SourceTrustRecord(
                source_id=source_id, source_tier=source_tier.value, alpha=alpha, beta=beta,
                total_events=0, confirmed=0, retracted=0,
            )
            db.add(rec)
        if artifact_hash and confirmed is not None:
            if db.get(SourceObservation, (source_id, artifact_hash, confirmed)):
                confirmed = None
            else:
                db.add(SourceObservation(source_id=source_id, raw_sha256=artifact_hash, confirmed=confirmed))
        if confirmed is not None:
            rec.total_events += 1
            if confirmed:
                rec.alpha += 1.0
                rec.confirmed += 1
            else:
                rec.beta += 1.5
                rec.retracted += 1
            rec.updated_at_utc = datetime.now(UTC)
        db.commit()
        return SourceTrustRow(
            source_id=rec.source_id, source_tier=SourceTier(rec.source_tier),
            alpha=round(rec.alpha, 2), beta=round(rec.beta, 2),
            posterior_trust=round(rec.alpha / (rec.alpha + rec.beta), 3),
            total_events=rec.total_events, confirmed=rec.confirmed, retracted=rec.retracted,
        )


def evaluate_champion_challenger_gate(
    champion_losses: list[float],
    challenger_losses: list[float],
    challenger_coverage_80: float,
    *,
    min_samples: int = 30,
    alpha_p: float = 0.05,
    n_bootstrap: int = 1000,
    seed: int = 42,
    cluster_ids: list[Any] | None = None,
) -> dict:
    """
    Promote Challenger ONLY if:
    1. Out-of-sample count >= min_samples
    2. Lower mean loss than Champion
    3. Paired bootstrap p-value < alpha_p (date-clustered block bootstrap when `cluster_ids` provided
       so cross-sectional correlations on the same rebalance date cannot artificially deflate p-values)
    4. Empirical 80% interval coverage lies in [0.72, 0.88]
    """
    if (
        min_samples < 1 or n_bootstrap < 1 or len(champion_losses) < min_samples
        or len(champion_losses) != len(challenger_losses)
        or (cluster_ids is not None and len(cluster_ids) != len(champion_losses))
        or not all(math.isfinite(x) for x in (*champion_losses, *challenger_losses, challenger_coverage_80))
    ):
        return {
            "promote": False, "status": "COLLECTING_DATA", "p_value": 1.0,
            "improvement": 0.0, "effective_clusters": 0,
        }

    champ = np.array(champion_losses, dtype=float)
    chal = np.array(challenger_losses, dtype=float)
    diffs = champ - chal  # >0 means challenger has LOWER (better) loss
    mean_imp = float(np.mean(diffs))

    if cluster_ids is not None:
        buckets: dict[Any, list[float]] = {}
        for cid, dv in zip(cluster_ids, diffs, strict=True):
            buckets.setdefault(cid, []).append(float(dv))
        boot_unit = np.array([float(np.mean(v)) for v in buckets.values()], dtype=float)
        eff_clusters = len(boot_unit)
    else:
        boot_unit = diffs
        eff_clusters = len(diffs)

    if mean_imp <= 0.0:
        return {
            "promote": False, "status": "REJECTED_OVERFIT", "p_value": 1.0,
            "improvement": round(mean_imp, 5), "effective_clusters": eff_clusters,
        }

    rng = np.random.default_rng(seed)
    n_u = len(boot_unit)
    boot_means = [float(np.mean(rng.choice(boot_unit, size=n_u, replace=True))) for _ in range(n_bootstrap)]
    p_val = float(np.mean(np.array(boot_means) <= 0.0))

    coverage_ok = 0.72 <= challenger_coverage_80 <= 0.88
    promote = (p_val < min(0.05, alpha_p)) and coverage_ok
    return {
        "promote": promote,
        "status": "PROMOTED" if promote else ("REJECTED_OVERFIT" if not coverage_ok else "SHADOW_TESTING"),
        "p_value": round(p_val, 4),
        "improvement": round(mean_imp, 5),
        "coverage_ok": coverage_ok,
        "effective_clusters": eff_clusters,
    }


@dataclass(frozen=True)
class CalibrationState:
    status: str = "COLLECTING_DATA"
    scale: float | None = None
    pairs: int = 0
    p_value: float | None = None
    coverage: float | None = None

    @property
    def promoted(self) -> bool:
        return self.status == "PROMOTED"


def calibration_state() -> CalibrationState:
    """Learn interval width on earlier outcomes, compare only pre-recorded shadow forecasts."""
    with get_session() as db:
        first_use = db.scalar(select(PredictionLedgerRow.as_of_utc).where(
            PredictionLedgerRow.kind == "SIGNAL",
            PredictionLedgerRow.model_version == "champion-v1.1"
        ).order_by(PredictionLedgerRow.id))
        pairs = db.execute(
            select(PredictionLedgerRow, PredictionOutcomeRow)
            .join(PredictionOutcomeRow, PredictionOutcomeRow.prediction_id == PredictionLedgerRow.prediction_id)
            .where(PredictionLedgerRow.kind == "SIGNAL", PredictionLedgerRow.model_version == "champion-v1.0")
            .order_by(PredictionOutcomeRow.id)
        ).all()
    # Only observations issued under the current provenance gates may train the challenger.
    ratios = []
    scale = None
    trained_at = None
    champion_losses = []
    shadow_losses = []
    hits = 0
    for pred, outcome in pairs:
        # Replay the decision with only outcomes available before the first promoted forecast.
        if first_use and _utc(outcome.evaluated_at_utc) > _utc(first_use):
            continue
        features = json.loads(pred.feature_snapshot_json)
        if "shadow_band" not in features:
            continue
        realized = outcome.realized_return_pct
        mid = pred.p50_pct
        width = pred.p90_pct - mid if realized >= mid else mid - pred.p10_pct
        if scale is None:
            if width > 0 and not features["shadow_band"]:
                ratios.append(abs(realized - mid) / width)
                if len(ratios) == 30:
                    scale = float(np.clip(np.quantile(ratios, 0.8), 0.5, 2.0))
                    trained_at = _utc(outcome.evaluated_at_utc)
            continue
        if not features["shadow_band"] or _utc(pred.as_of_utc) < trained_at:
            continue
        if features.get("shadow_scale") != scale or features["shadow_band"] != [
            round(mid - (mid - pred.p10_pct) * scale, 4),
            round(mid + (pred.p90_pct - mid) * scale, 4),
        ]:
            continue
        lo, hi = features["shadow_band"]
        hits += int(lo <= realized <= hi)
        for losses, lower, upper in (
            (champion_losses, pred.p10_pct, pred.p90_pct), (shadow_losses, lo, hi)
        ):
            losses.append((
                pinball_loss(realized, lower, 0.10)
                + pinball_loss(realized, mid, 0.50)
                + pinball_loss(realized, upper, 0.90)
            ) / 3)

    if scale is None:
        return CalibrationState()
    count = len(shadow_losses)
    if count < 30:
        return CalibrationState("SHADOW_TESTING", scale, count)
    coverage = hits / count
    gate = evaluate_champion_challenger_gate(champion_losses, shadow_losses, coverage)
    return CalibrationState(gate["status"], scale, count, gate["p_value"], coverage)


def get_calibration_report(benchmark_series: dict[str, Any] | None = None) -> CalibrationReport:
    """Build live self-learning scorecard from the append-only ledger & source trust table."""
    with get_session() as db:
        total_count = db.scalar(select(func.count()).select_from(PredictionLedgerRow))
        total_preds = list(db.scalars(select(PredictionLedgerRow).order_by(desc(PredictionLedgerRow.id)).limit(12)))
        directional_ids = set(db.scalars(select(PredictionLedgerRow.prediction_id).where(
            PredictionLedgerRow.signal_action.in_(("STRONG_BULLISH", "BULLISH", "STRONG_BEARISH", "BEARISH"))
        )))
        outcomes = list(db.scalars(select(PredictionOutcomeRow)))
        trust_rows = list(db.scalars(select(SourceTrustRecord).order_by(desc(SourceTrustRecord.alpha))))

    outcome_map = {o.prediction_id: o for o in outcomes}
    resolved = len(outcomes)
    pending = max(0, total_count - resolved)

    if outcomes:
        dir_acc = sum(1 for o in outcomes if o.direction_correct) / resolved * 100.0
        brier = sum(o.brier_error for o in outcomes) / resolved
        pb = sum(o.pinball_loss for o in outcomes) / resolved
        cov80 = sum(1 for o in outcomes if o.inside_80_band) / resolved * 100.0
        sig_outcomes = [o for o in outcomes if o.prediction_id in directional_ids]
        win_rate = (sum(1 for o in sig_outcomes if o.signal_pnl_pct > 0) / len(sig_outcomes) * 100.0) if sig_outcomes else 0.0
        avg_pnl = (sum(o.signal_pnl_pct for o in sig_outcomes) / len(sig_outcomes)) if sig_outcomes else 0.0
        last_eval = max(o.evaluated_at_utc for o in outcomes)
    else:
        dir_acc = 0.0
        brier = 0.0
        pb = 0.0
        cov80 = 0.0
        win_rate = 0.0
        avg_pnl = 0.0
        last_eval = None

    st_list = [
        SourceTrustRow(
            source_id=r.source_id,
            source_tier=SourceTier(r.source_tier),
            alpha=round(r.alpha, 2),
            beta=round(r.beta, 2),
            posterior_trust=round(r.alpha / (r.alpha + r.beta), 3),
            total_events=r.total_events,
            confirmed=r.confirmed,
            retracted=r.retracted,
        )
        for r in trust_rows
    ]

    calendars = {m: sorted(_dated_bars(s, m, datetime.now(UTC))) for m, s in (benchmark_series or {}).items()}

    def sessions_remaining(p):
        closes = calendars.get(p.market)
        if not closes or not p.horizon.endswith("d"):
            return None
        start = bisect_right(closes, _utc(p.as_of_utc))
        return max(0, int(p.horizon[:-1]) - (len(closes) - start)) if start else None

    recent = [
        {
            "prediction_id": p.prediction_id,
            "kind": p.kind,
            "symbol": p.symbol,
            "market": p.market,
            "horizon": p.horizon,
            "action": p.signal_action,
            "conviction": p.conviction,
            "p10_pct": p.p10_pct,
            "p50_pct": p.p50_pct,
            "p90_pct": p.p90_pct,
            "row_hash_short": p.row_hash[:12],
            "as_of_utc": p.as_of_utc.isoformat(),
            "resolved": p.prediction_id in outcome_map,
            "sessions_remaining": sessions_remaining(p) if p.prediction_id not in outcome_map else 0,
            "realized_return_pct": outcome_map[p.prediction_id].realized_return_pct if p.prediction_id in outcome_map else None,
        }
        for p in total_preds[:12]
    ]

    state = calibration_state()
    ordered_pairs = []
    with get_session() as db:
        rows_pair = db.execute(
            select(PredictionLedgerRow, PredictionOutcomeRow)
            .join(PredictionOutcomeRow, PredictionOutcomeRow.prediction_id == PredictionLedgerRow.prediction_id)
            .order_by(PredictionOutcomeRow.id.asc())
        ).all()
        ordered_pairs = [(p, o) for p, o in rows_pair]
    asaci = run_asaci_update_sequence(
        [o.realized_return_pct for _, o in ordered_pairs],
        [p.p10_pct for p, _ in ordered_pairs],
        [p.p90_pct for p, _ in ordered_pairs],
    )
    sig_rets = [o.signal_pnl_pct for p, o in ordered_pairs if p.prediction_id in directional_ids]
    dsr_prob = compute_deflated_sharpe_ratio(sig_rets, n_trials=2) if len(sig_rets) >= 10 else None
    meta_status = "READY" if len(ordered_pairs) >= 100 else "COLLECTING_DATA"

    return CalibrationReport(
        champion_version="champion-v1.1" if state.promoted else "champion-v1.0",
        challenger_version="challenger-v1.1-shadow",
        resolved_predictions=resolved,
        directional_samples=len(sig_rets),
        asaci_miss_lo=asaci.lo_miss_rate if asaci.samples else None,
        asaci_miss_hi=asaci.hi_miss_rate if asaci.samples else None,
        pending_predictions=pending,
        directional_accuracy_pct=round(dir_acc, 1),
        brier_score=round(brier, 4),
        pinball_loss_avg=round(pb, 4),
        empirical_80_coverage_pct=round(cov80, 1),
        signal_win_rate_pct=round(win_rate, 1),
        avg_signal_return_pct=round(avg_pnl, 3),
        challenger_status=state.status,
        challenger_pairs=state.pairs,
        challenger_p_value=state.p_value,
        challenger_coverage=state.coverage,
        asaci_alpha_lo=asaci.alpha_lo,
        asaci_alpha_hi=asaci.alpha_hi,
        asaci_status=asaci.status,
        deflated_sharpe_prob=dsr_prob,
        meta_labeling_status=meta_status,
        last_evaluated_utc=last_eval,
        source_trust=st_list,
        recent_ledger_entries=recent,
        chain_integrity_ok=verify_ledger_chain_integrity(),
    )
