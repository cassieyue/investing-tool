# User Stories — Investment Tool
> Version: 1.2 | Created: 2026-06-20 | Updated: 2026-06-22 | Status: Done
> Format: Given / When / Then

---

## Epic 1 — Data Pipeline

### US-01 Initial Data Load
**As a** solo investor setting up the system for the first time,
**I want to** run a single setup command that loads 5 years of price history and the latest financials for all S&P 500 stocks,
**So that** I have a complete historical dataset ready for signal computation and backtesting.

**Given** the system has valid API keys configured (yfinance, FMP, FRED)
**When** I run `python setup.py --universe sp500`
**Then** the pipeline loads 5 years of daily OHLCV + adjusted close for all active S&P 500 securities, loads the last 8 quarters of financials, and prints a completion summary with row counts and any gaps detected.

**Acceptance criteria:**
- < 1% of tickers missing data in any 30-day window
- Job completion logged to `job_log` table with row counts and duration
- Any data gaps flagged in terminal output

---

### US-02 Nightly Price Update
**As a** solo investor,
**I want** prices to update automatically each evening after market close,
**So that** my signals are always based on current data without any manual action.

**Given** the nightly job is scheduled (cron / GitHub Actions)
**When** the job runs at 6 PM ET on a trading day
**Then** the closing OHLCV + adjusted close for all active securities is fetched and upserted into the `prices` table; the job logs success/failure and row count.

**Acceptance criteria:**
- Idempotent — re-running the job does not create duplicate rows
- If yfinance fails for a ticker, FMP is attempted as fallback
- Tickers missing data for 2+ consecutive trading days are flagged in `alerts`

---

### US-03 Financial Data Refresh
**As a** solo investor,
**I want** quarterly financials to refresh automatically after each earnings season,
**So that** my screener always uses up-to-date revenue, earnings, and valuation data.

**Given** the weekly financial refresh job is scheduled
**When** a new filing appears in FMP within the last 7 days
**Then** the new quarterly figures are upserted into `financials`; TTM figures and valuation ratios are recomputed; the job logs the number of new filings processed.

---

### US-04 Universe Expansion
**As a** solo investor who has outgrown the S&P 500 universe,
**I want to** switch my pipeline to run on the Russell 3000 or full US equity universe without rewriting any code,
**So that** I can expand coverage as my research needs grow.

**Given** the system is running on `--universe sp500`
**When** I change the config to `universe: russell3000` and run the ingestion job
**Then** the pipeline loads all Russell 3000 tickers not already in the security master, tags them with `russell3000`, and begins including them in nightly price updates and signal computation.

---

## Epic 2 — Signals

### US-05 Weekly Macro Regime
**As a** solo investor,
**I want to** know each Monday whether the macro environment favours risk-on or risk-off positioning,
**So that** I can adjust how aggressively I act on screener output.

**Given** it is Monday morning and prices + macro data are current
**When** the macro regime job runs
**Then** a regime score (0–5) and classification (Risk-On / Neutral / Risk-Off) is computed from 5 factors and stored in `macro_signals`; the result is included in the weekly digest.

**Acceptance criteria:**
- Score updates every Monday before digest generation
- All 5 factors (SPX/200MA, breadth, VIX, yield curve via FRED, HY spread) are computed and stored individually alongside the composite score
- If FRED API is unavailable, yield curve factor is skipped and score computed from 4 factors with a pipeline health warning

---

### US-06 Weekly Sector Rotation Rankings
**As a** solo investor,
**I want to** see which sectors are leading and lagging the market each week,
**So that** I know where to focus my stock selection.

**Given** sector ETF prices are current
**When** the sector rotation job runs on Monday
**Then** all 11 GICS sectors are ranked by weighted RS composite (4w/13w/26w); top 3 and bottom 3 are highlighted; momentum direction (improving / deteriorating) is flagged; results stored in `sector_ranks`.

---

### US-07 Daily Security Trend Signals
**As a** solo investor,
**I want** trend signals (MA structure, RSI, MACD, RS vs. sector) computed for every stock each night,
**So that** the screener always reflects the latest price action.

**Given** nightly prices have been updated
**When** the signal computation job runs
**Then** 50MA, 200MA, RSI(14), MACD, and RS vs. sector ETF are computed for all active securities and upserted into `security_trend`.

---

## Epic 3 — Screener

### US-08 Run Weekly Screener
**As a** solo investor,
**I want** the screener to automatically surface the top 10 stocks matching my criteria each Monday,
**So that** I have a focused shortlist to review without manually scanning hundreds of stocks.

**Given** all signals are current and a screener profile is configured
**When** the weekly digest job runs
**Then** the screener applies all filters, ranks passing stocks by composite signal score, and outputs the top 10 with a signal snapshot per name (sector rank, MA structure, RSI, MACD, RS vs. sector, revenue growth, EV/EBITDA).

---

### US-09 Understand Why a Stock Was Excluded
**As a** solo investor curious why a specific stock didn't make the shortlist,
**I want to** see exactly which filter it failed and what its actual value was,
**So that** I can decide whether to adjust my screener config or accept the exclusion.

**Given** the screener has run
**When** I check the exclusion log for a specific ticker (e.g. AAPL)
**Then** I see each filter evaluated, whether it passed or failed, and the actual value (e.g. "RSI: 74 — FAIL (cap: 70)").

---

### US-10 Switch Screener Profiles
**As a** solo investor who wants to test a different investment style,
**I want to** switch between named screener profiles (e.g. growth momentum vs. value recovery) without editing the main config,
**So that** I can compare what each profile surfaces and iterate on my filters.

**Given** multiple profile files exist in `screener/`
**When** I run `python screener.py --profile value_recovery`
**Then** the screener applies the filters defined in `value_recovery.yaml` and outputs a ranked shortlist using that profile's criteria.

---

## Epic 4 — AI Thesis Generation

### US-11 Generate an AI Thesis On Demand via Claude Code
**As a** solo investor reviewing this week's screener shortlist,
**I want to** ask Claude Code to generate a thesis for a stock I'm interested in,
**So that** I have a structured 3-sentence starting point covering trend, fundamentals, and key risk — without needing a separate Anthropic API subscription.

**Given** the MCP server is running and the pipeline has run this week
**When** I ask Claude Code "generate a thesis for NVDA"
**Then** Claude Code calls `get_signals(NVDA)` and `get_financials(NVDA)` via MCP, generates a 3-sentence thesis citing specific signal values (RSI, sector rank, revenue growth), and calls `store_thesis(NVDA, thesis_text)` to persist it; the stored thesis is confirmed in the response.

**Acceptance criteria:**
- Thesis persisted to `theses` table with a server-side computed signal hash
- If a cached thesis with the same signal hash already exists, `store_thesis` returns the cached version without rewriting
- Thesis covers exactly 3 sentences: technical trend, fundamental support, key risk
- Specific signal values (RSI, sector rank, at minimum) are cited in the thesis text

---

### US-12 Reuse Cached Thesis When Signals Are Unchanged
**As a** solo investor,
**I want** Claude Code to surface a cached thesis when the stock's signals haven't materially changed since the last thesis was written,
**So that** I'm not re-generating content for positions I've already assessed.

**Given** a thesis exists in `theses` for NVDA from last week
**When** I ask Claude Code for NVDA's thesis and the current signal hash matches the stored hash
**Then** Claude Code retrieves and presents the cached thesis, noting the date it was generated and that signals are unchanged; no new thesis is written.

---

## Epic 5 — Performance Tracking

### US-13 See How Past Ideas Performed
**As a** solo investor,
**I want** the weekly digest to show how stocks from ~4 weeks ago performed since they first appeared on the shortlist,
**So that** I can evaluate whether my screener signals are translating into actual returns.

**Given** stocks entered the shortlist 4+ weeks ago
**When** the weekly snapshot is generated or when I ask Claude Code "how are my past ideas performing?"
**Then** a "Past ideas" section shows each name, entry date, return since entry, and SPY return over the same period.

---

### US-14 Exit Signal Detection
**As a** solo investor,
**I want** the system to automatically detect when a stock's thesis is no longer supported by signals,
**So that** I know when to reconsider a position without manually monitoring every name.

**Given** a stock has been on the shortlist for 2+ weeks
**When** it fails to appear on the screener output for 2 consecutive weeks
**Then** it is marked as exited in `recommendations` with exit date and price; it appears in the digest under "Exits this week" with its total return vs. SPY.

---

## Epic 6 — Thesis Integrity Monitoring

### US-15 Get Alerted When a Thesis Breaks Down
**As a** solo investor tracking an active idea,
**I want** to be notified in the digest when a stock I'm watching triggers a thesis invalidation condition,
**So that** I can re-evaluate the position before the situation deteriorates further.

**Given** a stock is on the active shortlist and thesis invalidation conditions are configured
**When** the weekly integrity check runs and one or more conditions are triggered (e.g. RSI > 75, sector rank drops below 7)
**Then** the alert is written to the `alerts` table and surfaced in the weekly snapshot's "Thesis alerts" section; also visible when I call `get_pipeline_health()` via Claude Code.

---

## Epic 7 — Earnings Calendar

### US-16 See Upcoming Earnings in the Digest
**As a** solo investor reviewing the weekly shortlist,
**I want to** know which shortlisted stocks are reporting earnings within the next 7 days,
**So that** I can factor event risk into any decisions I make based on the shortlist.

**Given** earnings dates have been fetched from FMP for all shortlist names
**When** the weekly snapshot is generated or when I ask Claude Code about the shortlist
**Then** any name reporting within 7 days is flagged inline: "[TICKER] — reports [DATE], event risk present."

---

### US-17 Suppress High-Risk Earnings Names
**As a** solo investor who doesn't want to act on ideas days before an earnings print,
**I want to** configure the system to automatically exclude stocks reporting within N days from the shortlist,
**So that** the shortlist only surfaces names where the immediate risk/reward is cleaner.

**Given** `suppress_within_days_of_earnings: 3` is set in screener config
**When** the screener runs and NVDA is reporting in 2 days
**Then** NVDA is excluded from the shortlist and noted separately: "Excluded — earnings in 2 days."

---

## Epic 8 — Weekly Digest

### US-18 Receive the Automated Weekly Screener Snapshot
**As a** solo investor,
**I want** a screener snapshot to appear every Monday morning without any action on my part,
**So that** I have a concrete starting point for the week's research even if I don't open Claude Code immediately.

**Given** the Monday morning cron job triggers the pipeline
**When** all data jobs complete (signals, screener, integrity check, earnings check, performance update)
**Then** a snapshot file is written to `reports/output/YYYY-MM-DD-snapshot.md` containing: macro regime + score, sector rankings (top 3 / bottom 3), screener shortlist with signal snapshots (no AI theses), pipeline health summary; terminal confirms the file path.

**Acceptance criteria:**
- File written without any manual trigger for 4 consecutive Mondays (SC-1)
- Snapshot contains the shortlist with signal data even if no theses have been generated
- If any pipeline job failed, the snapshot still generates with a Pipeline Health warning section
- AI thesis column in snapshot shows "— generate via Claude Code" for any ticker without a cached thesis

---

### US-19 Choose Output Format
**As a** solo investor,
**I want to** configure whether my digest is delivered as Markdown, HTML, or PDF,
**So that** I can read it in whatever context suits me — editor, browser, or saved file.

**Given** `digest_format` is set in `config.yaml` (valid values: `markdown`, `html`, `pdf`)
**When** the digest pipeline runs
**Then** the output is written in the configured format; if `digest_format` is absent from config, Markdown is used as the default; no interactive prompt is shown.

---

### US-20 Pipeline Health Check
**As a** solo investor,
**I want** the digest to include a pipeline health section,
**So that** I know immediately if any data gaps, job failures, or API issues affected this week's output.

**Given** all pipeline jobs have run
**When** the digest is generated
**Then** a "Pipeline Health" section shows: job status for each component, any tickers with stale data, any API failures encountered, and whether any fallbacks were triggered.

---

## Epic 9 — MCP + Claude Code Interactive Analysis

### US-23 Check Pipeline Health Before Starting Research
**As a** solo investor opening Claude Code to do research,
**I want** Claude Code to immediately surface any pipeline failures or data staleness from the last run,
**So that** I'm not analysing signals built on bad data.

**Given** the MCP server is running
**When** I start a research session in Claude Code
**Then** Claude Code calls `get_pipeline_health()` and reports: last job run status, any undelivered alerts, and the `computed_at` date for the most recent screener output; if data is > 7 days old, a warning is shown before proceeding.

---

### US-24 Run a DCF or Comparative Analysis On Demand
**As a** solo investor who wants to go deeper on a screener name,
**I want to** ask Claude Code to build a quick DCF or compare two stocks using data from my own pipeline,
**So that** I get analysis grounded in my DB rather than Claude's general knowledge.

**Given** the pipeline has run and financials are current
**When** I ask Claude Code "build a DCF for NVDA" or "compare NVDA and AVGO"
**Then** Claude Code calls `get_financials` and `get_prices` MCP tools, uses the returned data (revenue, FCF, debt, cash, market cap derivable from shares × price) to build the model, and clearly attributes every number to the DB value it came from.

**Acceptance criteria:**
- All financial figures cited are drawn from `get_financials` tool response, not Claude's training data
- DCF notes data limitations (single-year FCF history, no analyst estimates until M3)
- Comparison cites specific signal values from `get_signals` for each ticker

---

## Epic 10 — Backtesting

### US-21 Validate That My Screener Signals Work  *(Epic 10)*
**As a** solo investor who wants confidence in the system,
**I want to** run a backtest that shows whether stocks surfaced by my screener historically outperformed SPY,
**So that** I know the signals have genuine predictive value before acting on them.

**Given** 5 years of historical price and signal data is available
**When** I run `python backtesting/engine.py --profile growth_momentum`
**Then** the engine replays screener signals on historical data, computes 1m/3m/6m forward returns for each pick, compares to SPY, and writes results to `backtesting/results/` with a summary report showing hit rate, average excess return, and Sharpe estimate.

**Acceptance criteria:**
- Price-based signals (MA, RSI, MACD) are fully point-in-time accurate
- Fundamental signals use report date for joins (not period end date) — results carry inherent look-ahead risk on fundamentals; summary report includes a caveat stating this limitation

---

### US-22 Validate Sector Rotation Signal
**As a** solo investor,
**I want to** verify that the top-ranked sectors historically outperformed the bottom-ranked sectors,
**So that** I can trust the sector rotation signal as a meaningful filter for stock selection.

**Given** historical sector RS rankings and sector ETF price data are available
**When** I run the sector RS backtest
**Then** the engine shows 1m/3m/6m forward returns for top-3 vs. bottom-3 ranked sectors over the full historical window, with statistical significance noted.
