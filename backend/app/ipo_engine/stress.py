"""Live Open-IPO World-Event & Sector-Peer Stress Engine (Official SEC S-1 + Labeled Fixture Fallback)."""

from __future__ import annotations

import re
from datetime import date, timedelta

from app.schemas.truth import (
    FreshnessLabel,
    OpenIPOAssessment,
    RegimeCode,
    SectorPulse,
    SourceTier,
    VerifiedEvent,
)

_S1_TITLE_RE = re.compile(r"^\s*(?:S-1(?:/A)?|F-1(?:/A)?)\s*-\s*(.+?)\s*(?:\(\d{6,10}\))?(?:\s*\(Filer\))?\s*$", re.IGNORECASE)


def _guess_sector_from_text(text: str) -> str:
    low = text.lower()

    def has_any(*patterns: str) -> bool:
        return any(re.search(p, low) for p in patterns)

    if has_any(r"\bbio(tech|pharma)?\b", r"\bpharma", r"\btherapeut", r"\bmed(ical|tech)?\b", r"\bhealth(care)?\b", r"\bclinic", r"\bgenom"):
        return "PHARMA"
    if has_any(r"\bsemiconductor", r"\bchip(set)?\b", r"\bsilicon\b", r"\bsoftware\b", r"\bcloud\b", r"\bcyber", r"\bdata center\b", r"\bai\b"):
        return "SEMICONDUCTORS"
    if has_any(r"\benergy\b", r"\boil\b", r"\bgas\b", r"\bsolar\b", r"\bpower\b", r"\bpetrol", r"\bgrid\b"):
        return "ENERGY"
    if has_any(r"\bdefen[cs]e\b", r"\baerospace\b", r"\bdrone\b", r"\bmissile\b", r"\bspacecraft\b", r"\brocket\b"):
        return "DEFENSE"
    if has_any(r"\buranium\b", r"\bmining\b", r"\bmineral", r"\bmetal", r"\bsteel\b", r"\bgold\b", r"\broyalty\b"):
        return "METALS_INFRA"
    if has_any(r"\bbank\b", r"\bfinanc", r"\bcapital\b", r"\binsur", r"\bacquisition corp\b", r"\bspac\b", r"\btrust\b", r"\bfund\b"):
        return "BANKING"
    if has_any(r"\bauto(motive)?\b", r"\bev\b", r"\bvehicle", r"\bbattery\b", r"\bmobility\b"):
        return "AUTO_EV"
    if has_any(r"\bair(line|way|cargo)?\b", r"\bcargo\b", r"\blogistics\b", r"\bfreight\b", r"\bshipping\b", r"\baviation\b"):
        return "AVIATION"
    if has_any(r"\bbeauty\b", r"\bcosmetic", r"\bapparel\b", r"\bfood", r"\bbeverag", r"\bretail\b", r"\bconsumer\b"):
        return "FMCG"
    return "GENERAL"


def _parse_sec_s1_filings(events: list[VerifiedEvent]) -> list[dict]:
    seen: set[str] = set()
    parsed: list[dict] = []
    for ev in events:
        if ev.provenance.source_id != "sec_edgar_s1":
            continue
        title = ev.summary.headline.strip()
        m = _S1_TITLE_RE.match(title)
        company = (m.group(1) if m else title).strip(" -")
        norm = company.lower()
        if not company or norm in seen:
            continue
        seen.add(norm)
        filed_date = ev.provenance.published_at_utc.date().isoformat()
        parsed.append(
            {
                "ipo_id": f"sec-s1-{ev.event_id}",
                "company_name": company[:120],
                "market": "US",
                "board": "NASDAQ",
                "sector": _guess_sector_from_text(f"{company} {ev.raw_excerpt}"),
                "status": "UPCOMING",
                "price_band": "See S-1 filing",
                "issue_size": "See S-1 filing",
                "open_date": filed_date,
                "close_date": "TBD",
                "listing_date": "TBD",
                "subscription_total_x": None,
                "subscription_qib_x": None,
                "subscription_nii_x": None,
                "subscription_retail_x": None,
                "unofficial_gmp_pct": None,
                "filing_url": ev.provenance.source_url,
                "source_tier": SourceTier.T1_REGULATORY,
                "freshness_label": FreshnessLabel.EOD,
            }
        )
        if len(parsed) >= 6:
            break
    return parsed


def _raw_ipo_catalog() -> list[dict]:
    today = date.today()
    return [
        {
            "ipo_id": "in-energy-grid-2026",
            "company_name": "Bharatiya Solar & Grid Ltd",
            "market": "IN",
            "board": "MAINBOARD",
            "sector": "ENERGY",
            "status": "OPEN",
            "price_band": "₹312 – ₹328",
            "issue_size": "₹4,200 Cr",
            "open_date": (today - timedelta(days=1)).isoformat(),
            "close_date": (today + timedelta(days=1)).isoformat(),
            "listing_date": (today + timedelta(days=5)).isoformat(),
            "subscription_total_x": 6.4,
            "subscription_qib_x": 9.8,
            "subscription_nii_x": 7.1,
            "subscription_retail_x": 4.2,
            "unofficial_gmp_pct": 19.5,
            "filing_url": "https://www.sebi.gov.in/sebiweb/home/HomeAction.do?doListing=yes&sid=3&ssid=15&smid=11",
            "source_tier": SourceTier.T4_UNVERIFIED,
        },
        {
            "ipo_id": "in-aero-defense-2026",
            "company_name": "Vayu Aerospace Systems Ltd",
            "market": "IN",
            "board": "MAINBOARD",
            "sector": "DEFENSE",
            "status": "OPEN",
            "price_band": "₹540 – ₹568",
            "issue_size": "₹1,850 Cr",
            "open_date": today.isoformat(),
            "close_date": (today + timedelta(days=2)).isoformat(),
            "listing_date": (today + timedelta(days=6)).isoformat(),
            "subscription_total_x": 11.2,
            "subscription_qib_x": 14.5,
            "subscription_nii_x": 12.8,
            "subscription_retail_x": 8.4,
            "unofficial_gmp_pct": 31.0,
            "filing_url": "https://www.nseindia.com/market-data/all-upcoming-issues-ipo",
            "source_tier": SourceTier.T4_UNVERIFIED,
        },
        {
            "ipo_id": "in-jet-logistics-2026",
            "company_name": "Deccan Cargo Air Ltd",
            "market": "IN",
            "board": "MAINBOARD",
            "sector": "AVIATION",
            "status": "OPEN",
            "price_band": "₹205 – ₹216",
            "issue_size": "₹980 Cr",
            "open_date": (today - timedelta(days=1)).isoformat(),
            "close_date": (today + timedelta(days=1)).isoformat(),
            "listing_date": (today + timedelta(days=5)).isoformat(),
            "subscription_total_x": 1.15,
            "subscription_qib_x": 0.62,
            "subscription_nii_x": 0.88,
            "subscription_retail_x": 1.65,
            "unofficial_gmp_pct": 2.0,
            "filing_url": "https://www.bseindia.com/markets/PublicIssues/IPOIssues_new.aspx",
            "source_tier": SourceTier.T4_UNVERIFIED,
        },
        {
            "ipo_id": "us-ai-chip-2026",
            "company_name": "Helios Silicon Fabrics Inc",
            "market": "US",
            "board": "NASDAQ",
            "sector": "SEMICONDUCTORS",
            "status": "OPEN",
            "price_band": "$24 – $27",
            "issue_size": "$1.4B",
            "open_date": today.isoformat(),
            "close_date": (today + timedelta(days=3)).isoformat(),
            "listing_date": (today + timedelta(days=5)).isoformat(),
            "subscription_total_x": 4.8,
            "subscription_qib_x": 5.5,
            "subscription_nii_x": None,
            "subscription_retail_x": 3.1,
            "unofficial_gmp_pct": None,
            "filing_url": "https://www.sec.gov/edgar/search/#/forms=S-1",
            "source_tier": SourceTier.T4_UNVERIFIED,
        },
        {
            "ipo_id": "in-sme-chem-2026",
            "company_name": "Narmada Specialty Resins SME",
            "market": "IN",
            "board": "SME",
            "sector": "CHEMICALS_PAINTS",
            "status": "UPCOMING",
            "price_band": "₹94 – ₹99",
            "issue_size": "₹62 Cr",
            "open_date": (today + timedelta(days=2)).isoformat(),
            "close_date": (today + timedelta(days=4)).isoformat(),
            "listing_date": (today + timedelta(days=8)).isoformat(),
            "subscription_total_x": None,
            "subscription_qib_x": None,
            "subscription_nii_x": None,
            "subscription_retail_x": None,
            "unofficial_gmp_pct": 8.5,
            "filing_url": "https://www.nseindia.com/emerge/market-data/all-upcoming-issues-ipo",
            "source_tier": SourceTier.T4_UNVERIFIED,
        },
    ]


def evaluate_open_ipos(
    *,
    sector_pulses: list[SectorPulse],
    vix_regime: RegimeCode = "ELEVATED",
    middle_east_risk_score: float = 62.0,
    include_sme: bool = True,
    sec_s1_events: list[VerifiedEvent] | None = None,
    india_ipo_rows: list[dict] | None = None,
) -> list[OpenIPOAssessment]:
    """
    Dynamically score live NSE India IPOs + real SEC EDGAR S-1 filings (T1_REGULATORY)
    plus clearly labeled reference fixtures against live sector peers, oil risk & volatility regime.
    """
    sec_lookup: dict[tuple[str, str], SectorPulse] = {(p.market, p.sector_id): p for p in sector_pulses}
    out: list[OpenIPOAssessment] = []

    live_s1 = _parse_sec_s1_filings(sec_s1_events or [])
    live_in = list(india_ipo_rows or [])
    catalog = live_in + live_s1 + _raw_ipo_catalog()

    for row in catalog:
        if not include_sme and row["board"] == "SME":
            continue
        pulse = sec_lookup.get((row["market"], row["sector"]))
        peer_chg = pulse.change_pct if pulse else 0.0
        oil_beta = pulse.oil_beta if pulse else 0.0

        # World-event headwind/tailwind score (-100 = severe headwind, +100 = strong tailwind)
        me_pressure = (middle_east_risk_score - 40.0) * 0.85  # >0 means elevated crisis
        oil_impact = oil_beta * me_pressure
        vix_drag = {"CALM": 6.0, "ELEVATED": -10.0, "CRISIS": -28.0}[vix_regime]
        headwind = round(max(-100.0, min(100.0, oil_impact + peer_chg * 6.5 + vix_drag)), 1)

        qib = row["subscription_qib_x"] or 0.0
        base = 50.0 + headwind * 0.42 + min(28.0, qib * 2.1)
        if row["board"] == "SME":
            base -= 8.0  # Lower liquidity penalty
        conviction = int(max(12, min(95, round(base))))

        risk_flags: list[str] = []
        if vix_regime in ("ELEVATED", "CRISIS"):
            risk_flags.append(f"Volatility regime is {vix_regime}: listing pops compress sharply during fear spikes.")
        if oil_beta <= -0.4 and middle_east_risk_score >= 55:
            risk_flags.append(f"High negative oil sensitivity ({oil_beta:+.2f}) during active Middle East tension.")
        if peer_chg < -1.0:
            risk_flags.append(f"Listed sector peers are down {peer_chg:.2f}% — valuation cushion shrunk.")
        if row["subscription_qib_x"] is not None and row["subscription_qib_x"] < 1.0:
            risk_flags.append("Weak institutional (QIB) demand (<1.0x) so far.")
        if row["board"] == "SME":
            risk_flags.append("SME board carries higher lot size & thin post-listing liquidity.")

        if conviction >= 72:
            verdict = "FAVORABLE_SETUP"
        elif conviction >= 54:
            verdict = "SELECTIVE_APPLY"
        elif conviction >= 38:
            verdict = "CAUTIOUS"
        else:
            verdict = "AVOID_RISK_OFF"

        eli10 = (
            f"{row['company_name']} ({row['sector'].replace('_', ' ').title()}) is {row['status'].lower()} "
            f"while its rival stocks moved {peer_chg:+.2f}% and world-event score is {headwind:+.0f}. "
            + (
                f"Big institutions (QIB) already bid {qib:.1f}x."
                if qib > 0
                else "Subscription hasn't opened yet — watch QIB demand on Day 2-3."
            )
        )

        out.append(
            OpenIPOAssessment(
                ipo_id=row["ipo_id"],
                company_name=row["company_name"],
                market=row["market"],
                board=row["board"],
                sector=row["sector"],
                status=row["status"],
                price_band=row["price_band"],
                issue_size=row["issue_size"],
                open_date=row["open_date"],
                close_date=row["close_date"],
                listing_date=row["listing_date"],
                subscription_total_x=row["subscription_total_x"],
                subscription_qib_x=row["subscription_qib_x"],
                subscription_nii_x=row["subscription_nii_x"],
                subscription_retail_x=row["subscription_retail_x"],
                unofficial_gmp_pct=row["unofficial_gmp_pct"],
                peer_sector_change_pct=round(peer_chg, 2),
                vix_regime=vix_regime,
                world_event_headwind=headwind,
                verdict=verdict,
                conviction=conviction,
                eli10_note=eli10,
                risk_flags=risk_flags,
                filing_url=row["filing_url"],
                source_tier=row["source_tier"],
                freshness_label=row.get("freshness_label", FreshnessLabel.SYNTHETIC_FIXTURE),
            )
        )

    out.sort(
        key=lambda i: (
            i.freshness_label != FreshnessLabel.SYNTHETIC_FIXTURE,
            i.status == "OPEN",
            i.conviction,
        ),
        reverse=True,
    )
    return out
