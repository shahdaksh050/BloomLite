"""Paper-trading portfolio tracker, plain-English position sizer, fee model & risk guardrails."""

from __future__ import annotations

import math
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import desc, select

from app.db.models import (
    PaperPositionRow,
    PaperThesisRow,
    PortfolioEquityPointRow,
    PortfolioSettingsRow,
    get_session,
)

# Realistic round-trip baseline fee rates (labeled ESTIMATED)
# India equity delivery: STT 0.1% buy + 0.1% sell + stamp/exchange/SEBI/GST (~0.04%) ≈ 0.24%
# US equity: $0 commission + estimated bid/ask slippage (~0.10% round-trip)
ROUNDTRIP_FEE_PCT: dict[str, float] = {"IN": 0.24, "US": 0.10}


def get_or_init_settings() -> PortfolioSettingsRow:
    with get_session() as db:
        row = db.get(PortfolioSettingsRow, 1)
        if row is None:
            row = PortfolioSettingsRow(id=1)
            db.add(row)
            db.commit()
            db.refresh(row)
        return row


def update_settings(payload: dict[str, Any]) -> dict[str, Any]:
    with get_session() as db:
        row = db.get(PortfolioSettingsRow, 1)
        if row is None:
            row = PortfolioSettingsRow(id=1)
            db.add(row)
        if "base_currency" in payload and payload["base_currency"] in ("INR", "USD"):
            row.base_currency = payload["base_currency"]
        for field, lo, hi in (
            ("starting_capital_inr", 1000.0, 1e10),
            ("starting_capital_usd", 100.0, 1e9),
            ("max_risk_per_trade_pct", 0.1, 5.0),
            ("max_portfolio_heat_pct", 1.0, 20.0),
            ("max_sector_weight_pct", 5.0, 100.0),
            ("max_single_position_pct", 2.0, 50.0),
        ):
            if field in payload and isinstance(payload[field], (int, float)) and math.isfinite(float(payload[field])):
                setattr(row, field, max(lo, min(hi, float(payload[field]))))
        row.updated_at_utc = datetime.now(UTC)
        db.commit()
        db.refresh(row)
        return _settings_dict(row)


def _settings_dict(row: PortfolioSettingsRow) -> dict[str, Any]:
    return {
        "base_currency": row.base_currency,
        "starting_capital_inr": round(row.starting_capital_inr, 2),
        "starting_capital_usd": round(row.starting_capital_usd, 2),
        "max_risk_per_trade_pct": round(row.max_risk_per_trade_pct, 2),
        "max_portfolio_heat_pct": round(row.max_portfolio_heat_pct, 2),
        "max_sector_weight_pct": round(row.max_sector_weight_pct, 2),
        "max_single_position_pct": round(row.max_single_position_pct, 2),
    }


def estimate_roundtrip_fees(market: str, entry_price: float, qty: float, exit_price: float | None = None) -> float:
    """Return ESTIMATED round-trip fees/slippage in the instrument's native currency."""
    rate = ROUNDTRIP_FEE_PCT.get(market, 0.15) / 100.0
    ex = exit_price if (exit_price is not None and exit_price > 0) else entry_price
    notional_avg = 0.5 * (entry_price + ex) * max(0.0, qty)
    return round(notional_avg * rate, 2)


def _market_capital(settings: PortfolioSettingsRow, market: str) -> float:
    return settings.starting_capital_inr if market == "IN" else settings.starting_capital_usd


def preview_position_size(
    *,
    symbol: str,
    market: str,
    sector: str,
    side: str = "LONG",
    entry_price: float,
    stop_price: float,
    target_price: float | None = None,
    days_to_next_earnings: int | None = None,
) -> dict[str, Any]:
    """
    Compute disciplined share count, max loss, net R:R, estimated fees, and portfolio guardrails.
    """
    mkt = "IN" if market == "IN" else "US"
    cur = "INR" if mkt == "IN" else "USD"
    sgn = 1.0 if side.upper() != "SHORT" else -1.0
    if entry_price <= 0 or stop_price <= 0 or not (math.isfinite(entry_price) and math.isfinite(stop_price)):
        raise ValueError("Entry and stop prices must be positive finite numbers")
    stop_dist = sgn * (entry_price - stop_price)
    if stop_dist <= 0:
        raise ValueError("LONG stop must be below entry; SHORT stop must be above entry")

    settings = get_or_init_settings()
    capital = _market_capital(settings, mkt)
    risk_budget = capital * (settings.max_risk_per_trade_pct / 100.0)
    fee_rate = ROUNDTRIP_FEE_PCT.get(mkt, 0.15) / 100.0
    fee_per_share = entry_price * fee_rate

    qty_by_risk = risk_budget / max(stop_dist + fee_per_share, 1e-6)
    max_notional = capital * (settings.max_single_position_pct / 100.0)
    qty_by_cap = max_notional / entry_price
    qty = math.floor(min(qty_by_risk, qty_by_cap))
    capped_by = "POSITION_CAP" if qty_by_cap < qty_by_risk else "RISK_BUDGET"

    notional = round(qty * entry_price, 2)
    est_fees = estimate_roundtrip_fees(mkt, entry_price, qty, target_price or entry_price)
    max_loss = round(qty * stop_dist + est_fees, 2)
    risk_pct_actual = round((max_loss / max(capital, 1.0)) * 100.0, 2)

    target_gain: float | None = None
    net_rr: float | None = None
    if target_price is not None and target_price > 0:
        tgt_dist = sgn * (target_price - entry_price)
        if tgt_dist > 0:
            target_gain = round(qty * tgt_dist - est_fees, 2)
            net_rr = round(target_gain / max(max_loss, 0.01), 2)

    # Check live portfolio guardrails against OPEN positions in same market
    with get_session() as db:
        open_rows = db.scalars(
            select(PaperPositionRow).where(PaperPositionRow.status == "OPEN", PaperPositionRow.market == mkt)
        ).all()
    open_heat_abs = sum(abs(r.avg_entry - r.stop_price) * r.qty for r in open_rows)
    projected_heat_pct = round(((open_heat_abs + qty * stop_dist) / max(capital, 1.0)) * 100.0, 2)
    open_sec_notional = sum(r.avg_entry * r.qty for r in open_rows if r.sector == sector)
    projected_sector_pct = round(((open_sec_notional + notional) / max(capital, 1.0)) * 100.0, 2)

    warnings: list[str] = []
    if qty <= 0:
        warnings.append("Risk budget too small for even 1 share at this stop distance.")
    if projected_heat_pct > settings.max_portfolio_heat_pct:
        warnings.append(
            f"Portfolio heat would hit {projected_heat_pct:.1f}% (above {settings.max_portfolio_heat_pct:.1f}% cap)."
        )
    if projected_sector_pct > settings.max_sector_weight_pct:
        warnings.append(
            f"Sector weight for {sector} would hit {projected_sector_pct:.1f}% (above {settings.max_sector_weight_pct:.1f}% cap)."
        )
    if isinstance(days_to_next_earnings, int) and 0 <= days_to_next_earnings <= 14:
        warnings.append(f"Earnings blackout: report due in {days_to_next_earnings}d — consider half-size or waiting.")
    if net_rr is not None and net_rr < 1.5:
        warnings.append(f"Low net reward-to-risk ({net_rr:.2f}:1) after estimated fees.")

    return {
        "symbol": symbol,
        "market": mkt,
        "currency": cur,
        "side": side.upper(),
        "qty": qty,
        "entry_price": round(entry_price, 2),
        "stop_price": round(stop_price, 2),
        "target_price": round(target_price, 2) if target_price else None,
        "notional_value": notional,
        "position_weight_pct": round((notional / max(capital, 1.0)) * 100.0, 2),
        "max_loss_estimated": max_loss,
        "risk_pct_of_capital": risk_pct_actual,
        "target_gain_estimated": target_gain,
        "net_rr_ratio": net_rr,
        "estimated_fees": est_fees,
        "fee_label": "ESTIMATED",
        "capped_by": capped_by,
        "projected_heat_pct": projected_heat_pct,
        "projected_sector_pct": projected_sector_pct,
        "warnings": warnings,
        "plain_english": (
            f"{'Buy' if sgn > 0 else 'Short'} {qty} {symbol} @ {entry_price:,.2f} {cur} "
            f"(stop {stop_price:,.2f}, est. max loss {max_loss:,.0f} {cur} incl. fees)."
            if qty > 0
            else f"Skip or widen budget — 1 share exceeds your {settings.max_risk_per_trade_pct:.1f}% risk limit."
        ),
    }


def open_paper_position(
    *,
    symbol: str,
    company_name: str,
    market: str,
    sector: str,
    side: str,
    qty: float,
    entry_price: float,
    stop_price: float,
    target_price: float | None = None,
    signal_id: str | None = None,
    notes: str = "",
    thesis: dict | None = None,
) -> dict[str, Any]:
    if qty <= 0 or entry_price <= 0 or stop_price <= 0:
        raise ValueError("Quantity, entry, and stop price must be positive")
    s_norm = "SHORT" if side.upper() == "SHORT" else "LONG"
    if (s_norm == "LONG" and stop_price >= entry_price) or (s_norm == "SHORT" and stop_price <= entry_price):
        raise ValueError("Invalid stop price for position side")
    mkt = "IN" if market == "IN" else "US"
    pid = f"pp-{uuid.uuid4().hex[:12]}"
    row = PaperPositionRow(
        position_id=pid,
        symbol=symbol.upper(),
        company_name=company_name[:140],
        sector=sector[:64] or "OTHER",
        market=mkt,
        side=s_norm,
        qty=round(float(qty), 4),
        avg_entry=round(float(entry_price), 4),
        stop_price=round(float(stop_price), 4),
        target_price=round(float(target_price), 4) if target_price else None,
        status="OPEN",
        signal_id=signal_id,
        notes=notes[:500],
    )
    with get_session() as db:
        db.add(row)
        if thesis:
            db.add(PaperThesisRow(position_id=pid, **thesis))
        db.commit()
    return {"ok": True, "position_id": pid, "symbol": row.symbol, "status": "OPEN"}


def close_paper_position(position_id: str, exit_price: float) -> dict[str, Any]:
    if exit_price <= 0 or not math.isfinite(exit_price):
        raise ValueError("Exit price must be positive finite number")
    with get_session() as db:
        row = db.get(PaperPositionRow, position_id)
        if row is None:
            raise KeyError("Position not found")
        if row.status != "OPEN":
            raise ValueError("Position is already closed")
        sgn = 1.0 if row.side == "LONG" else -1.0
        fees = estimate_roundtrip_fees(row.market, row.avg_entry, row.qty, exit_price)
        gross = sgn * (exit_price - row.avg_entry) * row.qty
        net_pnl = round(gross - fees, 2)
        row.exit_price = round(float(exit_price), 4)
        row.closed_at_utc = datetime.now(UTC)
        row.est_fees_paid = fees
        row.realized_pnl = net_pnl
        row.status = "CLOSED"
        db.commit()
    return {
        "ok": True,
        "position_id": position_id,
        "symbol": row.symbol,
        "exit_price": exit_price,
        "est_fees_paid": fees,
        "realized_pnl": net_pnl,
    }


def get_portfolio_summary(
    price_map: dict[str, float],
    *,
    earnings_map: dict[str, dict[str, Any]] | None = None,
    usd_inr_rate: float | None = None,
    nifty_price: float | None = None,
    spy_price: float | None = None,
) -> dict[str, Any]:
    """Build live portfolio view with unrealized P&L, heat, sector weights, FX split & benchmark points."""
    settings = get_or_init_settings()
    e_map = earnings_map or {}
    fx = float(usd_inr_rate) if (usd_inr_rate and usd_inr_rate > 0) else 85.0

    with get_session() as db:
        rows = db.scalars(select(PaperPositionRow).order_by(desc(PaperPositionRow.opened_at_utc))).all()
        theses = {t.position_id: t for t in db.scalars(select(PaperThesisRow))}
        eq_pts = db.scalars(
            select(PortfolioEquityPointRow).order_by(PortfolioEquityPointRow.as_of_date.asc()).limit(180)
        ).all()

    open_list: list[dict[str, Any]] = []
    closed_list: list[dict[str, Any]] = []
    heat_by_mkt = {"IN": 0.0, "US": 0.0}
    sector_weights: dict[str, dict[str, float]] = {"IN": {}, "US": {}}
    unrealized_by_mkt = {"IN": 0.0, "US": 0.0}
    realized_by_mkt = {"IN": 0.0, "US": 0.0}
    invested_by_mkt = {"IN": 0.0, "US": 0.0}
    position_alerts: list[dict[str, Any]] = []

    for r in rows:
        thesis = theses.get(r.position_id)
        review = None
        if thesis:
            pnl = r.realized_pnl
            review = {
                "premise": thesis.premise, "failure_case": thesis.failure_case,
                "risk_checked": thesis.risk_checked, "catalysts_checked": thesis.catalysts_checked,
                "process_score": sum((bool(thesis.premise.strip()), bool(thesis.failure_case.strip()),
                                      thesis.risk_checked, thesis.catalysts_checked)),
                "outcome": "OPEN" if pnl is None else ("WIN" if pnl > 0 else "LOSS" if pnl < 0 else "FLAT"),
                "stop": r.stop_price, "target": r.target_price, "opened": r.opened_at_utc.isoformat(),
            }
        if r.status == "OPEN":
            last_px = float(price_map.get(r.symbol) or r.avg_entry)
            sgn = 1.0 if r.side == "LONG" else -1.0
            unr = round(sgn * (last_px - r.avg_entry) * r.qty, 2)
            unr_pct = round(sgn * ((last_px - r.avg_entry) / max(r.avg_entry, 1e-6)) * 100.0, 2)
            notional = last_px * r.qty
            risk_abs = abs(r.avg_entry - r.stop_price) * r.qty
            stop_dist_pct = round(sgn * ((last_px - r.stop_price) / max(last_px, 1e-6)) * 100.0, 2)
            tgt_dist_pct = (
                round(sgn * ((r.target_price - last_px) / max(last_px, 1e-6)) * 100.0, 2)
                if r.target_price
                else None
            )
            d_earn = (e_map.get(r.symbol) or {}).get("days_to_next_earnings")
            heat_by_mkt[r.market] += risk_abs
            unrealized_by_mkt[r.market] += unr
            invested_by_mkt[r.market] += notional
            sector_weights[r.market][r.sector] = sector_weights[r.market].get(r.sector, 0.0) + notional

            stop_hit = (r.side == "LONG" and last_px <= r.stop_price) or (r.side == "SHORT" and last_px >= r.stop_price)
            tgt_hit = r.target_price is not None and (
                (r.side == "LONG" and last_px >= r.target_price) or (r.side == "SHORT" and last_px <= r.target_price)
            )
            if stop_hit:
                position_alerts.append({"kind": "STOP_HIT", "severity": "CRITICAL", "symbol": r.symbol, "message": f"{r.symbol} hit stop {r.stop_price:,.2f} (last {last_px:,.2f})."})
            elif tgt_hit:
                position_alerts.append({"kind": "TARGET_HIT", "severity": "MEDIUM", "symbol": r.symbol, "message": f"{r.symbol} reached target {r.target_price:,.2f} (last {last_px:,.2f})."})
            if isinstance(d_earn, int) and 0 <= d_earn <= 14:
                position_alerts.append({"kind": "EARNINGS_SOON", "severity": "HIGH", "symbol": r.symbol, "message": f"{r.symbol} reports earnings in {d_earn}d."})

            open_list.append(
                {
                    "position_id": r.position_id,
                    "symbol": r.symbol,
                    "company_name": r.company_name,
                    "sector": r.sector,
                    "market": r.market,
                    "side": r.side,
                    "qty": r.qty,
                    "avg_entry": r.avg_entry,
                    "last_price": round(last_px, 2),
                    "stop_price": r.stop_price,
                    "target_price": r.target_price,
                    "unrealized_pnl": unr,
                    "unrealized_pnl_pct": unr_pct,
                    "stop_dist_pct": stop_dist_pct,
                    "target_dist_pct": tgt_dist_pct,
                    "days_to_next_earnings": d_earn,
                    "opened_at_utc": r.opened_at_utc.isoformat(),
                    "notes": r.notes,
                    "thesis": review,
                }
            )
        else:
            realized_by_mkt[r.market] += float(r.realized_pnl or 0.0)
            closed_list.append(
                {
                    "position_id": r.position_id,
                    "symbol": r.symbol,
                    "market": r.market,
                    "side": r.side,
                    "qty": r.qty,
                    "avg_entry": r.avg_entry,
                    "exit_price": r.exit_price,
                    "thesis": review,
                    "est_fees_paid": r.est_fees_paid,
                    "realized_pnl": r.realized_pnl,
                    "closed_at_utc": r.closed_at_utc.isoformat() if r.closed_at_utc else None,
                }
            )

    wins = sum(1 for c in closed_list if (c["realized_pnl"] or 0.0) > 0)
    win_rate = round((wins / len(closed_list)) * 100.0, 1) if closed_list else None

    markets_summary: dict[str, dict[str, Any]] = {}
    for mkt, cap, bench_px in (
        ("IN", settings.starting_capital_inr, nifty_price),
        ("US", settings.starting_capital_usd, spy_price),
    ):
        eq_val = round(cap + realized_by_mkt[mkt] + unrealized_by_mkt[mkt], 2)
        cash_val = round(cap + realized_by_mkt[mkt] - invested_by_mkt[mkt], 2)
        heat_pct = round((heat_by_mkt[mkt] / max(cap, 1.0)) * 100.0, 2)
        sec_list = [
            {
                "sector": sec,
                "notional": round(val, 2),
                "weight_pct": round((val / max(cap, 1.0)) * 100.0, 1),
                "over_cap": (val / max(cap, 1.0)) * 100.0 > settings.max_sector_weight_pct,
            }
            for sec, val in sorted(sector_weights[mkt].items(), key=lambda kv: kv[1], reverse=True)
        ]
        markets_summary[mkt] = {
            "currency": "INR" if mkt == "IN" else "USD",
            "starting_capital": cap,
            "equity": eq_val,
            "cash": cash_val,
            "invested": round(invested_by_mkt[mkt], 2),
            "unrealized_pnl": round(unrealized_by_mkt[mkt], 2),
            "realized_pnl": round(realized_by_mkt[mkt], 2),
            "heat_pct": heat_pct,
            "over_heat_cap": heat_pct > settings.max_portfolio_heat_pct,
            "sector_weights": sec_list,
            "benchmark_price": bench_px,
        }

    # FX split in INR equivalent
    in_eq_inr = markets_summary["IN"]["equity"]
    us_eq_inr = markets_summary["US"]["equity"] * fx
    tot_inr = max(in_eq_inr + us_eq_inr, 1.0)

    # Record today's equity snapshot idempotently
    today_iso = datetime.now(UTC).date().isoformat()
    with get_session() as db:
        for mkt, bench in (("IN", nifty_price), ("US", spy_price)):
            existing = db.scalar(
                select(PortfolioEquityPointRow).where(
                    PortfolioEquityPointRow.as_of_date == today_iso,
                    PortfolioEquityPointRow.market == mkt,
                )
            )
            if existing is None:
                db.add(
                    PortfolioEquityPointRow(
                        as_of_date=today_iso,
                        market=mkt,
                        equity_value=markets_summary[mkt]["equity"],
                        cash_value=markets_summary[mkt]["cash"],
                        benchmark_value=bench,
                    )
                )
            else:
                existing.equity_value = markets_summary[mkt]["equity"]
                existing.cash_value = markets_summary[mkt]["cash"]
                existing.benchmark_value = bench
        db.commit()

    return {
        "disclaimer": "Paper Trading Simulation — Estimated Fees Only — Not SEBI/SEC Registered Advice",
        "settings": _settings_dict(settings),
        "markets": markets_summary,
        "fx_exposure": {
            "usd_inr_rate": round(fx, 2),
            "inr_share_pct": round((in_eq_inr / tot_inr) * 100.0, 1),
            "usd_share_pct": round((us_eq_inr / tot_inr) * 100.0, 1),
        },
        "win_rate_pct": win_rate,
        "closed_count": len(closed_list),
        "open_positions": open_list,
        "closed_positions": closed_list[:50],
        "alerts": position_alerts,
        "equity_curve": [
            {
                "date": pt.as_of_date,
                "market": pt.market,
                "equity": pt.equity_value,
                "benchmark": pt.benchmark_value,
            }
            for pt in eq_pts
        ],
    }
