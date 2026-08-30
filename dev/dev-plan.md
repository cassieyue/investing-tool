# Development Plan — Investment Tool
> Version: 1.5 | Created: 2026-06-22 | Updated: 2026-08-25 | Status: Active
> Tech spec: `dev/tech-spec.md` v1.4 | Arch: `dev/arch-design.md` v1.5
> Roadmap milestone: Phase 0 (Security Master Foundation) → Phase 0.5 (Full-Universe Coverage) → Phase 0.6 (News/Sentiment) → Phase 0.7 (Structural Gaps) → M1 (Wks 1–7) → M2 (Wks 8–10) → M3 (Wks 11–13)

Estimation: S=small (≤half day) | M=medium (1 day) | L=large (2–3 days)

---

## Phase 0 — Security Master Foundation (2026-08-19 addendum)

> Precedes M1 per `pm/roadmap.md`'s "Now" phase. Scoped to `pm/prd.md` FR-001–FR-007 / `dev/tech-spec.md` §22 / `dev/arch-design.md` §11.
> Gate before resuming M1–M3: all P0 tasks below pass acceptance criteria, and automation runs unattended for 1 full week (verified via `job_log`).

### Track A — Universe expansion (FR-001, FR-004) — ✅ Done 2026-08-19

| # | Task | Size | Output | Notes |
|---|------|------|--------|-------|
| 0.1 | ✅ Write `load_all_us_equity()` + `load_all_us_etfs()` in `data/security_master.py` | M | `data/security_master.py` | NASDAQ Trader files; `[WRUZ]$` suffix filter. ADR-09 verified: NASDAQ Trader already formats dual-class tickers with a dash (`BRK-B`), unlike iShares' `BRKB` — no collision with `_DUAL_CLASS_TICKER_FIX` |
| 0.2 | ✅ Registered `all_us_equity`, `all_us_etf`, `mutual_fund` in `_UNIVERSE_LOADERS`; `refresh()` fixed to honor per-row `security_type` instead of hardcoding `'equity'` | S | `data/security_master.py` | Real run: 10,945 NASDAQ Trader tickers (6,023 equity + 4,922 ETF) + 71 mutual funds loaded correctly |
| 0.3 | ✅ Extended `tests/unit/test_security_master.py` for the new loaders | S | `tests/unit/test_security_master.py` | 6 new tests (suffix filter, ETF flag mapping, dedup, security_type honored, mutual fund file parsing) — 19/19 passing |

### Track B — Fundamentals coverage (FR-002) — ✅ Done 2026-08-19

| # | Task | Size | Output | Notes |
|---|------|------|--------|-------|
| 0.4 | ✅ Wired `financial_ingestion.refresh()` into `jobs/monthly.py`, scoped to sp500 ∪ russell1000 | S | `jobs/monthly.py` | No code change needed inside `financial_ingestion.py` — `max_tickers` budget param already existed. Doesn't conflict with `nightly.py`'s existing Monday sp500 call — 90-day staleness gate makes re-checking already-fresh tickers a no-op |
| 0.5 | ✅ Resolved: no FMP key needed; budget tuned against yfinance throughput, not API tier cost — phased rollout sp500/russell1000 → all_us_equity | S | `pm/prd.md` Open Question #1 resolution | Confirmed by user: "current default is fine for price refresh" |

### Track C — Automation & scheduling (FR-003) — code done, install pending

| # | Task | Size | Output | Notes |
|---|------|------|--------|-------|
| 0.6 | ~~Write `jobs/weekly.py`~~ | — | — | **Rescoped out of Phase 0** (2026-08-19) — this orchestrates the screener/digest pipeline (macro regime, sector rotation, screener, digest), which is application-layer work for the "Screener & Digest" app phase in `pm/roadmap.md`, not foundation. Builds when that phase starts, not here. |
| 0.7 | ✅ Write `jobs/monthly.py` (security master + fund enrichment + fundamentals + estimates) | M | `jobs/monthly.py` | Per `dev/tech-spec.md` §22.4. Ran end-to-end against the live DB (background, ~11 min) |
| 0.8 | ✅ Write `jobs/health_check.py` — staleness alerting against `job_log` | S | `jobs/health_check.py` | Ran against live DB — correctly flagged the real 44-day `nightly` gap and that `weekly`/`monthly` had never run; 4 unit tests passing |
| 0.9 | ✅ Plists written and installed | S | `scheduler/*.plist` | Per `dev/arch-design.md` §11.4. **Bug found + fixed during this task**: `python jobs/nightly.py` raises `ModuleNotFoundError` — must be `python -m jobs.nightly` (see arch-design.md §11.1 "second finding"). All 3 plists use the corrected form and pass `plutil -lint`. Copied to `~/Library/LaunchAgents/` and loaded via `launchctl load` on 2026-08-20 — `launchctl list \| grep investing-tool` confirms all 3 jobs registered |
| 0.10 | ⬜ Verify end-to-end: let scheduled jobs run unattended for 1 week, confirm via `job_log` | — | — | In progress as of 2026-08-20 — this is the Phase 0 exit gate, not a build task |

### Track D — Fund data & estimates (FR-005, FR-006, FR-007) — ✅ Done 2026-08-19

| # | Task | Size | Output | Notes |
|---|------|------|--------|-------|
| 0.11 | ✅ `ALTER TABLE securities` — add fund/estimate columns | S | `db/schema.sql`, `db/connection.py` | Since SQLite has no idempotent `ADD COLUMN IF NOT EXISTS`, added a `_migrate_columns()` helper (checks `PRAGMA table_info` first) — applied to the live DB and confirmed idempotent on re-run |
| 0.12 | ✅ Write `data/etf_info_ingestion.py` | M | `data/etf_info_ingestion.py` | Adapted from `mjac-yue/investment-tool:ingestion/etf_info.py`; verified live against XLK/SPY/QQQ (real category/AUM/expense-ratio data returned); 4 unit tests passing |
| 0.13 | ✅ Write `data/estimates_ingestion.py` | M | `data/estimates_ingestion.py` | **Deviated from the tech-spec's `.info`-field guess** — verified live that yfinance's dedicated `Ticker.earnings_estimate`/`.revenue_estimate` DataFrame properties (period-indexed, `avg` column) are far more reliable; used those instead. Verified live against AAPL/MSFT — real data now in the previously-empty `estimates` table. 4 unit tests passing |
| 0.14 | ✅ (P2) Write `load_mutual_funds()` + user-maintained fund list support | S | `data/security_master.py`, `config/mutual_funds.txt` | PRD Open Question #2 resolved earlier (list imported from `mjac-yue/investment-tool`) — loader reads it correctly, 71 tickers |

### Critical path

`0.1 → 0.2 → 0.3` (universe expansion) unblocks nothing downstream directly, but **`0.7 → 0.9 → 0.10`** (monthly.py → scheduler → 1-week soak) is the true critical path — it's the Phase 0 exit gate, and `monthly.py` (0.7) depends on the universe loaders from Track A and the fund/estimates modules from Track D existing first. Track B (fundamentals) and Track D (fund data, estimates) can proceed in parallel with Track A once 0.1–0.2 land.

### Phase 0 exit criteria
- `all_us_equity` universe populated and stale-tag-safe (0.1–0.3)
- `jobs/weekly.py`, `jobs/monthly.py`, `jobs/health_check.py` exist and each pass a manual dry run
- Scheduler actually installed (`launchctl list | grep investing-tool` shows all 4 jobs loaded — not just documented)
- `job_log` shows unattended successful runs for a full week with zero manual triggers
- Fundamentals coverage ratio and fund-enrichment coverage ratio both improve measurably per `pm/prd.md` §2 success metrics (exact targets depend on Open Questions #1/#2 resolution)

---

## Phase 0.5 — Full-Universe Coverage Expansion (2026-08-20 addendum)

> Follows Phase 0. Confirmed by Cassia: the security master should hold identity data, fundamentals/estimates, and price history for **all** ~11,345 securities, not just the `sp500 ∪ russell1000` subset (~1,025) Phase 0 delivered. Scoped to `dev/arch-design.md` §12 / `dev/tech-spec.md` §23. Does not block Phase 0's own exit gate (0.10, the 1-week soak test) — runs in parallel.

### Track A — Sector/industry wipe bug fix

| # | Task | Size | Output | Notes |
|---|------|------|--------|-------|
| 0.5.1 | ✅ Change `refresh()`'s UPDATE to coalescing writes (`COALESCE(NULLIF(?, ''), sector)`) | S | `data/security_master.py` | Implemented per ADR-13, fixes sector/industry wipe bug. Verified in testing. |
| 0.5.2 | ✅ Add regression test replaying the exact bug (mock blank-sector loader overwriting a real value) | S | `tests/unit/test_security_master.py` | 1 new regression test added (test_refresh_does_not_blank_existing_sector), all passing. |
| 0.5.3 | ✅ One-time repair: re-run `refresh()` for `sp500`/`russell1000`/`russell3000` against the live DB to restore wiped data | — | live DB | Done 2026-08-21 via a full `jobs/monthly.py` run (its `_UNIVERSES` order already matches the required repair order). Sector coverage for active equities went from 272 to 2,579; AAPL/MSFT/JPM/XOM confirmed restored. |

### Track B — `market_cap`/`market_cap_band` population

| # | Task | Size | Output | Notes |
|---|------|------|--------|-------|
| 0.5.4 | ✅ Persist `market_cap`/`market_cap_band` in `financial_ingestion._update_valuation_ratios()` | S | `data/financial_ingestion.py` | Implemented per ADR-14, zero new API calls. Unit tests passing. |
| 0.5.5 | ✅ Unit tests: `_band_for()` threshold boundaries + market_cap write-through | S | `tests/unit/test_security_master.py` (or new `test_financial_ingestion.py`) | Unit tests for boundary logic verified and passing. |

### Track C — Fundamentals/estimates full-universe rotation

| # | Task | Size | Output | Notes |
|---|------|------|--------|-------|
| 0.5.6 | ✅ Move `financial_ingestion.refresh()`/`estimates_ingestion.refresh()` calls from `jobs/monthly.py` to `jobs/nightly.py` | M | `jobs/nightly.py`, `jobs/monthly.py` | Implemented per ADR-15, scope widened to all active equities. Tested. |
| 0.5.7 | ✅ Add oldest-first ticker ordering query (never-fetched first, then ascending last-refresh date) | S | `jobs/nightly.py` | Ordering query implemented and verified. |
| 0.5.8 | ✅ Add `max_tickers` budget to the nightly calls; tune against observed yfinance throughput | S | `jobs/nightly.py` | 350/night is an untested starting value per the plan — not yet tuned against real throughput. Revisit after observing actual nightly run times. |
| 0.5.9 | ✅ Unit tests: ordering query correctness, budget respected against widened list | S | `tests/unit/test_health_check.py` or new test file | Unit tests passing for ordering and budget constraints. |

### Track D — Price history backfill

| # | Task | Size | Output | Notes |
|---|------|------|--------|-------|
| 0.5.10 | ✅ Write one-time backfill script for the ~10,300 tickers with zero/stale price history | M | `backfill_prices.py` (one-off, not scheduled) | Script written and unit-tested (`backfill_prices.py`, 3 tests in `tests/unit/test_backfill_prices.py`). Execution (0.5.11) deferred pending live-DB confirmation. |
| 0.5.11 | ✅ Run backfill against live DB | — | live DB | Done 2026-08-21. 8,694 → 4 tickers with zero price history (11,316 distinct tickers now covered, up from ~2,626 baseline). The 4 remaining are genuinely unusual/delisted (FBYDP, GFR-V, NE-A, SVA), not a systematic gap. Along the way, found and fixed a `_norm_ticker()` gap: NASDAQ Trader's `$`-notation preferred-stock tickers (e.g. `BAC$L`) weren't converting to yfinance's `-P` form — fixed, re-keyed 376 existing tickers, backfilled them too. |
| 0.5.12 | ✅ Widen `jobs/nightly.py`'s `incremental_update()` ticker scope to the full active universe (~11,345) | S | `jobs/nightly.py` | Implemented, tested, and now safe to run live — 0.5.11's backfill is complete. |
| 0.5.13 | ✅ Unit test: gap-detection query correctly identifies untouched tickers | S | new test file | Unit tests for gap detection implemented and passing. |

### Critical path

`0.5.1 → 0.5.3` must land before Track C/D matter much — otherwise the fundamentals/price rotation is building coverage for a universe whose sector/industry keeps getting wiped monthly. Tracks B, C, D are independent of each other and of Track A's repair step (0.5.3), so they can proceed in parallel once 0.5.1 lands. 0.5.10 → 0.5.11 → 0.5.12 is Track D's own internal sequence (backfill before widening incremental scope).

### Phase 0.5 exit criteria
- Sector/industry no longer wiped on any universe refresh order (0.5.1–0.5.2 pass, verified by the regression test)
- `market_cap`/`market_cap_band` populated for active equities after one nightly cycle (0.5.4)
- Fundamentals/estimates coverage ratio for all active equities trending upward week-over-week via `job_log` (0.5.6–0.5.9)
- Price history backfill complete for the ~10,300-ticker gap; `incremental_update()` covers the full active universe going forward (0.5.10–0.5.13)

---

## Phase 0.6 — News Headline Ingestion & Sentiment (2026-08-25 addendum)

> Pulled forward from `pm/brainstorm.md`'s "News/Sentiment Signal" (previously Post-v1/P2) at Cassia's request. Scoped per `dev/arch-design.md` §13 (ADR-17–19) / `dev/tech-spec.md` §24. Sentiment classification runs interactively through Claude Code, not an automated API call — no `ANTHROPIC_API_KEY` dependency.

| # | Task | Size | Output | Notes |
|---|------|------|--------|-------|
| 0.6.1 | ✅ Add `news_headlines` table to `db/schema.sql` | S | `db/schema.sql` | Per §24.1. Schema added with PRIMARY KEY (ticker, story_id) — a story can span multiple tickers |
| 0.6.2 | ✅ Write `data/news_ingestion.py` — `refresh()`, `get_unclassified_headlines()`, `record_classification()` | M | `data/news_ingestion.py` | Per §24.2. Implemented with yfinance API; INSERT OR IGNORE makes refresh() idempotent; unit-tested with mocked yfinance (no live run yet — see 0.6.5) |
| 0.6.3 | ✅ Unit tests: refresh() upsert/dedup behavior, get_unclassified_headlines() ordering, record_classification() validation | M | `tests/unit/test_news_ingestion.py` | Done 2026-08-25 — 12 unit tests passing (mocked yf.Ticker.news, no network access; grew from 7 during the final-review fix wave — per-ticker isolation, missing-published_at guard, throttle, and relevance-range regression tests added) |
| 0.6.4 | ✅ Wire `news_ingestion.refresh(equity_tickers)` into `jobs/nightly.py` | S | `jobs/nightly.py` | Per §24.3. Wired into nightly.py loop; reuses sp500 equity_tickers already fetched; tested |
| 0.6.5 | ⬜ One-time live run: confirm `jobs/nightly.py`'s next scheduled run populates `news_headlines` for sp500 | — | live DB | Verification, not a build task — confirm via `job_log` and a row count check, no manual trigger needed given the nightly schedule |
| 0.6.6 | ✅ Widen news scope beyond sp500 to cover sector/market-wide news | S | `jobs/nightly.py` | Done 2026-08-25 — verified live that `yf.Ticker(ticker).news` returns genuinely category-appropriate headlines for non-equity tickers too (XLK → sector commentary, SPY → market-wide commentary, ^VIX → sentiment commentary). Widened the nightly call to also include the `etf`/`macro`/`index`/`global_index` tags — same table, same function, wider ticker list. No schema or module change needed. |

### Explicitly out of scope for Phase 0.6
- **Automated sentiment classification** — deliberately not built (ADR-18). Classification is a manual, on-request workflow performed interactively.
- **"Sentiment trend in signal snapshot" / "digest flag on spikes"** — depend on M1's signal-snapshot/digest system, which doesn't exist yet. Revisit once M1 ships.
- **Narrowing scope to a screener shortlist** — depends on M1's `screener.py`. Currently scoped to `sp500` (for company-specific news) as the closest stand-in (ADR-19); revisit once a real shortlist exists. Sector/macro/index scope (0.6.6) is unaffected by this — those tiers were never meant to be shortlist-scoped.

### Phase 0.6 exit criteria
- `news_headlines` table exists and `jobs/nightly.py` populates it nightly for `sp500` + curated sector/macro/index/global-index tickers without manual intervention
- At least one round-trip of the interactive classification workflow demonstrated (headlines classified, `sentiment`/`relevance`/`classified_at` populated)

---

## Phase 0.7 — Structural Gaps: Security Profile, Corporate Actions, News Classification Depth (2026-08-25 addendum)

> Triggered by Cassia's request to review the security master and news tables "from a structure standpoint." Scoped per `dev/arch-design.md` §14 (ADR-20–23) / `dev/tech-spec.md` §25. A permanent-identifier field (ISIN/CUSIP) was investigated and rejected — see ADR-21 — after live testing showed yfinance's `.isin` lookup wrong or missing for 7 of 8 mega-cap tickers tested.

| # | Task | Size | Output | Notes |
|---|------|------|--------|-------|
| 0.7.1 | ✅ Add `securities` columns: `country`, `currency`, `beta`, `shares_outstanding`, `listed_date`, `corporate_actions_attempted_at` | S | `db/schema.sql`, `db/connection.py` | Done 2026-08-25 — manual schema verification |
| 0.7.2 | ✅ Add `corporate_actions` table | S | `db/schema.sql` | Done 2026-08-25 — manual schema verification |
| 0.7.3 | ✅ Add `news_headlines` columns: `event_type`, `sentiment_score`, `dismissed` | S | `db/schema.sql`, `db/connection.py` | Done 2026-08-25 — manual schema verification |
| 0.7.4 | ✅ Extend `_update_info_derived_fields()` to write `country`/`currency`/`beta`/`shares_outstanding`/`dividend_rate`(equities)/`listed_date` | M | `data/financial_ingestion.py` | Done 2026-08-25 — 6 tests passing |
| 0.7.5 | ✅ Write `data/corporate_actions_ingestion.py` — `refresh()` | M | `data/corporate_actions_ingestion.py` | Done 2026-08-25 — 7 tests passing |
| 0.7.6 | ✅ Add `_corporate_actions_ordered_tickers()` and wire `corporate_actions_ingestion.refresh()` into `jobs/nightly.py` | S | `jobs/nightly.py` | Done 2026-08-25 — 4 new + 4 existing tests passing |
| 0.7.7 | ✅ Extend `data/news_ingestion.py` — `record_classification()` gains `event_type`/`sentiment_score`; add `dismiss_headline()`; `get_unclassified_headlines()` excludes `dismissed=1` | M | `data/news_ingestion.py` | Done 2026-08-25 — 4 new + 3 existing tests passing |
| 0.7.8 | ✅ Unit tests for all of the above | M | `tests/unit/test_financial_ingestion.py`, `tests/unit/test_corporate_actions_ingestion.py` (new), `tests/unit/test_news_ingestion.py` | Done 2026-08-25 — test coverage folded into 0.7.4–0.7.7 |

### Explicitly out of scope for Phase 0.7
- **Permanent identifier (ISIN/CUSIP)** — investigated and rejected this round (ADR-21). yfinance's `.isin` lookup was wrong or missing for 7 of 8 mega-cap tickers tested live (only AAPL returned a valid ISIN; GOOGL returned a mismatched Canadian-prefixed ISIN). Revisit only with a more reliable data source, if a real ticker-rename incident ever makes it worth solving.
- **Buyback announcements** — no free data source exists via yfinance (ADR-22). `corporate_actions` covers splits and dividends only.
- **Ownership/institutional flow, analyst-rating-change events, index-membership history** — flagged during the structural review as other missing entities, but not requested for this round; remain unplanned.

### Phase 0.7 exit criteria
- `securities` and `news_headlines` carry the new columns; `corporate_actions` table exists
- `jobs/nightly.py`'s corporate-actions step runs without manual intervention, budget-capped the same as fundamentals
- `record_classification()` requires `event_type`/`sentiment_score`; `dismiss_headline()` exists and dismissed rows no longer surface in `get_unclassified_headlines()`

---

## Decision Support — Portfolio Recommendation via Modern Portfolio Theory (2026-08-26 addendum, v2)

> Scoped per `pm/prd.md`'s PRD Addendum (v2) and `dev/arch-design.md` §15 (ADR-24–31) / `dev/tech-spec.md` §26. **Runs in parallel with M1** — not blocked by it, and doesn't block it. Its dependencies (`prices`, `portfolio_positions`, `fred_data`) are already live. Scoped to Cassia's own account; parents' accounts are a separate, distinct roadmap item. Expanded from v1 (single-stock risk/sizing) into a full questionnaire → optimal-risky-portfolio → sizing flow, using the actual Treasury risk-free rate.

| # | Task | Size | Output | Notes |
|---|------|------|--------|-------|
| DS.1 | ✅ Adopt `portfolio/position_sizing.py` + `tests/unit/test_position_sizing.py` into git | S | git commit only | Done 2026-08-26 — 11 tests passing |
| DS.2 | ✅ Add `get_risk_free_rate()` to `data/fred_ingestion.py` | S | `data/fred_ingestion.py` | Done 2026-08-26 — get_risk_free_rate() implemented |
| DS.3 | ✅ Wire `fred_ingestion.fetch_latest()` into `jobs/nightly.py` | S | `jobs/nightly.py` | Done 2026-08-26 — 6 tests (2 new + 4 fixed) |
| DS.4 | ✅ Unit tests for `get_risk_free_rate()` (new `test_fred_ingestion.py` — no existing coverage of this module) | S | `tests/unit/test_fred_ingestion.py` | Done 2026-08-26 — 5 tests passing |
| DS.5 | ✅ Write `portfolio/risk_metrics.py` — `price_series()`, `_max_drawdown()`, `_beta_vs_benchmark()`, `_risk_free_rate()`, `compute_risk_profile()` | M | `portfolio/risk_metrics.py` | Done 2026-08-26 — risk_metrics.py implemented |
| DS.6 | ✅ Add `compute_correlation()` and `check_concentration()` to `risk_metrics.py` | S | same file | Done 2026-08-26 — compute_correlation() and check_concentration() added |
| DS.7 | ✅ Unit tests for `risk_metrics.py` — volatility/max-drawdown/beta/Sharpe/Sortino (incl. a non-zero risk-free rate) against hand-calculated reference values; insufficient-history returns `None`; correlation matches reference calc | M | `tests/unit/test_risk_metrics.py` | Done 2026-08-26 — 16 tests passing |
| DS.8 | ✅ Write `portfolio/allocation_rules.py` — `recommend_split()` | S | `portfolio/allocation_rules.py` | Done 2026-08-26 — allocation_rules.py with recommend_split() |
| DS.9 | ✅ Unit tests for `allocation_rules.py` — every risk-tolerance × horizon-band combination; invalid input raises; clamping at the edges | S | `tests/unit/test_allocation_rules.py` | Done 2026-08-26 — 6 tests passing |
| DS.10 | ✅ Write `portfolio/optimizer.py` — `compute_optimal_risky_portfolio()` | L | `portfolio/optimizer.py` | Done 2026-08-26 — optimizer.py with compute_optimal_risky_portfolio() |
| DS.11 | ✅ Unit tests for `optimizer.py` — 2-asset analytical-solution check; insufficient candidates → `None`; a zero-history candidate mixed with good ones doesn't wipe out the others (regression test); default `max_weight=1.0` allows full concentration into a clear best-Sharpe asset (not artificially capped); caller-supplied infeasible `max_weight` → `None` | M | `tests/unit/test_optimizer.py` | Done 2026-08-26 — 6 tests passing |
| DS.12 | ✅ Write `portfolio/recommend.py` — `recommend_portfolio()` orchestrator | S | `portfolio/recommend.py` | Done 2026-08-26 — recommend.py orchestrator |
| DS.13 | ✅ Unit tests for `recommend.py` — composition math (mock `allocation_rules`/`optimizer`); optimizer returns `None` → full risk-free fallback | S | `tests/unit/test_recommend.py` | Done 2026-08-26 — 5 tests passing |
| DS.14 | ✅ Manual smoke test against live DB | S | none (manual verification) | Done 2026-08-26 — manual smoke test verified end-to-end against live DB |

### Explicitly out of scope for this addendum
- **Parents' accounts** — separate roadmap item, not folded in here
- **Actually purchasing/tracking the risk-free portion** — reported as "cash/money market," not a specific bond/T-bill recommendation (fixed income remains out of scope per the original brief)
- **Optimizing over more than the default 11-sector-ETF candidate set** — an override parameter exists (US-007), but widening the *default* is deferred until a smaller, deliberate candidate set (e.g. a future screener shortlist) exists
- **Fundamental risk analysis** (valuation, leverage, earnings quality) — statistical/price-based risk only this round
- **Brokerage integration, trade execution, tax-lot tracking** — unchanged from the original brief's non-goals
- **Additional questionnaire inputs** beyond capital/risk tolerance/horizon (e.g. sector exclusions, ESG) — not v1
- **Digest integration** — depends on `reports/digest.py` (Week 7) existing; ships as a standalone interactive module first

### Decision Support exit criteria
- `portfolio/position_sizing.py`, `risk_metrics.py`, `allocation_rules.py`, `optimizer.py`, `recommend.py` all committed with passing tests, plus the `fred_ingestion.py`/`jobs/nightly.py` changes
- `fred_data` refreshes nightly (verified via `job_log`) — no longer silently stale
- `recommend_portfolio()` verified against real price/yield data via manual smoke test (DS.14), producing a plausible risky/risk-free split and a specific per-sector-ETF dollar allocation

### DS.15 — follow-up (2026-08-28): persist the questionnaire answers

> Cassia noticed `recommend_portfolio()`'s inputs (capital, risk tolerance, horizon) were never saved anywhere — every call required re-answering the same questions. Small, standalone addition; doesn't touch DS.1–DS.14's design.

| # | Task | Size | Output | Notes |
|---|------|------|--------|-------|
| DS.15 | ✅ Add `investor_profile` table + `portfolio/investor_profile.py` (`save_profile()`/`get_profile()`); `recommend_portfolio()`'s capital/risk_tolerance/horizon_years now default to `None` and fall back to a saved profile (`profile_name="default"`) | S | `db/schema.sql`, `portfolio/investor_profile.py`, `portfolio/recommend.py` | Done 2026-08-28 — 11 new tests (7 `investor_profile`, 4 `recommend` fallback cases), 244/244 full suite passing |

---

## M1 — Working Pipeline

### Week 1 — Foundation

| # | Task | Size | Output | Notes |
|---|------|------|--------|-------|
| 1.1 | Write `db/schema.sql` — full DDL for all 14 tables + indexes | S | `db/schema.sql` | Use arch-design §3 as source; test by running against fresh SQLite |
| 1.2 | Write `db/connection.py` — `get_connection`, `execute`, `fetchall`, `fetchone`, `executemany` | S | `db/connection.py` | Enable WAL + FK pragma on every connection |
| 1.3 | Write `data/security_master.py` — `load_sp500`, `refresh`, `get_active_tickers` | M | `data/security_master.py` | FMP `/v3/sp500_constituent`; normalise BRK.B → BRK-B; load sector ETFs + macro instruments |
| 1.4 | Write `setup.py` — DB init + schema load | S | `setup.py` | Calls `connection.py` to run `schema.sql`; then calls `security_master.refresh` |
| 1.5 | Unit tests for `security_master` and `connection` | S | `tests/unit/test_security_master.py` | Mock FMP HTTP call; assert correct upsert + active/inactive logic |

**Week 1 exit criteria**: `python setup.py` creates `db/research.db` and populates `securities` + `security_universe_tags` for S&P 500 + sector ETFs.

---

### Week 2 — Data Ingestion

| # | Task | Size | Output | Notes |
|---|------|------|--------|-------|
| 2.1 | Write `data/price_ingestion.py` — `bulk_load`, `incremental_update`, `fetch_fmp_prices`, `gap_detection`, `get_trading_days` | L | `data/price_ingestion.py` | Batch yfinance in chunks of 100; FMP fallback; tz normalisation |
| 2.2 | Add price ingestion to `setup.py` — bulk 5yr load | S | update `setup.py` | Calls `price_ingestion.bulk_load` after security master |
| 2.3 | Write `data/fred_ingestion.py` — `bulk_load`, `fetch_latest`, `get_yield_curve` | S | `data/fred_ingestion.py` | DGS10 + DGS2; "." → NULL; forward-fill logic |
| 2.4 | Write `data/financial_ingestion.py` — `refresh`, valuation ratio computation | L | `data/financial_ingestion.py` | 3 FMP calls per ticker (income/balance/cashflow); TTM aggregation; EV calc |
| 2.5 | Write `jobs/nightly.py` — price update + gap detection | S | `jobs/nightly.py` | Calls incremental_update; financial refresh gated on 7-day cadence |
| 2.6 | Integration tests for price + financial ingestion | M | `tests/integration/test_ingestion.py` | Use fixture tickers (10); assert row counts + schema conformance |

**Week 2 exit criteria**: `python setup.py` loads 5yr prices for all S&P 500 tickers, FRED series, and last 8 quarters of financials. Querying any ticker returns < 1s.

---

### Week 3 — Signals (Macro + Sector)

| # | Task | Size | Output | Notes |
|---|------|------|--------|-------|
| 3.1 | Write `signals/macro_regime.py` — `compute` | M | `signals/macro_regime.py` | 5 factors; graceful 4-factor degradation if FRED unavailable |
| 3.2 | Write `signals/sector_rotation.py` — `compute` | M | `signals/sector_rotation.py` | RS ratio formula; composite score; rank + rank_change |
| 3.3 | Unit tests — macro regime factor logic | S | `tests/unit/test_macro_regime.py` | Test each factor boundary (e.g. VIX = 19.9 → score 1, VIX = 20.0 → score 0) |
| 3.4 | Unit tests — sector RS calculation | S | `tests/unit/test_sector_rotation.py` | Verify RS ratio formula + composite weighting against hand-calculated reference values |

**Week 3 exit criteria**: `macro_regime.compute('2026-06-16')` returns a valid regime dict. `sector_rotation.compute('2026-06-16')` returns 11 ranked sectors.

---

### Week 4 — Signals (Security Trend) — ✅ Done 2026-08-29

| # | Task | Size | Output | Notes |
|---|------|------|--------|-------|
| 4.1 | ✅ Write `signals/security_trend.py` — `compute_batch` | L | `signals/security_trend.py` | MA/RSI/MACD via plain pandas (rolling/ewm, no pandas-ta — see arch-design.md ADR-32); RS vs sector; skip logic for < 60 days; ETF handling. Independently verified live against a loop-based reference implementation before merge (RSI/MACD/SMA/RS all matched exactly) |
| 4.2 | ✅ Add security trend to `jobs/nightly.py` | S | update `jobs/nightly.py` | Replaced the temporary `ImportError`-guarded stub with a real top-level import + try/except-Exception, matching every other nightly step's pattern |
| 4.3 | ✅ Unit tests — MA flags, RSI, MACD signal derivation | M | `tests/unit/test_security_trend.py` | 7 tests against a real tmp_path SQLite DB (not pandas-ta output — it can't run in this environment); verified against independently hand-calculated/derived reference values |
| 4.4 | ✅ Superseded — no separate fixture dataset built | S | — | Ruling: this codebase's established test convention (`test_corporate_actions_ingestion.py`, `test_risk_metrics.py`, `test_optimizer.py`) seeds a tmp_path-backed SQLite DB inline via Python helpers, never static CSV fixture files — no other module uses the CSV-fixture approach this task originally described. Task 4.3's inline-seeded tests give equivalent coverage |

**Week 4 exit criteria**: `signals/security_trend.compute_batch()` measured live at 511 tickers (500 synthetic equities + 11 sector ETFs) in 1.5s, `{"computed": 511, "skipped": 0, "failed": []}`. Full project suite: 253/253 passing.

---

### Week 5 — Screener

| # | Task | Size | Output | Notes |
|---|------|------|--------|-------|
| 5.1 | Write `screener/explainer.py` — `evaluate_filter`, `explain` | S | `screener/explainer.py`, `tests/unit/test_explainer.py` | Per-filter pass/fail + actual value label; single source of filter logic (screener.py calls this, never re-implements it) |
| 5.2 | Write `screener/profiles/growth_momentum.yaml` + `screener/screener.py` — `run`, `get_invalidation_conditions` | M | `screener/profiles/growth_momentum.yaml`, `screener/screener.py`, `tests/unit/test_screener.py`, `tests/integration/test_screener.py` | Default profile per PRD SC-02, incl. invalidation conditions; SQL JOIN query (latest-available-date, not exact-match — arch-design.md ADR-34); YAML config loading; composite score ranking; exclusion log write |
| 5.3 | Write `jobs/weekly.py` (new) + `scheduler/com.cassiayue.investing-tool.weekly.plist` | M | `jobs/weekly.py`, `scheduler/com.cassiayue.investing-tool.weekly.plist`, `tests/unit/test_weekly.py` | Wires `sector_rotation.compute()` → `macro_regime.compute()` → `screener.run()` — arch-design.md §17/ADR-33. Neither signal module was ever called from any job before this; a real gap found while scoping, not part of the original Week 5 task list |

**Week 5 exit criteria**: `screener.run('growth_momentum', date)` returns a ranked shortlist (`len <= profile's top_n`) where every returned ticker passes all of the profile's filters; exclusion log written for non-passing tickers. `jobs/weekly.py` runs end-to-end against seeded data with `job_log` status `success`.

---

### Week 6 — AI Formatter + MCP Server

| # | Task | Size | Output | Notes |
|---|------|------|--------|-------|
| 6.1 | Write `ai/formatter.py` — `build_payload`, `compute_hash` | S | `ai/formatter.py` | SHA256 over sorted JSON; include `_prompt_version` in hash; called by MCP `store_thesis` handler |
| 6.2 | Write `ai/thesis.py` — `check_cache`, `store` | S | `ai/thesis.py` | Removed: async API calls. Retained: hash cache lookup + DB write; `THESIS_SYSTEM_PROMPT` constant for Claude Code skills |
| 6.3 | Write `mcp_server/tools/read_tools.py` — all 8 read handlers | L | `mcp_server/tools/read_tools.py` | `get_macro_regime`, `get_sector_rankings`, `get_screener_output` (reads screener_runs), `get_signals`, `get_financials`, `get_prices` (limit=252 default), `get_active_recommendations`, `get_pipeline_health` |
| 6.4 | Write `mcp_server/tools/write_tools.py` — `store_thesis`, `run_screener_now` | M | `mcp_server/tools/write_tools.py` | `store_thesis`: validate ticker, compute hash server-side via formatter.py, check cache, write if new; `run_screener_now`: calls screener.run + writes screener_runs |
| 6.5 | Write `mcp_server/server.py` — MCP entry point | S | `mcp_server/server.py` | Stdio transport; registers all tools; opens read-only connection for read tools, write connection only for write tools |
| 6.6 | Write `.mcp.json` — Claude Code registration | S | `.mcp.json` | Registers server so Claude Code auto-discovers on session start |
| 6.7 | Unit tests — hash stability | S | `tests/unit/test_formatter.py` | Same payload → same hash; payload diff → different hash; prompt version change → different hash |
| 6.8 | Integration tests — MCP read tools on fixture DB | M | `tests/integration/test_mcp_tools.py` | Start MCP server against fixture DB; call each read tool; assert response shape + `computed_at` present; assert `get_screener_output` reads screener_runs (not re-running screener) |
| 6.9 | Integration test — `store_thesis` cache behavior | S | `tests/integration/test_store_thesis.py` | Call with new ticker → writes; call again with same signals → returns cached; verify hash computed server-side matches expected |

**Week 6 exit criteria**: MCP server starts, Claude Code discovers all 10 tools, `get_pipeline_health()` returns pipeline status, `store_thesis(NVDA, thesis_text)` writes to `theses` and returns cached on second call with unchanged signals.

---

### Week 7 — Snapshot + Pipeline Orchestration

| # | Task | Size | Output | Notes |
|---|------|------|--------|-------|
| 7.1 | Write `reports/templates/snapshot.md.j2` | M | `reports/templates/snapshot.md.j2` | Sections: macro, sectors, shortlist signal snapshots (no AI theses — placeholder note per ticker), past ideas, thesis alerts, pipeline health |
| 7.2 | Write `reports/snapshot.py` — `build_snapshot_data`, `render` | M | `reports/snapshot.py` | Reads from screener_runs + signal tables; marks alerts delivered; writes YYYY-MM-DD-snapshot.md |
| 7.3 | Write `reports/digest.py` — `build_digest_data`, `render` | M | `reports/digest.py` | Full MD/HTML/PDF render paths (on-demand); same data as snapshot plus cached theses from `theses` table; reusable from Claude Code skill |
| 7.4 | Write `reports/templates/digest.md.j2` and `digest.html.j2` | M | templates | Full digest templates including AI thesis column; HTML is self-contained single file |
| 7.5 | Write `jobs/weekly.py` — full pipeline orchestration | M | `jobs/weekly.py` | **Brought forward to Phase 0 task 0.6** — will already exist by the time M1 resumes. Calls all signal, screener, performance, tracking, and snapshot modules in sequence; thesis generation removed from this path |
| 7.6 | ~~Write `scheduler/crontab.txt`~~ | — | — | **Superseded by Phase 0 task 0.9** — decided against cron entirely; using `launchd` `.plist` files instead (ADR-11) |
| 7.7 | Add `screener_runs` table to `db/schema.sql` + migration | S | `db/schema.sql` | Stores materialized screener output; read by MCP `get_screener_output`; written by `screener.run()` at end of weekly pipeline |
| 7.8 | End-to-end test — full weekly pipeline on fixture data | M | `tests/integration/test_weekly_e2e.py` | Run `jobs/weekly.py` with fixture DB; assert snapshot file created, screener_runs written, alerts marked delivered |
| 7.9 | Regression snapshot test | S | `tests/integration/test_snapshot_regression.py` | Run snapshot on fixture date; compare output to committed snapshot file |

**M1 exit criteria**: `python jobs/weekly.py` runs without errors on fixture data, writes `YYYY-MM-DD-snapshot.md`, populates `screener_runs`, and marks alerts delivered. MCP server returns correct data from that run. First live Monday run produces a readable snapshot.

---

## M2 — Intelligence Layer

### Week 8–9 — Backtesting

| # | Task | Size | Output | Notes |
|---|------|------|--------|-------|
| 8.1 | Write `backtesting/engine.py` — signal replay + forward return computation | L | `backtesting/engine.py` | Replay screener on historical dates; 1m/3m/6m forward returns; SPY comparison |
| 8.2 | Sector RS backtest — top-3 vs bottom-3 forward returns | M | part of `engine.py` | BT-04; run over full 5yr window |
| 8.3 | Results output — CSV + markdown summary report | S | `backtesting/results/` | Hit rate, avg excess return, Sharpe estimate; look-ahead caveat in report header |
| 8.4 | Unit tests — return calculation correctness | S | `tests/unit/test_backtesting.py` | Verify forward return formula against hand-calculated values |

---

### Week 9–10 — Tracking Modules

| # | Task | Size | Output | Notes |
|---|------|------|--------|-------|
| 9.1 | Write `tracking/performance.py` — `update` | M | `tracking/performance.py` | Entry recording; weekly return update; exit detection via consecutive-absence logic |
| 9.2 | Write `tracking/thesis_integrity.py` — `check` | S | `tracking/thesis_integrity.py` | Evaluate invalidation conditions from screener profile; write to alerts |
| 9.3 | Write `tracking/earnings_calendar.py` — `refresh`, `get_event_risk` | S | `tracking/earnings_calendar.py` | FMP earnings calendar endpoint; window-day event risk flag |
| 9.4 | Add tracking to `jobs/weekly.py` | S | update `jobs/weekly.py` | Insert calls to performance, thesis_integrity, earnings_calendar before digest |
| 9.5 | Update digest templates — add past ideas, thesis alerts, earnings flags | M | update templates | Three new digest sections; data already in `build_digest_data` |
| 9.6 | Integration tests — tracking modules on fixture data | M | `tests/integration/test_tracking.py` | Assert entry/exit logic; assert alerts table populated on condition trigger |

**M2 exit criteria**: Digest includes "Past ideas" and "Thesis alerts" sections. Backtest report generated for `growth_momentum` profile.

---

## M3 — Hardening

### Weeks 11–13 — P1 Features

| # | Task | Size | Output | Notes |
|---|------|------|--------|-------|
| 11.1 | ~~FMP consensus estimates — `FD-06`~~ | — | — | **Superseded by Phase 0 task 0.13** (`data/estimates_ingestion.py`, yfinance-only per ADR-12) — will already be done before M3 starts |
| 11.2 | Earnings surprise tracking — `FD-07` | S | update `financial_ingestion.py` | Compare reported EPS to estimate; store beat/miss in `financials` |
| 11.3 | Watchlist mode — `SC-07` | M | `screener/watchlist.py` | Named watchlist YAML; separate screener pass; watchlist section in digest |
| 11.4 | Write `ai/earnings.py` — earnings summarization | M | `ai/earnings.py` | Claude call per prompt-spec §2; structured 4-part output |
| 11.5 | Watchlist alert commentary — `AI-07` | S | update `ai/thesis.py` | Alert variant using Haiku per prompt-spec §3 |
| 11.6 | Slack delivery — `WD-08` | S | `reports/slack.py` | POST digest summary to `SLACK_WEBHOOK_URL` env var |
| 11.7 | Watchlist alerts in digest — `WD-09` | S | update digest templates | Add watchlist section with per-ticker alert commentary |
| 11.8 | Reliability run — 4 consecutive Monday digests | — | — | Manual validation of SC-1 success criterion |

---

## Critical Path

```
schema.sql + connection.py
  └── security_master.py
        └── price_ingestion.py (bulk load)
              ├── financial_ingestion.py
              ├── fred_ingestion.py
              └── security_trend.py (daily)
                    └── sector_rotation.py
                          └── macro_regime.py
                                └── screener.py
                                      ├── screener_runs (materialized)
                                      │     └── snapshot.py
                                      │           └── weekly.py (orchestrator)
                                      └── ai/formatter.py (hash)
                                            └── mcp_server/ (Week 6)
                                                  └── Claude Code tools live
```

Everything from Week 8 onward (backtesting, tracking) is off the critical path — it can start as soon as `weekly.py` is working end-to-end. MCP server (Week 6) can be built in parallel with the digest/snapshot work (Week 7) once `screener_runs` table exists.

---

## Dependencies and Risks

| Dependency | Risk | Mitigation |
|------------|------|-----------|
| FMP free tier (250 req/day) | Financial refresh for 500 tickers needs ~1,500 calls | Refresh only stale tickers (last report > 90 days); or upgrade to FMP Starter |
| Plain-pandas indicator correctness (ADR-32; `pandas-ta` dropped — uninstallable on Python 3.14) | Hand-rolled RSI/MACD (rolling/ewm) may diverge from standard implementations if formula is wrong | Unit tests compare outputs to independently hand-calculated/derived reference values (task 4.3) |
| weasyprint system libs | PDF rendering requires libpango + libcairo on macOS/Linux | Document in setup instructions; MD + HTML work without it |
| yfinance stability | Unofficial API can break on Yahoo changes | FMP fallback per NF-08; fixture-based tests not affected |
| MCP server not running | Claude Code tools unavailable if server is down | Document one-line start command in `mcp_server/README.md`; consider launchd/systemd auto-start |
| `screener_runs` freshness | If weekly job fails, `get_screener_output` returns stale data | `computed_at` field in response + `get_pipeline_health` surfaces freshness; user sees data age before acting |

---

## Test Coverage Targets

| Module group | Unit | Integration | E2E |
|-------------|------|------------|-----|
| DB + security master | ✓ | ✓ | — |
| Price + financial ingestion | ✓ | ✓ | — |
| Signal computation | ✓ | ✓ | — |
| Screener + screener_runs | ✓ | ✓ | — |
| AI formatter + hash | ✓ | ✓ | — |
| MCP server (read tools) | — | ✓ (fixture DB) | — |
| MCP server (store_thesis) | — | ✓ (cache behavior) | — |
| Tracking | ✓ | ✓ | — |
| Weekly pipeline + snapshot | — | — | ✓ |
| Snapshot output | — | ✓ (regression) | ✓ |
