"""Descriptive options research. Observed skew and hypothetical payoffs remain separate."""

import math
from datetime import date
from itertools import pairwise
from typing import Literal

from pydantic import BaseModel, Field, FiniteFloat
from scipy.special import ndtr
from sqlalchemy import select

from app.db.models import DailySkewRow, get_session, serialize_writes

TENORS = (14, 30, 60, 90)


def treasury_rate(series: list[dict], dte: int, today: date) -> tuple[float | None, str]:
    nodes = {"DGS1MO": 30, "DGS2MO": 60, "DGS3MO": 90}
    curves = {}
    for row in series:
        days = nodes.get(row.get("series_id"))
        if not days:
            continue
        try:
            day = date.fromisoformat(row["as_of_date"])
            rate = float(row["value"]) / 100
        except (TypeError, KeyError, ValueError):
            continue
        if 0 <= (today - day).days <= 7 and -0.05 <= rate <= 0.5:
            curves.setdefault(day, {})[days] = rate
    for day in sorted(curves, reverse=True):
        curve = curves[day]
        t = min(90, max(30, dte))
        lo, hi = (30, 60) if t <= 60 else (60, 90)
        if t in curve:
            return curve[t], f"FRED · {day}"
        if lo in curve and hi in curve:
            return curve[lo] + (curve[hi] - curve[lo]) * (t - lo) / (hi - lo), f"FRED · {day}"
    return None, "Estimated"


def skew_rank(symbol: str, day: date, expiry: str, dte: int, skew: float) -> dict:
    """One observation per symbol, quote session and actual maturity bucket."""
    tenor = min(TENORS, key=lambda t: abs(t - dte))
    if not math.isfinite(skew) or abs(tenor - dte) > tenor / 2:
        return {"percentile": None, "samples": 0}
    key = (symbol, day.isoformat(), tenor)
    with get_session() as db:
        serialize_writes(db, DailySkewRow)
        history = list(
            db.scalars(
                select(DailySkewRow.skew)
                .where(
                    DailySkewRow.symbol == symbol,
                    DailySkewRow.tenor == tenor,
                    DailySkewRow.session_date < key[1],
                )
                .order_by(DailySkewRow.session_date.desc())
                .limit(252)
            )
        )
        if db.get(DailySkewRow, key) is None:
            db.add(DailySkewRow(symbol=symbol, session_date=key[1], tenor=tenor, expiry=expiry, skew=skew))
            db.commit()
    n = len(history)
    pct = 100 * sum(v <= skew for v in history) / n if n >= 20 else None
    return {"percentile": round(pct, 1) if pct is not None else None, "samples": n, "tenor": tenor}


class Leg(BaseModel):
    kind: Literal["call", "put"]
    side: Literal[-1, 1]
    strike: FiniteFloat = Field(gt=0, le=1e8)
    premium: FiniteFloat = Field(ge=0, le=1e8)


class Payoff(BaseModel):
    legs: list[Leg] = Field(min_length=2, max_length=4)
    spot: FiniteFloat = Field(gt=0.0001, le=1e8)
    iv: FiniteFloat = Field(gt=0.0001, le=5)
    days: int = Field(ge=1, le=1095)
    rate: FiniteFloat = Field(ge=-0.05, le=0.5)
    dividend: FiniteFloat = Field(ge=0, le=1)


def payoff(data: Payoff) -> dict:
    """Integrate positive piecewise-linear intervals under one lognormal expiry distribution."""
    if sum(leg.side for leg in data.legs if leg.kind == "call") != 0:
        raise ValueError("Choose balanced call legs for a capped payoff")
    t = data.days / 365
    mean = math.log(data.spot) + (data.rate - data.dividend - data.iv**2 / 2) * t
    debit = sum(leg.side * leg.premium for leg in data.legs)

    def cdf(price):
        return float(ndtr((math.log(price) - mean) / (data.iv * math.sqrt(t)))) if price > 0 else 0.0

    def pnl(price):
        return round(
            sum(
                leg.side * max(0, price - leg.strike if leg.kind == "call" else leg.strike - price)
                for leg in data.legs
            )
            - debit,
            8,
        )

    knots = sorted({leg.strike for leg in data.legs})
    edges = [0.0, *knots]
    roots = []
    prob = 1 - cdf(knots[-1]) if pnl(knots[-1]) > 0 else 0.0
    for a, b in pairwise(edges):
        left, right = pnl(a), pnl(b)
        if left * right < 0:
            root = a - left * (b - a) / (right - left)
            roots.append(root)
            if left > 0:
                b = root
            else:
                a = root
        if max(left, right) > 0:
            prob += cdf(b) - cdf(a)
    xs = sorted({min(knots[0], data.spot) * 0.93, *knots, *roots, max(knots[-1], data.spot) * 1.07})
    return {
        "debit": round(debit, 4),
        "pop": round(prob * 100, 2),
        "max_pnl": max(map(pnl, edges)),
        "min_pnl": min(map(pnl, edges)),
        "points": [{"price": x, "pnl": pnl(x)} for x in xs],
    }
