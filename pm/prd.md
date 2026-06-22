# Product Requirements Document — Investment Tool
> Version: 1.2 | Created: 2026-06-20 | Updated: 2026-06-22 | Status: In progress
> Author: PM + Claude | Reviewed by: —

---

## 1. Overview

### 1.1 Problem Statement
Independent investors lack a systematic, automated pipeline to surface actionable stock ideas. Manual research is slow, inconsistent, and hard to repeat. Institutional firms solve this with expensive data infrastructure and analyst teams. This system closes that gap for a solo operator.

### 1.2 Solution
A Python-based automated research pipeline paired with an MCP server and Claude Code as the primary analysis interface:
1. Ingests and maintains a security master, daily prices, and quarterly financials — fully automated on a schedule
2. Computes macro regime, sector rotation, and individual security trend signals on a schedule
3. Screens stocks against configurable fundamental + technical filters; materializes results to the DB on each run
4. Exposes the research database via an MCP server so Claude Code can read signals, screener output, financials, and prices as tool calls
5. Delivers a lightweight automated screener snapshot every Monday; full analysis (AI theses, DCF, comparisons) generated on demand via Claude Code
6. No Anthropic API key required — analysis runs through the user's existing Claude Code subscription

### 1.3 Users
| User | Description |
|------|-------------|
| Primary | Solo independent investor/learner — runs the system locally, reads the weekly digest, iterates on screener config |
| Future | Small investment team or RIA — shared pipeline, multiple readers |

### 1.4 Success Criteria
| # | Criterion | Measurement |
|---|-----------|-------------|
| 1 | Data pipeline and screener run without manual intervention | Data pipeline + screener snapshot run unattended for 4 consecutive Mondays; AI theses generated on demand via Claude Code (not part of this criterion) |
| 2 | Signal backtests show predictive value | At least one signal shows statistically significant forward return differential (p < 0.05) vs. random |
| 3 | AI theses are grounded and useful | User rates ≥ 80% of on-demand theses generated via Claude Code as "useful starting point" in self-review; theses written to `theses` table for auditability |
| 4 | Clean S&P 500 data coverage | < 1% of tickers with data gaps in any 30-day window |
| 5 | Extensible codebase | Institutional patterns (benchmark tracking, factor exposure) can be added without rewriting existing modules |

---

## 2. Functional Requirements

### 2.1 Security Master

**P0 — Must have for v1**

| ID | Requirement | Acceptance Criteria |
|----|-------------|---------------------|
| SM-01 | Schema supports full US market universe | Security master is designed for ~10,000 instruments (all US exchange-listed equities + ETFs); v1 populates S&P 500 only but schema does not need to change as universe expands |
| SM-02 | Universe tagging | Universe membership stored in a `security_universe_tags` junction table (`ticker`, `tag`, `added_date`) supporting tags: `sp500`, `russell1000`, `russell3000`, `all_us_equity`, `etf`; a security can have multiple rows (e.g. S&P 500 stock also tagged `russell1000`); runtime jobs filter by tag via join; `universe_tag` single column removed from `securities` table |
| SM-03 | Support security lifecycle management | Delistings marked `active = false`; new additions auto-populated on monthly refresh; historical records never deleted |
| SM-04 | Include `security_type` field | Field populated as `equity`, `etf`, `adr`, or `reit` for every record; ETFs included in price data and RS calculations but excluded from fundamental screener by default |
| SM-05 | Runtime universe selection | All pipeline jobs accept a `--universe` parameter (e.g. `sp500`, `russell3000`, `all_us`, `etf`); v1 default is `sp500` |
| SM-06 | Monthly refresh | Automated job runs on the 1st of each month; logs additions, removals, and tag changes |

---

### 2.2 Price Data Ingestion

**P0 — Must have for v1**

| ID | Requirement | Acceptance Criteria |
|----|-------------|---------------------|
| PD-01 | Bulk historical load | On first run, load 5 years of daily OHLCV + adjusted close for all active securities |
| PD-02 | Nightly incremental update | Job runs after market close (6 PM ET); fetches and stores the current day's OHLCV + adjusted close for all active securities |
| PD-03 | Adjusted close accuracy | Adjusted close accounts for splits and dividends; any corporate action triggers a retroactive adjustment |
| PD-04 | Gap detection | Pipeline flags any ticker missing more than 3 consecutive trading days of data and logs to an alert table |
| PD-05 | ETF reference instruments | Sector ETFs (XLK, XLF, XLE, XLV, XLY, XLP, XLI, XLB, XLRE, XLU, XLC) and macro instruments (SPY, TLT, HYG, ^VIX) loaded and updated alongside equities |

---

### 2.3 Financial Data Ingestion

**P0 — Must have for v1**

| ID | Requirement | Acceptance Criteria |
|----|-------------|---------------------|
| FD-01 | Quarterly fundamentals | Revenue, gross profit, EBITDA, net income, EPS (basic + diluted), FCF, total debt, cash & equivalents stored per ticker per fiscal quarter |
| FD-02 | Trailing twelve months (TTM) | TTM figures computed and stored alongside quarterly snapshots for all income statement line items |
| FD-03 | Point-in-time integrity | Best-effort using FMP free tier (report date used for joins, not period end date); full point-in-time data available on FMP Starter upgrade — backtest results should be interpreted with this limitation in mind |
| FD-04 | Quarterly refresh cadence | Job runs weekly; picks up new filings within 7 days of SEC submission |
| FD-05 | Valuation ratios | P/E (TTM), EV/EBITDA (TTM), EV/Revenue (TTM), and P/FCF stored and updated with each price update |

**P1 — Target for v1 if feasible**

| ID | Requirement | Acceptance Criteria |
|----|-------------|---------------------|
| FD-06 | Consensus estimates | Next-quarter and next-year EPS + revenue estimates stored per ticker; sourced from FMP or equivalent |
| FD-07 | Earnings surprise | Beat/miss vs. consensus stored for each reported quarter |

---

### 2.4 Macro Regime Signal

**P0 — Must have for v1**

| ID | Requirement | Acceptance Criteria |
|----|-------------|---------------------|
| MR-01 | Five-factor regime score | Score computed weekly from: (1) SPX vs. 200MA, (2) % S&P 500 stocks above 50MA, (3) VIX level, (4) 10Y–2Y yield curve spread via FRED API, (5) HY credit spread (HYG proxy) |
| MR-02 | Regime classification | Score 0–5 mapped to: 0–2 = Risk-Off, 3 = Neutral, 4–5 = Risk-On; stored with date |
| MR-03 | Weekly cadence | Computed every Monday before market open; stored in `macro_signals` table |
| MR-04 | Digest inclusion | Current regime classification and score included in every weekly digest |

---

### 2.4a FRED Data Ingestion

**P0 — Must have for v1** *(required by MR-01 — macro regime depends on yield curve)*

| ID | Requirement | Acceptance Criteria |
|----|-------------|---------------------|
| FR-01 | FRED API authentication | FRED API key stored as `FRED_API_KEY` environment variable; never hardcoded |
| FR-02 | Series ingestion | Two FRED series fetched and stored: `DGS10` (10-year Treasury yield) and `DGS2` (2-year Treasury yield); yield curve spread computed as `DGS10 − DGS2` and stored in `fred_data` table (`date`, `series_id`, `value`) |
| FR-03 | Bulk historical load | On first run, load 5 years of daily observations for both series |
| FR-04 | Weekly refresh | Job runs every Monday before macro regime computation (MR-03); fetches any observations since last stored date |
| FR-05 | Gap tolerance | FRED publishes on business days only; weekend/holiday gaps are expected and not flagged as errors; missing observations for non-business days treated as `null` and forward-filled for regime scoring |

---

### 2.5 Sector Rotation Signal

**P0 — Must have for v1**

| ID | Requirement | Acceptance Criteria |
|----|-------------|---------------------|
| SR-01 | Relative strength scoring | For each of 11 GICS sectors: RS computed vs. SPY over 4w (20 trading days), 13w (65 days), 26w (130 days) |
| SR-02 | Composite score | Weighted composite: 50% × RS_4w + 30% × RS_13w + 20% × RS_26w; stored per sector per week |
| SR-03 | Ranked output | Sectors ranked 1–11 by composite score each week; rank stored alongside score |
| SR-04 | Momentum direction | Week-over-week change in rank stored; improving vs. deteriorating flagged |
| SR-05 | Weekly cadence | Computed every Monday; stored in `sector_ranks` table |
| SR-06 | Digest inclusion | Top 3 and bottom 3 sectors with scores and momentum direction included in every weekly digest |

---

### 2.6 Individual Security Trend Signal

**P0 — Must have for v1**

| ID | Requirement | Acceptance Criteria |
|----|-------------|---------------------|
| ST-01 | Moving average structure | 50MA and 200MA computed daily for each security; `above_50ma` and `above_200ma` boolean flags stored |
| ST-02 | MA alignment | `ma_alignment` flag = true when 50MA > 200MA (golden cross structure) |
| ST-03 | RSI | 14-period RSI computed daily; stored per ticker |
| ST-04 | MACD | MACD line (12/26 EMA), signal line (9 EMA of MACD), and histogram computed daily; crossover flag stored |
| ST-05 | Relative strength vs. sector | 13-week RS of each stock vs. its sector ETF computed and stored daily |
| ST-06 | Daily cadence | All signals computed nightly after price update; stored in `security_trend` table |

---

### 2.7 Stock Screener

**P0 — Must have for v1**

| ID | Requirement | Acceptance Criteria |
|----|-------------|---------------------|
| SC-01 | Configurable filters | Screener filters defined in a YAML/JSON config file; no hardcoded thresholds in source code |
| SC-02 | Default filter set | Default config includes: above 50MA, above 200MA, RSI between 40–70, positive RS vs. sector ETF, in a top-5 ranked sector, market cap > $2B, TTM revenue growth > 5% |
| SC-03 | Ranked output | Screener outputs a ranked shortlist (default top 10) sorted by composite signal score |
| SC-04 | Signal snapshot | Each shortlist entry includes: ticker, sector rank, MA structure, RSI, MACD signal, RS vs. sector, TTM revenue growth, EV/EBITDA |
| SC-05 | Run on demand + scheduled | Screener can be triggered manually or runs automatically as part of the weekly digest job |
| SC-06 | Performance | Screener produces output in < 10 seconds on S&P 500 universe |

**P1 — Target for v1 if feasible**

| ID | Requirement | Acceptance Criteria |
|----|-------------|---------------------|
| SC-07 | Watchlist mode | User can maintain a named watchlist of tickers; screener runs against watchlist separately and includes in digest |

---

### 2.8 AI Thesis Generation

**P0 — Must have for v1**

| ID | Requirement | Acceptance Criteria |
|----|-------------|---------------------|
| AI-01 | MCP tool schema for structured signal access | MCP server exposes `get_screener_output`, `get_signals`, `get_financials`, `get_prices`, `get_macro_regime`, `get_sector_rankings`, `get_active_recommendations`, `get_pipeline_health`, and `store_thesis` as callable tools; Claude Code reads signal data via these tools |
| AI-02 | On-demand thesis generation via Claude Code | User asks Claude Code to generate a thesis for a screened stock; Claude Code calls `get_signals` + `get_financials` MCP tools, generates a 3-sentence thesis covering trend, fundamental support, and key risk, then calls `store_thesis` to persist it |
| AI-03 | Thesis persistence and cache reuse | `store_thesis` MCP tool computes the signal hash server-side from the current DB state; if a thesis with that hash already exists in `theses`, the cached thesis is returned without rewriting; hash is never accepted as a caller-supplied parameter |
| AI-04 | Pipeline health surfaced at session start | `get_pipeline_health` tool returns all undelivered `alerts` + last 7 `job_log` rows; Claude Code skills call this at the start of any research session so data freshness and pipeline errors are visible before analysis begins |
| AI-05 | Theses accessible in screener snapshot | Weekly screener snapshot file includes a pointer to any cached thesis for each shortlisted ticker; full thesis text available on demand via Claude Code |

**P1 — Target for v1 if feasible**

| ID | Requirement | Acceptance Criteria |
|----|-------------|---------------------|
| AI-06 | Earnings summarization | After earnings release, Claude summarizes transcript/filing: revenue vs. estimate, EPS vs. estimate, guidance tone, 3 key points |
| AI-07 | Watchlist alert commentary | For watchlist names, Claude generates a one-sentence alert explanation when a MA crossover or RSI extreme is triggered |

---

### 2.9 Weekly Digest

**P0 — Must have for v1**

| ID | Requirement | Acceptance Criteria |
|----|-------------|---------------------|
| WD-01 | Automated screener snapshot | Every Monday morning, the pipeline writes an automated screener snapshot to `reports/output/YYYY-MM-DD-snapshot.md` containing: macro regime, sector rankings, shortlist signal snapshots (no AI theses); scheduled via cron, zero manual trigger |
| WD-02 | Full digest content (on demand) | Full digest assembles on demand via Claude Code skill: (1) macro regime score + classification, (2) sector rotation rankings (top 3 / bottom 3), (3) screener shortlist with cached AI theses if available, (4) pipeline health summary |
| WD-03 | Format selection | Output format configured via `config.yaml` (`digest_format: markdown \| html \| pdf`); default is `markdown` if key is absent; no interactive prompt — cron jobs have no stdin |
| WD-04 | Markdown output | Digest written to `reports/output/YYYY-MM-DD.md`; human-readable without any tooling |
| WD-05 | HTML output | Digest rendered as styled HTML to `reports/output/YYYY-MM-DD.html`; self-contained single file (inline CSS) |
| WD-06 | PDF output | Digest rendered to `reports/output/YYYY-MM-DD.pdf` via HTML → PDF conversion (e.g. `weasyprint` or `pdfkit`) |
| WD-07 | Run confirmation | After output is written, pipeline prints file path and format to terminal |

**P1 — Target for v1 if feasible**

| ID | Requirement | Acceptance Criteria |
|----|-------------|---------------------|
| WD-08 | Slack delivery | Digest summary posted to a configured Slack webhook with link to local file path |
| WD-09 | Watchlist alerts | Named watchlist section in digest with alert commentary for triggered signals |

---

### 2.10 Backtesting Module

**P0 — Must have for v1**

| ID | Requirement | Acceptance Criteria |
|----|-------------|---------------------|
| BT-01 | Signal replay | Backtesting engine replays historical screener signals on stored price data; **point-in-time limitation**: financial data uses report date for joins (not period end date) per FD-03 — backtest results carry inherent look-ahead risk on fundamentals and must be interpreted accordingly; price-based signals (MA, RSI, MACD) are unaffected |
| BT-02 | Forward return measurement | For each historical screener output, measures 1-month, 3-month, and 6-month forward returns of selected stocks |
| BT-03 | Benchmark comparison | Forward returns compared to SPY over the same periods |
| BT-04 | Sector RS validation | Validates whether top-3 ranked sectors outperform bottom-3 over 1m/3m/6m horizons |
| BT-05 | Results output | Backtest results written to `backtesting/results/` as CSV + summary markdown report |
| BT-06 | Hit rate and return stats | Summary includes: hit rate (% of picks outperforming SPY), average excess return, Sharpe ratio estimate |

---

### 2.11 Live Idea Performance Tracking

**P0 — Must have for v1**

| ID | Requirement | Acceptance Criteria |
|----|-------------|---------------------|
| PT-01 | Record shortlist entries | When a ticker first appears in screener output, record entry date and closing price in `recommendations` table |
| PT-02 | Weekly return computation | Each week, compute return since entry date for all open recommendations; store in `recommendations` table |
| PT-03 | Exit signal detection | When a ticker falls off the screener shortlist for 2+ consecutive weeks, mark as exited; record exit date and price |
| PT-04 | Benchmark comparison | Each recommendation's return compared to SPY over the same holding period |
| PT-05 | Monthly lookback in digest | Digest includes a "Past ideas" section: names that entered the shortlist ~4 weeks ago with their return vs. SPY since entry |

---

### 2.12 Thesis Integrity Monitoring

**P0 — Must have for v1**

| ID | Requirement | Acceptance Criteria |
|----|-------------|---------------------|
| TI-01 | Configurable invalidation conditions | Screener config supports per-profile invalidation rules (e.g. `rsi_above: 75`, `sector_rank_below: 7`, `price_below_200ma: true`) |
| TI-02 | Weekly integrity check | Each week, for all names on the active shortlist, evaluate all invalidation conditions against current signals |
| TI-03 | Digest alert section | Digest includes a "Thesis alerts" section listing names where one or more invalidation conditions are now true, with the specific condition triggered |
| TI-04 | Alert storage | Thesis integrity alerts logged to `alerts` table with ticker, date, condition triggered, and signal value |

---

### 2.13 Earnings Calendar Awareness

**P0 — Must have for v1**

| ID | Requirement | Acceptance Criteria |
|----|-------------|---------------------|
| EC-01 | Earnings date lookup | For each ticker on the active shortlist, fetch next earnings date from FMP; store in `earnings_calendar` table; refresh weekly |
| EC-02 | Digest event risk flag | For any shortlist name reporting within 7 days, digest shows: "[TICKER] reports [DATE] — event risk present" |
| EC-03 | Configurable suppression | Screener config supports `suppress_within_days_of_earnings: N`; if set, tickers within N days of earnings are excluded from shortlist and noted separately |

---

### 2.14 Screener Config Profiles + Explainability

**P0 — Must have for v1**

| ID | Requirement | Acceptance Criteria |
|----|-------------|---------------------|
| SP-01 | Named screener profiles | Multiple named profiles supported in `screener/` directory (e.g. `growth_momentum.yaml`, `value_recovery.yaml`); active profile selected via CLI flag or config |
| SP-02 | Per-stock inclusion/exclusion explanation | Screener output includes an `explain` field per ticker: lists each filter, whether it passed or failed, and the actual value (e.g. "RSI: 74 — FAIL (cap: 70)") |
| SP-03 | Exclusion log | Tickers that were evaluated but excluded are written to a separate exclusion log with reasons; available for review outside the digest |

---

### 2.15 MCP Server

**P0 — Must have for v1**

| ID | Requirement | Acceptance Criteria |
|----|-------------|---------------------|
| MCP-01 | MCP server exposes research DB as tools | `mcp_server/server.py` implements the MCP protocol over stdio; registered in `.mcp.json` at project root so Claude Code discovers it automatically |
| MCP-02 | Read tools | Eight read tools implemented: `get_macro_regime(date?)`, `get_sector_rankings(date?)`, `get_screener_output(date?)`, `get_signals(ticker, date?)`, `get_financials(ticker, periods?)`, `get_prices(ticker, start, end, limit?)`, `get_active_recommendations()`, `get_pipeline_health()` |
| MCP-03 | Write tool | One write tool: `store_thesis(ticker, thesis_text, as_of_date?)`; handler computes signal hash server-side from current DB state; validates ticker exists; returns the hash stored |
| MCP-04 | Read-only DB connections | All read tools use a read-only SQLite connection; only `store_thesis` opens a write connection; WAL mode enabled to allow concurrent reads during pipeline writes |
| MCP-05 | Data freshness metadata | All read tools include a `computed_at` or `as_of_date` field in the response so Claude Code can surface data staleness to the user |
| MCP-06 | Screener output is materialized | `get_screener_output` reads from a `screener_runs` table written by the weekly pipeline — it does not re-run the screener live; `run_screener_now()` is a separate explicit tool for forced refresh |

---

## 3. Non-Functional Requirements

| ID | Category | Requirement |
|----|----------|-------------|
| NF-01 | Data integrity | All SQL written as Postgres-compatible standard SQL; no SQLite-specific syntax |
| NF-02 | Reliability | Each pipeline job logs start time, end time, success/failure, and row counts to a `job_log` table |
| NF-03 | Recoverability | Failed jobs are retryable without duplicating data; all inserts use upsert logic |
| NF-04 | Observability | Data gap alerts and job failures surfaced in the weekly digest under a "Pipeline Health" section |
| NF-05 | Security | API keys (FMP, FRED) stored as environment variables; never hardcoded; no Anthropic API key required — analysis uses Claude Code subscription |
| NF-06 | Extensibility | Modules are independently importable; adding a new signal does not require changes to existing signal modules |
| NF-07 | Performance | Full automated pipeline run (signals + screener + snapshot) completes in < 5 minutes on S&P 500 universe; MCP tool calls respond in < 3 seconds for all read tools; performance targets are universe-scoped and will be re-evaluated as universe expands |
| NF-08 | Data source resilience | Price ingestion follows a fallback chain: yfinance → FMP; if both fail for a ticker, log to `alerts` table and skip; do not halt the pipeline |
| NF-09 | Stale data detection | Any ticker missing price data for 2+ consecutive trading days is flagged in the `alerts` table and surfaced in the digest Pipeline Health section |
| NF-10 | Universe scalability | Security master schema and all pipeline jobs are designed to support up to ~10,000 instruments; no architectural changes required to expand from S&P 500 to full US equity + ETF universe |

---

## 4. Data Model (Summary)

| Table | Key columns | Update cadence |
|-------|-------------|----------------|
| `securities` | ticker, name, exchange, sector, industry, market_cap_band, security_type, active | Monthly |
| `security_universe_tags` | ticker, tag, added_date | Monthly |
| `prices` | ticker, date, open, high, low, close, adj_close, volume | Nightly |
| `financials` | ticker, period, report_date, revenue, gross_profit, ebitda, net_income, eps, fcf, debt, cash | Weekly (new filings) |
| `estimates` | ticker, period_type, eps_est, revenue_est | Weekly |
| `fred_data` | date, series_id, value | Weekly |
| `macro_signals` | date, spx_200ma, breadth_pct, vix, yield_curve, hy_spread, regime_score, regime | Weekly |
| `sector_ranks` | date, sector, rs_4w, rs_13w, rs_26w, composite_score, rank, rank_change | Weekly |
| `security_trend` | date, ticker, above_50ma, above_200ma, ma_alignment, rsi, macd_signal, rs_vs_sector | Daily |
| `screener_runs` | run_date, profile, shortlist_json, computed_at | Weekly (pipeline write) |
| `theses` | ticker, date, signal_hash, thesis_text | On demand (Claude Code) |
| `recommendations` | ticker, entry_date, entry_price, exit_date, exit_price, return_pct, spy_return_pct | On shortlist entry/exit |
| `earnings_calendar` | ticker, next_earnings_date, source, updated_date | Weekly |
| `alerts` | date, ticker, alert_type, message, delivered | On trigger |
| `job_log` | job_name, run_date, status, rows_processed, duration_ms, error_message | Per job run |

---

## 5. Out of Scope — v1

- Real-time or intraday data
- Trade execution or order management
- OTC / Pink Sheet securities (exchange-listed only)
- Portfolio risk systems (Barra, Axioma)
- Web UI or dashboard (Streamlit or otherwise)
- Alternative data (satellite, credit card, web traffic)
- Fixed income, commodities, or FX
- Multi-user access or authentication
- Russell 3000 / all-US universe population (schema supports it; data ingestion limited to S&P 500 in v1)
- News / sentiment signal (post-v1)
- Position sizing guidance (post-v1)

---

## 6. Open Items

*All previously open items resolved. No open items.*
