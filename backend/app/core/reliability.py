"""Circuit breakers, quorum cross-check, and staleness SLA helpers."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from statistics import median

from app.core.config import get_settings
from app.core.sessions import ET, IST
from app.schemas.truth import DataStatus, FreshnessLabel, MarketQuote, SourceTier


@dataclass
class CircuitBreaker:
    name: str
    failure_threshold: int = 3
    recovery_seconds: float = 120.0
    failures: int = 0
    opened_at: float | None = None
    last_error: str = ""
    last_success_utc: datetime | None = None
    total_ok: int = 0
    total_fail: int = 0

    def allow(self) -> bool:
        return self.opened_at is None or time.monotonic() - self.opened_at >= self.recovery_seconds

    def record_success(self) -> None:
        self.failures = 0
        self.opened_at = None
        self.last_error = ""
        self.last_success_utc = datetime.now(UTC)
        self.total_ok += 1

    def record_failure(self, err: str) -> None:
        self.failures += 1
        self.total_fail += 1
        self.last_error = err[:300]
        if self.failures >= self.failure_threshold:
            self.opened_at = time.monotonic()

    @property
    def state(self) -> str:
        if self.opened_at is None:
            return "CLOSED"
        if (time.monotonic() - self.opened_at) >= self.recovery_seconds:
            return "HALF_OPEN"
        return "OPEN"

    def snapshot(self) -> dict:
        return {
            "name": self.name,
            "state": self.state,
            "failures": self.failures,
            "total_ok": self.total_ok,
            "total_fail": self.total_fail,
            "last_error": self.last_error,
            "last_success_utc": self.last_success_utc.isoformat() if self.last_success_utc else None,
        }


@dataclass
class CircuitRegistry:
    breakers: dict[str, CircuitBreaker] = field(default_factory=dict)

    def get(self, name: str, **kwargs) -> CircuitBreaker:
        if name not in self.breakers:
            self.breakers[name] = CircuitBreaker(name=name, **kwargs)
        return self.breakers[name]

    def all_snapshots(self) -> list[dict]:
        return [cb.snapshot() for cb in self.breakers.values()]


def check_price_quorum(
    quotes: list[tuple[str, float]],
    *,
    max_discrepancy_pct: float = 0.5,
) -> tuple[float, float, DataStatus]:
    """
    Cross-check prices from >=1 provider.
    Returns (consensus_price, discrepancy_pct, DataStatus).
    """
    valid = [(src, float(px)) for src, px in quotes if px and px > 0 and math.isfinite(px)]
    if not valid:
        raise ValueError("No valid price quotes provided")
    prices = sorted(px for _, px in valid)
    consensus = median(prices)
    if len(prices) == 1:
        return consensus, 0.0, DataStatus.VERIFIED
    max_dev = (prices[-1] - prices[0]) / consensus * 100.0
    if max_dev > max_discrepancy_pct:
        return consensus, round(max_dev, 4), DataStatus.CONFLICTING
    return consensus, round(max_dev, 4), DataStatus.VERIFIED


def evaluate_event_status(
    source_tiers: list[SourceTier],
    independent_domains: int,
    *,
    has_contradiction: bool = False,
) -> tuple[SourceTier, DataStatus]:
    """Promote/quarantine an event cluster strictly from its source tiers & quorum."""
    if not source_tiers:
        return SourceTier.T4_UNVERIFIED, DataStatus.DEGRADED
    if has_contradiction:
        best = min(source_tiers, key=_tier_rank)
        return best, DataStatus.CONFLICTING
    best = min(source_tiers, key=_tier_rank)
    if best in (SourceTier.T1_REGULATORY, SourceTier.T2_COMPANY_IR):
        return best, DataStatus.VERIFIED
    if independent_domains >= 2 and best == SourceTier.T3_CORROBORATED_WIRE:
        return SourceTier.T3_CORROBORATED_WIRE, DataStatus.VERIFIED
    return SourceTier.T4_UNVERIFIED, DataStatus.CORROBORATING


def _tier_rank(tier: SourceTier) -> int:
    return {
        SourceTier.T1_REGULATORY: 1,
        SourceTier.T2_COMPANY_IR: 2,
        SourceTier.T3_CORROBORATED_WIRE: 3,
        SourceTier.T4_UNVERIFIED: 4,
    }[tier]


def compute_staleness_status(
    published_at_utc: datetime,
    *,
    max_age_seconds: float,
    now: datetime | None = None,
) -> tuple[float, bool]:
    ref = now or datetime.now(UTC)
    if published_at_utc.tzinfo is None:
        published_at_utc = published_at_utc.replace(tzinfo=UTC)
    age = max(0.0, (ref - published_at_utc).total_seconds())
    return age, age > max_age_seconds or published_at_utc > ref


def quote_status(quote: MarketQuote, *, now: datetime | None = None) -> DataStatus:
    provenance = quote.provenance
    if provenance.status != DataStatus.VERIFIED:
        return provenance.status
    limits = {
        FreshnessLabel.LIVE: get_settings().max_intraday_tick_age_seconds,
        FreshnessLabel.DELAYED_15M: 30 * 60,
        FreshnessLabel.EOD: 4 * 86400,
    }
    limit = limits.get(provenance.freshness_label)
    if limit is None or provenance.source_tier == SourceTier.T4_UNVERIFIED:
        return DataStatus.DEGRADED
    if not all(math.isfinite(v) for v in (quote.price, quote.prev_close, quote.change_pct, quote.rvol)):
        return DataStatus.DEGRADED
    if min(quote.price, quote.prev_close) <= 0:
        return DataStatus.DEGRADED
    published = provenance.published_at_utc
    if published.tzinfo is None:
        published = published.replace(tzinfo=UTC)
    ref = now or datetime.now(UTC)
    if provenance.freshness_label == FreshnessLabel.EOD:
        local = ref.astimezone({"IN": IST, "US": ET}.get(quote.market, UTC))
        # A daily feed must contain the most recently completed weekday session.
        close_hour = {"IN": 16, "US": 17}.get(quote.market, 24)
        expected = local.date() - timedelta(days=int(local.hour < close_hour))
        while expected.weekday() >= 5:
            expected -= timedelta(days=1)
        if published.date() < expected:
            return DataStatus.STALE
    age = (ref - published).total_seconds()
    return DataStatus.VERIFIED if 0 <= age < limit else DataStatus.STALE
