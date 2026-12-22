"""
Real-Time $0/mo Broker WebSocket Tick Hub & <10s Day-Trading Freshness Gate.

Supports live streaming slots for:
  - US: Alpaca IEX (`ALPACA_API_KEY` + `ALPACA_API_SECRET`) & Finnhub (`FINNHUB_API_KEY`)
  - India: Angel One SmartAPI (`ANGEL_API_KEY`), Fyers (`FYERS_APP_ID`), Dhan (`DHAN_ACCESS_TOKEN`)

Zero fabrication invariant:
  - Observed 5m return (`change_5m_pct`) and intraday `vwap` are emitted ONLY when real
    ticks exist inside the rolling 5-minute window.
  - Quotes are promoted to `FreshnessLabel.LIVE` ONLY when tick age <= max_intraday_tick_age_seconds (default 10s).
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections import deque
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from app.core.config import Settings, get_settings
from app.schemas.truth import DataStatus, FreshnessLabel, MarketQuote

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class TickRecord:
    symbol: str
    price: float
    size: float
    timestamp_utc: datetime
    provider: str


class RealTimeTickHub:
    """In-memory ring-buffered tick store with strict <10s day-trading freshness gating."""

    def __init__(self, *, max_ticks_per_symbol: int = 1200) -> None:
        self._max_ticks = max_ticks_per_symbol
        self._latest: dict[str, TickRecord] = {}
        self._windows: dict[str, deque[TickRecord]] = {}
        self._provider_state: dict[str, str] = {}
        self._tasks: list[asyncio.Task[Any]] = []
        self._stop_event = asyncio.Event()

    def record_tick(self, tick: TickRecord) -> None:
        if tick.price <= 0 or not tick.symbol:
            return
        sym = tick.symbol.upper()
        self._latest[sym] = tick
        dq = self._windows.setdefault(sym, deque(maxlen=self._max_ticks))
        dq.append(tick)

    def get_latest(self, symbol: str) -> TickRecord | None:
        return self._latest.get(symbol.upper())

    def tick_age_seconds(self, symbol: str, *, now: datetime | None = None) -> float | None:
        rec = self._latest.get(symbol.upper())
        if not rec:
            return None
        ref = now or datetime.now(UTC)
        return max(0.0, (ref - rec.timestamp_utc).total_seconds())

    def is_fresh_for_daytrading(
        self,
        symbol: str,
        *,
        max_age_seconds: int = 10,
        now: datetime | None = None,
    ) -> bool:
        age = self.tick_age_seconds(symbol, now=now)
        return age is not None and age <= float(max_age_seconds)

    def compute_observed_5m_stats(
        self,
        symbol: str,
        *,
        now: datetime | None = None,
    ) -> tuple[float | None, float | None]:
        """Return (change_5m_pct, session_vwap) strictly from observed ticks, or (None, None)."""
        dq = self._windows.get(symbol.upper())
        if not dq:
            return None, None
        ref = now or datetime.now(UTC)
        in_window = [t for t in dq if (ref - t.timestamp_utc).total_seconds() <= 300.0]
        change_5m: float | None = None
        if len(in_window) >= 2 and in_window[0].price > 0:
            change_5m = round(((in_window[-1].price - in_window[0].price) / in_window[0].price) * 100.0, 3)
        total_vol = sum(max(0.0, t.size) for t in dq)
        vwap: float | None = None
        if total_vol > 0:
            vwap = round(sum(t.price * max(0.0, t.size) for t in dq) / total_vol, 4)
        return change_5m, vwap

    def apply_to_quote(
        self,
        quote: MarketQuote,
        *,
        max_age_seconds: int = 10,
        now: datetime | None = None,
    ) -> MarketQuote:
        """Promote a quote to LIVE only when an observed tick meets the <10s freshness gate."""
        rec = self._latest.get(quote.symbol.upper())
        if not rec or not self.is_fresh_for_daytrading(quote.symbol, max_age_seconds=max_age_seconds, now=now):
            return quote
        chg_5m, vwap = self.compute_observed_5m_stats(quote.symbol, now=now)
        chg_1d = round(((rec.price - quote.prev_close) / quote.prev_close) * 100.0, 2) if quote.prev_close > 0 else quote.change_pct
        updated_prov = quote.provenance.model_copy(
            update={
                "source_id": f"ws_{rec.provider}",
                "freshness_label": FreshnessLabel.LIVE,
                "published_at_utc": rec.timestamp_utc,
                "fetched_at_utc": now or datetime.now(UTC),
                "status": DataStatus.VERIFIED,
            }
        )
        return quote.model_copy(
            update={
                "price": rec.price,
                "change_pct": chg_1d,
                "change_5m_pct": chg_5m,
                "vwap": vwap,
                "provenance": updated_prov,
            }
        )

    def configured_providers(self, settings: Settings | None = None) -> dict[str, str]:
        cfg = settings or get_settings()
        return {
            "alpaca_iex": self._provider_state.get(
                "alpaca_iex",
                "READY" if (cfg.alpaca_api_key.strip() and cfg.alpaca_api_secret.strip()) else "UNCONFIGURED",
            ),
            "finnhub": self._provider_state.get(
                "finnhub",
                "READY" if cfg.finnhub_api_key.strip() else "UNCONFIGURED",
            ),
            "angel_smartapi": "SLOT_READY_NEEDS_SDK" if cfg.angel_api_key.strip() else "UNCONFIGURED",
            "fyers": "SLOT_READY_NEEDS_SDK" if cfg.fyers_app_id.strip() else "UNCONFIGURED",
            "dhan": "SLOT_READY_NEEDS_SDK" if cfg.dhan_access_token.strip() else "UNCONFIGURED",
        }

    def status_snapshot(self, settings: Settings | None = None) -> dict[str, Any]:
        cfg = settings or get_settings()
        now = datetime.now(UTC)
        fresh_count = sum(
            1
            for sym in self._latest
            if self.is_fresh_for_daytrading(sym, max_age_seconds=cfg.max_intraday_tick_age_seconds, now=now)
        )
        return {
            "max_intraday_tick_age_seconds": cfg.max_intraday_tick_age_seconds,
            "tracked_symbols": len(self._latest),
            "live_fresh_symbols": fresh_count,
            "daytrading_gate": "OPEN" if fresh_count > 0 else "EOD_FALLBACK",
            "providers": self.configured_providers(cfg),
        }

    async def start(self, us_symbols: list[str], settings: Settings | None = None) -> None:
        cfg = settings or get_settings()
        self._stop_event.clear()
        clean_us = [s.upper() for s in us_symbols if not s.endswith((".NS", ".BO", "=F", "=X")) and not s.startswith("^")]
        if cfg.finnhub_api_key.strip() and clean_us:
            self._tasks.append(asyncio.create_task(self._run_finnhub(cfg.finnhub_api_key.strip(), clean_us[:25])))
        if cfg.alpaca_api_key.strip() and cfg.alpaca_api_secret.strip() and clean_us:
            self._tasks.append(
                asyncio.create_task(
                    self._run_alpaca_iex(cfg.alpaca_api_key.strip(), cfg.alpaca_api_secret.strip(), clean_us[:30])
                )
            )

    async def stop(self) -> None:
        self._stop_event.set()
        for t in self._tasks:
            t.cancel()
            with suppress(asyncio.CancelledError):
                await t
        self._tasks.clear()

    async def _run_finnhub(self, token: str, symbols: list[str]) -> None:
        import websockets

        url = f"wss://ws.finnhub.io?token={token}"
        backoff = 2.0
        while not self._stop_event.is_set():
            try:
                async with websockets.connect(url, ping_interval=20, ping_timeout=10) as ws:
                    self._provider_state["finnhub"] = "STREAMING"
                    backoff = 2.0
                    for sym in symbols:
                        await ws.send(json.dumps({"type": "subscribe", "symbol": sym}))
                    async for raw in ws:
                        if self._stop_event.is_set():
                            break
                        msg = json.loads(raw)
                        if msg.get("type") != "trade":
                            continue
                        for item in msg.get("data", []) or []:
                            ts_ms = item.get("t")
                            px = float(item.get("p") or 0.0)
                            sz = float(item.get("v") or 0.0)
                            sym = str(item.get("s") or "")
                            if sym and px > 0:
                                ts = datetime.fromtimestamp(ts_ms / 1000.0, tz=UTC) if ts_ms else datetime.now(UTC)
                                self.record_tick(TickRecord(symbol=sym, price=px, size=sz, timestamp_utc=ts, provider="finnhub"))
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                self._provider_state["finnhub"] = f"RECONNECTING ({type(exc).__name__})"
                logger.warning("Finnhub WS reconnect in %.1fs: %s", backoff, type(exc).__name__)
                await asyncio.sleep(backoff)
                backoff = min(60.0, backoff * 2.0)

    async def _run_alpaca_iex(self, key: str, secret: str, symbols: list[str]) -> None:
        import websockets

        url = "wss://stream.data.alpaca.markets/v2/iex"
        backoff = 2.0
        while not self._stop_event.is_set():
            try:
                async with websockets.connect(url, ping_interval=20, ping_timeout=10) as ws:
                    self._provider_state["alpaca_iex"] = "AUTHENTICATING"
                    await ws.send(json.dumps({"action": "auth", "key": key, "secret": secret}))
                    await ws.send(json.dumps({"action": "subscribe", "trades": symbols}))
                    self._provider_state["alpaca_iex"] = "STREAMING"
                    backoff = 2.0
                    async for raw in ws:
                        if self._stop_event.is_set():
                            break
                        items = json.loads(raw)
                        if not isinstance(items, list):
                            continue
                        for item in items:
                            if item.get("T") != "t":
                                continue
                            sym = str(item.get("S") or "")
                            px = float(item.get("p") or 0.0)
                            sz = float(item.get("s") or 0.0)
                            raw_ts = item.get("t")
                            if sym and px > 0:
                                ts = datetime.fromisoformat(str(raw_ts)) if raw_ts else datetime.now(UTC)
                                self.record_tick(TickRecord(symbol=sym, price=px, size=sz, timestamp_utc=ts, provider="alpaca_iex"))
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                self._provider_state["alpaca_iex"] = f"RECONNECTING ({type(exc).__name__})"
                logger.warning("Alpaca IEX WS reconnect in %.1fs: %s", backoff, type(exc).__name__)
                await asyncio.sleep(backoff)
                backoff = min(60.0, backoff * 2.0)


tick_hub = RealTimeTickHub()
