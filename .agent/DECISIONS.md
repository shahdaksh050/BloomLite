# BloomLite — Architecture Decision Records (ADRs)

## ADR-001: Local Zero-Docker Default + Seamless Postgres/Redis Upgrade
- **Decision:** Default runtime uses SQLite WAL + in-process `asyncio` event bus (`scripts/dev.ps1`). Full PostgreSQL 16 + TimescaleDB + Redis 7 stack ships in `docker-compose.yml` + `backend/app/core/bus.py`.
- **Why:** Docker CLI is not installed on the user's Windows machine yet; zero-Docker guarantees instant local boot while keeping production scaling a 1-env-var switch.

## ADR-002: Deterministic Math + Guarded Gemini Firewall
- **Decision:** LLMs (`google-genai`, `GEMINI_API_KEY`) only translate verified text into ELI10 summaries inside `ClaimVerifier`. Zero tool execution, zero number invention, deterministic fallback on failure or missing key.
- **Why:** Protects financial integrity against hallucinations, prompt injection, and Gemini free-tier quota exhaustion.

## ADR-003: Actionable Research Signals Enabled (With Fail-Closed Gates)
- **Decision:** Emit deterministic `TradeSignal` objects (`STRONG_BULLISH` → `STRONG_BEARISH` / `HEDGE_VOL`) with invalidation stop, entry zone, R:R, and options playbook, logged immutably to `prediction_ledger`. Force `INSUFFICIENT_DATA` on stale/conflicting/`T4`-only evidence.
- **Why:** User explicitly requested actionable recommendations as the core goal of a personal super-terminal, backed by honest calibration tracking and clear disclaimers.

## ADR-004: AGPL-3.0 Reuse Permitted for Personal Super-Terminal
- **Decision:** Adapted OSINT taxonomy and chokepoint catalog inspired by `koala73/worldmonitor` (AGPL-3.0), attributed in `third_party/worldmonitor/ATTRIBUTION.md`.
- **Why:** User approved AGPL-3.0 reuse for personal super-terminal use. (If ever redistributed publicly as a networked SaaS, AGPL source-sharing obligations apply.)

## ADR-005: Free-First Data Adapters With Real-Time Upgrade Slots
- **Decision:** Start with zero-cost public feeds (`yfinance`, SEC EDGAR Atom, RSS, GDELT) with explicit `DELAYED_15M` / `DEGRADED` tags; keep config slots ready for `$0/mo` broker WebSockets (Angel/Fyers/Dhan, Alpaca/Finnhub) and future paid feeds.
- **Why:** Matches current zero-cost preference while preventing false real-time assumptions for day trading.

## ADR-006: Institutional Matte Graphite Visual System + Three.js WebGL Globe (v0.3)
- **Decision:** Replaced the neon obsidian-orchid theme (v0.2) with a calm, institutional graphite palette (`#0A0B0D` canvas, `#111317` surface, `#23272F` 1px borders, `#ECEEF1` chalk text, muted `#10B981`/`#E5484D`/`#EAB308` semantics strictly for P&L/status), `Inter` + `JetBrains Mono` `tabular-nums`, dense scannable tables, single `52px` top nav, and a dynamically imported interactive **Three.js WebGL wireframe globe** (`Globe3D.tsx`) with geodesic trade-route arcs, capped DPR, WebGL fallback, and `.dispose()` cleanup.
- **Why:** Eliminated AI-slop neon glows, floating orbital pill clutter, and redundant sidebars per user direction + `3d-web-experience` best practices.

## ADR-007 Observed Data and Prospective Calibration
- Daily Yahoo bars carry the session date and EOD label. A quote must cover the latest completed weekday session. The daily series provides no five-minute return or VWAP.
- Treat news older than 24 hours as stale. Exact normalized headlines from independent publisher domains can corroborate a wire report. Persist one trust observation per source, content hash and verdict.
- Keep synthetic offerings, modeled option data and drills visible as fixtures. Exclude them from signal conviction and calibration. Use a 75% conviction floor for strong directional email alerts.
- Store a proposed interval with each eligible prediction before its outcome. Freeze the challenger width scale at the 80th percentile of normalized errors from the first 30 eligible outcomes, clipped to [0.5, 2]. Compare at least 30 later pairs with the locked promotion gate. Prior predictions lacking shadow metadata retain their audit history.
- Check each stored candidate interval against the frozen scale and its issue time against training completion. Replay the gate using only outcomes available before the first promoted forecast.
