# BloomLite — Live Project Status & Changelog

**Last Updated** · 2026-12-23

**Current work** · ADR-011 v1.1 research and accuracy queue implemented

## Verification on 2026-12-23

- Passed 114 backend tests, Ruff, the uv lock check, TypeScript, the nine-route production build and 26 existing Playwright checks. Extra Chrome checks covered replay, Nifty term structure, the condor payoff and a paper thesis opened and closed on an isolated database.
- Refreshed a copy of SQLite. All 3,286 prior ledger hashes matched, the chain verified and the copy reached 3,293 forecasts with 551 resolved and 2,742 pending. The original database retained zero outcomes. Daily US quotes were partly stale in the isolated run. The corresponding hedge comparisons were withheld.
- The public-data check returned five disjoint macro episodes, four Nifty expiries with observed ATM IV and five comparison rows for RELIANCE.NS. Calendar dates combine earnings estimates and listed Nifty expiries with a partial 2027 schedule from the [Fed](https://www.federalreserve.gov/newsevents/pressreleases/monetary20261112a.htm), [BLS](https://www.bls.gov/schedule/news_release/cpi.htm), [RBI](https://www.rbi.org.in/Scripts/FS_PressRelease.aspx?prid=62422), [OPEC](https://www.opec.org/pr-detail/628-29-november-2026.html) and [OCC](https://infomemo.theocc.com/infomemos?number=60537). The published snapshot requires periodic updates.
- A separate 5Y / 41-symbol / 21-session Löwdin run qualified in round one (coverage 75.6%, bootstrap p = 0.004, net Sharpe 0.985). Both the review artifact and incumbent passed checksum and eligibility checks. Kept the incumbent active. Results from different historical windows are not a paired comparison.
- Broker credentials remain empty. The intraday gate reported `EOD_FALLBACK`. India connectors remain SDK slots. External alert delivery and Docker host testing remain deferred.

## Verification on 2026-12-22

| Check | Observed result |
|---|---|
| Backend | 99 pytest cases passed, Ruff passed, uv lock verified |
| Frontend | TypeScript and Next.js production build passed for eight app routes (`next@15.5.12`, `recharts@3.11.3`) |
| E2E Suite | Playwright (`@playwright/test@1.66.1`) smoke & visual regression suite passed `26/26` (`13` desktop `1280x800` + `13` mobile `390x844`) |
| Browser | Chrome via Playwright at 1280px and 390px. Tested all eight routes, scenario, source, map modes, saved scans, watchlist, comparison, scatter selection, WebGL fallback, stale labels and recovery after an API outage |
| API | Checked 49 stock routes and all 17 presets against their displayed match counts. Prior checks covered four simulated shocks and ledger isolation |
| Public market data | Isolated refresh returned 49 daily quotes, 41 screened securities, 12 sector definitions and 22 market/sector pulses |
| News | SEC Atom and six RSS feeds returned data. GDELT was unavailable during the check |
| Official telemetry | All four FRED and three EIA series returned data. NASA FIRMS returned a verified response. Checked key redaction |
| Calibration | Verified startup on a SQLite copy. All 2,922 original row hashes matched. The copy had 2,925 pending and 0 resolved after refresh, with the chain intact |
| Alerts | WebSocket connection and scenario delivery checked locally. Verified dry-run PNG and mocked Discord multipart and SMTP attachment delivery |
| Docker | Compose structure, build paths and locked dependencies checked. Docker CLI unavailable on this host |

## Geopolitics and stocks

- Open `/gods-eye` to search reports by route, headline or ticker. Filter stocks by market or sector, then select two to four to compare. Stock pages link back to mapped reports. Five-day ranges use a shared scale. A session gap requires two comparable quotes.
- `/api/gods-eye?comparison=true` returns the full mapped set for a verified report. Reports awaiting confirmation show possible paths only. Stale, degraded and conflicting reports have no comparison rows. Quote validity is checked separately. Scenario estimates remain labeled `SYNTHETIC_FIXTURE`.
- Chrome checks covered the report list and the Hormuz scenario at desktop and mobile widths, including selection of ONGC and BPCL. Regression tests cover all four scenarios, overlapping channels, incorrect route matches, source status and quote freshness. Stress ranges are heuristic. A price move may precede publication.

## Research dashboard and refresh timings

- Overview shows regime probabilities, stress, volatility target and dated NSE cash flows. Signals and stock pages share allocation, factor scores, countercase and reassessment criteria. Derivatives shows observed or estimated IV and the 63-session volatility spread. Calibration separates live outcomes from the offline 21-day model.
- In one isolated live run, 3 of 41 forecasts were watch-only and 38 were withheld. No directional trades were eligible. Missing outcomes leave performance measures blank.
- Local comparison used five alternating runs on the same inputs with output equality checks. Median time for 41 symbols with 252 bars fell from 888 ms to 403 ms by joining signals to existing features. Scoring 200 events fell from 5.77 s to 0.43 s by reusing static graph paths, starting with an empty cache each run.
- Cold startup still waits for public providers. The final isolated API run was ready within 26 s. The local medians for 11 requests after browser tests were 13 ms for signals, 11 ms for overview, 35 ms for SPY, 42 ms for the screener and 393 ms for calibration including a full ledger check. These timings depend on host load and provider latency.

## Honest Inventory: Live vs. Modeled / Pending
- **Phase 2–4 Institutional Quant Stack (`v0.5.0-alpha`):** Added exact analytical **Vanna, Charm, 25Δ Put-Call Skew & VRP** (`options_engine.py`), Bayesian-shrunk **rolling OLS cross-asset & domino ripple betas** (`backend/app/impact_engine/empirical_betas.py`), **3-state Gaussian HMM regime filter** (`backend/app/signal_engine/regime_hmm.py`), Grinold-Kahn **orthogonalized IC-weighted multi-factor alpha combiner** with **XVARY 4-pillar scores, 5-vector triangulation agreement penalty, variant perception, adversarial counter-case & kill criteria** (`backend/app/signal_engine/alpha_combiner.py`), **Triple-Barrier stops/targets, cost-adjusted net R:R & vol-targeted Quarter-Kelly sizing** (`recommender.py`), and **ASACI asymmetric conformal inference, Triple-Barrier path labeling, CPCV purged/embargoed splits & Deflated Sharpe Ratio (DSR)** (`backend/app/learning_loop/quant_validation.py` integrated into `CalibrationReport`). Verified with `58/58` pytest (`5.40s`), Ruff clean, and frontend `tsc --noEmit` clean.
- **Phase 1 Institutional Alpha Factors (`v0.4.x`):** Wired point-in-time SEC EDGAR XBRL `companyfacts` (`backend/app/adapters/edgar_xbrl.py`: Novy-Marx Gross Profitability, Sloan Accrual Ratio, Fama-French CMA Asset Growth, true YoY Piotroski F-Score), PEAD/SUE & 30D EPS revision momentum (`backend/app/adapters/earnings_adapter.py`), NSE live FII/DII cash flows & Full Bhavcopy Delivery % (`backend/app/adapters/india_feeds.py`), and institutional technicals (`mom_12_1_pct`, `mom_6_1_pct`, `ewma_vol_ann_pct`, `vol_scale_factor`, `frac_diff_z` in `backend/app/screener/technicals.py`) into the screener engine (+3 presets: `pead_drift`, `novy_marx_quality`, `india_accumulation`) and runtime hub (`official_telemetry.nse_fii_dii`). Verified live (`52/52` pytest, Ruff clean).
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
- **Observability & Data-Science Suite (2026-12-22):** Added low-cardinality Prometheus `/metrics`, `/api/observability` (RED `p50/p95/p99`, refresh duration, WS clients, circuit breakers, feed age, kill-alert counters, factor PSI gauges), Grafana/Prometheus dashboards-as-code (`observability/` + `docker-compose.yml` `observability` profile with datasource auto-provisioning, YAML validated), `/api/diagnostics` (factor coverage/missingness, pairwise correlation matrix + `|r|>=0.70` warnings, guaranteed-PSD listwise `N_eff`/condition #, PSI drift vs first-boot baseline, top-quartile sector tilt, Brier Skill Score + 5-bin reliability diagram), and strictly OOS multi-horizon IC decay profiling (`1d/5d/10d/21d/63d` in `train_recursive.py`). Logic-sanity audit fixed non-PSD `cond=999.0 → 2.38` (`N_eff=3.57`), cached ledger chain integrity checks for fast `/metrics` scrapes, excluded superseded unresolved stops in `kill_alerts.py`, moved kill-alert counter inside cooldown, and fixed `ic_decay_profile` in-sample leakage (`challenger_trained_21d.json`, `sha256=f7f88c0b65067248...`, OOS IC: `1d +0.0160 → 5d +0.0456 → 10d +0.0484 → 21d +0.0886 → 63d +0.1423`). Integrated into `/calibration` via `QuantDiagnostics.tsx`. Fixed `compute_brent_vs_20d_pct()` to accept live `list[float]` series from `hub.series_map`.

## Prioritized Backlog (ROI Roadmap — Impact ÷ Effort)

**Tier 1 complete** · The core graph remains at 49 symbols. ADR-010 allows the separate scanner universe.

### Tier 1 — Highest ROI (< 1 hr each)
1. **[DONE] Unblock `VERIFIED` News Quorum** (`live_feeds.py`, `hub.py`): raised `max_per_feed` (`4 → 15`), added free `T1` (`fed_press_releases`, promoted `sebi_notices` into `events`) & `T3` (`dw_world`, `france24_me`, `npr_world`, `livemint_markets`, `business_standard_mkts`) RSS feeds, and widened corroboration clustering to `title + excerpt` within `±12h` (still requiring 2+ distinct publisher domains).
2. **[DONE] Wire Promoted `21d` Offline Challenger Into Live Signals** (`hub.py`, `recommender.py`): loads SHA-256 verified `backend/data/models/challenger_trained_21d.json` (`PROMOTED_OFFLINE`), applies its asymmetric `scale_lo/scale_hi` (`0.85/1.26`) to `21d` factor signals, and exposes `official_telemetry.offline_challenger_21d`.
3. **[DONE] Surface research metrics** across Overview, Signals, Stock, Derivatives and Calibration. Playwright covers filtering, withheld forecasts, volatility availability and mobile layouts.
4. **[DONE] Separate Horizons: `21d` for Pure Factor Calls, `5d` for Catalysts/Shocks** (`schemas/truth.py`, `learning_loop/engine.py`, `recommender.py`): added `"21d"` horizon (`HORIZON_SECONDS` & `HORIZON_DAYS`) with symmetric `target_lo/target_hi` volatility scaling.

### Tier 2 — High ROI (1–3 hr each)
5. **Expand Universe `41 → ~150` Liquid Stocks** (`NIFTY 50` + `S&P 100`, `knowledge_graph.py`, `train_recursive.py`): deferred per ADR-008 49-symbol scope lock; also needed before `pit_14f` cross-sectional XBRL factors beat `ohlcv_8f` (currently only 19/41 symbols have US SEC XBRL).
6. **[DONE] Add Point-in-Time XBRL + PEAD/SUE + Event Features to Offline Trainer** (`train_recursive.py`, `edgar_xbrl.py`, `earnings_adapter.py`): added `--with-pit-fundamentals` (`pit_14f`, strict `filed <= t` & Bernard-Thomas `SUE` with `reported_date <= t` + linear 60d decay, causal 20D oil shock z-score). Writes isolated `*_pit.json` artifacts so live `challenger_trained_21d.json` (`ohlcv_8f`) stays untouched. **5Y Real-Data Benchmark (41 syms, XBRL=19, Earnings=39):** `H=5d` Net Sharpe improved `-0.367 → -0.186` (`CPCV IC=+0.0252`, `86.7%` pos splits, `p=0.009`, `Cov80%=80.3%`), still negative net of costs; `H=21d` scored `IC=+0.0680`, `NetSR=+1.098`, `PB=2.28151` (`p=0.012`, `DSR=0.932`, `Cov80%=78.9%`), trailing incumbent `ohlcv_8f` (`IC=+0.0900`, `NetSR=+1.324`, `PB=2.27962`) — kept `ohlcv_8f` live.
7. **[DONE] Auto-Alert on `kill_criteria` Triggers & Earnings Blackout Window** (`backend/app/alerts/kill_alerts.py`, `hub.py`, `learning_loop/engine.py`): stores `invalidation_price` inside immutable `prediction_ledger` `feature_snapshot_json` for new directional signals; evaluates open directional ledger stop breaches (`CRITICAL`, Discord + SMTP), `<=14d` earnings blackouts on active verified signals (`HIGH`, Discord + WS), and Brent 20D `±8%` crude shock triggers (`HIGH`, Discord + WS), gated strictly to verified quotes with cooldown dedupe.
8. **Live Intraday Broker Keys & India SDKs** (`.env`, `realtime_ws.py`): blocked on user-supplied keys (`ALPACA_API_KEY`, `FINNHUB_API_KEY`, `ANGEL_API_KEY`, `FYERS_APP_ID`, `DHAN_ACCESS_TOKEN` are empty in `.env`) to flip `daytrading_gate` from `EOD_FALLBACK → OPEN`.

### Tier 3 — Deferred (Do Not Build Yet)
- Neural Nets / Transformers / Deep RL (overfit risk on `41–150` stocks; shrunk IC-cov + HMM + ASACI beats complex ML OOS).
- Meta-Labeling ML classifier (gated behind `N ≥ 100` resolved live Triple-Barrier outcomes).
- Paid News/Options APIs (defer until free `T1`/`T3` sources are maxed out).
- Optional Docker Compose host verification + live Discord/SMTP test when explicitly authorized.

### Institutional Accuracy Roadmap (ADR-011 — v1.1)
1. **[DONE] Live Beta-Adjusted Outcome Attribution Hook** (`learning_loop/engine.py`, `hub.py`): `evaluate_due_predictions()` accepts horizon-matched `benchmark_series` (`SPY`/`^NSEI`) and `betas` from `hub.py` so live `abnormal_return_pct` isolates alpha instead of raw return.
2. **[DONE] Portfolio Factor X-Ray & Correlation Heatmap** (`portfolio/xray.py`, `/api/portfolio/xray`, `/api/portfolio/xray-preview`, `PortfolioXRay.tsx`, `PaperTradeDrawer.tsx`): aggregate factor betas (`Market`, `Brent`, `USD/INR`, `VIX`), covariance-aware 1D VaR 95%, annualized vol, avg pairwise correlation, crowding flags (`|r|>=0.70`), and live before→after marginal delta preview inside the trade drawer.
3. **[DONE] Market Internals, Breadth, Pairwise Correlation & Sector RRG** (`screener/internals.py`, `/api/internals`, `MarketInternals.tsx`): `% > 20/50/200 DMA`, Advance/Decline, 21D pairwise correlation regime meter, 4-quadrant sector Relative Rotation Graph (`Leading/Weakening/Lagging/Improving`), and Risk Posture throttle (`1.0x / 0.5x / 0.25x`).
4. **[DONE] Post-Trade Forensics (MFE/MAE & Setup × Regime Expectancy)** (`learning_loop/forensics.py`, `/api/forensics`, `PostTradeForensics.tsx` on `/calibration`): excursion diagnostics, alpha vs beta drift attribution, and `MUTE` flags (`N >= 10`, `EV < 0`).
5. **[DONE] "Already Priced In?" Event & Drift Check** (`impact_engine/priced_in.py`, `/api/stock/{symbol}/priced-in`, `PricedInCard.tsx` on `/stock/[symbol]`): trailing `T-5/T-10` stretch vs realized volatility, empirical `>=2.2σ` post-shock drift (`T+5/T+21`), and ATM straddle implied-vs-realized move ratio.
6. **[DONE] Historical analogs and crisis replay** on Overview. Select SPY or Nifty and a cutoff date for empirical 5/21/63-session return distributions.
7. **[DONE] Options term structure and payoff sandbox** on Derivatives. Skew ranks need 20 prior observed sessions in the same tenor group. Compare expiries to collect additional tenors. FRED short rates and estimated dividend yields feed the option model.
8. **[DONE] Calendar and hedge finder** on Overview and stock pages. Same-day risks share a row. Domestic peer comparisons show hedge ratios, spread z-scores and estimated half-lives.
9. **[DONE] Entry review and scoring** with a paper thesis journal, session countdown, estimated directional costs, issue-time beta and symmetric Löwdin factors in both live scoring and offline training. Evaluation relies on available SPY and Nifty bars and regular exchange close times. Missing history can delay scoring.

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
12. **Startup ledger collision** — Include market and resolved horizon in signal IDs. Reproduced SPY's 1d and 21d ID collision on a 2,922-row SQLite copy. Verified startup, duplicate refresh handling and chain integrity without rewriting historical rows.
