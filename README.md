# BloomLite — Personal God's Eye Super-Terminal

BloomLite tracks Indian, US and global markets, public filings, geopolitical events and 12 sectors. It uses daily Yahoo bars, pushes shock notifications over WebSocket and logs deterministic research signals in a hash-chained ledger. The IPO stress lab uses sample offerings and the derivatives view uses modeled option chains. See [current data coverage and checks](STATUS.md).

## Quick Start (Windows — Zero Docker Needed!)

```powershell
# 1. Backend deps
Set-Location D:\BloomLite\backend
uv sync --extra dev

# 2. Frontend deps
Set-Location D:\BloomLite\frontend
pnpm --config.verify-deps-before-run=false install --frozen-lockfile

# 3. Launch both natively
Set-Location D:\BloomLite
.\scripts\dev.ps1
```

Open **http://localhost:3000** (API docs: **http://127.0.0.1:8000/docs**).

## Optional Upgrades (Drop into `.env`)
- `GEMINI_API_KEY` — enables citation-pinned Gemini extraction & ELI10 summaries (otherwise runs clean deterministic fallback).
- `DISCORD_WEBHOOK_URL` / `DISCORD_SHOCK_WEBHOOK_URL` — sends live alerts with rendered PNG chart snapshots.
- `SMTP_*` — sends email alerts for `CRITICAL` tier events & strong directional signals with at least 75% conviction.
- `FRED_API_KEY`, `EIA_API_KEY`, `NASA_FIRMS_MAP_KEY` — enables the official macro, energy and satellite feeds.
- `ALPACA_API_KEY`, `FINNHUB_API_KEY`, `ANGEL_API_KEY`, `FYERS_APP_ID`, `DHAN_ACCESS_TOKEN` — reserved settings for future real-time broker adapters.
- Optional PostgreSQL+TimescaleDB+Redis via `docker-compose.yml` when Docker is installed.

## Verification
```powershell
Set-Location D:\BloomLite\backend
uv run pytest -v --tb=short
uv run ruff check app tests
Set-Location D:\BloomLite\frontend
pnpm --config.verify-deps-before-run=false typecheck
pnpm --config.verify-deps-before-run=false build
```

> Personal Research Signal — Not SEBI/SEC Registered Advice
