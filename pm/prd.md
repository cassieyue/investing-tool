# Product Requirements Document (PRD)

**Feature Name:** Security Master Foundation (Phase 1)
**Author:** Cassia (solo PM/builder, with AI assistance)
**Status:** Draft
**Created:** 2026-08-19
**Last Updated:** 2026-08-19
**Target Release:** Foundation phase — precedes all downstream applications

---

## 1. Problem Statement

The investment tool's original brief already called for a security master "designed for full US market (~10,000 instruments)," but v1 only ever populated the S&P 500. Today, the project's goal has expanded: instead of powering a single stock screener, the security master needs to be a general-purpose foundation for five planned applications — a screener, a personal 401k/portfolio tracker, AI thesis generation, a dashboard, and deep-dive valuation/recommendation tools. The current foundation can't support that: fundamentals only exist for 503 of 2,585 active equities (S&P 500 only), there's no fund/ETF tracking beyond 23 curated signal-input ETFs, the analyst-estimates table has zero rows, and the nightly automation that's supposed to keep everything fresh hasn't run in 6+ weeks (last successful run: 2026-07-06).

**Who is affected:** The builder (solo user) — every downstream application she wants to build will inherit whatever gaps exist in this foundation.
**How often:** Continuously — every future feature is blocked or degraded by foundation gaps (e.g., can't screen Russell 3000 names on fundamentals; can't track her parents' fund holdings at all).
**Impact if unsolved:** Each future application would need to patch around the same foundation gaps individually, or worse, silently produce wrong/incomplete results (as seen this session: malformed dual-class tickers, CVR/escrow ghost positions, and a stale-tag bug that silently kept dead tickers active).

---

## 2. Goals & Success Metrics

### Goals
- [ ] Security master covers the full US equity market, not just S&P 500, via a new named universe tag
- [ ] Fundamentals data extends across the full active universe, not just S&P 500
- [ ] ETFs and mutual funds are tracked as first-class securities, not just as curated signal inputs
- [ ] An analyst-estimates pipeline exists and is populated
- [ ] Fund metadata (ratings, expense ratio, AUM, fund family) is available for active ETFs/funds
- [ ] Nightly/weekly refresh jobs run automatically and reliably, without manual intervention

### Non-Goals (explicitly out of scope for this phase)
- Building any of the five downstream applications (screener enhancements, 401k tracker, AI thesis generation, dashboard, valuation deep-dives) — those are separate, later phases
- Real-time/intraday data, trade execution, OTC/Pink Sheet securities, fixed income/commodities/FX (unchanged from original brief's out-of-scope list)
- Multi-user access or a web UI
- Backtesting or signal computation changes — this phase is data foundation only

### Success Metrics
| Metric | Baseline | Target | Measurement Method |
|--------|----------|--------|--------------------|
| Active equities in security master | 2,585 (S&P/Russell only) | ~8,000–11,000 (full US market) | `SELECT COUNT(*) FROM securities WHERE active=1 AND security_type='equity'` |
| Tickers with fundamentals data | 503 (S&P 500 only) | Matches full active equity count | `SELECT COUNT(DISTINCT ticker) FROM financials` vs. active equity count |
| Estimates table rows | 0 | >0, refreshed on a defined cadence | `SELECT COUNT(*) FROM estimates` |
| ETFs/mutual funds tracked | 23 (curated signal inputs only) | Full US-listed ETF universe + user's specific fund holdings | `SELECT COUNT(*) FROM securities WHERE security_type IN ('etf','mutual_fund')` |
| Funds with metadata enrichment | 0 | All active ETFs/mutual funds | `SELECT COUNT(*) FROM securities WHERE security_type IN ('etf','mutual_fund') AND fund_category IS NOT NULL` |
| Days since last successful automated refresh | 44+ days (as of 2026-08-19) | 0–1 (runs nightly/weekly as scheduled, unattended) | `job_log` most recent `run_date` per job vs. today |

---

## 3. User Stories

> Single-user context — "user" below always refers to Cassia as builder/operator of the pipeline.

### Must Have (P0)
- **US-001:** As the builder, I want the security master to cover the full US equity market (not just S&P 500), so that future applications aren't blocked by artificially narrow ticker coverage.
  - **Acceptance Criteria:**
    - Given the security master refresh runs, when a new `all_us_equity` universe is added, then it upserts all NASDAQ/NYSE/AMEX-listed common equities (excluding warrants/rights/units/test issues) without disrupting existing `sp500`/`russell1000`/`russell3000` tags
    - Given a ticker is delisted from all sources, when refresh runs, then it's marked inactive (reusing the stale-tag-safe deactivation logic fixed this session)

- **US-002:** As the builder, I want reliable, unattended automation, so that the foundation doesn't silently go stale the way it did for the last 6+ weeks.
  - **Acceptance Criteria:**
    - Given the nightly/weekly jobs are scheduled, when a run fails partially, then `job_log` records it and an alert is written (reusing existing `alerts` table)
    - Given I check the system after a week of no manual intervention, when I query `job_log`, then there's a successful run logged for each expected cadence (daily prices, weekly financials)

- **US-003:** As the builder, I want fundamentals data for every active equity, not just S&P 500, so that any future screener or valuation tool can evaluate the full universe.
  - **Acceptance Criteria:**
    - Given `financial_ingestion.refresh()` runs against the full active equity list, when it completes, then `financials` has at least one row per active equity with a report_date within the last 2 quarters (allowing for genuine reporting lag)

### Should Have (P1)
- **US-004:** As the builder, I want ETFs and mutual funds tracked as first-class securities with real metadata (Morningstar rating, expense ratio, AUM, fund family), so that a future personal 401k/portfolio tracker has something to read from.
  - **Acceptance Criteria:**
    - Given an active ETF/mutual fund ticker, when fund enrichment runs, then `securities` has non-null `fund_category`, `expense_ratio`, and `aum` unless the source genuinely has no data (in which case it's visited/skipped, not retried every run)

- **US-005:** As the builder, I want an analyst-estimates pipeline populated for actively-covered equities, so that valuation/deep-dive tools have forward-looking data, not just historical fundamentals.
  - **Acceptance Criteria:**
    - Given the `estimates` table schema (already defined in `db/schema.sql`), when an estimates refresh job runs, then it's populated for at least the S&P 500 subset (full-universe estimates coverage may be gated by data source cost/rate limits — see Open Questions)

### Nice to Have (P2)
- **US-006:** As the builder, I want my parents' actual fund holdings (401k, brokerage — accounts I help manage on their behalf) trackable by ticker, so that a future portfolio tracker app has a real starting list rather than a generic universe.
  - **Acceptance Criteria:**
    - Given a user-maintained fund list (similar in spirit to `mjac-yue/investment-tool`'s `config/mutual_funds.txt`), when security master refresh runs, then those tickers are upserted with `security_type='mutual_fund'`

---

## 4. Functional Requirements

| ID | Requirement | Priority | Notes |
|----|-------------|----------|-------|
| FR-001 | System shall add a NASDAQ Trader-sourced (`nasdaqlisted.txt`/`otherlisted.txt`) full-market equity loader, tagged `all_us_equity` | P0 | Port pattern from `mjac-yue/investment-tool:ingestion/security_master.py:fetch_exchange_listed()`; apply `[WRUZ]$` suffix exclusion regex |
| FR-002 | System shall extend `financial_ingestion.refresh()` to run against the full active equity universe, not just `sp500` | P0 | Existing function already takes a ticker list argument per `jobs/nightly.py:66` |
| FR-003 | System shall schedule and verify nightly/weekly jobs actually execute unattended | P0 | Investigate why `nightly` job stopped running 2026-07-06 before building anything new on top of it — a scheduler, cron, or launchd job may be missing or broken |
| FR-004 | System shall add a broad ETF universe loader (all US-listed ETFs via the `ETF` flag in NASDAQ Trader files) | P1 | Same source as FR-001; distinguishes `security_type='etf'` |
| FR-005 | System shall add a fund/ETF metadata enrichment job (Morningstar rating, expense ratio, AUM, fund family, category) | P1 | Port pattern from `mjac-yue/investment-tool:ingestion/etf_info.py`; requires new `securities` columns |
| FR-006 | System shall build an estimates ingestion job populating the existing `estimates` table | P1 | Table schema already exists (`db/schema.sql:94-101`) but has zero rows — no ingestion code currently references it |
| FR-007 | System shall support a user-maintained mutual fund/personal-holdings list | P2 | Analogous to `mjac-yue/investment-tool`'s `config/mutual_funds.txt` pattern |

---

## 5. Non-Functional Requirements

- **Performance:** Full-market bulk price load (~8,000–11,000 tickers vs. today's 2,608) should complete within a single overnight window; batch failures (like the `CRDO`→`DGII` yfinance bug found this session) must not silently drop legitimate tickers — retry/fallback logic is required.
- **Data integrity:** Any new ingestion source must be checked for the same failure classes found this session — malformed tickers, non-tradable ghost positions (CVRs/escrows), and stale-tag deactivation bugs — before being trusted as a foundation for other apps.
- **Reliability:** Automation must be independently verifiable (via `job_log`) without requiring a manual check-in session like this one to notice a 6-week outage.
- **Compatibility:** All new tables/columns must remain SQLite-compatible per `db/schema.sql`'s existing convention (Postgres-compatible standard SQL, ISO 8601 text dates, INTEGER booleans).

---

## 6. UX / Design

Not applicable — this phase has no user-facing surface. It is a data-layer foundation only; downstream applications (out of scope here) will each define their own UX in later phases.

---

## 7. Technical Considerations

- **Schema changes required:** `securities` needs new columns to support fund enrichment (`fund_category`, `fund_family`, `ms_rating`, `expense_ratio`, `aum`, etc. — see `mjac-yue/investment-tool:db/schema.py` for a working reference shape) and possibly a `market_cap` numeric column (currently only `market_cap_band` exists).
- **New universe tag interacts with existing deactivation logic:** the stale-tag fix made this session (`refresh()` deleting a universe's tag immediately on removal) must be re-verified once a 4th+ universe (`all_us_equity`) is added — more universes tagging the same ticker increases the chance of subtle cross-universe staleness bugs.
- **Automation gap is a blocking dependency:** FR-003 (verify/fix scheduling) should likely be resolved *before* or *alongside* FR-001/FR-002, since a broader foundation that also silently stops refreshing doesn't actually solve the underlying problem — it just makes the staleness bigger.
- **Rate limits / API cost:** Decided 2026-08-19 — Yahoo Finance (yfinance) is the sole data source for this phase; FMP is not used (see ADR-12, `dev/arch-design.md` §11.5). This removes API-tier cost as a constraint, but yfinance's own unofficial rate-limit behavior (as seen with the `CRDO`→`DGII` batch failure this session) is now the primary risk for full-universe coverage of 8,000+ tickers.

---

## 8. Dependencies & Risks

| Risk | Likelihood | Impact | Mitigation |
|------|-----------|--------|------------|
| Full-market fundamentals/estimates ingestion hits yfinance's unofficial rate limits at ~8,000+ tickers (no FMP fallback — see ADR-12) | Medium | Medium | Reuse the per-ticker fallback pattern already fixed in `bulk_load()`; scope initial rollout to `sp500`/`russell1000` first, expand to `all_us_equity` once throughput is proven |
| yfinance `.info` calls (needed for fund enrichment) are unofficial and prone to batch failures like the one found this session | Medium | Medium | Reuse the per-ticker fallback pattern already fixed in `bulk_load()`; throttle requests as `mjac-yue`'s `etf_info.py` does |
| Automation was already silently broken for 6+ weeks without detection | Confirmed (already happened) | High | FR-003 must include a way to *notice* future outages (e.g., an alert if `job_log`'s most recent `nightly` run is older than 2 days), not just fix the immediate cause |
| Adding ~3-4x more tickers slows every downstream job that scans "all active securities" | High | Low-Medium | Ensure jobs scope to explicit universe tags (`get_active_tickers(universe=...)` already requires this) rather than defaulting to "all active" |

**Dependencies:**
- [x] ~~Decision on whether `FMP_API_KEY` will be obtained~~ — **Resolved 2026-08-19: no.** Yahoo Finance (yfinance) only, per ADR-12. The ~101-ticker `CRDO`→`DGII` batch-failure gap from this session will not self-heal via FMP; recovering it (if desired) now requires a yfinance-only retry strategy instead.
- [ ] Access to NASDAQ Trader files and iShares CSVs (both already proven reachable this session, no auth required)

---

## 9. Open Questions

| # | Question | Owner | Due Date | Resolution |
|---|----------|-------|----------|------------|
| 1 | Should full-universe fundamentals/estimates be P0, or is S&P 500 + Russell 1000 fundamentals coverage "good enough" for now? | Cassia | Before `/design` | **Resolved 2026-08-19:** No FMP — Yahoo Finance only (ADR-12). Constraint shifted from API cost to yfinance rate-limit risk; rollout still phased (sp500/russell1000 first) per updated Risks table above. |
| 2 | Is the user's actual specific 401k/brokerage fund list (US-006/FR-007) ready to hand over, or does it need to be compiled first? | Cassia | Before P2 work begins | **Resolved 2026-08-19:** imported directly from `mjac-yue/investment-tool:config/mutual_funds.txt` (private collaborator repo) into `config/mutual_funds.txt` here, unchanged. These are Cassia's **parents'** 401k/brokerage accounts (Jean and Martin), which she helps manage — not her own personal holdings. |
| 3 | What caused nightly automation to stop running on 2026-07-06 — was it ever actually scheduled (cron/launchd), or was it only ever run manually? | Cassia (investigate) | Before `/design` | **Resolved 2026-08-19:** it was never actually scheduled — `scheduler/` was an empty stub dir, `jobs/weekly.py`/`jobs/monthly.py` were never built, and `crontab -l` confirms nothing was ever installed. See `dev/arch-design.md` §11.1. Not a regression — Week 7 of the original plan was simply never finished. |
| 4 | Do downstream apps need this data refreshed daily, or does cadence vary (e.g., 401k tracker might only need weekly)? Affects FR-003 scheduling design. | Cassia | Before `/design` | **Resolved 2026-08-19:** current default cadence is fine — daily prices (`nightly`), weekly-gated financials (90-day staleness), monthly fund/estimates refresh, per `dev/arch-design.md` §11.4. No per-app cadence variation needed for Phase 1. |

---

## 10. Appendix

- Discovery summary from this session (2026-08-19): S&P-500-scoped fundamentals gap, 6-week automation outage, empty estimates table — all confirmed via direct DB queries, not assumptions
- Comparative reference: `mjac-yue/investment-tool` (private, accepted as collaborator this session) — source for the NASDAQ Trader full-market loader pattern (FR-001/FR-004) and fund metadata enrichment pattern (FR-005)
- Prior fixes this session (data quality, foundation to build on top of): dual-class ticker normalization, CVR/escrow ghost-position filtering, stale universe-tag deactivation bug, `bulk_load()` batch-retry via FMP fallback — all in `data/security_master.py` and `data/price_ingestion.py`, commit `a751f9e`

---

# PRD Addendum — Decision Support: Position Sizing & Risk/Return (2026-08-26)

**Feature Name:** Decision Support — Position Sizing & Statistical Risk/Return
**Author:** Cassia (solo PM/builder, with AI assistance)
**Status:** Draft
**Created:** 2026-08-26
**Last Updated:** 2026-08-26
**Target Release:** Buildable now, in parallel with M1 — does not block on or get blocked by Week 4 (`security_trend.py`) or Week 5 (screener)

---

## 1. Problem Statement

Once the screener/digest (planned, not yet built) surfaces a stock, there is currently no systematic way to turn "this looks good" into "buy $X of it, sized against what I already hold, with a clear read on how risky it is relative to its expected return." Cassia today falls back on manual, ad-hoc sizing and risk judgment for her own investing decisions — the same "slow, inconsistent, hard to scale" problem the original project brief was created to eliminate, just one step further down the pipeline than fundamentals/signals/screening.

An abandoned, never-committed module (`portfolio/position_sizing.py`, dated July, predating this project's active build phase) already attempts target-weight allocation sizing with stop-loss and rebalance-band flagging — direct evidence this need was felt independently before it was ever discussed as a roadmap item. The `portfolio_positions` schema table (`target_weight`, `shares`, `stop_loss_price`, etc.) has existed since an early phase, but the logic layer on top of it was never finished or wired to anything.

**Who is affected:** Cassia, for her own investing decisions. (Her parents' 401k/brokerage accounts are explicitly out of scope for this round — see Non-Goals; that remains a separate roadmap item.)
**How often:** Every time the screener/digest surfaces a candidate (weekly, once built) or whenever Cassia has fresh capital to deploy — not an edge case, but the necessary last step of the entire pipeline being built.
**Impact if unsolved:** The screener and AI-thesis work (once built) produce ideas but never close the loop into an actual, sized decision — the manual bottleneck this project exists to remove simply moves one step later in the pipeline.

---

## 2. Goals & Success Metrics

### Goals
- [ ] Given a candidate ticker, compute a statistical risk/return profile (volatility, max drawdown, beta, Sharpe/Sortino, correlation to existing holdings) from data already in `prices` — no new data source required
- [ ] Given fresh capital and a target weight/dollar amount, compute a recommended position size (shares + dollar amount)
- [ ] Given an existing open position, compute rebalance/trim/add recommendations when weight drift exceeds a configurable band, and flag stop-loss breaches
- [ ] Make this usable interactively (via a Claude Code session) before the digest exists, not gated on Week 5–7 landing first

### Non-Goals (explicitly out of scope for v1)
- **Parents' accounts** — this initiative covers Cassia's own investing decisions only. Her parents' 401k/brokerage accounts remain a separate, distinct roadmap item (`pm/roadmap.md`'s "Portfolio tracker for parents' 401k/brokerage accounts") and are not folded into this one.
- Fundamental risk analysis (valuation vs. peers, leverage, earnings quality) — statistical/price-based risk only for this round; fundamental risk is a future consideration once this ships
- Brokerage API integration, real-time account balance sync, or trade execution — unchanged from the original brief's non-goals; "capital available" is a manually-maintained figure, not a live balance
- Tax-lot tracking, wash-sale rules, or account-type-aware (401k vs. taxable) constraints — sizing math is identical across stocks/ETFs/mutual funds in v1 (share count × price)
- Automated position sizing that writes to `portfolio_positions` without an explicit action — this module computes and flags, mirroring `portfolio/position_sizing.py`'s own stated design principle ("does not place trades") and the same interactive-not-automated pattern already used for news classification (`data/news_ingestion.py`)
- Digest integration — depends on `reports/digest.py` existing (Week 7, not built); this ships as a standalone, interactively-queryable module first

### Success Metrics
| Metric | Baseline | Target | Measurement Method |
|--------|----------|--------|--------------------|
| Tickers with a computable risk/return profile | 0 (module doesn't exist) | Any active ticker with ≥60 trading days of price history | Direct function call against `prices` |
| Existing open positions with rebalance/stop-loss monitoring | 0 (module never wired to anything) | 100% of open `portfolio_positions` rows | `check_positions()` coverage vs. `portfolio_positions WHERE status='open'` |
| New external dependencies required | N/A | 0 | `numpy`/`scipy` already installed (verified 2026-08-26); no new package needed |

---

## 3. User Stories

> Single-user context — "user" below always refers to Cassia as builder/operator, sizing decisions for her own account only.

### Must Have (P0)
- **US-001:** As the builder, I want a statistical risk/return profile for any candidate ticker, so that I can judge whether its expected return justifies its risk before buying.
  - **Acceptance Criteria:**
    - Given a ticker with ≥60 trading days of price history, when I request its risk profile, then I get annualized volatility, max drawdown, beta vs. SPY, Sharpe ratio, and Sortino ratio
    - Given a ticker with <60 trading days of history (e.g., a recent IPO), when I request its risk profile, then the function returns a clear "insufficient history" result rather than an error or a misleading number

- **US-002:** As the builder, I want to know how a candidate ticker correlates with what I already hold, so that I don't unknowingly concentrate risk.
  - **Acceptance Criteria:**
    - Given my open positions, when I check a candidate ticker, then I get its price correlation against each open position, computed over the same trailing window as the risk profile

- **US-003:** As the builder, I want a recommended position size when I have fresh capital to deploy, so that "buy this" becomes "buy $X / N shares" without me doing the math by hand.
  - **Acceptance Criteria:**
    - Given a target weight (or dollar amount) and a manually-entered capital-available figure, when I request a sizing recommendation, then I get shares, dollar amount, and an initial stop-loss price
    - Given weights that don't sum to ~1.0 (±0.5%) across an allocation, when sizing runs, then it raises a clear error rather than silently under/over-allocating (reuses `portfolio/position_sizing.py`'s existing validation)

- **US-004:** As the builder, I want rebalance and stop-loss flags on my existing open positions, so that drift and downside risk don't go unnoticed between digests.
  - **Acceptance Criteria:**
    - Given open positions in `portfolio_positions`, when I run a check as of a given date, then positions whose current weight has drifted beyond their `rebalance_band_pct` are flagged trim/add, and positions whose price has fallen through `stop_loss_price` are flagged separately
    - Given this is checked, when results are returned, then no trade is placed and no `portfolio_positions` row is modified — flagging only

### Should Have (P1)
- **US-005:** As the builder, I want to query this interactively through a Claude Code session before the digest exists, so that this is useful immediately rather than blocked on Week 5–7.
  - **Acceptance Criteria:**
    - Given the module exists as a standalone Python module, when I ask a Claude Code session to check a ticker or my open positions, then it can call the module directly against the live database, the same way news classification is used today

### Nice to Have (P2)
- **US-006:** As the builder, I want this wired into the weekly digest once it exists, so that risk/sizing context appears automatically alongside every shortlisted name.
  - **Acceptance Criteria:**
    - Given `reports/digest.py` exists (Week 7), when the digest builds, then each shortlisted ticker's risk profile and a suggested size (given a configured default capital-available figure) appear in the digest output

---

## 4. Functional Requirements

| ID | Requirement | Priority | Notes |
|----|-------------|----------|-------|
| FR-001 | System shall compute annualized volatility, max drawdown, beta vs. SPY, Sharpe ratio, and Sortino ratio for a ticker from `prices` | P0 | New module; `numpy`/`scipy` already installed, no new dependency |
| FR-002 | System shall compute price correlation between a candidate ticker and each of Cassia's open positions | P0 | Same trailing window as FR-001; degrade gracefully on <60 days history |
| FR-003 | System shall compute a recommended position size (shares, dollar amount, initial stop-loss) given a target weight/amount and available capital | P0 | Reuse `portfolio/position_sizing.py`'s `build_allocation()` validation logic (weights sum to ~1.0) |
| FR-004 | System shall flag rebalance (trim/add) and stop-loss conditions for open `portfolio_positions` rows, without modifying any row | P0 | Reuse `portfolio/position_sizing.py`'s `check_positions()` — compute-and-flag only, matches its existing docstring intent |
| FR-005 | System shall expose all of the above as directly callable functions usable from an interactive Claude Code session, independent of the digest | P0 | Mirrors `data/news_ingestion.py`'s interactive-not-automated pattern |
| FR-006 | System shall support a manually-maintained "capital available" figure as a sizing input | P1 | No brokerage balance integration in v1 — manual entry only |
| FR-007 | System shall surface risk/sizing context for shortlisted names in the weekly digest | P2 | Blocked on `reports/digest.py` (Week 7) existing — not required for v1 usefulness |

---

## 5. Non-Functional Requirements

- **Performance:** Risk/return computation for a single ticker completes in <1s using existing `prices` data — no new API calls, no network dependency.
- **Data integrity:** Any metric requiring a minimum history window (≥60 trading days) must degrade to an explicit "insufficient history" result rather than a silently misleading number — same pattern already planned for `signals/security_trend.py`'s skip logic.
- **Reliability:** This module makes no automated writes — every function in scope for v1 is read/compute/flag only (`build_allocation()`'s writes to `portfolio_positions` are the one exception, and only happen on explicit call, never from a scheduled job).
- **Compatibility:** No new external dependencies (`numpy`/`scipy` confirmed already installed 2026-08-26); all DB access through `db/connection.py`, consistent with the rest of the codebase.

---

## 6. UX / Design

Not applicable in the traditional sense — no web UI (unchanged non-goal). The "interface" is a Python module called either interactively from a Claude Code session (P0, ships first) or from the future digest template (P2, ships later). No wireframes needed; `/design` can be skipped or reduced to defining the exact function signatures and output shapes if that level of detail is wanted before `/tech-plan`.

---

## 7. Technical Considerations

- **No dependency on Week 4 or Week 5:** the statistical risk/return and sizing computations only need `prices` (already populated, 10.5M rows) and `portfolio_positions` (already exists, currently empty) — they do not need `signals/security_trend.py` or the screener to exist first. This can be built now, in parallel with the rest of M1, rather than waiting in a queue behind it.
- **Reuse, don't rewrite:** `portfolio/position_sizing.py` (currently untracked, sitting outside git) already implements `build_allocation()`, `check_positions()`, and `close_position()` matching FR-003/FR-004 closely. The right move is to formally adopt it into the tracked codebase (add tests) rather than design it from scratch.
- **New module needed:** nothing in the current codebase computes volatility/max-drawdown/beta/Sharpe/Sortino/correlation — this is new code, though straightforward given `prices` already has adjusted close history.
- **Single account for now:** `portfolio_positions.allocation_name` already exists and could support multi-account scoping later without a schema change, but this round only needs a single allocation for Cassia's own account — no scoping design work needed until parents' accounts are actually taken up as their own initiative.
- **Digest integration is a later, separate step:** FR-007 depends on `reports/digest.py` (Week 7) existing. Recommend shipping FR-001–FR-005 now as a standalone module, usable interactively, and revisiting FR-006/FR-007 once the digest phase starts.

---

## 8. Dependencies & Risks

| Risk | Likelihood | Impact | Mitigation |
|------|-----------|--------|------------|
| Without brokerage integration, "capital available" and actual holdings can drift out of sync with reality if not manually updated | Medium | Medium | Known v1 limitation — revisit brokerage integration only if manual upkeep proves unsustainable in practice |
| Risk metrics computed from price history alone can mislead for thinly-traded or newly-listed tickers | Medium | Medium | Enforce the ≥60-trading-day minimum (FR-001/FR-002) and degrade explicitly rather than showing a number |
| `portfolio/position_sizing.py` was written in isolation (July, pre-dating this project's current conventions) and may not match current DB-access/testing patterns | Low | Low | Treat adoption as its own small task with tests, not a copy-paste; review against current `db/connection.py` usage conventions before merging |

**Dependencies:**
- [x] `portfolio_positions` schema table — already exists, no migration needed
- [x] `prices` table with sufficient history — already exists, 10.5M rows live

---

## 9. Open Questions

| # | Question | Owner | Due Date | Resolution |
|---|----------|-------|----------|------------|
| 1 | Does every screener shortlist name get auto-sized, or only ones flagged for consideration? | Cassia | Before `/tech-plan` | **Proposed 2026-08-26:** every shortlisted name gets a risk profile computed for display (cheap, read-only), but committing an actual sized position (writing to `portfolio_positions`) always requires an explicit call — never automatic, matching FR-004's compute-and-flag-only design. |
| 2 | Is there an existing "capital available" figure Cassia maintains, or does this need a new manual input? | Cassia | Before `/tech-plan` | **Proposed 2026-08-26:** new manually-maintained figure (FR-006) — no brokerage balance sync in v1 (non-goal). |
| 3 | Reuse the abandoned `position_sizing.py` logic, or redesign now that the destination (screener-integrated) is clearer? | Cassia | Before `/tech-plan` | **Proposed 2026-08-26:** reuse and extend (see Technical Considerations) — its core logic already matches FR-003/FR-004 as-is. |

---

## 10. Appendix

- Discovery summary (2026-08-26): problem hypothesis, existing signals (abandoned `portfolio/position_sizing.py`, pre-existing `portfolio_positions` schema, roadmap's undefined-scope "AI deep-dive valuation" item), and a competitive scan (Portfolio Visualizer and similar calculators provide the statistical risk metrics as a category, but analyze a manually-input portfolio disconnected from any systematic signal pipeline — this tool's differentiation is closing that loop, since it already owns both the signal generation and the price data most standalone calculators must import from the user)
- Note: `pm/roadmap.md`'s "Later" section separately lists "Portfolio tracker for parents' 401k/brokerage accounts" — that item is intentionally **not** folded into this initiative (see Non-Goals). It remains its own, distinct future initiative, unrelated in scope to this one for now.
