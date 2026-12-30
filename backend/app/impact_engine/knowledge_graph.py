"""
God's Eye Temporal Exposure Knowledge Graph & 2-Hop Contagion Impact Scorer.

Covers:
- 5 Global Maritime & Geopolitical Chokepoints (including Middle East Hormuz / Red Sea / Suez)
- 11 Macro / Commodity / FX / Volatility transmission nodes
- 12 Complete Global Sectors (US + India)
- 44+ Renowned US, Indian, and Global Bellwether equities with supply-chain domino edges
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from itertools import islice, pairwise
from typing import Any, Literal

import networkx as nx

from app.schemas.truth import ImpactBand, MarketCode, RegimeCode


@dataclass(frozen=True)
class ChokepointDef:
    node_id: str
    name: str
    region: str
    lat: float
    lon: float
    daily_oil_share_pct: float
    description: str


CHOKEPOINTS: list[ChokepointDef] = [
    ChokepointDef("STRAIT_OF_HORMUZ", "Strait of Hormuz", "Middle East", 26.56, 56.25, 21.0, "Carries ~21% of global seaborne petroleum liquids & Qatar LNG."),
    ChokepointDef("RED_SEA_BAB_EL_MANDEB", "Red Sea / Bab el-Mandeb", "Middle East", 12.58, 43.33, 9.0, "Critical Europe-Asia container & energy lane linking to Suez."),
    ChokepointDef("SUEZ_CANAL", "Suez Canal", "Middle East / Egypt", 30.58, 32.27, 8.5, "Fastest maritime bridge between Mediterranean & Indian Ocean."),
    ChokepointDef("STRAIT_OF_MALACCA", "Strait of Malacca", "Asia-Pacific", 2.5, 101.2, 16.0, "Main energy & electronics artery for India, China, Japan, Korea."),
    ChokepointDef("TAIWAN_STRAIT", "Taiwan Strait", "East Asia", 24.5, 119.5, 0.0, "Global leading-edge semiconductor & shipping chokepoint."),
]


@dataclass(frozen=True)
class SectorDef:
    sector_id: str
    name: str
    us_proxy: str
    in_proxy: str
    oil_beta: float
    rate_beta: float
    geopolitical_sensitivity: float


GLOBAL_SECTORS: list[SectorDef] = [
    SectorDef("ENERGY", "Energy & Oil/Gas", "XLE", "^CNXENERGY", 0.85, -0.05, 0.90),
    SectorDef("DEFENSE", "Defense & Aerospace", "ITA", "HAL.NS", 0.15, -0.05, 0.95),
    SectorDef("AVIATION", "Aviation & Logistics", "JETS", "INDIGO.NS", -0.80, -0.20, 0.85),
    SectorDef("CHEMICALS_PAINTS", "Paints & Chemicals", "XLB", "ASIANPAINT.NS", -0.65, -0.15, 0.65),
    SectorDef("BANKING", "Banking & Financials", "XLF", "^NSEBANK", -0.18, 0.45, 0.45),
    SectorDef("TECH_IT", "Technology & IT Services", "XLK", "^CNXIT", -0.10, -0.55, 0.35),
    SectorDef("SEMICONDUCTORS", "Semiconductors & AI", "SOXX", "DIXON.NS", -0.12, -0.50, 0.80),
    SectorDef("PHARMA", "Pharma & Healthcare", "XLV", "^CNXPHARMA", -0.08, -0.15, 0.25),
    SectorDef("AUTO_EV", "Auto & EV", "CARZ", "^CNXAUTO", -0.42, -0.35, 0.50),
    SectorDef("FMCG", "Consumer Staples / FMCG", "XLP", "^CNXFMCG", -0.22, -0.15, 0.30),
    SectorDef("METALS_INFRA", "Metals & Infrastructure", "XLI", "^CNXMETAL", -0.15, -0.20, 0.60),
    SectorDef("SAFE_HAVEN_GOLD", "Gold & Precious Metals", "GLD", "GOLDBEES.NS", 0.25, -0.55, 0.85),
]


@dataclass(frozen=True)
class AssetMeta:
    symbol: str
    name: str
    market: MarketCode
    sector: str
    currency: str
    is_bellwether: bool = True
    fallback_price: float = 100.0
    domino_peers: tuple[str, ...] = ()


# Comprehensive Bellwether Universe spanning US, India & Global Macro/FX/Commodities
UNIVERSE: list[AssetMeta] = [
    # --- Macro / Indices / Commodities / FX ---
    AssetMeta("BZ=F", "Brent Crude Futures", "GLOBAL", "ENERGY", "USD", True, 78.5, ("ONGC.NS", "XOM", "INDIGO.NS", "ASIANPAINT.NS", "BPCL.NS")),
    AssetMeta("CL=F", "WTI Crude Futures", "GLOBAL", "ENERGY", "USD", True, 74.2, ("XOM", "CVX", "DAL", "ONGC.NS")),
    AssetMeta("GC=F", "Gold Futures", "GLOBAL", "SAFE_HAVEN_GOLD", "USD", True, 2680.0, ("NEM", "TITAN.NS", "MUTHOOTFIN.NS")),
    AssetMeta("^VIX", "CBOE VIX (US Fear)", "US", "VOLATILITY", "USD", True, 16.5, ("SPY", "QQQ", "NVDA", "JPM")),
    AssetMeta("^INDIAVIX", "India VIX (Fear)", "IN", "VOLATILITY", "INR", True, 14.2, ("^NSEI", "^NSEBANK", "HDFCBANK.NS")),
    AssetMeta("INR=X", "USD/INR FX Rate", "GLOBAL", "FX", "INR", True, 84.5, ("INFY.NS", "TCS.NS", "INDIGO.NS", "BPCL.NS")),
    AssetMeta("^NSEI", "NIFTY 50 Index", "IN", "INDEX", "INR", True, 24100.0, ("RELIANCE.NS", "HDFCBANK.NS", "TCS.NS", "INFY.NS")),
    AssetMeta("^NSEBANK", "BANK NIFTY Index", "IN", "BANKING", "INR", True, 51800.0, ("HDFCBANK.NS", "ICICIBANK.NS", "SBIN.NS")),
    AssetMeta("SPY", "S&P 500 ETF", "US", "INDEX", "USD", True, 588.0, ("AAPL", "MSFT", "NVDA", "AMZN")),
    AssetMeta("QQQ", "NASDAQ 100 ETF", "US", "INDEX", "USD", True, 508.0, ("NVDA", "AAPL", "MSFT", "META", "GOOGL")),
    # --- US Bellwethers (All Major Sectors) ---
    AssetMeta("NVDA", "NVIDIA Corp", "US", "SEMICONDUCTORS", "USD", True, 138.0, ("AMD", "AVGO", "TSM", "MSFT", "QQQ")),
    AssetMeta("TSM", "TSMC (ADR)", "GLOBAL", "SEMICONDUCTORS", "USD", True, 194.0, ("NVDA", "AAPL", "AMD", "ASML", "AVGO")),
    AssetMeta("ASML", "ASML Holding", "GLOBAL", "SEMICONDUCTORS", "USD", True, 735.0, ("TSM", "NVDA", "AMD", "INTC")),
    AssetMeta("AMD", "Advanced Micro Devices", "US", "SEMICONDUCTORS", "USD", True, 142.0, ("NVDA", "TSM", "AVGO")),
    AssetMeta("AVGO", "Broadcom Inc", "US", "SEMICONDUCTORS", "USD", True, 215.0, ("NVDA", "AAPL", "TSM")),
    AssetMeta("AAPL", "Apple Inc", "US", "TECH_IT", "USD", True, 238.0, ("TSM", "AVGO", "MSFT", "QQQ", "DIXON.NS")),
    AssetMeta("MSFT", "Microsoft Corp", "US", "TECH_IT", "USD", True, 432.0, ("NVDA", "AMZN", "GOOGL", "TCS.NS", "INFY.NS")),
    AssetMeta("GOOGL", "Alphabet Inc", "US", "TECH_IT", "USD", True, 185.0, ("META", "AMZN", "MSFT")),
    AssetMeta("META", "Meta Platforms", "US", "TECH_IT", "USD", True, 595.0, ("GOOGL", "NVDA", "AMZN")),
    AssetMeta("AMZN", "Amazon.com Inc", "US", "FMCG", "USD", True, 218.0, ("MSFT", "WMT", "DAL")),
    AssetMeta("TSLA", "Tesla Inc", "US", "AUTO_EV", "USD", True, 385.0, ("M&M.NS", "GM", "NVDA")),
    AssetMeta("XOM", "Exxon Mobil", "US", "ENERGY", "USD", True, 118.0, ("CVX", "BZ=F", "ONGC.NS", "RELIANCE.NS")),
    AssetMeta("CVX", "Chevron Corp", "US", "ENERGY", "USD", True, 152.0, ("XOM", "BZ=F", "ONGC.NS")),
    AssetMeta("LMT", "Lockheed Martin", "US", "DEFENSE", "USD", True, 535.0, ("RTX", "NOC", "HAL.NS", "BEL.NS")),
    AssetMeta("RTX", "RTX Corp", "US", "DEFENSE", "USD", True, 124.0, ("LMT", "HAL.NS", "BA")),
    AssetMeta("DAL", "Delta Air Lines", "US", "AVIATION", "USD", True, 61.0, ("UAL", "INDIGO.NS", "BZ=F")),
    AssetMeta("JPM", "JPMorgan Chase", "US", "BANKING", "USD", True, 242.0, ("BAC", "GS", "HDFCBANK.NS", "SPY")),
    AssetMeta("LLY", "Eli Lilly", "US", "PHARMA", "USD", True, 810.0, ("JNJ", "SUNPHARMA.NS")),
    AssetMeta("CAT", "Caterpillar Inc", "US", "METALS_INFRA", "USD", True, 388.0, ("LT.NS", "XLI")),
    # --- India Bellwethers (NSE/BSE, All Major Sectors) ---
    AssetMeta("RELIANCE.NS", "Reliance Industries", "IN", "ENERGY", "INR", True, 1285.0, ("^NSEI", "ONGC.NS", "BPCL.NS", "BHARTIARTL.NS")),
    AssetMeta("ONGC.NS", "ONGC India", "IN", "ENERGY", "INR", True, 268.0, ("OIL.NS", "BPCL.NS", "BZ=F", "XOM")),
    AssetMeta("BPCL.NS", "Bharat Petroleum", "IN", "ENERGY", "INR", True, 305.0, ("IOC.NS", "ONGC.NS", "INDIGO.NS")),
    AssetMeta("HDFCBANK.NS", "HDFC Bank", "IN", "BANKING", "INR", True, 1765.0, ("^NSEBANK", "ICICIBANK.NS", "SBIN.NS", "^NSEI")),
    AssetMeta("ICICIBANK.NS", "ICICI Bank", "IN", "BANKING", "INR", True, 1295.0, ("HDFCBANK.NS", "^NSEBANK", "AXISBANK.NS")),
    AssetMeta("SBIN.NS", "State Bank of India", "IN", "BANKING", "INR", True, 835.0, ("^NSEBANK", "HDFCBANK.NS", "LT.NS")),
    AssetMeta("TCS.NS", "Tata Consultancy Services", "IN", "TECH_IT", "INR", True, 4180.0, ("INFY.NS", "HCLTECH.NS", "MSFT", "INR=X")),
    AssetMeta("INFY.NS", "Infosys Ltd", "IN", "TECH_IT", "INR", True, 1895.0, ("TCS.NS", "WIPRO.NS", "MSFT", "INR=X")),
    AssetMeta("HAL.NS", "Hindustan Aeronautics", "IN", "DEFENSE", "INR", True, 4420.0, ("BEL.NS", "LMT", "RTX")),
    AssetMeta("BEL.NS", "Bharat Electronics", "IN", "DEFENSE", "INR", True, 308.0, ("HAL.NS", "LMT")),
    AssetMeta("INDIGO.NS", "InterGlobe Aviation", "IN", "AVIATION", "INR", True, 4380.0, ("BZ=F", "DAL", "BPCL.NS", "INR=X")),
    AssetMeta("ASIANPAINT.NS", "Asian Paints", "IN", "CHEMICALS_PAINTS", "INR", True, 2490.0, ("BZ=F", "PIDILITIND.NS")),
    AssetMeta("SUNPHARMA.NS", "Sun Pharma", "IN", "PHARMA", "INR", True, 1825.0, ("DRREDDY.NS", "CIPLA.NS", "LLY")),
    AssetMeta("M&M.NS", "Mahindra & Mahindra", "IN", "AUTO_EV", "INR", True, 2980.0, ("MARUTI.NS", "TSLA")),
    AssetMeta("MARUTI.NS", "Maruti Suzuki", "IN", "AUTO_EV", "INR", True, 11450.0, ("M&M.NS", "TSLA")),
    AssetMeta("ITC.NS", "ITC Ltd", "IN", "FMCG", "INR", True, 478.0, ("HINDUNILVR.NS", "^NSEI")),
    AssetMeta("LT.NS", "Larsen & Toubro", "IN", "METALS_INFRA", "INR", True, 3620.0, ("TATASTEEL.NS", "HAL.NS", "CAT")),
    AssetMeta("TATASTEEL.NS", "Tata Steel", "IN", "METALS_INFRA", "INR", True, 152.0, ("JSWSTEEL.NS", "LT.NS")),
    AssetMeta("DIXON.NS", "Dixon Technologies", "IN", "SEMICONDUCTORS", "INR", True, 14800.0, ("AAPL", "TSM", "NVDA")),
    AssetMeta("TITAN.NS", "Titan Company", "IN", "SAFE_HAVEN_GOLD", "INR", True, 3420.0, ("GC=F", "ITC.NS")),
]

ASSET_MAP: dict[str, AssetMeta] = {a.symbol: a for a in UNIVERSE}
SECTOR_MAP: dict[str, SectorDef] = {s.sector_id: s for s in GLOBAL_SECTORS}


def build_exposure_graph() -> nx.DiGraph:
    """Construct the directed multi-hop geopolitical -> macro -> sector -> company contagion graph."""
    g = nx.DiGraph()

    for cp in CHOKEPOINTS:
        g.add_node(cp.node_id, kind="CHOKEPOINT", label=cp.name, region=cp.region)

    macro_nodes = {
        "BRENT_CRUDE": "Brent Crude Oil",
        "CONTAINER_FREIGHT": "Global Freight & Insurance",
        "DEFENSE_SPEND": "Defense Orders & Budgets",
        "GOLD_SAFE_HAVEN": "Gold & Safe-Haven Flows",
        "USD_STRENGTH": "US Dollar / USD-INR Pressure",
        "RISK_OFF_VOL": "VIX / Risk-Off Volatility",
        "SEMI_SUPPLY": "Semiconductor Supply Chain",
        "RATE_EXPECTATIONS": "Fed / RBI Rate Expectations",
    }
    for nid, label in macro_nodes.items():
        g.add_node(nid, kind="MACRO", label=label)

    for sec in GLOBAL_SECTORS:
        g.add_node(sec.sector_id, kind="SECTOR", label=sec.name)

    for asset in UNIVERSE:
        g.add_node(asset.symbol, kind="ASSET", label=asset.name, market=asset.market, sector=asset.sector)

    # Chokepoint -> Macro transmission weights (shock=+1.0 means disruption/escalation)
    chokepoint_edges = [
        ("STRAIT_OF_HORMUZ", "BRENT_CRUDE", 0.92, "21% of seaborne oil transits Hormuz"),
        ("STRAIT_OF_HORMUZ", "CONTAINER_FREIGHT", 0.65, "Tanker war-risk insurance spikes"),
        ("STRAIT_OF_HORMUZ", "DEFENSE_SPEND", 0.72, "Regional deterrence & interceptor restocking"),
        ("STRAIT_OF_HORMUZ", "GOLD_SAFE_HAVEN", 0.60, "Safe-haven demand surge"),
        ("STRAIT_OF_HORMUZ", "USD_STRENGTH", 0.45, "Higher oil widens India CAD / strengthens USD"),
        ("STRAIT_OF_HORMUZ", "RISK_OFF_VOL", 0.78, "VIX / India VIX escalation"),
        ("RED_SEA_BAB_EL_MANDEB", "CONTAINER_FREIGHT", 0.90, "Ships reroute around Cape of Good Hope"),
        ("RED_SEA_BAB_EL_MANDEB", "BRENT_CRUDE", 0.58, "Tanker transit delay & risk premium"),
        ("RED_SEA_BAB_EL_MANDEB", "DEFENSE_SPEND", 0.52, "Naval escort & air-defense demand"),
        ("RED_SEA_BAB_EL_MANDEB", "GOLD_SAFE_HAVEN", 0.40, "Geopolitical hedge inflows"),
        ("RED_SEA_BAB_EL_MANDEB", "RISK_OFF_VOL", 0.55, "Supply-chain inflation fear"),
        ("SUEZ_CANAL", "CONTAINER_FREIGHT", 0.85, "Europe-Asia route bottleneck"),
        ("SUEZ_CANAL", "BRENT_CRUDE", 0.50, "Refined fuel & LNG diversion"),
        ("STRAIT_OF_MALACCA", "BRENT_CRUDE", 0.55, "Asian crude import disruption"),
        ("STRAIT_OF_MALACCA", "SEMI_SUPPLY", 0.62, "Electronics shipping bottleneck"),
        ("TAIWAN_STRAIT", "SEMI_SUPPLY", 0.96, "Leading-edge wafer fab concentration"),
        ("TAIWAN_STRAIT", "RISK_OFF_VOL", 0.88, "Global equity risk-off shock"),
        ("TAIWAN_STRAIT", "GOLD_SAFE_HAVEN", 0.68, "Global flight to safety"),
        ("TAIWAN_STRAIT", "DEFENSE_SPEND", 0.80, "Indo-Pacific defense acceleration"),
    ]
    for src, dst, w, why in chokepoint_edges:
        g.add_edge(src, dst, weight=w, reason=why)

    # Macro -> Sector signed sensitivities
    macro_sector_edges = [
        # Oil shock
        ("BRENT_CRUDE", "ENERGY", +0.78, "Oil producers can earn more per barrel when crude rises"),
        ("BRENT_CRUDE", "AVIATION", -0.82, "Jet fuel is ~35-40% of airline costs"),
        ("BRENT_CRUDE", "CHEMICALS_PAINTS", -0.68, "Crude derivatives drive paint/chemical input costs"),
        ("BRENT_CRUDE", "AUTO_EV", -0.40, "Higher fuel prices soften ICE demand"),
        ("BRENT_CRUDE", "FMCG", -0.25, "Packaging & diesel transport margin drag"),
        ("BRENT_CRUDE", "BANKING", -0.22, "Inflation fears delay rate cuts"),
        # Defense spend
        ("DEFENSE_SPEND", "DEFENSE", +0.86, "Direct orderbook & backlog expansion"),
        # Freight
        ("CONTAINER_FREIGHT", "AVIATION", -0.45, "Air/sea logistics disruption"),
        ("CONTAINER_FREIGHT", "AUTO_EV", -0.32, "Imported component delays"),
        ("CONTAINER_FREIGHT", "METALS_INFRA", -0.20, "Higher landed shipping costs"),
        # Gold
        ("GOLD_SAFE_HAVEN", "SAFE_HAVEN_GOLD", +0.85, "Safe-haven & inflation hedge inflows"),
        # USD / INR
        ("USD_STRENGTH", "TECH_IT", +0.34, "USD-billed IT exporters benefit on FX translation"),
        ("USD_STRENGTH", "PHARMA", +0.28, "US export revenues gain in INR"),
        ("USD_STRENGTH", "AVIATION", -0.32, "USD aircraft leases & ATF cost rise"),
        # Risk-off vol
        ("RISK_OFF_VOL", "BANKING", -0.45, "Credit spread widening & FII outflows"),
        ("RISK_OFF_VOL", "TECH_IT", -0.38, "High-multiple equities compress on VIX spike"),
        ("RISK_OFF_VOL", "SEMICONDUCTORS", -0.48, "High-beta growth sees fast de-risking"),
        ("RISK_OFF_VOL", "METALS_INFRA", -0.40, "Global growth slowdown pricing"),
        # Semi supply
        ("SEMI_SUPPLY", "SEMICONDUCTORS", -0.82, "Fab/equipment supply bottleneck"),
        ("SEMI_SUPPLY", "AUTO_EV", -0.42, "Automotive chip delays"),
        ("SEMI_SUPPLY", "TECH_IT", -0.30, "AI server delivery slippage"),
        # Rates (hawkish=+1)
        ("RATE_EXPECTATIONS", "BANKING", +0.28, "Net interest margin support (offset by credit risk)"),
        ("RATE_EXPECTATIONS", "TECH_IT", -0.58, "Higher discount rates compress tech valuations"),
        ("RATE_EXPECTATIONS", "SEMICONDUCTORS", -0.50, "Growth duration sensitivity"),
        ("RATE_EXPECTATIONS", "AUTO_EV", -0.36, "Auto loan rates dampen demand"),
        ("RATE_EXPECTATIONS", "SAFE_HAVEN_GOLD", -0.48, "Higher real yields compete with non-yielding gold"),
    ]
    for src, dst, w, why in macro_sector_edges:
        g.add_edge(src, dst, weight=w, reason=why)

    # Explain why a company can react differently from the sector average.
    overrides = {
        "BPCL.NS": (-0.38, "Sudden crude cost increases can squeeze fuel marketing margins"),
        "RELIANCE.NS": (0.42, "Retail and telecom dilute the impact of crude on the group"),
        "TITAN.NS": (0.35, "Jewellery demand can offset part of the benefit from rising gold"),
        "DIXON.NS": (0.45, "Component shortages can delay electronics assembly"),
    }
    for asset in UNIVERSE:
        if asset.symbol.startswith("^"):
            continue
        mult, reason = overrides.get(asset.symbol, (1.0, ""))
        g.add_edge(asset.sector, asset.symbol, weight=mult, reason=reason)

    return g


GRAPH = build_exposure_graph()


def _regime_multiplier(regime: RegimeCode) -> float:
    return {"CALM": 1.0, "ELEVATED": 1.25, "CRISIS": 1.55}[regime]


@lru_cache(maxsize=4096)
def _exposure_paths(seed: str, symbol: str) -> tuple[tuple[str, ...], ...]:
    """Reuse only static graph paths. Recompute weights and forecasts for each event."""
    paths = nx.all_simple_paths(GRAPH, seed, symbol, cutoff=3)
    return tuple(tuple(path) for path in islice(paths, 4))


def score_event_impacts(
    *,
    event_id: str,
    chokepoints: list[str],
    shock_tags: list[str],
    shock_magnitude: float,
    affected_sectors: list[str],
    affected_symbols: list[str],
    regime: RegimeCode = "ELEVATED",
    horizon: Literal["1h", "1d", "5d", "30d"] = "5d",
    source_trust: float = 0.80,
    model_version: str = "exposure-v2",
    max_results: int = 12,
    elasticity_overrides: dict[str, float] | None = None,
    empirical_betas: dict[str, dict[str, Any]] | None = None,
) -> list[ImpactBand]:
    """
    Propagate a verified event across the temporal exposure graph (up to 3 hops:
    Chokepoint -> Macro -> Sector -> Asset) and output calibrated p10/p50/p90 bands.
    """
    horizon_scale = {"1h": 0.35, "1d": 0.65, "5d": 1.0, "30d": 1.65}[horizon]
    reg_mult = _regime_multiplier(regime)
    base_amp = max(0.15, min(1.0, shock_magnitude)) * 6.0 * horizon_scale * source_trust

    scores: dict[str, float] = {}
    best_path: dict[str, list[str]] = {}
    best_reason: dict[str, str] = {}

    # Count each macro channel once. Prefer the strongest named route over
    # an echo of the same driver in the headline (e.g. Hormuz plus Brent).
    channels: dict[str, tuple[str, float]] = {}
    for cp in sorted(set(chokepoints)):
        if cp not in GRAPH:
            continue
        for channel, edge in GRAPH[cp].items():
            if channel not in channels or edge["weight"] > channels[channel][1]:
                channels[channel] = (cp, edge["weight"])
    for tag in shock_tags:
        if tag in GRAPH:
            channels.setdefault(tag, (tag, 0.90))
    # A sector name alone supplies context but no direction for a price shock.

    for asset in UNIVERSE if channels else ():
        sym = asset.symbol
        if sym.startswith("^") or sym.endswith(("=F", "=X")):
            continue
        effects: list[tuple[float, tuple[str, ...]]] = []
        for channel in sorted(channels):
            # Currency translation into rupees applies only to Indian issuers.
            if channel == "USD_STRENGTH" and asset.market != "IN":
                continue
            origin, weight = channels[channel]
            for path in _exposure_paths(channel, sym):
                contribution = weight * 0.72
                for u, v in pairwise(path):
                    contribution *= GRAPH[u][v]["weight"]
                full_path = path if channel == origin else (origin, *path)
                effects.append((contribution, full_path))
        if not effects:
            continue
        net = sum(value for value, _ in effects)
        scores[sym] = net
        # Show the strongest route supporting the net direction, even with offsets.
        _, path = max(effects, key=lambda effect: effect[0] if net >= 0 else -effect[0])
        best_path[sym] = [GRAPH.nodes[node].get("label", node) for node in path]
        reasons = [GRAPH[u][v]["reason"] for u, v in pairwise(path) if GRAPH[u][v]["reason"]]
        if GRAPH[path[-2]][sym]["weight"] < 0:
            reasons = reasons[-1:]
        best_reason[sym] = ". ".join(reasons) or f"Sector exposure through {best_path[sym][-2]}"
        if any(value * net < 0 for value, _ in effects):
            best_reason[sym] += ". Other channels partly offset this effect"

    # Direct company mentions override/add direct shock
    for sym in affected_symbols:
        if sym in ASSET_MAP and sym not in scores:
            meta = ASSET_MAP[sym]
            scores[sym] = -0.35 if regime == "CRISIS" else 0.35
            best_path[sym] = ["Direct Filing / News", meta.name]
            best_reason[sym] = "Direct primary-source mention affecting issuer fundamentals."

    ranked = sorted(scores.items(), key=lambda kv: abs(kv[1]), reverse=True)[:max_results]
    bands: list[ImpactBand] = []
    for sym, raw_s in ranked:
        if abs(raw_s) < 0.08:
            continue
        meta = ASSET_MAP[sym]
        cal = (elasticity_overrides or {}).get(meta.sector, 1.0)
        # Blend gently toward observed empirical oil beta when oil drives the shock and fit is reliable
        if empirical_betas and "BRENT_CRUDE" in channels and sym in empirical_betas:
            eb = empirical_betas[sym]
            n_obs = int(eb.get("beta_obs") or 0)
            oil_r2 = float(eb.get("oil_r2") or 0.0)
            oil_emp = eb.get("oil_beta_emp")
            if n_obs >= 40 and oil_r2 >= 0.08 and isinstance(oil_emp, (int, float)):
                # Only adjust magnitude modestly within [0.55, 1.45] to preserve structural sign safety
                prior_oil = abs(SECTOR_MAP[meta.sector].oil_beta) if meta.sector in SECTOR_MAP else 0.0
                if prior_oil > 0.15 and (raw_s * float(oil_emp)) > 0:
                    ratio = max(0.55, min(1.45, abs(float(oil_emp)) / prior_oil))
                    cal *= 0.65 + 0.35 * ratio
        p50 = max(-18.0, min(18.0, raw_s * base_amp * cal))
        spread = (1.35 + abs(p50) * 0.38) * reg_mult
        p10 = round(p50 - spread, 2)
        p50_r = round(p50, 2)
        p90 = round(p50 + spread, 2)
        conf = round(max(0.32, min(0.88, 0.42 + source_trust * 0.36 - (reg_mult - 1.0) * 0.16)), 2)
        bias: Literal["POSITIVE", "NEGATIVE", "MIXED"] = (
            "POSITIVE" if p50_r > 0.45 else ("NEGATIVE" if p50_r < -0.45 else "MIXED")
        )
        bands.append(
            ImpactBand(
                event_id=event_id,
                symbol=sym,
                company_name=meta.name,
                market=meta.market,
                sector=meta.sector,
                horizon=horizon,
                p10_pct=p10,
                p50_pct=p50_r,
                p90_pct=p90,
                confidence=conf,
                regime=regime,
                analog_sample_size=0,
                model_version=model_version,
                causal_path=best_path.get(sym, [meta.name]),
                plain_english_reason=best_reason.get(sym, f"Exposure through {meta.sector}."),
                direction_bias=bias,
            )
        )
    return bands
