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

# PRD Addendum — Decision Support: Portfolio Recommendation via Modern Portfolio Theory (2026-08-26)

**Feature Name:** Decision Support — Questionnaire-Driven Portfolio Recommendation (Optimal Risky Portfolio + Position Sizing)
**Author:** Cassia (solo PM/builder, with AI assistance)
**Status:** Draft
**Created:** 2026-08-26
**Last Updated:** 2026-08-26 (v2 — expanded from single-stock risk/sizing to a full questionnaire-driven portfolio recommendation, per conversation with Cassia)
**Target Release:** Buildable now, in parallel with M1 — does not block on or get blocked by Week 4 (`security_trend.py`) or Week 5 (screener)

> **Revision note:** the first draft of this addendum (2026-08-26, superseded) scoped this to sizing/risk-profiling one candidate stock at a time. Cassia asked for something bigger: a questionnaire (capital, risk tolerance, horizon) that produces a full portfolio recommendation — which securities, what weights, what dollar amounts — grounded in Modern Portfolio Theory's two-fund separation theorem. This version replaces that scope. The statistical risk/return work from the first draft (volatility, max drawdown, beta, Sharpe, Sortino, correlation) is retained as a required building block, not discarded.

---

## 1. Problem Statement

Cassia has no systematic way to turn "I have $X to invest, I'm a [risk tolerance] investor with a [N]-year horizon" into an actual, specific portfolio recommendation — which securities, at what weights, for how many dollars/shares each. Today this is entirely manual judgment, the same "slow, inconsistent, hard to scale" problem the original project brief was created to eliminate, applied to portfolio construction rather than single-stock research.

Two pieces of existing evidence this need was already felt independently: an abandoned, never-committed module (`portfolio/position_sizing.py`, dated July) already implements target-weight allocation sizing with stop-loss/rebalance flagging, and Cassia's own memory notes reference a prior "FINA3301 Core Growth Portfolio" exercise — manually building sector allocations for a coursework portfolio. This feature formalizes and automates that same kind of exercise for real investing decisions, grounded in the actual finance theory (Markowitz mean-variance optimization, the two-fund separation theorem) rather than ad hoc judgment.

**Who is affected:** Cassia, for her own investing decisions. (Her parents' 401k/brokerage accounts are explicitly out of scope for this round — see Non-Goals; that remains a separate roadmap item.)
**How often:** Whenever Cassia has fresh capital to deploy and wants a full portfolio recommendation, not just a single-stock check — not an edge case, but the natural entry point for "what should I actually buy."
**Impact if unsolved:** Every future application built on top of the security master (screener, AI thesis, etc.) surfaces information and ideas, but nothing ever closes the loop into an actual, theoretically-grounded portfolio decision — the manual bottleneck this project exists to remove simply resurfaces at the point where it matters most.

---

## 2. Goals & Success Metrics

### Goals
- [ ] Given capital, a risk tolerance, and a time horizon (collected via a short interactive questionnaire), produce a full portfolio recommendation: specific securities, weights, and dollar amounts
- [ ] The recommendation implements the two-fund separation theorem: one "optimal risky portfolio" (the max-Sharpe tangency portfolio, computed once per candidate set/date — the same for every investor) combined with a risk-free allocation whose *split* varies by the investor's risk tolerance/horizon
- [ ] The optimal risky portfolio is computed using the *actual* current risk-free rate from Treasury data already ingested by this project (`data/fred_ingestion.py`), not a placeholder
- [ ] Given a candidate ticker (inside or outside the recommendation flow), compute a statistical risk/return profile (volatility, max drawdown, beta, Sharpe/Sortino, correlation to existing holdings) from data already in `prices`
- [ ] Turn the recommendation's weights into concrete position sizes (shares, dollar amounts, stop-losses) via the existing (adopted) `portfolio/position_sizing.py`, as a separate, explicit "commit this" step — never automatic
- [ ] Make all of this usable interactively (via a Claude Code session — the questionnaire itself is just the conversation) before the digest exists, not gated on Week 5–7 landing first

### Non-Goals (explicitly out of scope for v1)
- **Parents' accounts** — this initiative covers Cassia's own investing decisions only. Her parents' 401k/brokerage accounts remain a separate, distinct roadmap item (`pm/roadmap.md`'s "Portfolio tracker for parents' 401k/brokerage accounts") and are not folded into this one.
- **Actually purchasing/tracking the risk-free portion** — the risk-free rate is used as a *calculation input* (Sharpe ratio, tangency portfolio, capital-allocation-line split), but the risk-free capital itself is reported as "keep in cash / money market," not recommended as a specific bond/T-bill security to buy — fixed income remains out of scope per the original brief's non-goals.
- **Optimizing over the full security-master universe** — the optimizer's candidate set defaults to the 11 sector ETFs already tracked (`config.SECTOR_ETFS`), with an explicit override for a custom list. Optimizing over thousands of individual stocks is deferred until there's a smaller, deliberate candidate set to feed it (e.g. the screener's shortlist, once Week 5 ships) — doing it over the full universe now would produce fragile, noise-fitted allocations (see Dependencies & Risks).
- Fundamental risk analysis (valuation vs. peers, leverage, earnings quality) — statistical/price-based risk only for this round
- Brokerage API integration, real-time account balance sync, or trade execution — unchanged from the original brief's non-goals
- Tax-lot tracking, wash-sale rules, or account-type-aware (401k vs. taxable) constraints
- Additional questionnaire inputs beyond capital, risk tolerance, and horizon (e.g. sector exclusions, ESG screens) — v1 is exactly these three inputs; more can be added later if wanted
- Automated portfolio construction that writes to `portfolio_positions` without an explicit action — this computes and recommends; committing to `portfolio_positions` is always a separate, deliberate call
- Digest integration — depends on `reports/digest.py` existing (Week 7, not built); this ships as a standalone, interactively-queryable module first

### Success Metrics
| Metric | Baseline | Target | Measurement Method |
|--------|----------|--------|--------------------|
| End-to-end recommendation available | 0 (doesn't exist) | Given capital + risk tolerance + horizon, returns specific securities/weights/dollar amounts | Direct function call, no manual math |
| Risk-free rate used in Sharpe/optimizer calculations | Hardcoded 0% (first-draft placeholder) | Actual current short-term Treasury rate, refreshed nightly | `portfolio/risk_metrics.py`/`portfolio/optimizer.py` read `fred_ingestion.get_risk_free_rate()`, not a constant |
| Yield curve data freshness | Stale since one-time `setup.py` load (never refreshed — discovered while scoping this feature) | Refreshed nightly via `jobs/nightly.py` | `fred_data` most recent date vs. today |
| Tickers with a computable risk/return profile | 0 (module doesn't exist) | Any active ticker with ≥60 trading days of price history | Direct function call against `prices` |
| New external dependencies required | N/A | 0 | `numpy`/`scipy` already installed (verified 2026-08-26) — `scipy.optimize` covers the optimizer too |

---

## 3. User Stories

> Single-user context — "user" below always refers to Cassia as builder/operator, for her own account only. The "questionnaire" is literally an interactive Claude Code conversation asking these three questions, then calling the module with the answers — no separate UI is built.

### Must Have (P0)
- **US-001:** As the builder, I want to answer a short questionnaire (capital, risk tolerance, horizon) and get back a full portfolio recommendation, so that "I have $X to invest" becomes a specific, ready-to-review allocation instead of a blank page.
  - **Acceptance Criteria:**
    - Given capital, a risk tolerance (conservative/moderate/aggressive), and a horizon in years, when I request a recommendation, then I get the risky/risk-free split, the specific securities and weights in the risky portion, and a dollar amount per security
    - Given the optimizer can't find a valid solution (e.g. all candidates have insufficient price history), when this happens, then the full amount is reported as risk-free capital and the risky portion is empty — not an error

- **US-002:** As the builder, I want the recommended risky portfolio to be the actual mean-variance-optimal (max-Sharpe / tangency) portfolio, computed with the real current risk-free rate, so that the recommendation is grounded in theory I actually trust, not an arbitrary weighting.
  - **Acceptance Criteria:**
    - Given a candidate set of securities with sufficient price history, when the optimal risky portfolio is computed, then it maximizes Sharpe ratio subject to weights summing to 1 and long-only — with no default per-position cap, so the result reflects what the optimization actually favors ("let the math decide," per Cassia); an optional cap remains available for a caller who wants one
    - Given the risk-free rate is needed for this calculation, when it's fetched, then it comes from `fred_ingestion.py`'s actual Treasury short-rate data (as of the recommendation date), not a hardcoded placeholder

- **US-003:** As the builder, I want the risky/risk-free split to reflect my stated risk tolerance and horizon, so that a conservative, short-horizon profile doesn't get the same allocation as an aggressive, long-horizon one.
  - **Acceptance Criteria:**
    - Given the same optimal risky portfolio, when two different risk-tolerance/horizon inputs are given, then the risky-vs-risk-free split differs between them in the expected direction (more aggressive/longer horizon → higher risky fraction)

- **US-004:** As the builder, I want a statistical risk/return profile for any candidate ticker, so that I can judge whether its expected return justifies its risk before buying — whether or not it came from the recommendation flow.
  - **Acceptance Criteria:**
    - Given a ticker with ≥60 trading days of price history, when I request its risk profile, then I get annualized volatility, max drawdown, beta vs. SPY, Sharpe ratio, and Sortino ratio, using the real risk-free rate
    - Given a ticker with <60 trading days of history, when I request its risk profile, then the function returns `None` rather than a misleading number

- **US-005:** As the builder, I want to know how a candidate ticker correlates with what I already hold, so that I don't unknowingly concentrate risk.
  - **Acceptance Criteria:**
    - Given my open positions, when I check a candidate ticker, then I get its price correlation against each open position, computed over the same trailing window as the risk profile

- **US-006:** As the builder, I want to turn a recommendation (or a single sized position) into an actual tracked position only when I explicitly say so, so that computing a recommendation never silently commits me to it.
  - **Acceptance Criteria:**
    - Given a recommendation's weights and risky-capital amount, when I want to commit it, then I call `portfolio/position_sizing.py`'s existing `build_allocation()` as a separate, explicit step — the recommendation function itself never writes to `portfolio_positions`
    - Given open positions already exist, when I check them, then rebalance/stop-loss flags are computed without modifying any row (reuses `check_positions()`)

### Should Have (P1)
- **US-007:** As the builder, I want to override the default candidate set (11 sector ETFs) with my own list of tickers, so that I can optimize over a specific shortlist once I have one (e.g. from the future screener).
  - **Acceptance Criteria:**
    - Given an explicit list of candidate tickers, when I request a recommendation, then the optimizer uses that list instead of the sector-ETF default

- **US-008:** As the builder, I want to query all of this interactively through a Claude Code session before the digest exists, so that this is useful immediately rather than blocked on Week 5–7.
  - **Acceptance Criteria:**
    - Given the modules exist as standalone Python, when I ask a Claude Code session for a recommendation or a risk check, then it calls them directly against the live database, the same way news classification is used today

### Nice to Have (P2)
- **US-009:** As the builder, I want this wired into the weekly digest once it exists, so that a refreshed recommendation appears automatically.
  - **Acceptance Criteria:**
    - Given `reports/digest.py` exists (Week 7), when the digest builds, then it includes a recommendation snapshot for a configured default capital/risk-tolerance/horizon profile

---

## 4. Functional Requirements

| ID | Requirement | Priority | Notes |
|----|-------------|----------|-------|
| FR-001 | System shall compute annualized volatility, max drawdown, beta vs. SPY, Sharpe ratio, and Sortino ratio for a ticker from `prices`, using the actual risk-free rate | P0 | `portfolio/risk_metrics.py`; no new dependency |
| FR-002 | System shall compute price correlation between a candidate ticker and each of Cassia's open positions | P0 | Same trailing window as FR-001; degrade gracefully on <60 days history |
| FR-003 | System shall expose `get_risk_free_rate()` sourced from `fred_ingestion.py`'s existing short-rate series (Treasury), converted to a decimal | P0 | New function in `data/fred_ingestion.py`; no new data source |
| FR-004 | System shall wire `fred_ingestion.fetch_latest()` into `jobs/nightly.py` so the risk-free rate stays current | P0 | Discovered gap: currently only called once from `setup.py`; `fred_data` has been stale ever since |
| FR-005 | System shall compute the optimal risky portfolio (max-Sharpe / tangency portfolio) over a candidate set of securities, long-only, weights summing to 1, with no default per-position cap (an optional cap remains available to a caller) | P0 | `portfolio/optimizer.py`, via `scipy.optimize` — no new dependency |
| FR-006 | System shall default the optimizer's candidate set to a strategic asset-class lineup (`config.ASSET_CLASS_ETFS`: US Large/Mid/Small-Cap, International Developed, Emerging Markets, US Bonds, REITs), with an explicit override parameter for a custom list | P0/P1 | **Updated 2026-09-01 (see `dev/arch-design.md` ADR-42):** originally defaulted to the 11 sector ETFs (`config.SECTOR_ETFS`) — reversed because sector ETFs are for tactical sector-momentum ranking (`signals/sector_rotation.py`), not a diversified strategic allocation; a live run concentrated ~94% into 3 sectors. Default = P0, override = P1 (US-007) |
| FR-007 | System shall map risk tolerance + horizon to a risky/risk-free capital split via an explainable, rules-based lookup — not optimization | P0 | `portfolio/allocation_rules.py`; implements the two-fund separation theorem's investor-specific half |
| FR-008 | System shall combine the split (FR-007) and the optimal risky portfolio (FR-005) into a full recommendation: risky capital, risk-free capital, and a per-security dollar amount | P0 | `portfolio/recommend.py` — orchestrates FR-005/006/007, read-only |
| FR-009 | System shall compute a recommended position size (shares, dollar amount, stop-loss) and rebalance/stop-loss flags for open positions, without modifying any row unless explicitly committed | P0 | Reuse `portfolio/position_sizing.py`'s `build_allocation()`/`check_positions()` as-is (already exists, already tested) |
| FR-010 | System shall expose all of the above as directly callable functions usable from an interactive Claude Code session, independent of the digest | P0 | Mirrors `data/news_ingestion.py`'s interactive-not-automated pattern |
| FR-011 | System shall surface a recommendation snapshot in the weekly digest | P2 | Blocked on `reports/digest.py` (Week 7) existing |

---

## 5. Non-Functional Requirements

- **Performance:** A full recommendation (11-candidate optimization + risk profile) completes in a few seconds using existing `prices` data — no new API calls beyond the existing nightly yield-curve refresh.
- **Data integrity:** Any metric requiring a minimum history window (≥60 trading days) degrades to an explicit `None` rather than a misleading number. The optimizer requires at least 2 candidates with sufficient aligned history to run at all — otherwise it returns `None` and the recommendation falls back to 100% risk-free.
- **Reliability:** No automated writes to `portfolio_positions` from any function in this addendum — only `build_allocation()` writes, and only on an explicit, separate call (reused as-is from the existing module).
- **Compatibility:** No new external dependencies — `numpy`/`scipy` (including `scipy.optimize`) are already installed; all DB access through `db/connection.py`.

---

## 6. UX / Design

Not applicable in the traditional sense — no web UI (unchanged non-goal). The "questionnaire" is the interactive conversation itself (a Claude Code session asks the three questions, then calls `recommend_portfolio(capital, risk_tolerance, horizon_years)`); no separate intake UI or form is built. `/design` can be skipped.

---

## 7. Technical Considerations

- **No dependency on Week 4 or Week 5:** all of this only needs `prices`, `portfolio_positions`, and `fred_data`, all already live. Can be built now, in parallel with the rest of M1.
- **Reuse, don't rewrite:** `portfolio/position_sizing.py` (untracked) already implements sizing/rebalance/stop-loss exactly as needed (11/11 existing tests pass as-is, verified 2026-08-26) — adopt it unchanged.
- **Two-fund separation theorem, literally implemented:** the optimal risky portfolio (FR-005) is computed once, independent of investor risk tolerance — exactly one tangency portfolio per candidate set/date. Risk tolerance and horizon (FR-007) only ever change the *split* between that portfolio and the risk-free asset, never the risky portfolio's own composition. This is the actual textbook two-fund separation result, not an approximation of it.
- **A real risk-free rate requires fixing a live automation gap:** `fred_ingestion.py` is currently only invoked from `setup.py`'s one-time bulk load — `fred_data` has been stale since then. FR-004 (wiring `fetch_latest()` into `jobs/nightly.py`) is a hard prerequisite for "the actual risk-free rate" to mean anything ongoing, not a nice-to-have.
- **Candidate set choice matters for optimizer stability:** optimizing over many individual stocks with limited history produces noisy, fragile covariance estimates and can concentrate into positions that look "optimal" but are really overfitting noise. Defaulting to the 11 long-history, liquid sector ETFs (FR-006) is the guardrail against this for v1. A per-position weight cap was considered as a second guardrail but explicitly rejected by Cassia — "let the math decide" — so the optimizer's output is unconstrained beyond long-only/sums-to-1 by default; the `max_weight` parameter remains available for a caller who wants to apply one.

---

## 8. Dependencies & Risks

| Risk | Likelihood | Impact | Mitigation |
|------|-----------|--------|------------|
| `fred_data` (yield curve / risk-free rate source) has been silently stale since a one-time `setup.py` load — same class of automation gap found elsewhere in this project | Confirmed (already the case) | Medium | FR-004 wires `fetch_latest()` into `jobs/nightly.py`; treat as a required task, not optional polish |
| Optimizing over too many/noisy candidates produces fragile, concentrated allocations that look confident but are really fitting estimation noise | Medium (if candidate set is later widened carelessly) | Medium | Default candidate set stays small and deliberate (11 sector ETFs); explicit non-goal against optimizing the full universe until a real shortlist exists. No per-position cap by default (accepted tradeoff, see Non-Goals/ADR-29) — concentration risk is mitigated by keeping the candidate set small, not by capping individual weights |
| Risk metrics computed from price history alone can mislead for thinly-traded or newly-listed tickers | Medium | Medium | Enforce the ≥60-trading-day minimum and degrade explicitly to `None` |
| `portfolio/position_sizing.py` was written in isolation (July, pre-dating current conventions) | Low | Low | Adoption is its own small task with its own review, not a copy-paste |
| yfinance's `^IRX`/`^TNX` (or FRED's `DGS2`) as the short-rate proxy isn't a perfect textbook match for "risk-free rate" (a 3-month bill is the more standard Sharpe-ratio convention; the FRED path currently uses a 2-year note) | Low | Low | Accepted as a pragmatic v1 choice — reuses data already being fetched rather than adding a new FRED series; revisit only if the mismatch visibly skews results |

**Dependencies:**
- [x] `portfolio_positions` schema table — already exists, no migration needed
- [x] `prices` table with sufficient history — already exists, 10.5M rows live
- [x] `fred_data` table and short-rate series already fetched by `fred_ingestion.py` — needs wiring into a recurring job (FR-004), not new ingestion code

---

## 9. Open Questions

| # | Question | Owner | Due Date | Resolution |
|---|----------|-------|----------|------------|
| 1 | Does every screener shortlist name get its own risk profile automatically, or only ones flagged for consideration? | Cassia | Before `/tech-plan` | **Proposed 2026-08-26:** computing a risk profile is cheap/read-only, so it can run for any candidate on request; committing a sized position always requires an explicit call (US-006). |
| 2 | Reuse the abandoned `position_sizing.py` logic, or redesign now that the destination (recommendation-integrated) is clearer? | Cassia | Before `/tech-plan` | **Proposed 2026-08-26:** reuse and extend as-is — its interface (weights → shares/dollar amounts/stop-loss) already composes cleanly with the recommendation's output. |
| 3 | Is the 2-year-note-vs-3-month-bill mismatch in the FRED risk-free-rate path (see Dependencies & Risks) worth fixing now by adding a new FRED series (e.g. `DTB3`)? | Cassia | Before `/tech-plan` | **Proposed 2026-08-26:** no — most users don't set `FRED_API_KEY` (yfinance `^IRX`, a true 3-month bill, is the default path), so this only affects the optional FRED path. Revisit only if `FRED_API_KEY` is actually adopted. |

---

## 10. Appendix

- Discovery/definition conversation (2026-08-26): the original scope (single-stock risk/sizing) was expanded, through direct conversation with Cassia, into a full questionnaire-driven recommendation grounded in Modern Portfolio Theory — specifically the two-fund separation theorem (one optimal risky/tangency portfolio, an investor-specific risk-free split) and mean-variance optimization for the risky portfolio's composition.
- Competitive scan (retained from v1 discovery): Portfolio Visualizer and similar calculators provide comparable statistical risk metrics and even mean-variance optimization as a category, but operate on a manually-input portfolio, disconnected from any systematic signal/data pipeline. This tool's differentiation is that it already owns the price data and (eventually) the signal-generation pipeline that standalone calculators require the user to supply.
- Note: `pm/roadmap.md`'s "Later" section separately lists "Portfolio tracker for parents' 401k/brokerage accounts" — intentionally **not** folded into this initiative (see Non-Goals). It remains its own, distinct future initiative.

---

# PRD Addendum — Investor Profile v2: Multi-Dimensional Risk Assessment & Goals (2026-08-31)

**Feature Name:** Investor Profile v2 — Tolerance/Capacity Risk Scoring, Multi-Goal Tracking, Versioned History, Staleness Review
**Author:** Cassia (solo PM/builder, with AI assistance)
**Status:** Draft
**Created:** 2026-08-31
**Last Updated:** 2026-09-01 (multi-account scope reversal — see revision note below)
**Target Release:** Buildable now — extends the existing `portfolio/` module (Decision Support v1, 2026-08-26 addendum above), no dependency on unbuilt phases (digest, MCP, tracking)

> **Revision note (2026-08-31, initial):** v1's investor profile (this same PRD, addendum above) was deliberately minimal — three inputs (capital, a self-picked conservative/moderate/aggressive label, horizon in years), a single mutable row, no goals, no review mechanism. Cassia found this "too basic" after using it and asked for real complexity: a proper multi-question risk assessment, support for multiple goals with independent risk sizing, full history instead of overwrite-in-place, and a way to revisit/update as risk and goals change over time (aging, life events, market conditions). This addendum replaces v1's `investor_profile` table and `allocation_rules.recommend_split()` interface entirely — the one real saved profile in production (`capital=$10,000, moderate, 3yr`) migrates into the new model as part of the change, not left on an old code path. Designed through a structured brainstorming session (2026-08-31) that included two independent domain-expert reviews (investment-advisory suitability practice, and behavioral-finance/survey-methodology) of the proposed risk-assessment design before finalizing it — see Appendix for both reviews' key findings and how they changed this design.
>
> **Revision note (2026-09-01, scope reversal):** during this addendum's own review cycle, a third domain-expert review evaluated the design against a "financial advisor with a multi-client book" persona and found real gaps (no client isolation, no access control, no client-facing document generation). Cassia clarified in response that the tool's actual goal was never single-client-only — it's a single operator (Cassia) who manages multiple accounts, starting with her own and her parents', with no privacy/isolation concern between them since she is the sole person operating all of them. This reverses the v1 addendum's "parents' accounts out of scope" Non-Goal for this addendum going forward (the v1 addendum's original text is left unedited as a historical record of that earlier decision). See §1, §2, §4 (FR-011), and Appendix for what changed and — just as importantly — what did NOT change (no access control, no multi-tenancy, no client-facing reporting layer are added; those gaps the third review found remain correctly out of scope, because the persona they'd serve was never the actual one).

---

## 1. Problem Statement

v1's investor profile conflated three different things into one flat, unreviewed snapshot: a self-reported risk label with no psychometric grounding, a single horizon number standing in for however many actual financial goals Cassia has, and no way to see how any of it changed over time or to know when it was time to reconsider it. This is the same "manual, ad hoc, hard to scale" problem the original project brief targeted, now showing up one layer deeper: even with a working recommendation engine (optimizer + allocation rules), the *inputs* feeding it were too coarse to trust, and nothing prompted a revisit as circumstances change with age, income, market conditions, or new financial goals.

**Who is affected:** Cassia — for her own investing decisions, **and** for the other accounts she personally manages (starting with her parents'). **Scope reversal (2026-08-31, mid-review):** the v1 addendum's "parents' accounts are out of scope" Non-Goal is superseded here. Cassia is the sole operator across every account either way — there is no second real person ever interacting with this tool — so this is fundamentally different from the "financial advisor with a client book" scenario a domain-expert review raised during this addendum's own review cycle (see Appendix): no access control, no client isolation, and no delegated-access layer are needed, since privacy/isolation between the accounts she manages was explicitly ruled out as a concern. The one real design implication: each account's **capacity** score must reflect that account's actual holder's real financial situation (her parents' real income/dependents/debt, not Cassia's own) — see FR-011.
**How often:** Once per initial setup per account, then whenever risk/goals genuinely change (life events, approaching a goal, or a scheduled annual check-in) — not a one-time setup artifact.
**Impact if unsolved:** `recommend_portfolio()`'s output is only as trustworthy as its inputs. A self-picked risk label with no capacity check, and a goal with no funding-adequacy check, can silently produce a recommendation that's wrong for the actual person and situation — and nothing would ever prompt a second look. Left single-account, this also means every future accounts Cassia manages would need this redesigned again from scratch rather than just adding a new named profile.

---

## 2. Goals & Success Metrics

### Goals
- [ ] Replace the single self-reported risk label with a two-dimensional assessment — psychological risk **tolerance** and financial risk **capacity** — combined via "the more conservative wins," matching standard advisory practice (not invented for this project; see Appendix)
- [ ] Support multiple named goals per profile (e.g. retirement, house down payment), each with its own target amount, target date, and allocated capital — replacing the single flat `horizon_years`
- [ ] Retain full version history for the risk score and for each goal — updates create new versions, never overwrite
- [ ] Detect and surface when a goal's funding is inadequate for the risk the profile actually supports (the "required risk" reconciliation), rather than silently picking a number
- [ ] Prompt a review — not force one — when a profile is stale by calendar time, a goal is approaching its target date, or the market has moved sharply since the last scoring
- [ ] Keep this interactive-only, matching the existing Decision Support design philosophy — no automated trading, no automated profile changes
- [ ] Support multiple independently-managed accounts under one operator (Cassia's own, her parents', any future account she manages) — each account gets its own profile/goals, scored against that account's actual holder, with a single rollup view across all of them for staleness/review purposes

### Non-Goals (explicitly out of scope for this addendum)
- **Monte Carlo / probabilistic goal-success simulation** — the required-risk reconciliation (Goal 4 above) is deterministic (a single implied-required-return calculation), not a simulated distribution of outcomes. Explicitly deferred as its own follow-on decision (see Open Questions) once this data model (goals with real target amounts/dates) exists and has been used — not because it isn't valuable, but because it introduces its own real design questions (return/volatility sampling model, path count, correlated goals sharing one capital pool) that deserve their own brainstorming round, not a bolt-on here.
- **Formal regulatory/suitability compliance** — this is a self-directed retail investor's own tool, not a registered advisor's client-management system. The design borrows from professional suitability practice (FINRA Rule 2111 factors, CFP practice standards) because it produces a better instrument, not because compliance is a goal.
- **Full psychometric validation** — the tolerance survey borrows structure from validated instruments (Grable & Lytton's item style, in particular) but is not itself independently validated, normed, or peer-reviewed. Treated as directionally useful, not clinically precise (this is explicitly why scores are reported in qualitative bands with a deadband, not as a bare precise number — see §7).
- **Per-goal risk tolerance re-surveying** — tolerance stays a person-level trait shared across all goals (re-asking psychological questions per goal would add noise, not signal, per the behavioral-finance review). Only capacity effectively varies per goal, via the near-term hard ceiling (§7).
- **Goal-change history UI/diffing** — goals are versioned at the data layer (full history retained), but no tooling is built to visualize or diff that history; it's queryable, not presented.
- **Access control / multi-tenancy between managed accounts** — a domain-expert review conducted during this addendum's own review cycle (see Appendix) evaluated this design against a "financial advisor with a multi-client book" persona and correctly flagged the total absence of client isolation, staff-access audit logging, and delegated access as fundamental gaps *for that persona*. That persona doesn't apply here: Cassia is the sole operator of every account this tool manages (her own and her parents'), so there is no second real person whose data needs protecting from another — access control is deliberately not built, not an oversight. This would need to change if a genuinely different person ever operated an account independently.
- **Client-facing document generation (IPS, proposal, signed disclosures)** — same review, same reasoning: this exists to inform Cassia's own decisions, not to be handed to and signed by an independent client. No output beyond what's already specified (scores, recommendations, alerts) is in scope.

### Success Metrics
| Metric | Baseline | Target | Measurement Method |
|--------|----------|--------|--------------------|
| Risk dimensions assessed | 1 (self-picked label) | 2, independently scored and combined | `investor_profile_versions.tolerance_score` / `.capacity_score` both populated |
| Goals supported per profile | 1 (implicit, via `horizon_years`) | Unlimited, independently sized | `investor_goals_versions` rows per `profile_name` |
| Profile/goal history retained | 0 (overwrite-in-place) | 100% — every change versioned | No `UPDATE`/`DELETE` on `investor_profile_versions` or `investor_goal_versions`, ever — insert-only |
| Underfunded goals detected | 0 (no mechanism existed) | 100% of active goals checked on every recommendation request | `goal_funding_checks` row exists for every `(profile_version, goal_version)` pair recommended against |
| Staleness triggers | 0 | 3 independent triggers live (calendar, goal-proximity, market-shock) | `alerts` table rows with the 3 new alert types, written by the extended `health_check.py` |

---

## 3. User Stories

> Single-*operator* context — "user" always refers to Cassia, who may be answering questions about her own account or about an account she manages on someone else's behalf (e.g. her parents'). Every story below applies per-account; nothing here implies a second real person ever interacts with the tool directly.

### Must Have (P0)
- **US-001:** As the builder, I want my risk profile built from two independent, honest assessments (what I can psychologically tolerate, what I can financially afford to risk) instead of picking a label for myself, so the recommendation isn't skewed by self-selection bias.
  - **Acceptance Criteria:**
    - Given I answer the tolerance survey (4 scored items + informational-only experience/objective questions) and the capacity survey (4 deterministic-band items), when a version is saved, then `tolerance_score`, `capacity_score`, `effective_risk_score`, and `bound_by` (which one capped the result) are all recorded and visible to me — never just a single opaque number
    - Given my two consistency-check items (Q3/Q4) diverge by more than one category, when the version is scored, then the divergence is flagged in the stored record rather than silently averaged away

- **US-002:** As the builder, I want to track multiple financial goals independently, each with its own target amount, date, and allocated capital, so "retirement" and "a house down payment" don't get flattened into one number.
  - **Acceptance Criteria:**
    - Given I add a goal with a name, target amount, target date, and capital allocated, when I request a recommendation for that goal, then `horizon_years` is derived from `target_date` at request time, never manually re-entered or allowed to go stale
    - Given a goal's target date is under 3 years away, when a recommendation is computed for it, then the risky-asset allocation is capped at ~20-30% regardless of the profile's overall risk score

- **US-003:** As the builder, I want to see whether a goal is actually funded adequately for the risk my profile supports, so I find out about a shortfall from the tool, not from missing the goal later.
  - **Acceptance Criteria:**
    - Given a goal's target amount, date, and allocated capital, when a recommendation is requested, then the implied required annual return is computed and compared against what the effective risk score supports, and a clear warning is surfaced (not silently resolved) if the goal is underfunded
    - Given this check runs, when its result is computed, then a `goal_funding_checks` row is written referencing the exact profile version and goal version it was computed against, plus the market-data date used

- **US-004:** As the builder, I want every profile and goal change retained as history, not overwritten, so I can see how my risk score and goals evolved instead of only ever seeing the current state.
  - **Acceptance Criteria:**
    - Given I re-take the risk questionnaire, when it's saved, then a new `investor_profile_versions` row is inserted — the prior version's row is never modified or deleted
    - Given I edit a goal (amount, date, capital, or status), when it's saved, then a new `investor_goal_versions` row is inserted the same way

- **US-005:** As the builder, I want a new risk score to be dampened against my prior score rather than fully replacing it, so a single re-take taken right after a market crash or rally doesn't fully swing my allocation on documented, temporary state-dependent noise.
  - **Acceptance Criteria:**
    - Given a prior version exists for a profile name, when a new version is scored, then `effective_risk_score = 0.6 * raw_effective + 0.4 * prior_effective_risk_score` (first-ever version uses the raw score unmodified)
    - Given a version is saved, when it's stored, then a market-context snapshot (e.g. SPY trailing-90-day return) is recorded alongside it, so a later review of history can judge whether a given score might have been state-contaminated

- **US-008 (added 2026-09-01):** As the builder, I want to manage multiple accounts (my own, my parents') under completely independent profiles and goals, scored against each account's real holder, so my parents' retired/fixed-income capacity never gets conflated with my own.
  - **Acceptance Criteria:**
    - Given I save a profile version under a given account name (e.g. `parents-jean`), when the capacity survey is answered, then the answers reflect that account's actual holder's real financial situation, not Cassia's own
    - Given multiple accounts exist, when the staleness check (US-006) runs, then it evaluates every account independently and can report a single rollup across all of them (e.g. "2 of 3 accounts are due for review")
    - Given multiple accounts exist, when I request a recommendation for one, then nothing about another account's data is read, referenced, or required — account-scoping is complete via `profile_name`/`goal_name` alone, with no access-control layer needed since there is only ever one real operator

### Should Have (P1)
- **US-006:** As the builder, I want to be prompted to review my profile when it's stale, a goal is approaching, or the market has moved sharply, so revisiting risk/goals isn't something I have to remember to do unprompted.
  - **Acceptance Criteria:**
    - Given a profile's latest version is more than 12 months old, when the extended `health_check.py` job runs, then a `profile_review_due` alert is written
    - Given any active goal's `target_date` is within 12-24 months, when the same check runs, then a `goal_approaching` alert is written
    - Given SPY's trailing-90-day return has moved more than ±15% since a profile's last `market_context` snapshot, when the same check runs, then a `market_shock_review_suggested` alert is written
    - Given any of these fire, when they do, then no profile or goal data is changed automatically — these are prompts, never automatic edits (matches existing "no automated trading/sizing" design philosophy)

### Nice to Have (P2)
- **US-007:** As the builder, I want the risk score reported to me in a qualitative band, not a bare precise number, so I don't over-trust a level of precision a ~10-item survey can't actually support.
  - **Acceptance Criteria:**
    - Given an `effective_risk_score`, when it's displayed, then it's shown alongside a qualitative label (e.g. "Moderately Aggressive (63)"), and the value used to drive the allocation curve is rounded to the nearest 5 (a deadband, so single-item noise doesn't move real dollars)

---

## 4. Functional Requirements

| ID | Requirement | Priority | Notes |
|----|-------------|----------|-------|
| FR-001 | System shall score risk tolerance (0-100) from 4 frozen-wording survey items (recalled-behavior/forced-choice, Grable-Lytton-style outcome trade-off, short-term-loss comfort, and its consistency-check pair) | P0 | New `portfolio/risk_questionnaire.py`; investing experience and investment objective are captured but NOT included in this score (informational only — folding self-reported experience into a risk score rewards overconfidence, not genuine tolerance) |
| FR-002 | System shall score risk capacity (0-100) from 4 deterministic threshold-banded factors (income stability, emergency-fund months, dependents, debt-to-income) | P0 | Deterministic bands, not Likert-style self-report — these are objective facts, not attitudes |
| FR-003 | System shall combine tolerance and capacity via `min()`, record which one bound the result, and smooth the result against the prior version (60% new / 40% prior) before storing `effective_risk_score` | P0 | First-ever version for a profile name uses the raw (unsmoothed) score |
| FR-004 | System shall persist every profile scoring as a new row in `investor_profile_versions`, never overwriting a prior version | P0 | Replaces v1's single-row `investor_profile` table entirely |
| FR-005 | System shall support multiple named goals per profile, each independently versioned in `investor_goal_versions` on any edit (amount, date, capital, or status) | P0 | Replaces v1's flat `horizon_years`; `horizon_years` is now always derived from `target_date`, never stored |
| FR-006 | System shall compute a required-risk reconciliation per goal (implied required return vs. what the effective risk score supports) and persist the result in `goal_funding_checks`, referencing the exact profile version and goal version used | P0 | Deterministic calculation (compound-growth solve), not a simulation — see Non-Goals |
| FR-007 | System shall replace the 3-bucket `recommend_split()` lookup with a continuous function of the (rounded, deadbanded) effective risk score and the goal's derived horizon, including a hard ceiling (~20-30% max equity) for goals under 3 years | P0 | `portfolio/allocation_rules.py` — piecewise-linear horizon adjustment through the same anchor points the old buckets used (0y/3y/7y/15y+), avoiding cliff effects |
| FR-008 | System shall extend `jobs/health_check.py` with three staleness checks (12-month calendar, goal-proximity within 12-24 months, market-shock >±15% trailing-90d SPY move) writing to the existing `alerts` table, run across every account (`profile_name`) independently | P1 | New alert types only — reuses the existing table, no schema change to `alerts`. Updated 2026-09-01: loops over all distinct `profile_name`s, not just `"default"`, per FR-011 |
| FR-009 | System shall report the effective risk score to the user in a qualitative band alongside the raw number | P2 | Presentation-layer concern in whatever interactively displays it (Claude Code conversation) |
| FR-010 | System shall migrate the one existing production profile (`default`: capital=$10,000, moderate, 3yr) into the new model as part of this change | P0 | One-time migration, not an ongoing compatibility shim — old `investor_profile` table dropped, not kept alongside |
| FR-011 | System shall support multiple independently-scored accounts under `profile_name` (Cassia's own, her parents', any future managed account), with capacity assessed against each account's real holder and no access-control/isolation layer between them | P0 | Added 2026-09-01 — reverses the v1 addendum's "parents' accounts out of scope" Non-Goal; `profile_name`/`goal_name` already provide full account-scoping since every table is keyed by them (ADR-36) — no schema change needed, just a convention (real account names, not just `"default"`) and a staleness-check rollup across all accounts (extends FR-008) |

---

## 5. Non-Functional Requirements

- **Data integrity:** Both `investor_profile_versions` and `investor_goal_versions` are insert-only — no `UPDATE` or `DELETE` statements against either table anywhere in the codebase, enforced by convention (matches this codebase's existing `sector_ranks` date-keyed history pattern) since SQLite has no first-class immutability enforcement to lean on.
- **Performance:** All scoring/reconciliation computation is local arithmetic over already-fetched data (no new external API calls beyond what `optimizer.py` already does for expected-return estimates) — sub-second, matching every other Decision Support computation.
- **Compatibility:** No new external dependencies — this is arithmetic, SQL, and string templates, all within what `numpy`/`scipy` (already installed) and the standard library provide.
- **Reliability:** Consistent with this project's degrade-gracefully discipline — if `capacity_score` or `tolerance_score` can't be computed (missing answers), `save_profile_version()` raises a clear `ValueError` before any write, matching v1's existing validation pattern in `investor_profile.py`.

---

## 6. UX / Design

Unchanged from v1: no web UI. The questionnaire is a Claude Code conversation using **frozen, verbatim question wording** stored in `portfolio/risk_questionnaire.py` — this is a new constraint v1 didn't need, added specifically because the behavioral-finance review found that letting the assistant paraphrase question wording differently across sessions breaks longitudinal comparability (a score from month 1 and month 12 wouldn't be measuring the same thing). `/design` remains skippable; the "design" is the frozen question bank itself, written out verbatim in §10's Appendix.

---

## 7. Technical Considerations

- **Replaces, does not extend, v1's `investor_profile.py`/`allocation_rules.py` interfaces** — `save_profile()`/`get_profile()` and the 3-bucket `recommend_split(risk_tolerance: str, horizon_years: int)` signature are both replaced, not kept alongside. `recommend.recommend_portfolio()` changes to work per-goal (`profile_name` + `goal_name`) rather than taking raw `capital`/`risk_tolerance`/`horizon_years` arguments directly.
- **Three new tables, one consistent append-only pattern:** `investor_profile_versions`, `investor_goal_versions`, `goal_funding_checks` — the last one is written on three trigger points (new profile version, new goal version, or an explicit on-demand check), not on every `recommend_portfolio()` call, to avoid write-volume noise disconnected from actual decision points.
- **Allocation curve math is fully specified** (base curve, piecewise-linear horizon adjustment anchored at the old bucket boundaries, near-term hard ceiling, global clamp) — see §10's Appendix for the exact formulas and a worked example against the real production profile.
- **Question wording is fully specified**, not a placeholder — see Appendix reference. All 4 scored tolerance items, the recalled-behavior/forced-choice fallback, and all 4 capacity bands are written out verbatim in the design transcript and should be copied into `risk_questionnaire.py` as constants, not re-derived or paraphrased during implementation.
- **Migration is a one-time script/step**, not an ongoing dual-write — the single existing `default` profile row gets converted into an `investor_profile_versions` row (capacity/tolerance sub-scores will need to be back-filled with a reasonable one-time default or re-collected directly, since v1 never asked the underlying sub-questions) plus a default goal row derived from its `horizon_years`.
- **Multi-account is a naming convention, not a new mechanism (added 2026-09-01, FR-011):** every new table (`investor_profile_versions`, `investor_goal_versions`, `goal_funding_checks`) is already keyed by `profile_name`/`goal_name` (ADR-36) — supporting Cassia's parents' accounts alongside her own means using real account identifiers (e.g. `parents-jean`, `parents-martin`) instead of only ever `"default"`, not a schema or architecture change. The one genuine implementation detail: `save_profile_version()`'s capacity questions must be answered about the actual account holder each time — the function itself has no way to enforce this (it just persists whatever answers it's given), so this is a usage discipline, not a code constraint. No access-control code is added anywhere — every account remains equally readable/writable by the same single operator, by design.

---

## 8. Dependencies & Risks

| Risk | Likelihood | Impact | Mitigation |
|------|-----------|--------|------------|
| A ~10-item from-scratch survey isn't independently validated/normed the way Grable-Lytton or FinaMetrica are | High (structural, not fixable in v1) | Medium | Explicitly treated as directional, not precise — qualitative-band reporting (FR-009), a deadband before the score reaches the allocation curve (FR-007), and smoothing against prior versions (FR-003) all exist specifically to avoid over-trusting single-point precision |
| Self-reported risk tolerance is documented in the literature to shift with recent market conditions, independent of any real change in the person | High (documented, not a design flaw) | Medium | Smoothing (FR-003) plus stored market-context snapshots (FR-004) mitigate without requiring a full re-architecture; explicitly not "solved," just dampened |
| Migrating the one real production profile loses information v1 never collected (sub-scores didn't exist) | Certain | Low | One-time migration explicitly re-derives a reasonable default rather than fabricating false precision; Cassia can re-take the full questionnaire immediately after migration to get real sub-scores whenever convenient |
| Required-risk reconciliation (FR-006) is deterministic, not probabilistic — can understate genuine uncertainty in whether a goal is actually achievable | Medium | Medium | Explicitly flagged as a known limitation and the reason Monte Carlo simulation is called out as a deferred follow-on decision (see Open Questions), not silently accepted as sufficient |

**Dependencies:**
- [x] `portfolio/risk_metrics.py`, `portfolio/optimizer.py`, `portfolio/allocation_rules.py` — already exist, `allocation_rules.py`'s interface changes but the module isn't new
- [x] `jobs/health_check.py` — already exists and already has the `_EXPECTED_CADENCE`-style pattern this extends
- [x] `alerts` table — already exists, no schema change needed, just new `alert_type` values
- [ ] Schema migration for the three new tables + drop of the old `investor_profile` table — needed before any implementation

---

## 9. Open Questions

| # | Question | Owner | Due Date | Resolution |
|---|----------|-------|----------|------------|
| 1 | Should Monte Carlo simulation replace the deterministic required-risk reconciliation (FR-006)? | Cassia | Follow-on, after this ships | **Decided 2026-08-31: deferred as its own follow-on decision.** The goals data model (target_amount/target_date/capital_allocated) this addendum builds is exactly what a future Monte Carlo layer needs, so deferring sequences the work correctly rather than creating rework — but it means the reconciliation stays a single-point estimate, not a probability-of-success figure, until that follow-on is separately scoped. |
| 2 | Should goal-change history get its own visualization/diffing tooling? | Cassia | Not scheduled | **Proposed 2026-08-31:** no — history is retained at the data layer (queryable) but not surfaced through any dedicated tooling; revisit only if reviewing raw version rows by hand becomes a real friction point. |
| 3 | Should tolerance be re-surveyed per goal instead of staying person-level? | Cassia | Resolved during brainstorming | **Decided 2026-08-31: no** — per the behavioral-finance review, tolerance is a stable-ish person-level trait; re-surveying per goal would add noise, not signal. Capacity effectively varies per goal already via the near-term hard ceiling (FR-007). |

---

## 10. Appendix

- **Design process (2026-08-31):** this addendum was produced through a structured brainstorming session (superpowers:brainstorming skill, architectural path) that included two independent domain-expert reviews of the proposed risk-assessment design before finalizing it:
  - **Suitability/professional-practice review** (evaluated against FINRA Rule 2111 factors, CFP Board practice standards, Chhabra's goals-based Wealth Allocation Framework): affirmed the tolerance/capacity split and `min()` combining rule as sound and matching established practice (the core insight behind FinaMetrica's methodology); identified a missing "required risk/need" third leg (→ FR-006), flagged that capacity should be partially goal-specific rather than purely person-level (→ FR-007's near-term hard ceiling), and recommended surfacing both sub-scores rather than silently applying `min()` (→ US-001).
  - **Behavioral-finance/survey-methodology review** (evaluated against Grable & Lytton's risk-tolerance scale, FinaMetrica's methodology, and documented findings on affective forecasting/hypothetical bias): found the originally-proposed "market fell 20%, what would you do?" hypothetical question is a well-documented unreliable question style (people can't accurately predict their own reaction to a hypothetical loss while calm) — replaced with a recalled-actual-behavior question falling back to a forced-choice trade-off (→ FR-001); flagged that summing ad hoc Likert items into a 0-100 score risks false precision once it drives a continuous allocation curve (→ FR-007's deadband, FR-009's qualitative-band reporting); found self-reported risk tolerance is documented (Yao/Sharpe/Wang 2011, Bucciol & Miniaci 2011) to shift with recent market conditions independent of real psychological change (→ FR-003's smoothing, FR-004's market-context snapshots); and flagged that investing-experience self-report correlates with overconfidence (Barber & Odean), not genuinely higher tolerance, so it shouldn't be scored into the tolerance sum (→ FR-001's informational-only treatment).
- **Third domain-expert review (2026-09-01) — advisor-workflow persona, and the scope reversal it triggered:** during the spec-review gate (before implementation), a third review evaluated the design against a "financial advisor with a multi-client book" persona. It correctly found fundamental gaps *for that persona*: no client isolation/access control (accounts are just strings in one shared table with no auth), no client-facing document generation (IPS, proposals, signed disclosures), no audit-of-staff-access log, and an interaction model (a live Claude Code conversation) that assumes one synchronous session rather than an asynchronous multi-client intake process. It also affirmed that the underlying scoring/reconciliation/versioning logic (ADR-35, 36, 38, 39, 40) was sound and would transfer to a real advisory practice as the "business logic layer," even though the surrounding system would need a full multi-tenant rebuild. Cassia's response resolved the apparent gap by clarifying the tool's actual target was never "advisor with independent clients" — it's "one operator (Cassia) managing multiple accounts under her own control" (her own, her parents'), a materially easier scope: no second real person ever interacts with the tool, so access control, client isolation, and client-facing reporting all remain correctly out of scope (see the updated Non-Goals in §2), while multi-account support itself (FR-011) was added as real, in-scope work, since `profile_name`/`goal_name` already provide full account-scoping with no schema change needed.
- **Frozen question bank — copy verbatim into `portfolio/risk_questionnaire.py`, do not re-derive or paraphrase (per ADR-37):**

  **Tolerance (4 scored items, normalized average → 0-100):**
  - **Q1 (recalled behavior, forced-choice fallback):** "Think back to a real market downturn you experienced as an investor — for example the COVID crash in March 2020 or the 2022 decline. What did you actually do with your investments at the time?" A) Sold some or all to limit further loss (1pt) B) Held steady, changed nothing (3pt) C) Invested more while prices were down (5pt) D) I wasn't investing yet → routes to fallback: *"If you had to choose: (A) a smaller, steady return you can count on, or (B) willing to risk down years for a chance at meaningfully higher long-run returns?"* (1/3/5pt)
  - **Q2 (Grable-Lytton-style outcome-range trade-off):** "Imagine $20,000 to invest for 10 years. Which best/worst-case range would you choose?" A) +$1,000 best / $0 worst (1pt) B) +$4,000 best / -$1,000 worst (2pt) C) +$13,000 best / -$4,000 worst (4pt) D) +$24,000 best / -$12,000 worst (5pt)
  - **Q3:** "How comfortable are you seeing your portfolio lose value for a year or more, if you believe it will likely recover?" A) Very uncomfortable, I'd move to safety (1pt) B) Somewhat uncomfortable, but I'd stay the course (3pt) C) Comfortable, I understand this is part of long-term investing (5pt)
  - **Q4 (consistency check — same construct as Q3, reworded, no reference to it):** "If your portfolio were down 15% a year from now, but you had many years until you needed the money, how would you feel about continuing to hold it?" A) Very anxious, likely want out (1pt) B) A bit uneasy, but likely stay in (3pt) C) Fine with it (5pt). *If Q3 and Q4 differ by more than one category, store a divergence flag; don't silently average.*
  - **Informational only, not scored:** investing experience level (novice / some / experienced); investment objective (growth / income / preservation).

  **Capacity (4 items, deterministic bands, averaged → 0-100):**
  - Income stability: stable salaried=100 / variable-but-predictable=60 / unpredictable=20
  - Emergency fund: 6+ months=100 / 3-6=70 / 1-3=40 / <1=10
  - Dependents: 0=100 / 1-2=70 / 3+=40
  - Debt-to-income (excl. mortgage): <15%=100 / 15-35%=70 / 35-50%=40 / >50%=10

  **Allocation curve (ADR-38), worked example:** `base_risky_fraction = 0.10 + (rounded_score/100) * 0.85`; horizon adjustment piecewise-linear through anchors (0y: -0.20, 3y: -0.10, 7y: 0.0, 15y+: +0.10); goals under 3y horizon capped at ~0.30 regardless of score; final clamped to [0.05, 0.95]. Worked example against the real production profile (moderate/3yr, effective score ≈60): `base = 0.10 + 0.60*0.85 = 0.61`, `horizon_adjustment(3) = -0.10` → `final = 0.51` (close to v1's old 0.50 bucket-based result at the same inputs, but now moves smoothly rather than only at fixed bucket boundaries).
