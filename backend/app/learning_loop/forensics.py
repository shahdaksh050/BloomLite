"""Post-Trade Forensics: MFE/MAE Excursions, Setup x Regime Expectancy Matrix & Alpha/Beta Attribution."""

from __future__ import annotations

import json
import math
from datetime import date, timedelta
from typing import Any

import numpy as np
from sqlalchemy import select

from app.db.models import PaperPositionRow, PredictionLedgerRow, PredictionOutcomeRow, get_session
from app.learning_loop.engine import _dated_bars, _session_window, _utc


def _compute_mfe_mae(
    ohlcv: Any,
    entry_price: float,
    start_day: date,
    end_day: date,
    direction: int,
) -> tuple[float | None, float | None]:
    """Compute Maximum Favorable & Adverse Excursion (%) strictly from observed High/Low/Close bars."""
    if ohlcv is None or getattr(ohlcv, "empty", True) or entry_price <= 0:
        return None, None
    try:
        dates = [d.date() if hasattr(d, "date") else d for d in ohlcv.index]
        mask = [start_day <= d <= end_day for d in dates]
        sub = ohlcv.loc[mask]
        if sub.empty:
            return None, None
        hi_col = sub["High"] if "High" in sub else sub["Close"]
        lo_col = sub["Low"] if "Low" in sub else sub["Close"]
        hi = float(np.nanmax(hi_col.to_numpy(dtype=float)))
        lo = float(np.nanmin(lo_col.to_numpy(dtype=float)))
        if not (math.isfinite(hi) and math.isfinite(lo)):
            return None, None
        if direction >= 0:
            mfe = ((hi - entry_price) / entry_price) * 100.0
            mae = ((lo - entry_price) / entry_price) * 100.0
        else:
            mfe = ((entry_price - lo) / entry_price) * 100.0
            mae = ((entry_price - hi) / entry_price) * 100.0
        return round(mfe, 2), round(mae, 2)
    except (AttributeError, IndexError, TypeError, ValueError):
        return None, None


def compute_forensics_report(ohlcv_map: dict[str, Any] | None = None) -> dict[str, Any]:
    """
    Build honest post-trade forensics from resolved prediction ledger outcomes and closed paper trades:
    - MFE / MAE scatter points (reveals tight stops & left-on-table targets)
    - Setup (action) x Regime expectancy matrix with auto-mute flag when N>=10 & EV<0
    - Raw return vs abnormal beta-adjusted alpha vs estimated fees attribution
    """
    omap = ohlcv_map or {}
    with get_session() as db:
        pairs = db.execute(
            select(PredictionLedgerRow, PredictionOutcomeRow).join(
                PredictionOutcomeRow, PredictionOutcomeRow.prediction_id == PredictionLedgerRow.prediction_id
            )
        ).all()
        closed_paper = list(
            db.scalars(select(PaperPositionRow).where(PaperPositionRow.status == "CLOSED"))
        )

    excursions: list[dict[str, Any]] = []
    cells: dict[tuple[str, str], list[float]] = {}
    raw_rets: list[float] = []
    alpha_rets: list[float] = []
    calendars = {}

    for pred, out in pairs:
        if pred.signal_action in ("STRONG_BULLISH", "BULLISH"):
            sgn = 1
        elif pred.signal_action in ("STRONG_BEARISH", "BEARISH"):
            sgn = -1
        else:
            continue
        regime = "UNKNOWN"
        snap = {}
        try:
            snap = json.loads(pred.feature_snapshot_json or "{}")
            regime = str(snap.get("regime") or "UNKNOWN")
        except (ValueError, TypeError):
            regime = "UNKNOWN"

        realized_dir_ret = float(out.signal_pnl_pct)
        abnormal_dir_ret = sgn * float(out.abnormal_return_pct)
        raw_rets.append(sgn * float(out.realized_return_pct))
        alpha_rets.append(abnormal_dir_ret)
        cells.setdefault((pred.signal_action, regime), []).append(realized_dir_ret)

        first, last = pred.as_of_utc.date(), out.evaluated_at_utc.date()
        if snap.get("session_clock"):
            if pred.market not in calendars:
                frame = omap.get("^NSEI" if pred.market == "IN" else "SPY")
                calendars[pred.market] = sorted(_dated_bars(
                    frame["Close"], pred.market, max(_utc(o.evaluated_at_utc) for _, o in pairs)
                )) if frame is not None and "Close" in frame else []
            window = _session_window(pred, calendars[pred.market])
            if window:
                first, last = window[0].date() + timedelta(days=1), window[1].date()
            else:
                # Withhold excursions if the benchmark window has rolled out of history.
                first = date.max
        mfe, mae = _compute_mfe_mae(
            omap.get(pred.symbol),
            float(pred.reference_price),
            first,
            last,
            sgn,
        )
        excursions.append(
            {
                "source": "LEDGER",
                "symbol": pred.symbol,
                "action": pred.signal_action,
                "regime": regime,
                "return_pct": round(realized_dir_ret, 2),
                "abnormal_pct": round(abnormal_dir_ret, 2),
                "mfe_pct": mfe,
                "mae_pct": mae,
            }
        )

    paper_fees_pct_list: list[float] = []
    for pp in closed_paper:
        if pp.exit_price is None or pp.avg_entry <= 0 or pp.qty <= 0:
            continue
        sgn = 1 if pp.side == "LONG" else -1
        gross_pct = sgn * ((pp.exit_price - pp.avg_entry) / pp.avg_entry) * 100.0
        notional = pp.avg_entry * pp.qty
        fee_pct = (float(pp.est_fees_paid or 0.0) / max(notional, 1e-6)) * 100.0
        net_pct = gross_pct - fee_pct
        paper_fees_pct_list.append(fee_pct)
        mfe, mae = _compute_mfe_mae(
            omap.get(pp.symbol),
            float(pp.avg_entry),
            pp.opened_at_utc.date(),
            (pp.closed_at_utc or pp.opened_at_utc).date(),
            sgn,
        )
        excursions.append(
            {
                "source": "PAPER",
                "symbol": pp.symbol,
                "action": f"PAPER_{pp.side}",
                "regime": "LIVE_PAPER",
                "return_pct": round(net_pct, 2),
                "abnormal_pct": None,
                "mfe_pct": mfe,
                "mae_pct": mae,
            }
        )

    matrix: list[dict[str, Any]] = []
    for (action, regime), vals in sorted(cells.items()):
        n = len(vals)
        wins = sum(1 for v in vals if v > 0)
        avg_r = sum(vals) / n
        matrix.append(
            {
                "setup": action,
                "regime": regime,
                "count": n,
                "win_rate_pct": round((wins / n) * 100.0, 1),
                "expectancy_pct": round(avg_r, 3),
                "mute_recommended": bool(n >= 10 and avg_r < 0.0),
            }
        )

    mfe_vals = [e["mfe_pct"] for e in excursions if e["mfe_pct"] is not None]
    mae_vals = [e["mae_pct"] for e in excursions if e["mae_pct"] is not None]
    avg_raw = round(sum(raw_rets) / len(raw_rets), 3) if raw_rets else None
    avg_alpha = round(sum(alpha_rets) / len(alpha_rets), 3) if alpha_rets else None
    avg_beta = round(avg_raw - avg_alpha, 3) if (avg_raw is not None and avg_alpha is not None) else None
    avg_fee = round(sum(paper_fees_pct_list) / len(paper_fees_pct_list), 3) if paper_fees_pct_list else None

    return {
        "resolved_directional_count": len(raw_rets),
        "closed_paper_count": len(closed_paper),
        "excursion_summary": {
            "avg_mfe_pct": round(sum(mfe_vals) / len(mfe_vals), 2) if mfe_vals else None,
            "avg_mae_pct": round(sum(mae_vals) / len(mae_vals), 2) if mae_vals else None,
            "sample_with_bars": len(mfe_vals),
        },
        "attribution": {
            "avg_raw_return_pct": avg_raw,
            "avg_alpha_return_pct": avg_alpha,
            "avg_beta_component_pct": avg_beta,
            "avg_paper_fee_pct": avg_fee,
        },
        "expectancy_matrix": matrix,
        "excursions": excursions[:80],
        "status": "ACTIVE" if (raw_rets or closed_paper) else "AWAITING_OUTCOMES",
        "note": (
            "No resolved directional ledger outcomes or closed paper trades yet. Metrics populate automatically once horizons close."
            if not (raw_rets or closed_paper)
            else "Setup x Regime cells flag MUTE when N >= 10 and average expectancy < 0%."
        ),
    }
