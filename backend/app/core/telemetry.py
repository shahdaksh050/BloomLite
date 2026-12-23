"""Low-cardinality RED/USE + Quant MLOps telemetry & zero-dependency Prometheus exposition."""

from __future__ import annotations

import math
import re
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Any

# Standard web + fast API latency histogram buckets (seconds)
LATENCY_BUCKETS: tuple[float, ...] = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)

# Route normalization prevents high-cardinality label explosion in Prometheus
_DYNAMIC_ROUTE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"^/api/stock/[^/]+$"), "/api/stock/{symbol}"),
    (re.compile(r"^/api/derivatives/[^/]+$"), "/api/derivatives/{symbol}"),
    (re.compile(r"^/api/charts/[^/]+$"), "/api/charts/{filename}"),
    (re.compile(r"^/api/screener/saved/[^/]+$"), "/api/screener/saved/{id}"),
    (re.compile(r"^/api/watchlist/[^/]+$"), "/api/watchlist/{symbol}"),
    (re.compile(r"^/api/simulate/[^/]+$"), "/api/simulate/{scenario}"),
)


def normalize_route(path: str) -> str:
    """Collapse dynamic path segments to low-cardinality route templates."""
    for pat, tmpl in _DYNAMIC_ROUTE_PATTERNS:
        if pat.match(path):
            return tmpl
    return path if path.startswith(("/api/", "/metrics", "/ws/")) else "/other"


def _status_class(status_code: int) -> str:
    return f"{status_code // 100}xx" if 100 <= status_code <= 599 else "other"


def _esc_label(val: str) -> str:
    return val.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")


def _quantile(sorted_vals: list[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    pos = (len(sorted_vals) - 1) * q
    lo = math.floor(pos)
    hi = min(lo + 1, len(sorted_vals) - 1)
    frac = pos - lo
    return sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac


@dataclass
class _RouteStats:
    count: int = 0
    errors_5xx: int = 0
    errors_4xx: int = 0
    duration_sum: float = 0.0
    buckets: list[int] | None = None
    recent_ms: deque[float] | None = None

    def __post_init__(self) -> None:
        if self.buckets is None:
            self.buckets = [0] * (len(LATENCY_BUCKETS) + 1)
        if self.recent_ms is None:
            self.recent_ms = deque(maxlen=256)


class TelemetryRegistry:
    """Thread-safe in-process RED/USE & Quant MLOps metric store."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._started_monotonic = time.monotonic()
        self._requests: dict[tuple[str, str, str], int] = {}
        self._routes: dict[str, _RouteStats] = {}
        self._refresh_durations_s: deque[float] = deque(maxlen=64)
        self._refresh_failures = 0
        self._refresh_total = 0
        self._kill_alerts: dict[str, int] = {}
        self._last_psi: dict[str, float] = {}

    def record_request(self, method: str, path: str, status_code: int, duration_seconds: float) -> None:
        route = normalize_route(path)
        s_class = _status_class(status_code)
        dur = max(0.0, float(duration_seconds))
        with self._lock:
            key = (method.upper(), route, s_class)
            self._requests[key] = self._requests.get(key, 0) + 1
            rs = self._routes.setdefault(route, _RouteStats())
            rs.count += 1
            if 500 <= status_code <= 599:
                rs.errors_5xx += 1
            elif 400 <= status_code <= 499:
                rs.errors_4xx += 1
            rs.duration_sum += dur
            placed = False
            for idx, bound in enumerate(LATENCY_BUCKETS):
                if dur <= bound:
                    rs.buckets[idx] += 1  # type: ignore[index]
                    placed = True
                    break
            if not placed:
                rs.buckets[-1] += 1  # type: ignore[index]
            rs.recent_ms.append(dur * 1000.0)  # type: ignore[union-attr]

    def record_refresh(self, duration_seconds: float, *, ok: bool) -> None:
        with self._lock:
            self._refresh_total += 1
            self._refresh_durations_s.append(max(0.0, float(duration_seconds)))
            if not ok:
                self._refresh_failures += 1

    def record_kill_alert(self, kind: str) -> None:
        with self._lock:
            self._kill_alerts[kind] = self._kill_alerts.get(kind, 0) + 1

    def update_factor_psi(self, psi_map: dict[str, float]) -> None:
        with self._lock:
            self._last_psi = {
                k: float(v) for k, v in psi_map.items() if isinstance(v, (int, float)) and math.isfinite(v)
            }

    def snapshot_json(self, *, runtime_gauges: dict[str, Any] | None = None) -> dict[str, Any]:
        """Return bounded RED/USE JSON summary for the in-app Observability dashboard."""
        with self._lock:
            total_req = sum(self._requests.values())
            err_5xx = sum(v for (_, _, sc), v in self._requests.items() if sc == "5xx")
            err_4xx = sum(v for (_, _, sc), v in self._requests.items() if sc == "4xx")
            all_ms: list[float] = []
            route_rows: list[dict[str, Any]] = []
            for route, rs in self._routes.items():
                vals = sorted(rs.recent_ms or ())
                all_ms.extend(vals)
                route_rows.append(
                    {
                        "route": route,
                        "requests": rs.count,
                        "errors_5xx": rs.errors_5xx,
                        "errors_4xx": rs.errors_4xx,
                        "p50_ms": round(_quantile(vals, 0.50), 1),
                        "p95_ms": round(_quantile(vals, 0.95), 1),
                        "p99_ms": round(_quantile(vals, 0.99), 1),
                        "avg_ms": round((rs.duration_sum / max(1, rs.count)) * 1000.0, 1),
                    }
                )
            route_rows.sort(key=lambda r: r["requests"], reverse=True)
            all_ms.sort()
            ref_list = list(self._refresh_durations_s)
            last_ref_ms = round(ref_list[-1] * 1000.0, 0) if ref_list else None
            avg_ref_ms = round((sum(ref_list) / len(ref_list)) * 1000.0, 0) if ref_list else None
            uptime_s = int(time.monotonic() - self._started_monotonic)
            kill_counts = dict(self._kill_alerts)
            psi_snapshot = dict(self._last_psi)
            refresh_total = self._refresh_total
            refresh_fail = self._refresh_failures

        rg = runtime_gauges or {}
        return {
            "uptime_seconds": uptime_s,
            "red": {
                "total_requests": total_req,
                "errors_5xx": err_5xx,
                "errors_4xx": err_4xx,
                "error_rate_pct": round((err_5xx / total_req) * 100.0, 2) if total_req else 0.0,
                "p50_ms": round(_quantile(all_ms, 0.50), 1),
                "p95_ms": round(_quantile(all_ms, 0.95), 1),
                "p99_ms": round(_quantile(all_ms, 0.99), 1),
                "routes": route_rows[:14],
            },
            "refresh": {
                "total_cycles": refresh_total,
                "failed_cycles": refresh_fail,
                "last_duration_ms": last_ref_ms,
                "avg_duration_ms": avg_ref_ms,
            },
            "kill_alerts_total": kill_counts,
            "factor_psi": psi_snapshot,
            "runtime": rg,
        }

    def render_prometheus(self, *, runtime_gauges: dict[str, Any] | None = None) -> str:
        """Render Prometheus 0.0.4 text exposition format with strictly bounded labels."""
        lines: list[str] = []
        with self._lock:
            uptime = time.monotonic() - self._started_monotonic
            req_copy = dict(self._requests)
            routes_copy = {
                r: (rs.count, rs.duration_sum, list(rs.buckets or ()))
                for r, rs in self._routes.items()
            }
            ref_total = self._refresh_total
            ref_fail = self._refresh_failures
            ref_last = self._refresh_durations_s[-1] if self._refresh_durations_s else 0.0
            kills = dict(self._kill_alerts)
            psi_map = dict(self._last_psi)

        lines += [
            "# HELP bloomlite_uptime_seconds Process uptime in seconds.",
            "# TYPE bloomlite_uptime_seconds gauge",
            f"bloomlite_uptime_seconds {uptime:.1f}",
            "# HELP bloomlite_http_requests_total Total HTTP requests by method, normalized route, and status class.",
            "# TYPE bloomlite_http_requests_total counter",
        ]
        for (method, route, sc), count in sorted(req_copy.items()):
            lines.append(
                f'bloomlite_http_requests_total{{method="{_esc_label(method)}",route="{_esc_label(route)}",status="{_esc_label(sc)}"}} {count}'
            )

        lines += [
            "# HELP bloomlite_http_request_duration_seconds HTTP request latency histogram by normalized route.",
            "# TYPE bloomlite_http_request_duration_seconds histogram",
        ]
        for route, (count, dur_sum, buckets) in sorted(routes_copy.items()):
            cum = 0
            r_lbl = _esc_label(route)
            for idx, bound in enumerate(LATENCY_BUCKETS):
                cum += buckets[idx]
                lines.append(
                    f'bloomlite_http_request_duration_seconds_bucket{{route="{r_lbl}",le="{bound}"}} {cum}'
                )
            cum += buckets[-1]
            lines.append(f'bloomlite_http_request_duration_seconds_bucket{{route="{r_lbl}",le="+Inf"}} {cum}')
            lines.append(f'bloomlite_http_request_duration_seconds_sum{{route="{r_lbl}"}} {dur_sum:.6f}')
            lines.append(f'bloomlite_http_request_duration_seconds_count{{route="{r_lbl}"}} {count}')

        lines += [
            "# HELP bloomlite_refresh_cycles_total Total hub data refresh cycles.",
            "# TYPE bloomlite_refresh_cycles_total counter",
            f"bloomlite_refresh_cycles_total {ref_total}",
            "# HELP bloomlite_refresh_failures_total Failed hub data refresh cycles.",
            "# TYPE bloomlite_refresh_failures_total counter",
            f"bloomlite_refresh_failures_total {ref_fail}",
            "# HELP bloomlite_refresh_last_duration_seconds Duration of the most recent refresh cycle.",
            "# TYPE bloomlite_refresh_last_duration_seconds gauge",
            f"bloomlite_refresh_last_duration_seconds {ref_last:.3f}",
        ]

        if kills:
            lines += [
                "# HELP bloomlite_kill_alerts_total Triggered kill-criteria exit and blackout alerts.",
                "# TYPE bloomlite_kill_alerts_total counter",
            ]
            for kind, cnt in sorted(kills.items()):
                lines.append(f'bloomlite_kill_alerts_total{{kind="{_esc_label(kind)}"}} {cnt}')

        if psi_map:
            lines += [
                "# HELP bloomlite_factor_psi Population Stability Index for cross-sectional factor drift.",
                "# TYPE bloomlite_factor_psi gauge",
            ]
            for fname, val in sorted(psi_map.items()):
                lines.append(f'bloomlite_factor_psi{{factor="{_esc_label(fname)}"}} {val:.4f}')

        rg = runtime_gauges or {}
        if rg:
            def _num_gauge(name: str, help_txt: str, value: float) -> None:
                lines.append(f"# HELP {name} {help_txt}")
                lines.append(f"# TYPE {name} gauge")
                lines.append(f"{name} {value}")

            _num_gauge("bloomlite_feed_age_seconds", "Seconds since last successful hub snapshot refresh.", float(rg.get("snapshot_age_seconds", 0.0)))
            _num_gauge("bloomlite_ws_clients", "Active WebSocket client connections.", int(rg.get("ws_clients", 0)))
            _num_gauge("bloomlite_quotes_verified", "Count of VERIFIED market quotes.", int(rg.get("quotes_verified", 0)))
            _num_gauge("bloomlite_quotes_total", "Total tracked market quotes.", int(rg.get("quotes_total", 0)))
            _num_gauge("bloomlite_events_verified", "Count of VERIFIED news/regulatory events.", int(rg.get("events_verified", 0)))
            _num_gauge("bloomlite_signals_actionable", "Count of directional/hedge verified signals.", int(rg.get("signals_actionable", 0)))
            _num_gauge("bloomlite_signals_withheld", "Count of INSUFFICIENT_DATA fail-closed signals.", int(rg.get("signals_withheld", 0)))
            _num_gauge("bloomlite_ledger_chain_intact", "1 if immutable ledger SHA-256 chain passes verification, else 0.", 1 if rg.get("chain_integrity_ok", True) else 0)
            _num_gauge("bloomlite_ledger_resolved", "Total resolved predictions in outcome table.", int(rg.get("ledger_resolved", 0)))
            _num_gauge("bloomlite_ledger_pending", "Total pending unresolved predictions.", int(rg.get("ledger_pending", 0)))
            _num_gauge("bloomlite_daytrading_gate_open", "1 if intraday tick gate is OPEN, 0 for EOD_FALLBACK.", 1 if rg.get("daytrading_gate") == "OPEN" else 0)
            _num_gauge("bloomlite_cache_hit_ratio", "L2 persistent provider cache hit ratio (0..1).", float(rg.get("cache_hit_ratio", 0.0)))
            _num_gauge("bloomlite_rate_limit_waits_total", "Token-bucket waits applied across external providers.", int(rg.get("rate_limit_waits_total", 0)))
            _num_gauge("bloomlite_universe_symbols_total", "Total active symbols in the managed scanner universe.", int(rg.get("universe_symbols_total", 0)))
            _num_gauge("bloomlite_scan_queue_depth", "Symbols awaiting Stage 2 enrichment.", int(rg.get("scan_queue_depth", 0)))

            cbs = rg.get("circuit_breakers") or []
            if cbs:
                lines += [
                    "# HELP bloomlite_circuit_breaker_state Circuit breaker state (0=CLOSED, 1=HALF_OPEN, 2=OPEN).",
                    "# TYPE bloomlite_circuit_breaker_state gauge",
                ]
                state_map = {"CLOSED": 0, "HALF_OPEN": 1, "OPEN": 2}
                for cb in cbs:
                    cname = _esc_label(str(cb.get("name") or "unknown"))
                    sval = state_map.get(str(cb.get("state") or "CLOSED"), 0)
                    lines.append(f'bloomlite_circuit_breaker_state{{breaker="{cname}"}} {sval}')

        return "\n".join(lines) + "\n"


telemetry = TelemetryRegistry()
