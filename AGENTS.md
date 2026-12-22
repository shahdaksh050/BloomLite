# BloomLite — Coding Agent Memory & Operating Manual

> Single source of truth for any AI coding agent or developer working in `d:\BloomLite`.
> Keep edits concise, factual, and synchronized with [`STATUS.md`](STATUS.md) and [`DECISIONS.md`](.agent/DECISIONS.md).

## 1. Product Mission & Locked User Decisions
- **Product:** **BloomLite** — personal "God's Eye" global market & geopolitical intelligence super-terminal.
- **Primary Focus:** India (`NSE/BSE/SEBI/F&O/IPOs`), United States (`NYSE/NASDAQ/SEC/Options/Futures/IPOs`), **Middle East Crisis** (Hormuz, Red Sea, Suez, crude, freight, defense, FX), **all 12 global sectors**, **real-time bellwether shock alerts with PNG charts**, and **closed-loop self-learning**.
- **Deployment:** **Personal super-terminal** (local zero-Docker Windows default via `scripts/dev.ps1`; optional Docker Compose with Postgres/TimescaleDB + Redis via `docker-compose.yml`).
- **Data Budget:** **Free APIs first** (`yfinance`, SEC EDGAR Atom, BBC ME/Biz, Al Jazeera, Guardian ME, ET Markets India, CNBC, GDELT). Swappable slots for future `$0/mo` real-time broker WebSockets (US: Alpaca/Finnhub; India: Angel SmartAPI/Fyers/Dhan) and paid feeds.
- **LLM:** **Gemini API** (`google-genai`, `GEMINI_API_KEY`) strictly behind the `ClaimVerifier` firewall + deterministic fallback when key missing or quota hit. **Severity-gated (`HIGH`/`CRITICAL`, max `4`/cycle) + cached** to protect free-tier RPM.
- **Alerts:** Live WebSocket + **Discord Webhook (multipart PNG chart)** + **Email SMTP** with cooldown deduplication.
- **Recommendations:** **ENABLED** — deterministic, evidence-backed Research Signals (`STRONG_BULLISH` → `STRONG_BEARISH` / `HEDGE_VOL` / `INSUFFICIENT_DATA`) with entry zone, invalidation stop, R:R, and derivatives playbook. Always show compact disclaimer: *"Personal Research Signal — Not SEBI/SEC Registered Advice"*.
- **AGPL-3.0 (`koala73/worldmonitor`):** Permitted for personal super-terminal use; keep attribution & license notice inside `third_party/worldmonitor/ATTRIBUTION.md`.

## 2. Hard Engineering Invariants (NEVER Break These)
1. **Numerical Isolation & Zero-Hallucination Firewall:** LLMs NEVER compute prices, Greeks, dates, ratios, or signal scores. Every generated summary must pass `backend/app/truth_engine/verifier.py` or fail closed to `build_deterministic_summary()`.
2. **Fail-Closed Provenance:** Stale, conflicting, or `T4_UNVERIFIED`-only data MUST force `TradeSignal.action = INSUFFICIENT_DATA` (`conviction = 0`). Never hide `DEGRADED`, `STALE`, or `SYNTHETIC_FIXTURE` status in UI.
3. **Immutable Append-Only Ledger:** Never alter or disable DB triggers blocking `UPDATE`/`DELETE` on `raw_artifacts` or `prediction_ledger`. Hash-chain integrity (`verify_ledger_chain_integrity()`) must stay `True`.
4. **Source Trust Accuracy:** NEVER penalize uncorroborated single-source wire stories (`CORROBORATING`) as retracted lies (`confirmed=False`). Only `CONFLICTING`/actual retractions increment `beta`.
5. **Security:** All external HTTP fetches go through `safe_fetch_bytes()` / `validate_external_url()` (SSRF-safe; `ipaddress` check stays *outside* `except ValueError` because `SSRFError` subclasses `ValueError`). All external news/PDF text goes through `sanitize_untrusted_text()`. Keep path-traversal checks on `/api/charts/{filename}`.
6. **Point-in-Time Learning:** Never leak future prices into past features. Challenger promotion requires `min_samples`, lower mean loss, paired bootstrap `p < 0.05`, and 80% coverage in `[0.72, 0.88]`.
7. **Windows & Cross-Platform Rules:**
   - Shell is **Windows PowerShell 5.1** (use `;`, never `&&` or bash utilities).
   - `frontend/next.config.ts` keeps `output: process.env.NEXT_STANDALONE === "1" ? "standalone" : undefined` (prevents Windows `EPERM` symlink error while Docker sets `NEXT_STANDALONE=1`).
   - Run frontend scripts with `pnpm --config.verify-deps-before-run=false <cmd>` (pnpm 11 strict build-script check for `sharp`).
   - Never commit `.env` or `backend/data/`.

## 3. UI Design Contract (Institutional Matte Graphite v0.3/v0.4 — Anti-AI-Slop)
- **Theme:** Matte graphite tonal hierarchy (`#0A0B0D` canvas, `#111317` panels, `#171A20` raised, `#23272F` 1px borders, `#ECEEF1` primary text, `#9AA1AC` secondary, `#646B78` muted). Semantic colors ONLY for numeric P&L/status (`#10B981` emerald, `#E5484D` crimson, `#EAB308` amber). Zero neon pink/purple glows.
- **Typography:** `Inter` (`400–700`) + `JetBrains Mono` for symbols/hashes/numbers. **Always use `tabular-nums`** on prices, percentages, strikes, OI, dates, and KPIs.
- **Anti-Slop Rules:** Zero emoji icons (use Lucide SVGs only), `cursor-pointer` on clickable elements, `aria-label` on icon-only buttons, respect `prefers-reduced-motion`, WCAG `>=4.5:1` contrast.
- **Core Custom Components:** `Globe3D.tsx` (Three.js WebGL wireframe globe + WebGL SVG fallback), `HatchedBandChart.tsx` (SVG diagonal-hatch `p10/p90` corridor), `ScreenerCharts.tsx` (`Sparkline`, `SnowflakeRadar`, `SectorHeatmap`, `ScreenerScatter`), `AppShell.tsx` (single `52px` top bar), `LayeredEventCard.tsx` (`Summary`/`Impact`/`Source` toggle), `Badges.tsx`.

## 4. Exact Architecture Map
```text
d:\BloomLite\
├── AGENTS.md / STATUS.md / .agent/DECISIONS.md   # Agent memory & tracker
├── docker-compose.yml                            # Postgres16/TimescaleDB + Redis7 + API + Web
├── scripts/dev.ps1                               # Zero-Docker local Windows launcher
├── third_party/worldmonitor/ATTRIBUTION.md       # AGPL-3.0 attribution
├── backend/
│   ├── Dockerfile & pyproject.toml               # Python 3.12+ (uv, frozen lock)
│   ├── app/core/                                 # config, security, reliability, sessions, bus (Redis/asyncio)
│   ├── app/schemas/truth.py                      # Canonical Pydantic v2 contracts
│   ├── app/db/models.py                          # SQLAlchemy 2.0 + immutable triggers
│   ├── app/adapters/live_feeds.py                # yfinance daily bars, SEC EDGAR 8-K/S-1, BBC/AJ/Guardian/ET/CNBC, GDELT
│   ├── app/adapters/option_chains.py             # Live US yfinance option chains (15m cache, IV cleanup, real Vol/OI)
│   ├── app/adapters/india_feeds.py               # Live NSE India IPOs (QIB/NII/Retail), SEBI RSS & NSE option-chain-v3
│   ├── app/adapters/realtime_ws.py               # $0/mo US WS tick hub (Finnhub/Alpaca) + India slots + <10s freshness gate
│   ├── app/adapters/official_apis.py             # FRED (DGS10/DFF/T10YIE/DTWEXBGS), EIA (RBRTE/RWTC/WCESTUS1), NASA FIRMS (VIIRS_NOAA20_NRT)
│   ├── app/truth_engine/                         # verifier.py (firewall) + llm_router.py (Gemini + fallback)
│   ├── app/impact_engine/knowledge_graph.py      # 5 chokepoints, 12 sectors, 49 symbols, 2-hop p10/p50/p90
│   ├── app/shock_engine/                         # detector.py + chart_snap.py (matplotlib PNG)
│   ├── app/ipo_engine/stress.py                  # Live peer/VIX/oil stress + quarantined Tier-4 GMP
│   ├── app/derivatives/options_engine.py         # BSM Greeks, Max Pain, Gamma Flip, GEX, PCR, IVR/IVP, OI Buildup, Basis
│   ├── app/screener/                             # technicals.py (1Y OHLCV), fundamentals.py (Snowflake/Piotroski/Pros-Cons), engine.py (safe AST DSL + 14 presets + CSV)
│   ├── app/signal_engine/recommender.py          # Deterministic actionable signals + fail-closed gates
│   ├── app/learning_loop/engine.py               # Hash-chained ledger, auto evaluator, Bayes trust, gate
│   ├── app/alerts/dispatcher.py                  # Cooldown-deduped Discord (+PNG) & SMTP email
│   ├── app/services/hub.py & app/main.py         # Runtime orchestrator, REST API, /ws/live
│   └── tests/                                    # 46 core, screener, P1 live-data & audit regression cases
└── frontend/                                     # Next.js 15.5.12, React 19, Tailwind v4, Recharts 3.11, Three.js, Playwright
    └── src/app/                                  # /, /screener, /gods-eye, /signals, /ipos, /derivatives, /stock/[symbol], /calibration
```

Current feed boundaries and calibration rules are recorded in [ADR-007](.agent/DECISIONS.md#adr-007-observed-data-and-prospective-calibration). The IPO catalog and default option chains are labeled fixtures. The broker settings are integration slots.

## 5. Verification Commands
```powershell
# Backend tests & lint
Set-Location "d:\BloomLite\backend"; uv run pytest -v --tb=short; uv run ruff check app tests

# Frontend type-check & build
Set-Location "d:\BloomLite\frontend"; pnpm --config.verify-deps-before-run=false typecheck; pnpm --config.verify-deps-before-run=false build

# Full local launch (zero Docker)
Set-Location "d:\BloomLite"; .\scripts\dev.ps1
```

## 6. Known Upstream Gotchas (Do Not Rediscover)
- **SEC EDGAR Atom API:** `count` parameter MUST be `10, 20, 30, 40, ...` (passing `5`, `8`, or `12` returns `HTTP 400`). Keep descriptive `User-Agent`.
- **Delisted Ticker:** `TATAMOTORS.NS` fails on `yfinance`; replaced with `M&M.NS`.
- **GDELT Timeout:** Intermittent `ConnectTimeout` on some networks; keep timeout at `5s` backed by BBC ME, Al Jazeera, and Guardian ME (`HTTP 200`).
- **Docker CLI:** Not installed on this Windows host yet; `docker-compose.yml` YAML is validated and ready for Docker Desktop.
- **Recharts:** Upgraded cleanly to `recharts@3.11.3` with full typecheck and Next.js production build verification.
