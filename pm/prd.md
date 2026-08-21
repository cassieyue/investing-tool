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
