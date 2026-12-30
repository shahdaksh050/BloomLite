"""
Unified BloomLite Screener Engine.
Combines:
- Fundamental & Valuation (Screener.in / Koyfin / Tickertape / Trendlyne / Simply Wall St)
- Technical & Momentum (TradingView 2.0 / Finviz Elite / Chartink / Minervini)
- Options / F&O & Smart Money (Sensibull / Opstra / Unusual Whales)
- God's Eye Geopolitics & Trust Firewall (BloomLite Exclusive)

Includes a STRICT zero-eval recursive-descent AST formula parser.
"""

from __future__ import annotations

import csv
import io
import math
import re
from dataclasses import dataclass
from typing import Any

import pandas as pd

from app.derivatives.options_engine import build_options_summary
from app.impact_engine.knowledge_graph import ASSET_MAP, SECTOR_MAP
from app.schemas.truth import (
    DataStatus,
    FreshnessLabel,
    MarketQuote,
    RegimeCode,
    SourceTier,
    TradeSignal,
    VerifiedEvent,
)
from app.screener.fundamentals import compute_fundamentals_snapshot
from app.screener.technicals import compute_technicals

# Friendly aliases mapped strictly to whitelisted row fields
FIELD_ALIASES: dict[str, str] = {
    # Identity / Meta
    "symbol": "symbol",
    "ticker": "symbol",
    "market": "market",
    "sector": "sector",
    "status": "data_status",
    "freshness": "freshness_label",
    # Price & Performance
    "price": "price",
    "current price": "price",
    "close": "price",
    "change": "perf_1d_pct",
    "1d": "perf_1d_pct",
    "perf_1d": "perf_1d_pct",
    "1w": "perf_1w_pct",
    "perf_1w": "perf_1w_pct",
    "1m": "perf_1m_pct",
    "perf_1m": "perf_1m_pct",
    "3m": "perf_3m_pct",
    "perf_3m": "perf_3m_pct",
    "6m": "perf_6m_pct",
    "1y": "perf_1y_pct",
    "rvol": "rvol",
    "rel vol": "rvol",
    "volume ratio": "rvol",
    "gap": "gap_pct",
    # Technicals
    "rsi": "rsi_14",
    "rsi14": "rsi_14",
    "adx": "adx_14",
    "atr": "atr_pct",
    "atr_pct": "atr_pct",
    "bb_width": "bb_width_pct",
    "squeeze": "squeeze_on",
    "ema_stack": "ema_stack",
    "ema20_dist": "dist_ema20_pct",
    "ema50_dist": "dist_ema50_pct",
    "ema200_dist": "dist_ema200_pct",
    "dist_52h": "dist_52w_high_pct",
    "from_52w_high": "dist_52w_high_pct",
    "dist_52l": "dist_52w_low_pct",
    "rs": "rs_rank",
    "rs_rank": "rs_rank",
    "rs_3m": "rs_vs_bench_3m",
    "minervini": "minervini_score",
    "tech_score": "tech_score",
    "rating": "technical_rating",
    "macd_state": "macd_state",
    "cross": "golden_death_cross",
    "zscore": "z_score_20",
    "z_score": "z_score_20",
    "vol_ann": "annualized_vol_pct",
    "ewma_vol": "ewma_vol_ann_pct",
    "vol_scale": "vol_scale_factor",
    "mom_12_1": "mom_12_1_pct",
    "mom_6_1": "mom_6_1_pct",
    "frac_diff": "frac_diff_z",
    "drawdown": "max_drawdown_90d_pct",
    # SEC EDGAR XBRL (Point-in-Time T1)
    "gross_prof": "novy_marx_gross_prof_pct",
    "novy_marx": "novy_marx_gross_prof_pct",
    "piotroski_xbrl": "piotroski_xbrl_score",
    "accrual_ratio": "accrual_ratio_pct",
    "asset_growth": "asset_growth_yoy_pct",
    "share_dilution": "share_dilution_yoy_pct",
    # PEAD / Earnings Surprise & Analyst Revisions
    "sue": "sue_score",
    "eps_surprise": "eps_surprise_pct",
    "rev_breadth": "eps_rev_breadth_30d",
    "eps_trend": "eps_trend_30d_pct",
    "pead": "pead_signal",
    "days_to_earnings": "days_to_next_earnings",
    # India NSE Smart Money
    "delivery": "delivery_pct",
    "delivery_pct": "delivery_pct",
    # Phase 2/3 Quantitative Alpha, Empirical Betas & Sizing
    "alpha_z": "alpha_zscore",
    "alpha_zscore": "alpha_zscore",
    "triangulation": "triangulation_score",
    "kelly_pos": "suggested_position_pct",
    "oil_beta_emp": "oil_beta_emp",
    "mkt_beta_emp": "market_beta_emp",
    "vrp": "vrp_pct",
    "skew_25d": "skew_25d_pct",
    # Fundamentals
    "market_cap": "market_cap_display",
    "mkt_cap": "market_cap_display",
    "pe": "pe_ttm",
    "pe_ttm": "pe_ttm",
    "fwd_pe": "forward_pe",
    "forward_pe": "forward_pe",
    "peg": "peg",
    "pb": "pb",
    "ps": "ps",
    "ev_ebitda": "ev_ebitda",
    "roe": "roe_pct",
    "roa": "roa_pct",
    "opm": "opm_pct",
    "margin": "net_margin_pct",
    "net_margin": "net_margin_pct",
    "de": "debt_to_equity",
    "d_e": "debt_to_equity",
    "debt_to_equity": "debt_to_equity",
    "current_ratio": "current_ratio",
    "beta": "beta",
    "fcf_yield": "fcf_yield_pct",
    "div_yield": "dividend_yield_pct",
    "dividend": "dividend_yield_pct",
    "rev_growth": "rev_growth_pct",
    "sales_growth": "rev_growth_pct",
    "eps_growth": "earn_growth_pct",
    "profit_growth": "earn_growth_pct",
    "short_float": "short_pct_float",
    "graham": "graham_discount_pct",
    "piotroski": "piotroski_score",
    "quality": "quality_score",
    "dvm_durability": "dvm_durability",
    "dvm_valuation": "dvm_valuation",
    "dvm_momentum": "dvm_momentum",
    "upside": "analyst_upside_pct",
    # Options / F&O
    "pcr": "pcr_oi",
    "ivr": "iv_rank",
    "iv_rank": "iv_rank",
    "ivp": "iv_percentile",
    "iv": "atm_iv_pct",
    "gex": "net_gex_total",
    "dealer_regime": "dealer_regime",
    "oi_quadrant": "oi_buildup_quadrant",
    "buildup": "oi_buildup_quadrant",
    "max_pain_dist": "max_pain_dist_pct",
    "gamma_flip_dist": "gamma_flip_dist_pct",
    "basis": "futures_basis_pct",
    "vol_oi": "vol_oi_ratio",
    # BloomLite God's Eye & Signals
    "oil_beta": "oil_beta",
    "rate_beta": "rate_beta",
    "geo_sensitivity": "geopolitical_sensitivity",
    "signal": "signal_action",
    "action": "signal_action",
    "conviction": "conviction",
    "rr": "risk_reward_ratio",
    "impact": "event_impact_p50_pct",
    "has_shock": "has_active_shock",
    "events": "active_events_count",
}


# Plain-English Glossary for tooltips & beginner UX
FIELD_GLOSSARY: list[dict[str, str]] = [
    {"field": "rsi_14", "label": "RSI (14)", "group": "Technical", "tip": "Speed gauge (0-100). Below 30 = washed out/oversold, above 70 = overheated."},
    {"field": "rvol", "label": "Rel Vol", "group": "Technical", "tip": "Today's volume vs normal 20-day average. Above 1.5x means big players are active."},
    {"field": "squeeze_on", "label": "Squeeze", "group": "Technical", "tip": "Price is tightly coiled like a spring (Bollinger inside Keltner). Big move often follows."},
    {"field": "minervini_score", "label": "Trend Score (0-8)", "group": "Technical", "tip": "Minervini 8-rule uptrend check. 6+ means healthy leadership uptrend."},
    {"field": "rs_rank", "label": "RS Rank", "group": "Technical", "tip": "Strength percentile (0-99) vs NIFTY / SPY. Above 75 = outperforming most peers."},
    {"field": "pe_ttm", "label": "P/E", "group": "Fundamental", "tip": "How many years of today's profit you pay for the stock. Lower usually means cheaper."},
    {"field": "roe_pct", "label": "ROE %", "group": "Fundamental", "tip": "Profit earned per $100 / ₹100 of owner money. Above 15% signals a strong business."},
    {"field": "debt_to_equity", "label": "Debt / Equity", "group": "Fundamental", "tip": "Borrowed money vs owned money. Under 0.5x is safe; above 1.5x adds rate risk."},
    {"field": "fcf_yield_pct", "label": "FCF Yield %", "group": "Fundamental", "tip": "Real leftover cash generated relative to company value. Positive & >3% is strong."},
    {"field": "piotroski_score", "label": "Health (0-9)", "group": "Fundamental", "tip": "9-point financial health & growth check (Piotroski style). 7+ is rock solid."},
    {"field": "pcr_oi", "label": "PCR (OI)", "group": "Options", "tip": "Put vs Call open interest. >1.2 hints heavy put floor support; <0.7 hints froth."},
    {"field": "iv_rank", "label": "IV Rank", "group": "Options", "tip": "Are option prices cheap (<25) or expensive (>70) compared to recent volatility?"},
    {"field": "oi_buildup_quadrant", "label": "OI Buildup", "group": "Options", "tip": "Tracks fresh money entering vs shorts covering using Price × Open Interest."},
    {"field": "oil_beta", "label": "Oil Beta", "group": "World Risk", "tip": "Positive (+0.8) profits when crude spikes; negative (-0.8) gets squeezed by oil."},
    {"field": "conviction", "label": "Conviction", "group": "Signals", "tip": "Deterministic strength score (0-100) from verified facts, options & regime."},
    {"field": "mom_12_1_pct", "label": "12-1M Mom", "group": "Institutional", "tip": "12-month return skipping the last 21 trading days to dodge short-term reversal."},
    {"field": "ewma_vol_ann_pct", "label": "EWMA Vol %", "group": "Institutional", "tip": "Fast-reacting RiskMetrics volatility (lambda=0.94) used for dynamic risk sizing."},
    {"field": "novy_marx_gross_prof_pct", "label": "Gross Prof/Assets", "group": "Institutional", "tip": "Novy-Marx quality factor from audited SEC 10-K XBRL (Gross Profit / Assets)."},
    {"field": "accrual_ratio_pct", "label": "Accrual Ratio %", "group": "Institutional", "tip": "Sloan earnings quality: lower/negative means profits are backed by real cash."},
    {"field": "sue_score", "label": "SUE (PEAD)", "group": "Institutional", "tip": "Standardized Unexpected Earnings surprise; >+0.8 drives post-earnings drift."},
    {"field": "eps_rev_breadth_30d", "label": "Rev Breadth 30D", "group": "Institutional", "tip": "Analyst EPS revisions (Up-Down)/(Up+Down) over 30 days (-1 to +1)."},
    {"field": "delivery_pct", "label": "NSE Delivery %", "group": "India Smart Money", "tip": "Share of NSE volume taken into Demat (real accumulation vs intraday churn)."},
]


@dataclass(frozen=True)
class PresetDef:
    preset_id: str
    name: str
    group: str  # MOMENTUM | QUALITY | OPTIONS | WORLD
    query: str
    description: str
    eli10: str


SCREENER_PRESETS: list[PresetDef] = [
    # --- Momentum & Technical (TradingView / Finviz / Chartink / Minervini) ---
    PresetDef(
        "breakout_ready",
        "Breakout Ready",
        "MOMENTUM",
        "dist_52h >= -8 AND rsi >= 52 AND tech_score >= 20",
        "Stocks coiling within 8% of 52-week highs with bullish momentum.",
        "Stocks near their best price of the year and gaining strength.",
    ),
    PresetDef(
        "strong_uptrend",
        "Strong Uptrend",
        "MOMENTUM",
        "minervini >= 6 AND rs >= 60",
        "Minervini Trend Template leaders passing 6+ of 8 rules with high relative strength.",
        "Clear winning stocks moving steadily upward faster than the market.",
    ),
    PresetDef(
        "squeeze_fire",
        "Coiled Squeeze",
        "MOMENTUM",
        "squeeze = true",
        "Bollinger Bands compressed inside Keltner Channels — volatility coil.",
        "Quiet stocks coiled like a spring that often make a sharp move soon.",
    ),
    PresetDef(
        "oversold_bounce",
        "Oversold Bounce",
        "MOMENTUM",
        "rsi <= 35 OR zscore <= -1.6",
        "Mean-reversion candidates stretched sharply below short-term averages.",
        "Stocks that dropped fast and may bounce back if buyers step in.",
    ),
    PresetDef(
        "unusual_volume",
        "Unusual Volume",
        "MOMENTUM",
        "rvol >= 1.5",
        "Relative volume >= 1.5x 20-day average indicating institutional participation.",
        "Stocks getting much more trading attention than normal today.",
    ),
    PresetDef(
        "bearish_breakdown",
        "Weak / Breakdown",
        "MOMENTUM",
        "tech_score <= -20 AND rsi <= 46",
        "Stocks in bearish structure below key averages with weak momentum.",
        "Falling stocks to avoid or watch for downside hedges.",
    ),
    # --- Fundamental & Value (Screener.in / Koyfin / Tickertape / SWS) ---
    PresetDef(
        "quality_compounders",
        "Quality Compounders",
        "QUALITY",
        "roe >= 16 AND de <= 0.8 AND quality >= 65",
        "High-return, manageable-debt businesses with strong composite quality.",
        "Strong money-making companies that don't borrow too much.",
    ),
    PresetDef(
        "deep_value",
        "Value Deals",
        "QUALITY",
        "pe <= 22 AND piotroski >= 5",
        "Reasonably priced equities filtered by financial health checks.",
        "Profitable stocks priced cheaper than the overall market.",
    ),
    PresetDef(
        "debt_free_cash",
        "Safe & Low Debt",
        "QUALITY",
        "de <= 0.3 AND piotroski >= 6",
        "Fortress balance sheets with minimal leverage and strong health score.",
        "Financially safe companies with very little debt.",
    ),
    PresetDef(
        "high_dividend",
        "Dividend Payers",
        "QUALITY",
        "div_yield >= 1.5",
        "Income-generating equities paying meaningful trailing dividend yields.",
        "Stocks that share real cash profits back with owners.",
    ),
    # --- Options & F&O (Sensibull / Opstra / Unusual Whales) ---
    PresetDef(
        "high_pcr_support",
        "Put-Floor Support",
        "OPTIONS",
        "pcr >= 1.05",
        "Put-Call Ratio >= 1.05 indicating heavy put-writer support below spot.",
        "Options traders are placing stronger safety floors underneath.",
    ),
    PresetDef(
        "neg_gamma_watch",
        "Fast-Move Gamma",
        "OPTIONS",
        "dealer_regime = NEGATIVE_GAMMA_AMPLIFYING",
        "Negative dealer gamma where hedges amplify directional price swings.",
        "Stocks where big moves can snowball faster than usual.",
    ),
    # --- BloomLite God's Eye Exclusive ---
    PresetDef(
        "hormuz_winners",
        "Hormuz / Oil Winners",
        "WORLD",
        "oil_beta >= 0.15 OR geo_sensitivity >= 0.85",
        "Upstream energy, defense & safe-haven beneficiaries of Middle East tension.",
        "Stocks that often benefit when oil or global tension rises.",
    ),
    PresetDef(
        "oil_losers_hedge",
        "Oil-Shock Vulnerable",
        "WORLD",
        "oil_beta <= -0.35",
        "Airlines, paints, chemicals & fuel-sensitive businesses squeezed by crude spikes.",
        "Stocks hurt when jet fuel and oil get more expensive.",
    ),
    # --- Institutional Alpha Factors (Phase 1) ---
    PresetDef(
        "pead_drift",
        "PEAD / Revision Drift",
        "MOMENTUM",
        "pead = POSITIVE_DRIFT OR (sue >= 0.8 AND rev_breadth >= 0)",
        "Positive earnings surprises paired with upward analyst EPS revision breadth.",
        "Companies beating profit expectations with analysts raising forecasts.",
    ),
    PresetDef(
        "novy_marx_quality",
        "XBRL Gross Quality",
        "QUALITY",
        "gross_prof >= 20 AND accrual_ratio <= 5",
        "Audited SEC 10-K Novy-Marx gross profitability >= 20% with cash-backed accruals.",
        "US businesses with audited high profit efficiency backed by real cash.",
    ),
    PresetDef(
        "india_accumulation",
        "NSE Delivery Accum.",
        "WORLD",
        "market = IN AND delivery_pct >= 50 AND tech_score >= 10",
        "Indian equities showing >=50% Demat delivery alongside constructive trend.",
        "Indian stocks where buyers are taking shares home instead of day-trading.",
    ),
]

PRESET_MAP: dict[str, PresetDef] = {p.preset_id: p for p in SCREENER_PRESETS}


# =============================================================================
# Strict Safe Recursive-Descent Formula Parser (ZERO eval / exec!)
# =============================================================================

_TOKEN_RE = re.compile(
    r"""
    \s*(?:
        (?P<LPAREN>\() |
        (?P<RPAREN>\)) |
        (?P<OP><=|>=|!=|==|<|>|=|\+|-|\*|/) |
        (?P<STRING>"[^"]*"|'[^']*') |
        (?P<ALIAS>(?i:1d|1w|1m|3m|6m|1y|current\ price|rel\ vol|volume\ ratio)\b) |
        (?P<NUMBER>\d+(?:\.\d+)?) |
        (?P<IDENT>[A-Za-z_][A-Za-z0-9_.]*)
    )
    """,
    re.VERBOSE,
)


class QuerySyntaxError(ValueError):
    """Raised when a user enters an invalid or unsafe screener query."""


def _tokenize(query: str) -> list[tuple[str, str]]:
    if len(query) > 2048:
        raise QuerySyntaxError("Query exceeds 2048 characters")
    tokens: list[tuple[str, str]] = []
    depth = 0
    pos = 0
    while pos < len(query):
        if query[pos:].strip() == "":
            break
        m = _TOKEN_RE.match(query, pos)
        if not m:
            raise QuerySyntaxError(f"Unexpected character near: {query[pos:pos+16]!r}")
        kind = m.lastgroup
        val = m.group(kind) if kind else ""
        if kind == "STRING":
            val = val[1:-1]
        if kind == "ALIAS":
            kind = "IDENT"
        if kind == "LPAREN":
            depth += 1
        if kind == "RPAREN":
            depth -= 1
        if depth > 32 or len(tokens) >= 256:
            raise QuerySyntaxError("Formula is too complex")
        tokens.append((kind or "", val))
        pos = m.end()
    return tokens


class _SafeParser:
    def __init__(self, tokens: list[tuple[str, str]], row: dict[str, Any]):
        self.tokens = tokens
        self.i = 0
        self.row = row

    def peek(self) -> tuple[str, str] | None:
        return self.tokens[self.i] if self.i < len(self.tokens) else None

    def eat(self) -> tuple[str, str]:
        tok = self.tokens[self.i]
        self.i += 1
        return tok

    def parse(self) -> bool:
        if not self.tokens:
            return True
        res = self._parse_or()
        if self.peek() is not None:
            raise QuerySyntaxError(f"Unexpected token: {self.peek()[1]!r}")
        return bool(res)

    def _parse_or(self) -> bool:
        left = self._parse_and()
        while (tok := self.peek()) and tok[0] == "IDENT" and tok[1].upper() == "OR":
            self.eat()
            right = self._parse_and()
            left = left or right
        return left

    def _parse_and(self) -> bool:
        left = self._parse_not()
        while (tok := self.peek()) and tok[0] == "IDENT" and tok[1].upper() == "AND":
            self.eat()
            right = self._parse_not()
            left = left and right
        return left

    def _parse_not(self) -> bool:
        tok = self.peek()
        if tok and tok[0] == "IDENT" and tok[1].upper() == "NOT":
            self.eat()
            return not self._parse_not()
        return self._parse_cmp()

    def _parse_cmp(self) -> bool:
        tok = self.peek()
        if tok and tok[0] == "LPAREN":
            # Look ahead to distinguish boolean parens from arithmetic parens
            saved = self.i
            try:
                self.eat()
                val = self._parse_or()
                if self.peek() and self.peek()[0] == "RPAREN":
                    self.eat()
                    # Check if followed by arithmetic or comparator
                    nxt = self.peek()
                    if not nxt or (nxt[0] == "IDENT" and nxt[1].upper() in ("AND", "OR")) or nxt[0] == "RPAREN":
                        return bool(val)
            except QuerySyntaxError:
                pass
            self.i = saved

        left = self._parse_add()
        tok = self.peek()
        if tok and tok[0] == "OP" and tok[1] in ("<", "<=", ">", ">=", "=", "==", "!="):
            op = self.eat()[1]
            right = self._parse_add()
            if left is None or right is None:
                return False
            # Numeric compare when possible
            if isinstance(left, (int, float)) and isinstance(right, (int, float)):
                lv, rv = float(left), float(right)
                if op == "<":
                    return lv < rv
                if op == "<=":
                    return lv <= rv
                if op == ">":
                    return lv > rv
                if op == ">=":
                    return lv >= rv
                if op in ("=", "=="):
                    return abs(lv - rv) < 1e-6
                if op == "!=":
                    return abs(lv - rv) >= 1e-6
            # Bool or case-insensitive string compare
            ls = str(left).upper()
            rs = str(right).upper()
            if op in ("=", "=="):
                return ls == rs
            if op == "!=":
                return ls != rs
            return False
        return bool(left)

    def _parse_add(self) -> Any:
        left = self._parse_mul()
        while (tok := self.peek()) and tok[0] == "OP" and tok[1] in ("+", "-"):
            op = self.eat()[1]
            right = self._parse_mul()
            if isinstance(left, (int, float)) and isinstance(right, (int, float)):
                left = left + right if op == "+" else left - right
            else:
                left = None
        return left

    def _parse_mul(self) -> Any:
        left = self._parse_unary()
        while (tok := self.peek()) and tok[0] == "OP" and tok[1] in ("*", "/"):
            op = self.eat()[1]
            right = self._parse_unary()
            if isinstance(left, (int, float)) and isinstance(right, (int, float)):
                if op == "/" and right == 0:
                    left = None
                else:
                    left = left * right if op == "*" else left / right
            else:
                left = None
        return left

    def _parse_unary(self) -> Any:
        tok = self.peek()
        if tok and tok[0] == "OP" and tok[1] == "-":
            self.eat()
            v = self._parse_unary()
            return -v if isinstance(v, (int, float)) else None
        return self._parse_atom()

    def _parse_atom(self) -> Any:
        tok = self.peek()
        if not tok:
            raise QuerySyntaxError("Unexpected end of query")
        kind, val = self.eat()
        if kind == "LPAREN":
            res = self._parse_add()
            if not self.peek() or self.peek()[0] != "RPAREN":
                raise QuerySyntaxError("Missing closing ')'")
            self.eat()
            return res
        if kind == "NUMBER":
            if not math.isfinite(float(val)):
                raise QuerySyntaxError("Numeric literal is too large")
            return float(val)
        if kind == "STRING":
            return val
        if kind == "IDENT":
            low = val.lower()
            if low == "true":
                return True
            if low == "false":
                return False
            if low in FIELD_ALIASES:
                return self.row.get(FIELD_ALIASES[low])
            if low in self.row:
                return self.row.get(low)
            # Treat uppercase enum words (e.g. IN, US, ENERGY, NEGATIVE_GAMMA_AMPLIFYING) as string literals
            if val.isupper() and not val.startswith("_"):
                return val
            raise QuerySyntaxError(f"Unknown field '{val}'. Try: pe, roe, rsi, rvol, de, pcr, ivr, oil_beta, quality.")
        raise QuerySyntaxError(f"Unexpected token '{val}'")


def evaluate_query_on_row(query: str, row: dict[str, Any]) -> bool:
    if not query or not query.strip():
        return True
    tokens = _tokenize(query)
    return _SafeParser(tokens, row).parse()


def describe_query_plain_english(query: str) -> str:
    if not query.strip():
        return "Showing all tracked US, India, and Global securities."
    friendly = query
    replacements = [
        ("dist_52h", "Distance from 52W High %"),
        ("minervini", "Trend Score (0-8)"),
        ("tech_score", "Technical Rating (-100..+100)"),
        ("oil_beta", "Oil Sensitivity"),
        ("geo_sensitivity", "Geopolitical Sensitivity"),
        ("dealer_regime", "Gamma Regime"),
        ("div_yield", "Dividend Yield %"),
        ("piotroski", "Health Score (0-9)"),
        ("rvol", "Relative Volume"),
        ("rsi", "RSI-14"),
        ("roe", "ROE %"),
        ("de", "Debt/Equity"),
        ("pe", "P/E"),
        ("pcr", "Put-Call Ratio"),
        ("ivr", "IV Rank"),
        ("squeeze", "Bollinger Squeeze"),
    ]
    for src, dst in replacements:
        friendly = re.sub(rf"\b{re.escape(src)}\b", dst, friendly, flags=re.IGNORECASE)
    return f"Matching stocks where: {friendly}"


def build_screener_rows(
    *,
    quotes: list[MarketQuote],
    ohlcv_map: dict[str, pd.DataFrame],
    fundamentals_map: dict[str, dict[str, Any]],
    signals: list[TradeSignal],
    events: list[VerifiedEvent],
    shocks_symbols: set[str],
    regime: RegimeCode,
    watchlist_symbols: set[str],
    edgar_xbrl_map: dict[str, dict[str, Any]] | None = None,
    earnings_map: dict[str, dict[str, Any]] | None = None,
    nse_delivery_map: dict[str, dict[str, Any]] | None = None,
    empirical_betas_map: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Join all BloomLite intelligence engines into unified ScreenerRow dicts."""
    xbrl_lookup = edgar_xbrl_map or {}
    earn_lookup = earnings_map or {}
    deliv_lookup = nse_delivery_map or {}
    emp_lookup = empirical_betas_map or {}
    # Benchmark 3M returns for RS computation
    spy_ret_3m = None
    in_ret_3m = None
    if "SPY" in ohlcv_map and ohlcv_map["SPY"]["Close"].count() >= 64:
        c = ohlcv_map["SPY"]["Close"].dropna()
        spy_ret_3m = float((c.iloc[-1] - c.iloc[-64]) / c.iloc[-64] * 100.0)
    if "^NSEI" in ohlcv_map and ohlcv_map["^NSEI"]["Close"].count() >= 64:
        c = ohlcv_map["^NSEI"]["Close"].dropna()
        in_ret_3m = float((c.iloc[-1] - c.iloc[-64]) / c.iloc[-64] * 100.0)

    verified_events = [
        event for event in events
        if event.provenance.status == DataStatus.VERIFIED
        and event.provenance.source_tier != SourceTier.T4_UNVERIFIED
        and event.provenance.freshness_label not in (FreshnessLabel.UNKNOWN, FreshnessLabel.SYNTHETIC_FIXTURE)
    ]
    rows: list[dict[str, Any]] = []
    for q in quotes:
        if q.symbol.startswith("^") or q.symbol.endswith("=F") or q.symbol.endswith("=X"):
            continue
        bench_3m = in_ret_3m if q.market == "IN" else spy_ret_3m
        tech = compute_technicals(
            ohlcv_map.get(q.symbol),
            bench_ret_3m=bench_3m,
            fallback_price=q.price,
            fallback_change_pct=q.change_pct,
            fallback_rvol=q.rvol,
        )
        fund = compute_fundamentals_snapshot(
            q.symbol,
            fundamentals_map.get(q.symbol),
            spot_price=q.price,
            currency=q.currency,
            tech_score=tech["tech_score"],
            market=q.market,
        )
        # Options/F&O snapshot anchored to real realized vol & live spot
        iv_base = max(0.14, min(0.65, tech["annualized_vol_pct"] / 100.0))
        opts = build_options_summary(
            symbol=q.symbol,
            market=q.market,
            spot_price=q.price,
            base_iv=iv_base,
            freshness_label=q.provenance.freshness_label,
            spot_change_pct=tech["perf_1d_pct"] or q.change_pct,
            realized_vol_pct=tech["annualized_vol_pct"],
            rvol=tech["rvol"],
        )

        sec = SECTOR_MAP.get(q.sector)
        rel_events = [e for e in verified_events if q.symbol in e.affected_symbols or q.sector in e.affected_sectors]
        impacts = [b for e in rel_events for b in e.impacts if b.symbol == q.symbol]
        avg_impact = round(sum(b.p50_pct for b in impacts) / len(impacts), 2) if impacts else 0.0
        best_causal = impacts[0].causal_path if impacts else []
        top_ev_title = rel_events[0].summary.headline if rel_events else ""

        meta = ASSET_MAP.get(q.symbol)
        row: dict[str, Any] = {
            "symbol": q.symbol,
            "name": q.name,
            "market": q.market,
            "sector": q.sector,
            "sector_name": sec.name if sec else q.sector,
            "currency": q.currency,
            "price": round(q.price, 2),
            "in_watchlist": q.symbol in watchlist_symbols,
            "has_active_shock": q.symbol in shocks_symbols,
            "domino_peers": list(meta.domino_peers) if meta else [],
            # Geopolitical / Macro sensitivity
            "oil_beta": sec.oil_beta if sec else 0.0,
            "rate_beta": sec.rate_beta if sec else 0.0,
            "geopolitical_sensitivity": sec.geopolitical_sensitivity if sec else 0.4,
            "active_events_count": len(rel_events),
            "event_impact_p50_pct": avg_impact,
            "causal_path": best_causal,
            "top_event_headline": top_ev_title,
            # Options / F&O
            "pcr_oi": opts.pcr_oi,
            "iv_rank": opts.iv_rank,
            "iv_percentile": opts.iv_percentile,
            "atm_iv_pct": opts.atm_iv_pct,
            "vrp_pct": opts.vrp_pct,
            "skew_25d_pct": opts.skew_25d_pct,
            "vanna_regime": opts.vanna_regime,
            "net_vanna_total": opts.net_vanna_total,
            "net_charm_total": opts.net_charm_total,
            "max_pain": opts.max_pain,
            "max_pain_dist_pct": opts.max_pain_dist_pct,
            "gamma_flip": opts.gamma_flip,
            "gamma_flip_dist_pct": opts.gamma_flip_dist_pct,
            "call_wall": opts.call_wall,
            "put_wall": opts.put_wall,
            "net_gex_total": opts.net_gex_total,
            "dealer_regime": opts.dealer_regime,
            "futures_basis_pct": opts.futures_basis_pct,
            "oi_change_pct": opts.oi_change_pct,
            "oi_buildup_quadrant": opts.oi_buildup_quadrant,
            "vol_oi_ratio": opts.vol_oi_ratio,
            "options_eli10": opts.eli10_summary,
            # Provenance / Trust (fail-closed visibility)
            "source_tier": q.provenance.source_tier.value,
            "quote_status": q.provenance.status.value,
            "options_freshness": opts.freshness_label.value,
            "freshness_label": q.provenance.freshness_label.value,
            "regime": regime,
        }
        row.update(tech)
        row.update(fund)

        # Merge Phase 1 institutional factors (honest None when unavailable)
        xbrl = xbrl_lookup.get(q.symbol) or {}
        row.update({
            "has_xbrl": bool(xbrl.get("has_xbrl", False)),
            "xbrl_source": xbrl.get("xbrl_source"),
            "xbrl_source_tier": xbrl.get("xbrl_source_tier"),
            "xbrl_fy": xbrl.get("xbrl_fy"),
            "xbrl_filed_date": xbrl.get("xbrl_filed_date"),
            "novy_marx_gross_prof_pct": xbrl.get("novy_marx_gross_prof_pct"),
            "gross_margin_pct": xbrl.get("gross_margin_pct"),
            "gross_margin_yoy_bps": xbrl.get("gross_margin_yoy_bps"),
            "accrual_ratio_pct": xbrl.get("accrual_ratio_pct"),
            "cfo_to_assets_pct": xbrl.get("cfo_to_assets_pct"),
            "asset_growth_yoy_pct": xbrl.get("asset_growth_yoy_pct"),
            "share_dilution_yoy_pct": xbrl.get("share_dilution_yoy_pct"),
            "piotroski_xbrl_score": xbrl.get("piotroski_xbrl_score"),
            "piotroski_xbrl_checks": xbrl.get("piotroski_xbrl_checks", 0),
        })
        earn = earn_lookup.get(q.symbol) or {}
        row.update({
            "has_earnings_data": bool(earn.get("has_earnings_data", False)),
            "last_earnings_date": earn.get("last_earnings_date"),
            "days_since_earnings": earn.get("days_since_earnings"),
            "in_pead_window": bool(earn.get("in_pead_window", False)),
            "next_earnings_date": earn.get("next_earnings_date"),
            "days_to_next_earnings": earn.get("days_to_next_earnings"),
            "eps_surprise_pct": earn.get("eps_surprise_pct"),
            "sue_score": earn.get("sue_score"),
            "eps_rev_up_30d": earn.get("eps_rev_up_30d"),
            "eps_rev_down_30d": earn.get("eps_rev_down_30d"),
            "eps_rev_breadth_30d": earn.get("eps_rev_breadth_30d"),
            "eps_trend_30d_pct": earn.get("eps_trend_30d_pct"),
            "pead_signal": earn.get("pead_signal", "NO_DATA"),
        })
        deliv = deliv_lookup.get(q.symbol) or {}
        row.update({
            "delivery_pct": deliv.get("delivery_pct"),
            "delivery_qty": deliv.get("delivery_qty"),
            "delivery_date": deliv.get("delivery_date"),
            "delivery_source": deliv.get("delivery_source"),
        })
        emp = emp_lookup.get(q.symbol) or {}
        row.update({
            "market_beta_emp": emp.get("market_beta_emp"),
            "oil_beta_emp": emp.get("oil_beta_emp"),
            "fx_beta_emp": emp.get("fx_beta_emp"),
            "vix_beta_emp": emp.get("vix_beta_emp"),
            "beta_obs": emp.get("beta_obs", 0),
        })
        rows.append(row)

    # Cross-sectional RS Rank (0..99) + finalize Minervini 8-rule score
    scored = sorted(
        [(idx, r["rs_vs_bench_3m"]) for idx, r in enumerate(rows) if r["rs_vs_bench_3m"] is not None],
        key=lambda x: x[1],
    )
    total = max(1, len(scored) - 1)
    for rank_i, (row_idx, _) in enumerate(scored):
        rs_pct = round((rank_i / total) * 99)
        rows[row_idx]["rs_rank"] = rs_pct
        m_full = rows[row_idx]["minervini_score"] + (1 if rs_pct >= 70 else 0)
        rows[row_idx]["minervini_score"] = m_full
        rows[row_idx]["minervini_pass"] = m_full >= 7

    attach_signals(rows, signals)
    return rows


def attach_signals(rows: list[dict[str, Any]], signals: list[TradeSignal]) -> None:
    """Join forecasts onto staged features without repeating OHLCV and Greeks calculations."""
    sig_map = {s.symbol: s for s in signals}
    for row in rows:
        sig = sig_map.get(row["symbol"])
        row.update({
            "data_status": sig.data_status.value if sig else row["quote_status"],
            "horizon": sig.horizon if sig else None,
            "disclaimer": sig.disclaimer if sig else "",
            "signal_action": sig.action.value if sig else "NEUTRAL_WATCH",
            "conviction": sig.conviction if sig else 0,
            "invalidation_price": sig.invalidation_price if sig else None,
            "risk_reward_ratio": sig.risk_reward_ratio if sig else None,
            "suggested_position_pct": sig.suggested_position_pct if sig else None,
            "alpha_zscore": sig.alpha_zscore if sig else None,
            "triangulation_score": sig.triangulation_score if sig else None,
            "xvary_pillars": sig.xvary_pillars if sig else None,
            "kill_criteria": list(sig.kill_criteria) if sig else [],
            "expected_range_pct": list(sig.expected_range_pct) if sig else [0.0, 0.0],
            "derivatives_playbook": sig.derivatives_playbook if sig else row["options_eli10"],
        })


def filter_and_sort_screener(
    rows: list[dict[str, Any]],
    *,
    market: str | None = None,
    sector: str | None = None,
    preset: str | None = None,
    query: str | None = None,
    search: str | None = None,
    hide_unverified: bool = False,
    watchlist_only: bool = False,
    sort_by: str = "conviction",
    sort_dir: str = "desc",
) -> tuple[list[dict[str, Any]], str, str | None]:
    """Apply preset, safe formula query, search & sort. Returns (matched_rows, effective_query, error_or_none)."""
    effective_query = (query or "").strip()
    if preset and preset not in PRESET_MAP:
        return [], effective_query, "Unknown preset"
    if preset:
        preset_q = PRESET_MAP[preset].query
        effective_query = f"({preset_q}) AND ({effective_query})" if effective_query else preset_q

    # Validate syntax once upfront
    error: str | None = None
    if effective_query:
        try:
            tokens = _tokenize(effective_query)
            _SafeParser(tokens, rows[0] if rows else dict.fromkeys(FIELD_ALIASES.values())).parse()
        except QuerySyntaxError as exc:
            return [], effective_query, str(exc)

    matched: list[dict[str, Any]] = []
    q_search = (search or "").strip().lower()
    for r in rows:
        if market and market.upper() != "ALL" and r["market"] != market.upper():
            continue
        if sector and sector.upper() != "ALL" and r["sector"] != sector.upper():
            continue
        if hide_unverified and r["data_status"] != DataStatus.VERIFIED.value:
            continue
        if watchlist_only and not r["in_watchlist"]:
            continue
        if q_search and q_search not in r["symbol"].lower() and q_search not in r["name"].lower() and q_search not in r["sector_name"].lower():
            continue
        if effective_query and not _SafeParser(tokens, r).parse():
            continue
        # Add concise matched reasons
        reasons: list[str] = []
        if r["has_active_shock"]:
            reasons.append("Live bellwether shock active")
        if r["minervini_pass"]:
            reasons.append(f"Passes {r['minervini_score']}/8 uptrend rules")
        if r["squeeze_on"]:
            reasons.append("Coiled Bollinger Squeeze")
        if r["rvol"] >= 1.5:
            reasons.append(f"High volume ({r['rvol']:.1f}x normal)")
        if r["quality_score"] >= 70:
            reasons.append(f"High quality ({r['quality_score']}/100)")
        if r["rsi_14"] <= 35:
            reasons.append(f"Oversold RSI ({r['rsi_14']:.0f})")
        if abs(r["oil_beta"]) >= 0.4:
            reasons.append(f"Strong oil sensitivity ({r['oil_beta']:+.2f})")
        if r["dealer_regime"] == "NEGATIVE_GAMMA_AMPLIFYING":
            reasons.append("Negative gamma (faster swings)")
        if not reasons:
            reasons.append(f"{r['technical_rating'].replace('_', ' ').title()} • {r['signal_action'].replace('_', ' ').title()}")
        r_copy = dict(r)
        r_copy["matched_reasons"] = reasons[:4]
        matched.append(r_copy)

    reverse = sort_dir.lower() != "asc"

    def _sort_key(item: dict[str, Any]):
        v = item.get(sort_by)
        if v is None:
            return (-1 if reverse else 1, 0.0, "")
        if isinstance(v, (int, float, bool)):
            return (0, float(v), "")
        return (0, 0.0, str(v))

    matched.sort(key=_sort_key, reverse=reverse)
    return matched, effective_query, error


def _csv_safe_cell(val: Any) -> Any:
    """Neutralize CSV formula injection (CWE-1236) for untrusted string values."""
    if isinstance(val, str) and val and val[0] in ("=", "+", "-", "@", "\t", "\r"):
        return f"'{val}"
    return val


def export_screener_csv(rows: list[dict[str, Any]]) -> str:
    cols = [
        "symbol", "name", "market", "sector", "price", "perf_1d_pct", "perf_1m_pct", "perf_3m_pct",
        "rvol", "rsi_14", "adx_14", "ema_stack", "squeeze_on", "minervini_score", "rs_rank",
        "tech_score", "technical_rating", "market_cap_display", "pe_ttm", "roe_pct", "debt_to_equity",
        "fcf_yield_pct", "dividend_yield_pct", "piotroski_score", "quality_score",
        "mom_12_1_pct", "ewma_vol_ann_pct", "vol_scale_factor",
        "novy_marx_gross_prof_pct", "accrual_ratio_pct", "piotroski_xbrl_score",
        "sue_score", "eps_surprise_pct", "eps_rev_breadth_30d", "pead_signal",
        "delivery_pct", "pcr_oi", "iv_rank", "oi_buildup_quadrant", "dealer_regime", "oil_beta",
        "signal_action", "conviction", "invalidation_price", "data_status", "freshness_label", "quote_status", "options_freshness", "disclaimer",
    ]
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
    writer.writeheader()
    for r in rows:
        writer.writerow({k: _csv_safe_cell(r.get(k)) for k in cols})
    return buf.getvalue()
