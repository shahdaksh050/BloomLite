# BloomLite — Your Personal Market & World-News Super-Terminal

Imagine having a radar screen that watches **Indian stocks (NSE/BSE)**, **US stocks (NYSE/NASDAQ)**, **oil & world news (like the Middle East)**, **company filings**, and **options markets** all in one place — and explains what happened in plain English **without making numbers up**.

That's **BloomLite**. It runs right on your Windows PC for free (no Docker required), pulls real public data, warns you when something looks risky, and keeps a tamper-proof report card of every prediction it makes so you can tell if it's actually good.

> **Plain-English Disclaimer:** *Personal Research Signal — Not SEBI/SEC Registered Advice.* BloomLite is a research tool for learning and tracking ideas, not a tip service telling you to buy or sell.

---

## Wait — Is the Data Real?

Mostly yes, and BloomLite **always labels** what's real vs. what's a backup sample:

| What you see | Where it comes from | Honest status |
| --- | --- | --- |
| **49 stock, index, commodity & currency quotes** (1Y daily bars) | Yahoo Finance (`yfinance`) | Real daily closing data (`EOD`). No fake 5-minute moves or fake VWAP. |
| **News & regulatory filings** | SEC EDGAR (US), SEBI RSS (India), Fed press releases, BBC, Al Jazeera, Guardian, ET Markets, CNBC, DW, France24, NPR, LiveMint, Business Standard | Real public feeds. A story only counts as `VERIFIED` if it's from an official regulator (`T1`/`T2`) or **2+ different news sites** agree. |
| **Macro & satellite telemetry** | FRED (rates/dollar), EIA (oil prices/inventories), NASA FIRMS (satellite heat/fire detections) | Real official APIs (when keys are set in `.env`). |
| **US Option Chains** | Yahoo Finance live option chains (15-min cache) | Real strikes, volume, Open Interest & cleaned IV. |
| **India Option Chains (`NIFTY`, `BANKNIFTY`, `.NS` stocks)** | NSE public `option-chain-v3` (15-min cache) | Real strikes, OI, OI change, volume & IV. |
| **Open IPOs (India & US)** | NSE active/upcoming IPO APIs + SEBI RSS + SEC S-1 filings | Real IPOs (zero fake grey-market premiums). Backup sample rows are clearly stamped `SYNTHETIC_FIXTURE`. |
| **India FII/DII Flows & Delivery %** | NSE public cash-flow & Bhavcopy reports | Real dated reports. |
| **US Deep Fundamentals** | SEC EDGAR XBRL (`10-K` / `20-F`) + Yahoo Finance | Real audited filings (only US companies — Indian `.NS` stocks don't file with the SEC). |
| **Stress-Test Scenarios** (e.g., *Hormuz Crisis*) | Built-in simulator | Clearly stamped `SYNTHETIC_FIXTURE` and kept separate from live signals. |
| **Live second-by-second day-trading ticks** | Reserved slots for Alpaca / Finnhub / Angel / Fyers / Dhan | Off until you add broker API keys in `.env` (`daytrading_gate: EOD_FALLBACK`). |

---

## The 9 Screens (What Each Page Does)

| Page | Plain-English Purpose |
| --- | --- |
| **`/` Overview** | Review the market regime, flows, news and shocks. Check the catalyst calendar or replay a past date against similar market conditions. |
| **`/gods-eye`** | Interactive 3D wireframe globe showing global trade chokepoints (Hormuz, Red Sea, Suez, Malacca, Taiwan Strait). Search news, see which stocks might win or lose, and compare 2–4 stocks side by side. |
| **`/screener`** | Powerful stock filter for all 41 equities: 17 one-click presets, safe custom formulas, sparklines, sector heatmap, scatter plot, watchlist, saved scans, CSV export, and a "Why did this match?" drawer. |
| **`/signals`** | Research signals (`STRONG_BULLISH` → `STRONG_BEARISH` / `HEDGE_VOL` / `INSUFFICIENT_DATA`) with entry zone, stop-loss level, risk-to-reward, factor scores, counter-argument, and "what would kill this idea" checks. |
| **`/derivatives`** | Compare listed expiries, inspect Greeks and skew, and model a vertical spread or iron condor at expiry. |
| **`/portfolio`** | Review paper positions, factor exposures, the bulk scanner and the thesis journal. Record the premise and failure case in the paper trade drawer. |
| **`/ipos`** | Live India NSE & US SEC S-1 IPOs with stress-testing against oil spikes, VIX, and sector health — zero fake GMP hype. |
| **`/stock/[symbol]`** | Explore price history, fundamentals, linked news, signals, option pricing and same-market hedge comparisons. |
| **`/calibration`** | BloomLite's **honest report card + engine room**: tamper-proof prediction ledger, Bayesian news-source trust, live API speed & circuit breakers, factor coverage, correlation heatmap, PSI drift, Brier Skill Score, and signal half-life (IC decay). |

Need every quant term explained like you're 15? Check out **[docs/GUIDE.md](docs/GUIDE.md)**.

---

## Quick Start (Windows — Zero Docker Needed)

```powershell
# 1. Install backend packages (Python 3.12+ / uv)
Set-Location D:\BloomLite\backend
uv sync --extra dev

# 2. Install frontend packages (Node / pnpm)
Set-Location D:\BloomLite\frontend
pnpm --config.verify-deps-before-run=false install --frozen-lockfile

# 3. Launch both servers together
Set-Location D:\BloomLite
.\scripts\dev.ps1
```

Then open:
- **App:** http://localhost:3000
- **API Docs (interactive):** http://127.0.0.1:8000/docs
- **Prometheus Metrics:** http://127.0.0.1:8000/metrics

*Note: First startup takes ~25–35 seconds because BloomLite grabs fresh quotes, filings, and news before opening the gates.*

---

## Optional Upgrades (Drop Keys into `.env`)

BloomLite boots with zero keys. Add any of these to `.env` when you want extra features:

- `GEMINI_API_KEY` — turns on guarded Gemini AI plain-English summaries for important verified news (every number is double-checked by code; falls back to deterministic templates if missing or out of quota).
- `FRED_API_KEY`, `EIA_API_KEY`, `NASA_FIRMS_MAP_KEY` — official US macro rates, crude oil data, and satellite fire/hotspot detections.
- `DISCORD_WEBHOOK_URL` / `DISCORD_SHOCK_WEBHOOK_URL` — sends shock alerts (with PNG charts!) and kill-criteria / earnings-blackout warnings to Discord.
- `SMTP_*` — sends email alerts for `CRITICAL` events, stop breaches, and strong (`>= 75%` conviction) signals.
- `ALPACA_API_KEY` / `ALPACA_API_SECRET` / `FINNHUB_API_KEY` / `ANGEL_API_KEY` / `FYERS_APP_ID` / `DHAN_ACCESS_TOKEN` — reserved slots for future live intraday WebSocket ticks.

---

## Offline Model Training & Testing

Want to test BloomLite's factor weights on 5 years of real history **without touching the live prediction ledger**?

```powershell
Set-Location D:\BloomLite
# Default 21-day factor model (writes backend/data/models/challenger_trained_21d.json)
.\scripts\train_recursive.ps1 -Horizon 21 -Period 5y

# Optional experiment adding point-in-time SEC XBRL + earnings surprise + oil-shock features
# (writes a separate *_pit.json file so the live 21d model stays safe)
Set-Location D:\BloomLite\backend
uv run python -m app.learning_loop.train_recursive --period 5y --horizon 21 --rounds 3 --with-pit-fundamentals
```

---

## Optional Docker + Grafana Dashboards

If you install Docker Desktop later:

```powershell
# Core app (Postgres + TimescaleDB + Redis + FastAPI + Next.js)
docker compose up --build

# Core app + Prometheus (:9090) & pre-built Grafana dashboards (:3001)
docker compose --profile observability up --build
```

Default Grafana login (override in `.env`): `admin` / `bloomlite`.

---

## Check That Everything Still Works

```powershell
Set-Location D:\BloomLite\backend
uv run pytest -v --tb=short
uv run ruff check app tests

Set-Location D:\BloomLite\frontend
pnpm --config.verify-deps-before-run=false typecheck
pnpm --config.verify-deps-before-run=false build
```

Current baseline: **91/91 backend tests passing**, Ruff clean, Next.js build clean.

---

## More Reading
- **[docs/GUIDE.md](docs/GUIDE.md)** — plain-English guide to every feature, safety rule, alert, and quant term
- **[STATUS.md](STATUS.md)** — live changelog, test results, and what's coming next
- **[.agent/DECISIONS.md](.agent/DECISIONS.md)** — architecture decisions and why they were made
- **[third_party/worldmonitor/ATTRIBUTION.md](third_party/worldmonitor/ATTRIBUTION.md)** — AGPL-3.0 attribution notice

> *Personal Research Signal — Not SEBI/SEC Registered Advice*
