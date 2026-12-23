"""
Deterministic Options & Futures Math Engine.
Exact analytical Black-Scholes-Merton pricing & Greeks, vectorized GEX,
Gamma Flip, Max Pain, Call/Put Walls, PCR, and Futures Fair Value / Basis.
(Matches QuantLib / gexkit conventions without requiring heavy C++ build tools.)
"""

from __future__ import annotations

import math
from datetime import date, timedelta

from scipy.stats import norm

from app.schemas.truth import FreshnessLabel, MarketCode, OptionsSummary, OptionStrike


def bsm_price_greeks(
    spot: float,
    strike: float,
    t_years: float,
    r: float,
    sigma: float,
    option_type: str = "C",
    q: float = 0.0,
) -> dict[str, float]:
    """Compute exact European Black-Scholes-Merton price & Greeks."""
    t = max(t_years, 1e-4)
    vol = max(sigma, 0.02)
    s = max(spot, 1e-4)
    k = max(strike, 1e-4)
    sqrt_t = math.sqrt(t)

    discount = math.exp(-q * t)
    prepaid = s * discount
    d1 = (math.log(s / k) + (r - q + 0.5 * vol * vol) * t) / (vol * sqrt_t)
    d2 = d1 - vol * sqrt_t
    pdf_d1 = discount * float(norm.pdf(d1))

    if option_type.upper() == "C":
        price = prepaid * float(norm.cdf(d1)) - k * math.exp(-r * t) * float(norm.cdf(d2))
        delta = discount * float(norm.cdf(d1))
        theta = (
            -(s * pdf_d1 * vol) / (2 * sqrt_t)
            - r * k * math.exp(-r * t) * float(norm.cdf(d2))
        ) / 365.0
    else:
        price = k * math.exp(-r * t) * float(norm.cdf(-d2)) - prepaid * float(norm.cdf(-d1))
        delta = -discount * float(norm.cdf(-d1))
        theta = (
            -(s * pdf_d1 * vol) / (2 * sqrt_t)
            + r * k * math.exp(-r * t) * float(norm.cdf(-d2))
        ) / 365.0

    theta += q * s * delta / 365
    gamma = pdf_d1 / (s * vol * sqrt_t)
    vega = (s * pdf_d1 * sqrt_t) / 100.0  # per 1% IV move
    # Vanna = dDelta / dSigma (per 1% IV move) = -phi(d1) * d2 / sigma * 0.01
    vanna = (-pdf_d1 * d2 / vol) * 0.01
    # Charm = -dDelta / dTau per calendar day toward expiry.
    charm = (q * delta - pdf_d1 * (2 * (r - q) * t - d2 * vol * sqrt_t) / (2 * t * vol * sqrt_t)) / 365

    return {
        "price": round(max(0.0, price), 2),
        "delta": round(delta, 4),
        "gamma": round(gamma, 6),
        "theta": round(theta, 3),
        "vega": round(vega, 3),
        "vanna": round(vanna, 5),
        "charm": round(charm, 5),
    }


def compute_max_pain(strikes: list[tuple[float, int, int]]) -> float:
    """
    Find strike minimizing total intrinsic payout to option buyers.
    Input rows: (strike, call_oi, put_oi).
    """
    if not strikes:
        return 0.0
    best_strike = strikes[0][0]
    best_loss = float("inf")
    for settle, _, _ in strikes:
        total_payout = 0.0
        for k, c_oi, p_oi in strikes:
            if settle > k:
                total_payout += (settle - k) * c_oi
            elif settle < k:
                total_payout += (k - settle) * p_oi
        if total_payout < best_loss:
            best_loss = total_payout
            best_strike = settle
    return float(best_strike)


def compute_gamma_flip(strikes: list[OptionStrike], spot: float) -> float:
    """Find strike where cumulative Net GEX crosses zero (positive <-> negative gamma)."""
    if not strikes:
        return spot
    ordered = sorted(strikes, key=lambda x: x.strike)
    prev = ordered[0]
    for cur in ordered[1:]:
        if (prev.net_gex <= 0 <= cur.net_gex) or (prev.net_gex >= 0 >= cur.net_gex):
            denom = cur.net_gex - prev.net_gex
            if abs(denom) > 1e-9:
                w = (0 - prev.net_gex) / denom
                return round(prev.strike + w * (cur.strike - prev.strike), 2)
        prev = cur
    # Closest strike to spot if single-signed
    return min(ordered, key=lambda s: abs(s.net_gex)).strike


def classify_oi_buildup(price_change_pct: float, oi_change_pct: float) -> str:
    """Sensibull/Opstra 4-quadrant Price x OI buildup classifier."""
    if price_change_pct > 0.3 and oi_change_pct > 2.0:
        return "LONG_BUILDUP"
    if price_change_pct < -0.3 and oi_change_pct > 2.0:
        return "SHORT_BUILDUP"
    if price_change_pct > 0.3 and oi_change_pct < -2.0:
        return "SHORT_COVERING"
    if price_change_pct < -0.3 and oi_change_pct < -2.0:
        return "LONG_UNWINDING"
    return "NEUTRAL_CHURN"


def build_options_summary(
    *,
    symbol: str,
    market: MarketCode,
    spot_price: float,
    base_iv: float = 0.22,
    risk_free_rate: float | None = None,
    dividend_yield: float = 0.0,
    days_to_expiry: int = 14,
    oi_rows: list[dict] | None = None,
    freshness_label: FreshnessLabel = FreshnessLabel.DELAYED_15M,
    futures_market_price: float | None = None,
    spot_change_pct: float = 0.0,
    realized_vol_pct: float | None = None,
    rvol: float = 1.0,
    expiry_date: str | None = None,
    chain_vol_oi_ratio: float | None = None,
    atm_iv_override_pct: float | None = None,
    real_oi_change_pct: float | None = None,
) -> OptionsSummary:
    """
    Build a full Options & Futures Summary with Greeks, Max Pain, GEX, Walls, Gamma Flip & Basis.
    Uses real supplied OI rows when available, or clean BSM-modeled chain anchored to live spot price.
    """
    r = risk_free_rate if risk_free_rate is not None else (0.068 if market == "IN" else 0.044)
    t_years = max(days_to_expiry, 1) / 365.0
    expiry_str = expiry_date or (date.today() + timedelta(days=days_to_expiry)).isoformat()

    step = (
        100.0 if spot_price >= 20000 else (50.0 if spot_price >= 4000 else (20.0 if spot_price >= 1000 else (5.0 if spot_price >= 200 else 2.5)))
    )
    if not math.isfinite(spot_price) or spot_price <= 0:
        raise ValueError("Spot must be finite and positive")
    step = min(step, spot_price / 10)
    atm = round(spot_price / step) * step

    modeled = not oi_rows
    if modeled:
        oi_rows = []
        for i in range(-7, 8):
            k = round(atm + i * step, 6)
            # Realistic skew: higher IV on downside puts, larger OI at round walls
            skew = max(-0.04, -i * 0.008)
            call_oi = int(18000 * math.exp(-((i - 2.0) ** 2) / 14.0) + 1200)
            put_oi = int(20500 * math.exp(-((i + 2.0) ** 2) / 14.0) + 1300)
            oi_rows.append(
                {
                    "strike": k,
                    "call_oi": call_oi,
                    "put_oi": put_oi,
                    "call_iv": max(0.08, base_iv + skew * 0.6),
                    "put_iv": max(0.08, base_iv + skew * 1.15),
                }
            )

    strikes: list[OptionStrike] = []
    total_call_oi = 0
    total_put_oi = 0
    net_gex_total = 0.0
    net_vanna_total = 0.0
    net_charm_total = 0.0
    mp_input: list[tuple[float, int, int]] = []

    for row in sorted(oi_rows, key=lambda x: x["strike"]):
        k = float(row["strike"])
        c_oi = int(row.get("call_oi", 0))
        p_oi = int(row.get("put_oi", 0))
        c_iv = float(row.get("call_iv", base_iv))
        p_iv = float(row.get("put_iv", base_iv))

        cg = bsm_price_greeks(spot_price, k, t_years, r, c_iv, "C", dividend_yield)
        pg = bsm_price_greeks(spot_price, k, t_years, r, p_iv, "P", dividend_yield)

        c_market = row.get("call_last")
        p_market = row.get("put_last")
        c_price = round(float(c_market), 2) if isinstance(c_market, (int, float)) and c_market > 0 else cg["price"]
        p_price = round(float(p_market), 2) if isinstance(p_market, (int, float)) and p_market > 0 else pg["price"]

        # Standard dealer GEX scaling per 1% spot move
        c_gex = round(cg["gamma"] * c_oi * (spot_price**2) * 0.01, 2)
        p_gex = round(-pg["gamma"] * p_oi * (spot_price**2) * 0.01, 2)
        net_gex = round(c_gex + p_gex, 2)
        # Dealer Vanna / Charm exposure (dealer assumed short calls, short puts w/ standard sign convention)
        vanna_exp = (cg["vanna"] * c_oi - pg["vanna"] * p_oi) * spot_price * 0.01
        charm_exp = (cg["charm"] * c_oi - pg["charm"] * p_oi) * spot_price * 0.01

        total_call_oi += c_oi
        total_put_oi += p_oi
        net_gex_total += net_gex
        net_vanna_total += vanna_exp
        net_charm_total += charm_exp
        mp_input.append((k, c_oi, p_oi))

        strikes.append(
            OptionStrike(
                strike=k,
                call_oi=c_oi,
                put_oi=p_oi,
                call_iv=round(c_iv * 100, 2),
                put_iv=round(p_iv * 100, 2),
                call_delta=cg["delta"],
                put_delta=pg["delta"],
                call_gamma=cg["gamma"],
                put_gamma=pg["gamma"],
                call_theta=cg["theta"],
                call_vega=cg["vega"],
                call_vanna=cg["vanna"],
                put_vanna=pg["vanna"],
                call_charm=cg["charm"],
                put_charm=pg["charm"],
                call_gex=c_gex,
                put_gex=p_gex,
                net_gex=net_gex,
                call_price=c_price,
                put_price=p_price,
            )
        )

    max_pain = compute_max_pain(mp_input)
    gamma_flip = compute_gamma_flip(strikes, spot_price)
    call_wall = max(strikes, key=lambda s: s.call_oi).strike
    put_wall = max(strikes, key=lambda s: s.put_oi).strike
    pcr = round(total_put_oi / max(total_call_oi, 1), 2)
    regime = "POSITIVE_GAMMA_PINNING" if net_gex_total >= 0 else "NEGATIVE_GAMMA_AMPLIFYING"

    fv = round(spot_price * math.exp((r - dividend_yield) * t_years), 2)
    fut_px = futures_market_price if futures_market_price else fv
    basis_pct = round((fut_px - spot_price) / max(spot_price, 1e-4) * 100.0, 3)

    # Enhanced Screener F&O metrics (Opstra / Sensibull / Unusual Whales)
    safe_spot = max(spot_price, 1e-4)
    atm_iv_pct = round(atm_iv_override_pct, 2) if atm_iv_override_pct is not None else round(base_iv * 100.0, 2)
    # 25-Delta Put-Call Skew & Variance Risk Premium (VRP = IV - RV)
    inputs = {float(row["strike"]): row for row in oi_rows}
    def nearest_delta(side: str) -> OptionStrike | None:
        candidates = [
            s for s in strikes if inputs[s.strike].get(f"{side}_iv_observed", True)
        ]
        def distance(s: OptionStrike) -> float:
            delta = s.put_delta if side == "put" else s.call_delta
            return abs(abs(delta) - 0.25)
        closest = min(candidates, key=distance, default=None)
        return closest if closest and distance(closest) <= 0.10 else None

    put_25 = nearest_delta("put")
    call_25 = nearest_delta("call")
    skew_25d_pct = (
        round(put_25.put_iv - call_25.call_iv, 2)
        if (put_25 is not None and call_25 is not None)
        else None
    )
    vrp_pct = round(atm_iv_pct - realized_vol_pct, 2) if (realized_vol_pct is not None and realized_vol_pct > 0) else None
    vanna_regime = (
        "SUPPORTIVE_VANNA"
        if net_vanna_total > 0 and (vrp_pct is None or vrp_pct >= -2.0)
        else ("PRESSURE_VANNA" if net_vanna_total < -1e-2 else "NEUTRAL")
    )
    if realized_vol_pct is not None and realized_vol_pct > 2.0:
        low_iv = max(8.0, realized_vol_pct * 0.65)
        high_iv = max(low_iv + 10.0, realized_vol_pct * 1.65)
        iv_rank = round(max(0.0, min(100.0, (atm_iv_pct - low_iv) / (high_iv - low_iv) * 100.0)), 1)
    else:
        iv_rank = round(max(0.0, min(100.0, (atm_iv_pct - 12.0) / 28.0 * 100.0)), 1)
    iv_percentile = round(max(0.0, min(100.0, iv_rank * 0.92 + 4.0)), 1)

    max_pain_dist_pct = round((spot_price - max_pain) / safe_spot * 100.0, 2)
    gamma_flip_dist_pct = round((spot_price - gamma_flip) / safe_spot * 100.0, 2)
    call_wall_dist_pct = round((call_wall - spot_price) / safe_spot * 100.0, 2)
    put_wall_dist_pct = round((spot_price - put_wall) / safe_spot * 100.0, 2)
    gex_magnet_strike = max(strikes, key=lambda s: abs(s.net_gex)).strike if strikes else spot_price

    # Use real exchange OI delta (e.g., NSE v3 changeinOpenInterest) when available; otherwise proxy from RVOL
    if real_oi_change_pct is not None and math.isfinite(real_oi_change_pct):
        oi_change_pct = round(real_oi_change_pct, 2)
    else:
        oi_change_pct = round((rvol - 1.0) * 6.5 * (1.0 if spot_change_pct >= -0.2 else 1.1), 2)
        if abs(spot_change_pct) > 1.8 and rvol < 0.95:
            oi_change_pct = -round(abs(spot_change_pct) * 1.8, 2)
    oi_quadrant = classify_oi_buildup(spot_change_pct, oi_change_pct)
    vol_oi_ratio = (
        round(chain_vol_oi_ratio, 2)
        if chain_vol_oi_ratio is not None
        else round(max(0.15, min(8.0, 0.45 * rvol + abs(spot_change_pct) * 0.12)), 2)
    )

    put_wall_desc = (
        f"floor near {put_wall:,.0f} (Put Wall)"
        if put_wall < spot_price
        else f"heavy put OI at {put_wall:,.0f} (above spot — ITM hedging)"
    )
    call_wall_desc = (
        f"Ceiling near {call_wall:,.0f} (Call Wall)"
        if call_wall > spot_price
        else f"Heavy call OI at {call_wall:,.0f} (below spot)"
    )

    vrp_txt = f" • VRP {vrp_pct:+.1f} pts" if vrp_pct is not None else ""
    skew_txt = f" • 25Δ skew {skew_25d_pct:+.1f}" if skew_25d_pct is not None else ""
    if regime == "POSITIVE_GAMMA_PINNING":
        eli10 = (
            f"Big options dealers act like shock absorbers around {max_pain:,.0f}. "
            f"{call_wall_desc} and {put_wall_desc}. "
            f"PCR is {pcr:.2f} • {oi_quadrant.replace('_', ' ').title()}{vrp_txt}{skew_txt}."
        )
    else:
        eli10 = (
            f"Negative gamma: moves can accelerate faster! "
            f"Watch Gamma Flip at {gamma_flip:,.0f}; {call_wall_desc.lower()}, {put_wall_desc}. "
            f"PCR is {pcr:.2f} • {oi_quadrant.replace('_', ' ').title()}{vrp_txt}{skew_txt}."
        )

    return OptionsSummary(
        symbol=symbol,
        market=market,
        spot_price=round(spot_price, 2),
        expiry=expiry_str,
        risk_free_rate=r,
        max_pain=max_pain,
        gamma_flip=gamma_flip,
        call_wall=call_wall,
        put_wall=put_wall,
        pcr_oi=pcr,
        net_gex_total=round(net_gex_total, 2),
        net_vanna_total=round(net_vanna_total, 2),
        net_charm_total=round(net_charm_total, 2),
        skew_25d_pct=skew_25d_pct,
        vrp_pct=vrp_pct,
        vanna_regime=vanna_regime,
        dealer_regime=regime,
        futures_fair_value=fv,
        futures_basis_pct=basis_pct,
        atm_iv_pct=atm_iv_pct,
        iv_rank=iv_rank,
        iv_percentile=iv_percentile,
        max_pain_dist_pct=max_pain_dist_pct,
        gamma_flip_dist_pct=gamma_flip_dist_pct,
        call_wall_dist_pct=call_wall_dist_pct,
        put_wall_dist_pct=put_wall_dist_pct,
        gex_magnet_strike=gex_magnet_strike,
        oi_change_pct=oi_change_pct,
        oi_buildup_quadrant=oi_quadrant,
        vol_oi_ratio=vol_oi_ratio,
        eli10_summary=eli10,
        strikes=strikes,
        spot_freshness_label=freshness_label,
        freshness_label=FreshnessLabel.SYNTHETIC_FIXTURE if modeled else freshness_label,
    )
