"""
Event Bus with automatic Redis Streams backend (Docker / scale mode)
and zero-Docker in-process asyncio fallback (local Windows mode).
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import UTC, datetime
from typing import Any

from app.core.config import get_settings


class BloomLiteEventBus:
    def __init__(self) -> None:
        self._redis = None
        self._queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=2000)
        self.mode: str = "asyncio-local"

    async def connect(self) -> str:
        url = get_settings().redis_url.strip()
        if not url:
            self.mode = "asyncio-local"
            return self.mode
        try:
            import redis.asyncio as aioredis  # type: ignore

            client = aioredis.from_url(url, decode_responses=True, socket_connect_timeout=3, socket_timeout=3)
            await client.ping()
            self._redis = client
            self.mode = "redis-streams"
        except Exception:
            logging.getLogger(__name__).exception("Redis connection failed")
            self._redis = None
            self.mode = "asyncio-local-fallback"
        return self.mode

    async def publish(self, stream: str, event_type: str, payload: dict[str, Any]) -> None:
        envelope = {
            "type": event_type,
            "stream": stream,
            "timestamp_utc": datetime.now(UTC).isoformat(),
            "payload": payload,
        }
        if self._redis is not None:
            try:
                await self._redis.xadd(
                    f"bloomlite:{stream}",
                    {"data": json.dumps(envelope, default=str)},
                    maxlen=5000,
                    approximate=True,
                )
                self.mode = "redis-streams"
                return
            except Exception:
                logging.getLogger(__name__).exception("Redis publish failed")
                self.mode = "asyncio-local-fallback"
        if self._queue.full():
            self._queue.get_nowait()
            self._queue.task_done()
        self._queue.put_nowait(envelope)

    async def close(self) -> None:
        if self._redis is not None:
            try:
                await self._redis.aclose()
            except Exception:
                logging.getLogger(__name__).exception("Redis disconnect failed")
            self._redis = None

    def status(self) -> dict[str, Any]:
        return {"mode": self.mode, "queued_local": self._queue.qsize()}


bus = BloomLiteEventBus()
