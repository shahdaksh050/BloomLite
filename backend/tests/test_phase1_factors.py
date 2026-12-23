"""Unit tests for Phase 1 Institutional Alpha Factors (SEC XBRL, PEAD/SUE, NSE Flows/Delivery, 12-1 Mom/EWMA Vol)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import numpy as np
import pandas as pd

from app.adapters.earnings_adapter import parse_earnings_payload
from app.adapters.edgar_xbrl import parse_companyfacts_factors
from app.adapters.india_feeds import parse_nse_bhavcopy_delivery, parse_nse_fii_dii
from app.screener.engine import PRESET_MAP, filter_and_sort_screener
from app.screener.technicals import compute_technicals


def _xbrl_fact(val: float, *, start: str | None, end: str, filed: str, form: str = "10-K") -> dict:
    row = {"val": val, "end": end, "filed": filed, "form": form}
    if start is not None:
        row["start"] = start
    return row


def test_edgar_xbrl_point_in_time_and_piotroski():
    payload = {
        "facts": {
            "us-gaap": {
                "Revenues": {
                    "units": {
                        "USD": [
                            _xbrl_fact(1000, start="2024-01-01", end="2024-12-31", filed="2025-02-15"),
                            _xbrl_fact(1200, start="2025-01-01", end="2025-12-31", filed="2026-02-15"),
                            # Future filing that must NOT leak when as_of_date=2026-06-01
                            _xbrl_fact(9999, start="2026-01-01", end="2026-12-31", filed="2027-02-15"),
                        ]
                    }
                },
                "CostOfRevenue": {
                    "units": {
                        "USD": [
                            _xbrl_fact(600, start="2024-01-01", end="2024-12-31", filed="2025-02-15"),
                            _xbrl_fact(660, start="2025-01-01", end="2025-12-31", filed="2026-02-15"),
                        ]
                    }
                },
                "NetIncomeLoss": {
                    "units": {
                        "USD": [
                            _xbrl_fact(100, start="2024-01-01", end="2024-12-31", filed="2025-02-15"),
                            _xbrl_fact(150, start="2025-01-01", end="2025-12-31", filed="2026-02-15"),
                        ]
                    }
                },
                "NetCashProvidedByUsedInOperatingActivities": {
                    "units": {
                        "USD": [
                            _xbrl_fact(180, start="2025-01-01", end="2025-12-31", filed="2026-02-15"),
                        ]
                    }
                },
                "Assets": {
                    "units": {
                        "USD": [
                            _xbrl_fact(2000, start=None, end="2024-12-31", filed="2025-02-15"),
                            _xbrl_fact(2100, start=None, end="2025-12-31", filed="2026-02-15"),
                            _xbrl_fact(5000, start=None, end="2026-12-31", filed="2027-02-15"),
                        ]
                    }
                },
                "AssetsCurrent": {
                    "units": {
                        "USD": [
                            _xbrl_fact(500, start=None, end="2024-12-31", filed="2025-02-15"),
                            _xbrl_fact(600, start=None, end="2025-12-31", filed="2026-02-15"),
                        ]
                    }
                },
                "LiabilitiesCurrent": {
                    "units": {
                        "USD": [
                            _xbrl_fact(300, start=None, end="2024-12-31", filed="2025-02-15"),
                            _xbrl_fact(300, start=None, end="2025-12-31", filed="2026-02-15"),
                        ]
                    }
                },
                "LongTermDebt": {
                    "units": {
                        "USD": [
                            _xbrl_fact(400, start=None, end="2024-12-31", filed="2025-02-15"),
                            _xbrl_fact(300, start=None, end="2025-12-31", filed="2026-02-15"),
                        ]
                    }
                },
                "WeightedAverageNumberOfDilutedSharesOutstanding": {
                    "units": {
                        "shares": [
                            _xbrl_fact(100, start="2024-01-01", end="2024-12-31", filed="2025-02-15"),
                            _xbrl_fact(98, start="2025-01-01", end="2025-12-31", filed="2026-02-15"),
                        ]
                    }
                },
            }
        }
    }
    res = parse_companyfacts_factors(payload, symbol="ACME", as_of_date=date(2026, 6, 1))
    assert res["has_xbrl"] is True
    assert res["xbrl_fy"] == 2025  # 2026 filing excluded!
    assert res["xbrl_filed_date"] == "2026-02-15"
    # Gross Profit = 1200 - 660 = 540; 540 / 2100 = 25.71%
    assert res["novy_marx_gross_prof_pct"] == 25.71
    # Accruals = (150 - 180) / 2100 = -1.43% (cash-backed!)
    assert res["accrual_ratio_pct"] == -1.43
    assert res["asset_growth_yoy_pct"] == 5.0
    assert res["piotroski_xbrl_checks"] == 9
    assert res["piotroski_xbrl_score"] == 9


def test_edgar_xbrl_handles_missing_cogs_honestly():
    payload = {
        "facts": {
            "us-gaap": {
                "Assets": {"units": {"USD": [_xbrl_fact(1000, start=None, end="2025-12-31", filed="2026-02-10")]}},
                "NetIncomeLoss": {"units": {"USD": [_xbrl_fact(50, start="2025-01-01", end="2025-12-31", filed="2026-02-10")]}},
            }
        }
    }
    res = parse_companyfacts_factors(payload, symbol="BANK", as_of_date=date(2026, 6, 1))
    assert res["has_xbrl"] is True
    assert res["novy_marx_gross_prof_pct"] is None
    assert res["piotroski_xbrl_checks"] == 1
    assert res["piotroski_xbrl_score"] == 1


def test_earnings_pead_sue_no_lookahead():
    now = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
    idx = [
        now + timedelta(days=28),  # future quarter (must NOT enter SUE)
        now - timedelta(days=15),  # latest reported (in PEAD window!)
        now - timedelta(days=105),
        now - timedelta(days=195),
        now - timedelta(days=285),
    ]
    ed = pd.DataFrame(
        {
            "EPS Estimate": [1.60, 1.40, 1.30, 1.20, 1.10],
            "Reported EPS": [None, 1.65, 1.34, 1.19, 1.12],
            "Surprise(%)": [None, 17.86, 3.08, -0.83, 1.82],
        },
        index=idx,
    )
    revs = pd.DataFrame({"upLast30days": [12, 8], "downLast30days": [2, 1]}, index=["0y", "+1y"])
    trend = pd.DataFrame({"current": [6.50, 7.20], "30daysAgo": [6.00, 6.90]}, index=["0y", "+1y"])

    out = parse_earnings_payload(earnings_dates=ed, eps_revisions=revs, eps_trend=trend, now_utc=now)
    assert out["has_earnings_data"] is True
    assert out["days_to_next_earnings"] == 28
    assert out["days_since_earnings"] == 15
    assert out["in_pead_window"] is True
    assert out["sue_score"] is not None and out["sue_score"] > 1.0
    assert out["eps_rev_breadth_30d"] == round((12 - 2) / 14, 2)
    assert out["eps_trend_30d_pct"] == 8.33
    assert out["pead_signal"] == "POSITIVE_DRIFT"


def test_nse_fii_dii_and_bhavcopy_delivery_parsers():
    fii_payload = [
        {"category": "DII", "date": "21-Dec-2026", "buyValue": "14200.50", "sellValue": "11100.00", "netValue": "3100.50"},
        {"category": "FII/FPI", "date": "21-Dec-2026", "buyValue": "9800.00", "sellValue": "12400.25", "netValue": "-2600.25"},
    ]
    flows = parse_nse_fii_dii(fii_payload)
    assert flows["available"] is True
    assert flows["fii_net_cr"] == -2600.25
    assert flows["dii_net_cr"] == 3100.50
    assert flows["combined_net_cr"] == 500.25
    assert flows["flow_regime"] == "DII_ABSORBING_FII"
    assert parse_nse_fii_dii([])["available"] is False

    csv_text = (
        "SYMBOL, SERIES, DATE1, PREV_CLOSE, OPEN_PRICE, HIGH_PRICE, LOW_PRICE, LAST_PRICE, CLOSE_PRICE, AVG_PRICE, TTL_TRD_QNTY, TURNOVER_LACS, NO_OF_TRADES, DELIV_QTY, DELIV_PER\n"
        "RELIANCE, EQ, 21-Dec-2026, 1280, 1285, 1295, 1278, 1292, 1290, 1288, 1000000, 12880, 50000, 615000, 61.50\n"
        "RELIANCE, BE, 21-Dec-2026, 1280, 1285, 1295, 1278, 1292, 1290, 1288, 5000, 60, 100, 5000, 100.00\n"
        "BADROW, EQ, 21-Dec-2026, 10, 10, 10, 10, 10, 10, 10, 100, 1, 1, 10, 150.00\n"
    )
    deliv = parse_nse_bhavcopy_delivery(csv_text, symbols_filter={"RELIANCE.NS", "BADROW.NS"})
    assert list(deliv.keys()) == ["RELIANCE.NS"]
    assert deliv["RELIANCE.NS"]["delivery_pct"] == 61.5
    assert deliv["RELIANCE.NS"]["delivery_qty"] == 615000
    assert deliv["RELIANCE.NS"]["delivery_date"] == "2026-12-21"


def test_technicals_skip_month_momentum_and_ewma_vol_scaling():
    # Steady uptrend for 240 days, then sharp 1M crash -> mom_12_1 stays strongly positive!
    days = 265
    prices = [100.0]
    for i in range(1, days):
        if i < days - 21:
            prices.append(prices[-1] * 1.003)
        else:
            prices.append(prices[-1] * 0.992)
    c = np.array(prices)
    df = pd.DataFrame(
        {"Open": c, "High": c * 1.005, "Low": c * 0.995, "Close": c, "Volume": np.full(days, 1_000_000)}
    )
    snap = compute_technicals(df, bench_ret_3m=2.0)
    assert snap["mom_12_1_pct"] is not None and snap["mom_12_1_pct"] > 50.0
    assert snap["mom_6_1_pct"] is not None and snap["mom_6_1_pct"] > 20.0
    assert snap["ewma_vol_ann_pct"] > 4.0
    assert 0.25 <= snap["vol_scale_factor"] <= 2.0
    assert -4.0 <= snap["frac_diff_z"] <= 4.0

    # High-volatility series should receive smaller vol_scale_factor
    rng = np.random.default_rng(1)
    wild = 100.0 * np.cumprod(1 + rng.normal(0, 0.04, size=265))
    df_wild = pd.DataFrame(
        {"Open": wild, "High": wild * 1.01, "Low": wild * 0.99, "Close": wild, "Volume": np.full(265, 1_000_000)}
    )
    snap_wild = compute_technicals(df_wild)
    assert snap_wild["ewma_vol_ann_pct"] > snap["ewma_vol_ann_pct"]
    assert snap_wild["vol_scale_factor"] < snap["vol_scale_factor"]


def test_phase1_screener_presets():
    assert {"pead_drift", "novy_marx_quality", "india_accumulation"} <= PRESET_MAP.keys()
    sample_rows = [
        {
            "symbol": "NVDA", "name": "NVIDIA", "market": "US", "sector": "SEMICONDUCTORS", "sector_name": "Semis",
            "data_status": "VERIFIED", "in_watchlist": False, "has_active_shock": False,
            "minervini_pass": False, "minervini_score": 5, "squeeze_on": False, "rvol": 1.2,
            "quality_score": 82, "rsi_14": 60, "oil_beta": -0.1, "dealer_regime": "POSITIVE_GAMMA_PINNING",
            "technical_rating": "BUY", "signal_action": "BULLISH", "conviction": 72,
            "pead_signal": "POSITIVE_DRIFT", "sue_score": 1.8, "eps_rev_breadth_30d": 0.6,
            "novy_marx_gross_prof_pct": 38.5, "accrual_ratio_pct": -3.2,
            "delivery_pct": None, "tech_score": 30,
        },
        {
            "symbol": "RELIANCE.NS", "name": "Reliance", "market": "IN", "sector": "ENERGY", "sector_name": "Energy",
            "data_status": "VERIFIED", "in_watchlist": False, "has_active_shock": False,
            "minervini_pass": False, "minervini_score": 4, "squeeze_on": False, "rvol": 1.1,
            "quality_score": 68, "rsi_14": 54, "oil_beta": 0.4, "dealer_regime": "POSITIVE_GAMMA_PINNING",
            "technical_rating": "BUY", "signal_action": "NEUTRAL_WATCH", "conviction": 55,
            "pead_signal": "NEUTRAL", "sue_score": 0.1, "eps_rev_breadth_30d": 0.0,
            "novy_marx_gross_prof_pct": None, "accrual_ratio_pct": None,
            "delivery_pct": 58.4, "tech_score": 18,
        },
    ]
    m1, _, e1 = filter_and_sort_screener(sample_rows, preset="pead_drift")
    assert e1 is None and [r["symbol"] for r in m1] == ["NVDA"]
    m2, _, e2 = filter_and_sort_screener(sample_rows, preset="novy_marx_quality")
    assert e2 is None and [r["symbol"] for r in m2] == ["NVDA"]
    m3, _, e3 = filter_and_sort_screener(sample_rows, preset="india_accumulation")
    assert e3 is None and [r["symbol"] for r in m3] == ["RELIANCE.NS"]
