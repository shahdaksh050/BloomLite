# BloomLite — Plain-English Guide (Explained Like You're 15)

Welcome! Finance dashboards usually throw giant walls of scary words at you (`Sharpe`, `Greeks`, `PSI`, `Piotroski`, `Brier Skill Score`) and pretend you already have a Wall Street degree.

This guide explains **how BloomLite works**, **how it protects you from BS**, and **what every nerdy word actually means** — in normal English.

---

## 1. The Big Idea: What Is BloomLite Trying to Do?

Think of the stock market like a giant chain of dominoes:

1. Something happens in the real world (e.g., ships get delayed near the Strait of Hormuz).
2. Oil prices jump.
3. Oil producers (like **ONGC** or **Exxon**) might make more money, while airlines and paint makers (who *buy* oil/fuel) might get squeezed.
4. BloomLite connects those dots automatically, checks company health and options activity, and tracks whether its past guesses actually came true.

It is **not** a magic crystal ball. It is a **disciplined research notebook** that refuses to guess when data is missing or sketchy.

---

## 2. BloomLite's 5 Golden Safety Rules

1. **No AI Math Allowed:** Gemini AI is only allowed to *summarize* verified news in simple English. It is **never** allowed to invent prices, percentages, dates, or scores. A strict firewall (`ClaimVerifier`) checks every single number it writes and throws the text away if anything doesn't match the source.
2. **Two Witnesses Rule for News:** One random news article is treated as *"awaiting confirmation"* (`CORROBORATING`), not fact. To become `VERIFIED`, a story must come from an official regulator/filing (`T1`/`T2`) or **2+ separate news websites** talking about the same event.
3. **"I Don't Know" Is a Real Answer:** If data is stale, contradictory, or missing, BloomLite shows `INSUFFICIENT_DATA` (`0%` conviction) instead of making up a confident-sounding tip.
4. **Tamper-Proof Diary (Hash-Chained Ledger):** Every prediction BloomLite logs gets chained to the previous one using SHA-256 math (like a tiny private blockchain inside SQLite). Database triggers block editing or deleting old predictions so nobody can quietly erase bad calls later.
5. **No Peeking at the Future:** When testing ideas on old history (backtesting), the code at date `t` can only see prices and company filings that *already existed* on or before date `t`.

---

## 3. How the Alerts Work

BloomLite checks for four kinds of "heads-up" alerts (sent via live WebSocket, Discord with PNG charts, or email when configured):

| Alert | What triggered it? | Why care? |
| --- | --- | --- |
| **Bellwether Shock** | A major stock/commodity moved sharply with unusually high volume | Big moves often ripple to connected companies ("domino watch"). |
| **Stop Breach (`CRITICAL`)** | An open directional idea hit its `invalidation_price` | The market proved the thesis wrong — time to review/exit, not hope. |
| **Earnings Blackout (`HIGH`)** | An active stock has earnings in `<= 14` days | Earnings days are coin-flips with huge overnight gaps. |
| **Crude Shock (`HIGH`)** | Brent crude jumped or dropped `>= 8%` vs. its 20-day average on an oil-sensitive stock | Changes the whole margin story for airlines, paints, and oil drillers. |

Cooldown timers stop BloomLite from spamming the exact same alert over and over.

---

## 4. Plain-English Glossary (Every Scary Term Decoded)

### Signals & Factor Scores
- **Factor:** A measurable clue about a stock — like "has it been winning lately?" (momentum) or "does it turn profits into real cash?" (accrual quality).
- **Z-Score (`σ`):** How far a stock stands out compared to its peers in the same country. `0` is average, `+2σ` is unusually strong, `-2σ` is unusually weak.
- **Orthogonalized Factors:** Removing overlap between clues so you don't accidentally count the same idea twice (like counting both "tall" and "long legs" as two completely separate sports advantages).
- **Information Coefficient (`IC`):** A score from `-1` to `+1` measuring how well BloomLite's rankings actually predicted which stocks went up vs. down next. In real stock markets, even **`+0.05` to `+0.10`** consistently over time is considered genuinely useful!
- **IC Decay / Signal Half-Life:** Checking whether a clue predicts returns over `1`, `5`, `10`, `21`, or `63` days. Our `21d` model scored **`+0.016`** at 1 day and grew steadily to **`+0.089`** at 21 days and **`+0.142`** at 63 days (out-of-sample) — meaning it's built for **weeks/months**, not fast day-trading.
- **Deflated Sharpe Ratio (`DSR`):** Checks whether a great backtest score is real skill or just getting lucky after trying lots of settings.
- **Quarter-Kelly Sizing:** A conservative bet-sizing math rule that scales trade size *down* when uncertainty or volatility is high so one bad trade doesn't wreck you.
- **Triple-Barrier Stop/Target:** Instead of blindly holding until a calendar date, it checks which happens *first*: hit your profit target, hit your stop-loss, or run out of time.

### Fundamentals & Company Quality
- **Novy-Marx Gross Profitability (`GP/A`):** How much gross profit a company squeezes out of every dollar of stuff it owns (assets). Higher = more efficient business.
- **Sloan Accrual Ratio:** Compares paper profits to *actual cash* entering the bank. Lower (negative) is better — cash is harder to fake than accounting profit.
- **Piotroski F-Score (`0–9`):** A 9-point health report card (making money? positive cash flow? shrinking debt? improving margins? not diluting shareholders?).
- **PEAD / SUE (Earnings Drift):** When a company beats analyst expectations by a *lot* relative to its usual surprise size (`SUE`), stocks often keep drifting in that direction for weeks afterward.
- **India Delivery %:** What fraction of traded shares people actually kept overnight instead of flipping intraday (higher can hint at real accumulation).

### Options & Derivatives
- **IV / IV Rank (`IVR`) / IV Percentile (`IVP`):** How expensive options feel right now compared to the past year. High IV = insurance is pricey; low IV = insurance is cheap.
- **VRP (Volatility Risk Premium):** Option-implied fear minus actual recent stock swings. Usually positive because people overpay for crash insurance.
- **Max Pain:** The strike price where option buyers as a group lose the most money at expiry.
- **Gamma Flip:** The price line where big dealers switch from *calming* moves down (buying dips, selling rips) to *amplifying* moves (chasing crashes & rallies).
- **25Δ Put-Call Skew:** How much extra traders are paying for crash-protection puts vs. upside calls.
- **Vanna & Charm:** Second-order Greeks showing how dealer hedging shifts when volatility drops (`Vanna`) or as time ticks closer to expiry (`Charm`).

### Data Science, Drift & System Health (`/calibration`)
- **PSI (Population Stability Index):** Checks whether today's stock scores look weirdly different from our starting baseline — a warning light even *before* predictions finish maturing.
  - `< 0.10` = Normal (`STABLE`)
  - `0.10 – 0.25` = Heads-up (`MODERATE_SHIFT`)
  - `> 0.25` = Big change (`SIGNIFICANT_SHIFT` — time to inspect/re-train)
- **Factor Coverage %:** Shows what percentage of stocks actually have real data for each clue. (For example, only US stocks file SEC XBRL reports, and only Indian stocks have NSE Delivery % — seeing red bars stops us from pretending missing data is zero!)
- **Effective Factors (`N_eff`) & Condition #:** If you feed 4 clues into a math model, `N_eff` tells you how many *truly independent* clues you actually have (right now `3.57` out of 4 dense factors, `cond = 2.38` — nice and healthy, not overlapping!).
- **Brier Skill Score (`BSS`) & Reliability Diagram:** Compares BloomLite's "chance of going up" percentages against a dumb coin-flip/base-rate guess. Positive `BSS` = smarter than guessing the average. (Stays blank until at least 10 real predictions finish!)
- **ASACI (Adaptive Conformal Intervals):** Automatically widens the crash side or upside side of our predicted price bands if real-world surprises keep poking outside them.
- **RED Metrics (`Rate`, `Errors`, `Duration`):** How busy the server is, how often it breaks (`5xx` errors), and how fast it responds (`p50` = typical speed, `p95` = slowest 5%).
- **Circuit Breaker:** Like a fuse box in your house. If an external website (like Yahoo or GDELT) keeps timing out, BloomLite trips its breaker (`OPEN`) for a couple minutes so the whole app doesn't freeze waiting for it.

---

## 5. Why Our Live 21-Day Model Kept `ohlcv_8f` (Instead of `pit_14f`)

We ran a fair head-to-head test on 5 years of real data (41 stocks):

- **5-day horizon (`H=5d`):** Even after adding SEC filings & earnings surprises (`-0.367 → -0.186` Net Sharpe), 5 days was still *negative* after trading costs. Lesson: pure price/fundamental clues move too slowly to beat fees every 5 days.
- **21-day horizon (`H=21d`):** Our simpler 8-factor model (`ohlcv_8f`) scored **`+0.0900` IC** and **`+1.324` Net Sharpe**, beating the 14-factor experiment (`pit_14f`: `+0.0680` IC, `+1.098` Net Sharpe) because only **19 out of 41** stocks in our mixed US/India list have US SEC XBRL filings — leaving 22 blank spots that added noise.

So BloomLite kept the **simpler, stronger** `ohlcv_8f` model live instead of blindly throwing more features at it. That's real data science: *simpler beats fancier when fancier doesn't win out-of-sample.*

---

## 6. How You Can Help It Keep Getting Better

- **Let time pass for live scorecards:** Every verified prediction waits until its real horizon (`1d` / `5d` / `21d`) expires before grading itself. Once `10+` resolve, Brier Skill Score and Reliability bins unlock automatically; once `30+` paired outcomes exist, the live challenger promotion gate activates.
- **Want live alerts or real-time intraday prices?** Drop free webhook/SMTP/broker keys into `.env` (no code changes needed for Discord/Email/FRED/EIA/NASA/Alpaca/Finnhub).
- **Want more stocks (`41 → ~150`)?** Expanding to NIFTY 50 + S&P 100 will give stronger cross-sectional comparisons and better fundamental coverage.
