"""Tiered equity scanner universe loader (Core 49, NIFTY 50, S&P 100, extensible to 500+)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select

from app.db.models import UniverseSymbolRow, get_session
from app.impact_engine.knowledge_graph import UNIVERSE

# Liquid NIFTY 50 constituents (Yahoo .NS suffixes; verified active, no TATAMOTORS.NS)
NIFTY_50_SEED: tuple[tuple[str, str, str], ...] = (
    ("RELIANCE.NS", "Reliance Industries", "ENERGY"),
    ("TCS.NS", "Tata Consultancy Services", "TECH_IT"),
    ("HDFCBANK.NS", "HDFC Bank", "BANKING"),
    ("ICICIBANK.NS", "ICICI Bank", "BANKING"),
    ("INFY.NS", "Infosys", "TECH_IT"),
    ("BHARTIARTL.NS", "Bharti Airtel", "TELECOM"),
    ("ITC.NS", "ITC Ltd", "FMCG"),
    ("SBIN.NS", "State Bank of India", "BANKING"),
    ("LT.NS", "Larsen & Toubro", "METALS_INFRA"),
    ("HINDUNILVR.NS", "Hindustan Unilever", "FMCG"),
    ("KOTAKBANK.NS", "Kotak Mahindra Bank", "BANKING"),
    ("AXISBANK.NS", "Axis Bank", "BANKING"),
    ("BAJFINANCE.NS", "Bajaj Finance", "BANKING"),
    ("ASIANPAINT.NS", "Asian Paints", "CHEMICALS_PAINTS"),
    ("MARUTI.NS", "Maruti Suzuki", "AUTO_EV"),
    ("SUNPHARMA.NS", "Sun Pharma", "PHARMA"),
    ("TITAN.NS", "Titan Company", "CONSUMER"),
    ("ULTRACEMCO.NS", "UltraTech Cement", "METALS_INFRA"),
    ("WIPRO.NS", "Wipro", "TECH_IT"),
    ("HCLTECH.NS", "HCL Technologies", "TECH_IT"),
    ("NTPC.NS", "NTPC", "ENERGY"),
    ("ONGC.NS", "ONGC", "ENERGY"),
    ("POWERGRID.NS", "Power Grid Corp", "ENERGY"),
    ("COALINDIA.NS", "Coal India", "ENERGY"),
    ("TATASTEEL.NS", "Tata Steel", "METALS_INFRA"),
    ("JSWSTEEL.NS", "JSW Steel", "METALS_INFRA"),
    ("HINDALCO.NS", "Hindalco", "METALS_INFRA"),
    ("ADANIENT.NS", "Adani Enterprises", "METALS_INFRA"),
    ("ADANIPORTS.NS", "Adani Ports", "AVIATION_LOGISTICS"),
    ("M&M.NS", "Mahindra & Mahindra", "AUTO_EV"),
    ("BAJAJ-AUTO.NS", "Bajaj Auto", "AUTO_EV"),
    ("EICHERMOT.NS", "Eicher Motors", "AUTO_EV"),
    ("HEROMOTOCO.NS", "Hero MotoCorp", "AUTO_EV"),
    ("DRREDDY.NS", "Dr Reddy's Labs", "PHARMA"),
    ("CIPLA.NS", "Cipla", "PHARMA"),
    ("APOLLOHOSP.NS", "Apollo Hospitals", "PHARMA"),
    ("NESTLEIND.NS", "Nestle India", "FMCG"),
    ("BRITANNIA.NS", "Britannia", "FMCG"),
    ("TATACONSUM.NS", "Tata Consumer", "FMCG"),
    ("TECHM.NS", "Tech Mahindra", "TECH_IT"),
    ("INDUSINDBK.NS", "IndusInd Bank", "BANKING"),
    ("GRASIM.NS", "Grasim Industries", "METALS_INFRA"),
    ("BPCL.NS", "Bharat Petroleum", "ENERGY"),
    ("BAJAJFINSV.NS", "Bajaj Finserv", "BANKING"),
    ("SHRIRAMFIN.NS", "Shriram Finance", "BANKING"),
    ("TRENT.NS", "Trent", "CONSUMER"),
    ("BEL.NS", "Bharat Electronics", "DEFENSE"),
    ("HAL.NS", "Hindustan Aeronautics", "DEFENSE"),
)

# Liquid S&P 100 blue-chip equities
SP_100_SEED: tuple[tuple[str, str, str], ...] = (
    ("AAPL", "Apple", "TECH_IT"),
    ("MSFT", "Microsoft", "TECH_IT"),
    ("NVDA", "Nvidia", "SEMICONDUCTORS"),
    ("AMZN", "Amazon", "CONSUMER"),
    ("GOOGL", "Alphabet", "TECH_IT"),
    ("META", "Meta Platforms", "TECH_IT"),
    ("BRK-B", "Berkshire Hathaway", "BANKING"),
    ("AVGO", "Broadcom", "SEMICONDUCTORS"),
    ("TSLA", "Tesla", "AUTO_EV"),
    ("LLY", "Eli Lilly", "PHARMA"),
    ("JPM", "JPMorgan Chase", "BANKING"),
    ("V", "Visa", "BANKING"),
    ("UNH", "UnitedHealth", "PHARMA"),
    ("XOM", "Exxon Mobil", "ENERGY"),
    ("MA", "Mastercard", "BANKING"),
    ("COST", "Costco", "FMCG"),
    ("PG", "Procter & Gamble", "FMCG"),
    ("JNJ", "Johnson & Johnson", "PHARMA"),
    ("HD", "Home Depot", "CONSUMER"),
    ("MRK", "Merck", "PHARMA"),
    ("ABBV", "AbbVie", "PHARMA"),
    ("CVX", "Chevron", "ENERGY"),
    ("KO", "Coca-Cola", "FMCG"),
    ("PEP", "PepsiCo", "FMCG"),
    ("CRM", "Salesforce", "TECH_IT"),
    ("BAC", "Bank of America", "BANKING"),
    ("WMT", "Walmart", "FMCG"),
    ("AMD", "AMD", "SEMICONDUCTORS"),
    ("NFLX", "Netflix", "CONSUMER"),
    ("ORCL", "Oracle", "TECH_IT"),
    ("ADBE", "Adobe", "TECH_IT"),
    ("ACN", "Accenture", "TECH_IT"),
    ("TMO", "Thermo Fisher", "PHARMA"),
    ("CSCO", "Cisco", "TECH_IT"),
    ("LIN", "Linde", "CHEMICALS_PAINTS"),
    ("ABT", "Abbott Labs", "PHARMA"),
    ("MCD", "McDonald's", "CONSUMER"),
    ("TXN", "Texas Instruments", "SEMICONDUCTORS"),
    ("QCOM", "Qualcomm", "SEMICONDUCTORS"),
    ("PM", "Philip Morris", "FMCG"),
    ("WFC", "Wells Fargo", "BANKING"),
    ("CAT", "Caterpillar", "METALS_INFRA"),
    ("DIS", "Walt Disney", "CONSUMER"),
    ("IBM", "IBM", "TECH_IT"),
    ("GE", "GE Aerospace", "DEFENSE"),
    ("INTU", "Intuit", "TECH_IT"),
    ("AMGN", "Amgen", "PHARMA"),
    ("NOW", "ServiceNow", "TECH_IT"),
    ("VZ", "Verizon", "TELECOM"),
    ("PFE", "Pfizer", "PHARMA"),
    ("GS", "Goldman Sachs", "BANKING"),
    ("RTX", "RTX Corp", "DEFENSE"),
    ("HON", "Honeywell", "DEFENSE"),
    ("UNP", "Union Pacific", "AVIATION_LOGISTICS"),
    ("SPGI", "S&P Global", "BANKING"),
    ("LOW", "Lowe's", "CONSUMER"),
    ("BA", "Boeing", "DEFENSE"),
    ("BKNG", "Booking Holdings", "CONSUMER"),
    ("LMT", "Lockheed Martin", "DEFENSE"),
    ("MS", "Morgan Stanley", "BANKING"),
    ("BLK", "BlackRock", "BANKING"),
    ("SYK", "Stryker", "PHARMA"),
    ("DE", "Deere & Co", "METALS_INFRA"),
    ("NEE", "NextEra Energy", "ENERGY"),
    ("COP", "ConocoPhillips", "ENERGY"),
    ("SLB", "SLB", "ENERGY"),
    ("UPS", "UPS", "AVIATION_LOGISTICS"),
    ("DAL", "Delta Air Lines", "AVIATION_LOGISTICS"),
    ("FDX", "FedEx", "AVIATION_LOGISTICS"),
    ("NKE", "Nike", "CONSUMER"),
    ("SBUX", "Starbucks", "CONSUMER"),
    ("MDT", "Medtronic", "PHARMA"),
    ("BMY", "Bristol Myers", "PHARMA"),
    ("INTC", "Intel", "SEMICONDUCTORS"),
    ("MU", "Micron", "SEMICONDUCTORS"),
    ("SO", "Southern Company", "ENERGY"),
    ("DUK", "Duke Energy", "ENERGY"),
    ("CL", "Colgate-Palmolive", "FMCG"),
    ("MO", "Altria", "FMCG"),
    ("TGT", "Target", "CONSUMER"),
    ("C", "Citigroup", "BANKING"),
    ("AXP", "American Express", "BANKING"),
    ("USB", "US Bancorp", "BANKING"),
    ("GM", "General Motors", "AUTO_EV"),
    ("F", "Ford Motor", "AUTO_EV"),
    ("NOC", "Northrop Grumman", "DEFENSE"),
    ("GD", "General Dynamics", "DEFENSE"),
)


def seed_universe_symbols() -> int:
    """Idempotently populate `universe_symbols` with Core 49 + NIFTY 50 + S&P 100 equities."""
    now = datetime.now(UTC)
    records: dict[str, dict[str, str]] = {}

    for asset in UNIVERSE:
        if asset.sector == "INDEX" or asset.symbol.startswith("^") or asset.symbol.endswith(("=F", "=X")):
            continue
        records[asset.symbol] = {
            "symbol": asset.symbol,
            "company_name": asset.name,
            "market": asset.market,
            "sector": asset.sector,
            "index_tag": "CORE",
        }
    for sym, name, sec in NIFTY_50_SEED:
        records.setdefault(sym, {"symbol": sym, "company_name": name, "market": "IN", "sector": sec, "index_tag": "NIFTY50"})
    for sym, name, sec in SP_100_SEED:
        records.setdefault(sym, {"symbol": sym, "company_name": name, "market": "US", "sector": sec, "index_tag": "SP100"})

    with get_session() as db:
        existing = {r.symbol: r for r in db.scalars(select(UniverseSymbolRow)).all()}
        added = 0
        for sym, rec in records.items():
            if sym not in existing:
                db.add(UniverseSymbolRow(**rec, active=True, updated_at_utc=now))
                added += 1
        db.commit()
    return added


def get_scanner_universe(tier: str = "standard") -> list[dict[str, Any]]:
    """Return active equity symbols for the configured scanner tier (`core` | `standard` | `expanded`)."""
    t = (tier or "standard").strip().lower()
    seed_universe_symbols()
    with get_session() as db:
        rows = db.scalars(select(UniverseSymbolRow).where(UniverseSymbolRow.active.is_(True))).all()
    if t == "core":
        rows = [r for r in rows if r.index_tag == "CORE"]
    elif t == "standard":
        rows = [r for r in rows if r.index_tag in ("CORE", "NIFTY50", "SP100")]
    return [
        {
            "symbol": r.symbol,
            "company_name": r.company_name,
            "market": r.market,
            "sector": r.sector,
            "index_tag": r.index_tag,
        }
        for r in sorted(rows, key=lambda x: (x.market, x.symbol))
    ]
