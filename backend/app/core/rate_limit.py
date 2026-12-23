"""Shared token-bucket rate limiter, jittered backoff & persistent SQLite L2 provider cache."""

from __future__ import annotations

import asyncio
import json
import logging
import random
import threading
import time
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select

from app.db.models import ProviderCacheRow, get_session

logger = logging.getLogger(__name__)


class TokenBucket:
    """Thread-safe token bucket enforcing smooth per-provider request pacing."""

    def __init__(self, rate_per_sec: float, *, capacity: float | None = None) -> None:
        self.rate = max(0.05, float(rate_per_sec))
        self.capacity = float(capacity if capacity is not None else max(1.0, self.rate * 2.0))
        self._tokens = self.capacity
        self._last = time.monotonic()
        self._lock = threading.Lock()
        self.wait_count = 0
        self.cooldown_until = 0.0

    def record_rate_limit(self, retry_after_seconds: float = 60.0) -> None:
        wait = max(5.0, min(300.0, float(retry_after_seconds)))
        with self._lock:
            self.cooldown_until = max(self.cooldown_until, time.monotonic() + wait)
            self._tokens = 0.0

    def is_cooling_down(self) -> bool:
        with self._lock:
            return time.monotonic() < self.cooldown_until

    def acquire_sync(self, *, max_wait_seconds: float = 10.0) -> bool:
        """Reserve 1 token synchronously. Returns False if cooling down or wait exceeds budget."""
        deadline = time.monotonic() + max_wait_seconds
        while True:
            with self._lock:
                now = time.monotonic()
                if now < self.cooldown_until:
                    return False
                elapsed = max(0.0, now - self._last)
                self._tokens = min(self.capacity, self._tokens + elapsed * self.rate)
                self._last = now
                if self._tokens >= 1.0:
                    self._tokens -= 1.0
                    return True
                need = (1.0 - self._tokens) / self.rate
                if now + need > deadline:
                    return False
                self.wait_count += 1
            time.sleep(min(need + random.uniform(0.02, 0.15), max(0.01, deadline - time.monotonic())))

    async def acquire_async(self, *, max_wait_seconds: float = 10.0) -> bool:
        deadline = time.monotonic() + max_wait_seconds
        while True:
            with self._lock:
                now = time.monotonic()
                if now < self.cooldown_until:
                    return False
                elapsed = max(0.0, now - self._last)
                self._tokens = min(self.capacity, self._tokens + elapsed * self.rate)
                self._last = now
                if self._tokens >= 1.0:
                    self._tokens -= 1.0
                    return True
                need = (1.0 - self._tokens) / self.rate
                if now + need > deadline:
                    return False
                self.wait_count += 1
            await asyncio.sleep(min(need + random.uniform(0.02, 0.15), max(0.01, deadline - time.monotonic())))


class RateLimitRegistry:
    """Central per-provider rate budgets protecting $0/mo APIs from HTTP 429 bans."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._buckets: dict[str, TokenBucket] = {
            "yfinance_bulk": TokenBucket(0.4, capacity=1.0),   # 1 chunk per 2.5s
            "yfinance_info": TokenBucket(1.5, capacity=2.0),   # 1.5 req/s
            "nse_public": TokenBucket(1.0, capacity=2.0),      # 1 req/s
            "sec_edgar": TokenBucket(4.0, capacity=4.0),       # well below SEC 10 req/s cap
        }
        self.cache_hits = 0
        self.cache_misses = 0

    def get(self, provider: str) -> TokenBucket:
        with self._lock:
            if provider not in self._buckets:
                self._buckets[provider] = TokenBucket(1.0, capacity=2.0)
            return self._buckets[provider]

    def record_cache_hit(self) -> None:
        with self._lock:
            self.cache_hits += 1

    def record_cache_miss(self) -> None:
        with self._lock:
            self.cache_misses += 1

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            total = self.cache_hits + self.cache_misses
            return {
                "cache_hits": self.cache_hits,
                "cache_misses": self.cache_misses,
                "cache_hit_ratio": round(self.cache_hits / total, 4) if total else 0.0,
                "rate_limit_waits_total": sum(b.wait_count for b in self._buckets.values()),
                "cooling_down": [name for name, b in self._buckets.items() if b.is_cooling_down()],
            }


rate_limits = RateLimitRegistry()


def get_cached_payload(provider: str, symbol: str, data_type: str, *, allow_stale: bool = False) -> Any | None:
    """Load payload from persistent SQLite L2 cache; skips expired rows unless allow_stale=True."""
    now = datetime.now(UTC)
    sym = symbol.upper()
    try:
        with get_session() as db:
            row = db.scalar(
                select(ProviderCacheRow).where(
                    ProviderCacheRow.provider == provider,
                    ProviderCacheRow.symbol == sym,
                    ProviderCacheRow.data_type == data_type,
                )
            )
            if row is None:
                rate_limits.record_cache_miss()
                return None
            exp = row.expires_at_utc
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=UTC)
            if not allow_stale and exp <= now:
                rate_limits.record_cache_miss()
                return None
            rate_limits.record_cache_hit()
            return json.loads(row.payload_json)
    except Exception as exc:  # noqa: BLE001 — optional cache read fallback
        logger.debug("L2 cache read skipped for %s/%s/%s: %s", provider, sym, data_type, type(exc).__name__)
        return None


def set_cached_payload(
    provider: str,
    symbol: str,
    data_type: str,
    payload: Any,
    *,
    ttl_seconds: float,
    status: str = "OK",
) -> None:
    """Persist JSON payload into SQLite L2 cache with explicit TTL."""
    now = datetime.now(UTC)
    exp = now + timedelta(seconds=max(60.0, float(ttl_seconds)))
    sym = symbol.upper()
    raw = json.dumps(payload, default=str)
    try:
        with get_session() as db:
            row = db.scalar(
                select(ProviderCacheRow).where(
                    ProviderCacheRow.provider == provider,
                    ProviderCacheRow.symbol == sym,
                    ProviderCacheRow.data_type == data_type,
                )
            )
            if row is None:
                db.add(
                    ProviderCacheRow(
                        provider=provider,
                        symbol=sym,
                        data_type=data_type,
                        payload_json=raw,
                        status=status,
                        fetched_at_utc=now,
                        expires_at_utc=exp,
                    )
                )
            else:
                row.payload_json = raw
                row.status = status
                row.fetched_at_utc = now
                row.expires_at_utc = exp
            db.commit()
    except Exception as exc:  # noqa: BLE001 — non-fatal cache write
        logger.debug("L2 cache write skipped for %s/%s/%s: %s", provider, sym, data_type, type(exc).__name__)


def is_rate_limit_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return "429" in msg or "too many requests" in msg or "rate limit" in msg or "ratelimit" in msg
