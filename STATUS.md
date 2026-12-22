# BloomLite — Live Project Status & Changelog

**Last Updated:** 2026-12-22  
**Current Version:** `v0.4.0` (World-Class Unified Screener + Safe Formula DSL + Heatmap/Scatter/Radar + Saved Scans & Watchlist)

## Verification on 2026-12-22

| Check | Observed result |
|---|---|
| Backend | 46 pytest cases passed (`5.10s`), Ruff passed (`0` errors), uv lock verified |
| Frontend | TypeScript and Next.js production build passed for eight app routes (`next@15.5.12`, `recharts@3.11.3`) |
| E2E Suite | Playwright (`@playwright/test@1.66.1`) smoke & visual regression suite passed `20/20` (`10` desktop `1280x800` + `10` mobile `390x844`) |
| Browser | Chrome via Playwright at 1280px and 390px. Tested all eight routes, scenario, source, map modes, saved scans, watchlist, comparison, scatter selection, WebGL fallback, stale labels and recovery after an API outage |
| API | Tested all 49 symbol routes, 14 presets and four simulated shocks. Simulations left research signals and the ledger unchanged |
| Public market data | Isolated refresh returned 49 daily quotes, 41 screened securities, 12 sector definitions and 22 market/sector pulses |
| News | SEC Atom and six RSS feeds returned data. GDELT was unavailable during the check |
| Official telemetry | All four FRED and three EIA series returned data. NASA FIRMS returned a verified response. Checked key redaction |
| Calibration | Existing SQLite chain verified read-only. The full count was 2,253 pending and 0 resolved at inspection |
| Alerts | WebSocket connection and scenario delivery checked locally. Verified dry-run PNG and mocked Discord multipart and SMTP attachment delivery |
| Docker | Compose structure, build paths and locked dependencies checked. Docker CLI unavailable on this host |

## Honest Inventory: Live vs. Modeled / Pending
- **v0.4 Unified Screener (`backend/app/screener/` + `/screener`):** 1Y real OHLCV technicals (`EMA 9/20/50/200`, `RSI-14`, `MACD`, `ADX`, `TTM Squeeze`, `ATR%`, `52W H/L`, `RS Rank`, `Minervini 8-Rule`, 20D sparklines), cached Yahoo fundamentals (`P/E`, `PEG`, `P/B`, `ROE`, `D/E`, `FCF Yield`, `Div Yield`, `Graham #`, `Piotroski 0-9`, `Snowflake 5-axis`, plain-English Pros/Cons & traffic-light checks), enhanced F&O (`IVR`, `IVP`, `OI Buildup Quadrant`, `Max Pain / Gamma Flip dist %`, `Vol/OI`), zero-eval safe formula DSL, 14 one-click presets, CSV export, persistent saved scans & watchlist, Table/Cards/Heatmap/Scatter views, "Why this matched" drawer, and 2–4 stock side-by-side compare dock.
- The quote feed uses Yahoo daily OHLCV with the session date. Five-minute changes and VWAP require actual observations. The WebSocket pushes refreshes and shock notifications. Tick-provider settings reserve future integrations.
- News uses publication timestamps, source attribution, a 24-hour age limit and matching headlines across independent publishers. Single-source stories await corroboration. Each source, artifact and verdict counts once in trust updates.
- The Gemini budget counts model requests including retries. Only verified HIGH/CRITICAL articles qualify. Deterministic fallback covers missing credentials, rejection, quota and provider errors.
- **Live US Option Chains (`backend/app/adapters/option_chains.py`):** Wired `yfinance` `.option_chain()` (15m cache, nearest expiry, cleaned IV ignoring Yahoo `1e-5` placeholders, real `vol_oi_ratio` & `atm_iv_pct`) into `/api/derivatives/{symbol}` with `chain_source: yfinance_live`. Verified live (`NVDA` `2027-01-08`, `19` strikes).
- **Live India Option Chains v3 (`backend/app/adapters/india_feeds.py`):** Wired NSE public `option-chain-contract-info` + `option-chain-v3` (15m cache, `safe_fetch_bytes` SSRF-safe, real `openInterest`, `changeinOpenInterest`, `totalTradedVolume`, cleaned IV) into `/api/derivatives/{symbol}` for `^NSEI` (`NIFTY`), `^NSEBANK` (`BANKNIFTY`), and all `.NS` equities with `chain_source: nse_live`. Verified live (`NIFTY` `2027-01-05`, `19` strikes, ATM IV `11.69%`; `RELIANCE.NS` `2026-12-29`, `19` strikes, ATM IV `15.82%`).
- **Live India NSE IPOs & SEBI RSS (`backend/app/adapters/india_feeds.py` + `stress.py`):** Real active & forthcoming NSE IPOs (`/api/ipo-current-issue`, `/api/all-upcoming-issues?category=ipo`) + per-symbol QIB/NII/Retail breakdown (`/api/ipo-active-category`) + SEBI RSS notices (`sebirss.xml`), zero fabricated GMP (`unofficial_gmp_pct=None`). Verified live (`6` India IPOs incl. `ANJALILAB` QIB `226.58x` / Total `102.79x`, `8` SEBI notices).
- **Live SEC EDGAR S-1 IPOs (`backend/app/ipo_engine/stress.py`):** Real `sec_edgar_s1` filings (`T1_REGULATORY`, `EOD`) surface alongside NSE IPOs ahead of labeled `SYNTHETIC_FIXTURE` sample rows.
- **Real-Time `$0/mo` WebSocket Tick Hub (`backend/app/adapters/realtime_ws.py`):** Implements `Finnhub` & `Alpaca IEX` async WebSocket trade listeners + India broker slots (`Angel SmartAPI` / `Fyers` / `Dhan`) with a strict `<10s` day-trading freshness gate (`daytrading_gate: OPEN | EOD_FALLBACK` in `/api/health/deep` and `/api/overview`). Zero fabricated 5m returns or VWAP when ticks are absent.
- The sample India/US IPO rows and unavailable option chains carry `SYNTHETIC_FIXTURE`. Scenario outputs stay separate from live signals and outcomes. Option-chain proxies do not contribute to signal conviction.
- The challenger learns a frozen interval scale from 30 eligible outcomes. It requires at least 30 later paired forecasts, lower mean pinball loss, paired bootstrap p < 0.05 and coverage in [0.72, 0.88]. The tests cover promotion, backdated forecasts and replay of the evidence available at first use. Live evaluation awaits elapsed horizons.
- WorldMonitor attribution is in `third_party/worldmonitor/ATTRIBUTION.md`. Optional modules have not been vendored.

## Prioritized Backlog
- **[P0]** Verify live Discord and SMTP delivery when configured and explicitly authorized. Verify the optional Compose deployment on a Docker host.
- **[P1]** Wire live India broker SDKs (`Angel One SmartAPI` / `Fyers` / `Dhan`) once keys are provided, and add US broker keys (`Alpaca IEX` / `Finnhub`) in `.env` to flip `daytrading_gate` from `EOD_FALLBACK` to `OPEN`.
- **[P2]** Completed: upgraded `recharts` `2.15.4` → `3.11.3`, added Playwright E2E smoke suite (`frontend/e2e/smoke.spec.ts`), and prepared initial git commit.

## Fixed Bugs Log (Regression Guard)
1. **SSRF `except ValueError` swallow** (`security.py`) — `SSRFError` subclassed `ValueError` and was silently skipped for literal private IPs. Fixed by separating `ipaddress.ip_address()` parse.
2. **SEC EDGAR `HTTP 400`** (`live_feeds.py`) — `count=12` / `count=8` rejected by SEC; must be multiple of `10` (`count=10`) with compliant `User-Agent`.
3. **Source Trust death spiral** (`hub.py`, `engine.py`) — Single-source uncorroborated RSS articles were penalized as retractions (`0.188`). Fixed via cross-feed clustering + `get_or_init_source_trust()`.
4. **Delisted ticker `TATAMOTORS.NS`** (`knowledge_graph.py`) — Replaced with `M&M.NS`; `49/49` quotes live.
5. **Next.js CVE-2025-66478** (`frontend/package.json`) — Upgraded `15.1.7` → `15.5.12`.
6. **Windows `next build` symlink `EPERM`** (`next.config.ts`, `frontend/Dockerfile`) — Gated `output: "standalone"` behind `NEXT_STANDALONE=1`.
7. **Gemini RPM flood & blocking charts** (`hub.py`) — Added severity gate (`HIGH`/`CRITICAL`, max `4`/cycle), summary cache, and `asyncio.to_thread` PNG rendering.

8. **Provenance and signal isolation** — Reject stale, conflicting, unknown, synthetic and Tier-4-only evidence. Recheck cached snapshots at API reads. Display feed states in the terminal.
9. **Ledger and trust** — Serialize dependent writes, deduplicate repeated observations, require an eligible timestamp after the horizon and count the entire ledger. Keep shadow bands alongside immutable prediction features.
10. **Alert retries and data integrity** — Reserve delivery before sending. A failed attempt is retryable and cooldowns start on success. Charts show observed prices and omit fabricated volume bars.
11. **Screener and UI** — Bound formula complexity, preserve saved filters and CSV parity, reject unknown presets, refresh on WebSocket updates and show retrieval errors.
