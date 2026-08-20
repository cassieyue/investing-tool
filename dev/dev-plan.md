# Development Plan — Investment Tool
> Version: 1.2 | Created: 2026-06-22 | Updated: 2026-08-19 | Status: Active
> Tech spec: `dev/tech-spec.md` v1.1 | Arch: `dev/arch-design.md` v1.2
> Roadmap milestone: Phase 0 (Security Master Foundation) → M1 (Wks 1–7) → M2 (Wks 8–10) → M3 (Wks 11–13)

Estimation: S=small (≤half day) | M=medium (1 day) | L=large (2–3 days)

---

## Phase 0 — Security Master Foundation (2026-08-19 addendum)

> Precedes M1 per `pm/roadmap.md`'s "Now" phase. Scoped to `pm/prd.md` FR-001–FR-007 / `dev/tech-spec.md` §22 / `dev/arch-design.md` §11.
> Gate before resuming M1–M3: all P0 tasks below pass acceptance criteria, and automation runs unattended for 1 full week (verified via `job_log`).

### Track A — Universe expansion (FR-001, FR-004)

| # | Task | Size | Output | Notes |
|---|------|------|--------|-------|
| 0.1 | Write `load_all_us_equity()` + `load_all_us_etfs()` in `data/security_master.py` | M | `data/security_master.py` | NASDAQ Trader files; `[WRUZ]$` suffix filter; verify dual-class ticker formatting independently (ADR-09) |
| 0.2 | Register `all_us_equity` in `_UNIVERSE_LOADERS`; run `refresh(universe="all_us_equity")` once manually | S | — | Confirms stale-tag deactivation logic (fixed this session) generalizes to a 4th universe |
| 0.3 | Extend `tests/unit/test_security_master.py` for the two new loaders | S | `tests/unit/test_security_master.py` | Mock NASDAQ Trader HTTP responses; assert suffix filter + ETF flag mapping |

### Track B — Fundamentals coverage (FR-002)

| # | Task | Size | Output | Notes |
|---|------|------|--------|-------|
| 0.4 | Update `jobs/monthly.py` (Track C) to call `financial_ingestion.refresh()` against the full active equity list, not just `sp500` | S | `jobs/monthly.py` | No code change needed inside `financial_ingestion.py` itself — `max_tickers` budget param already exists |
| 0.5 | Decide + document per-run `max_tickers` budget for full-universe fundamentals given yfinance rate-limit risk (no FMP — ADR-12) | S | `pm/prd.md` Open Question #1 resolution | Resolved: no FMP key needed; budget now tuned against yfinance throughput, not API tier cost — phase rollout `sp500`/`russell1000` → `all_us_equity` |

### Track C — Automation & scheduling (FR-003)

| # | Task | Size | Output | Notes |
|---|------|------|--------|-------|
| 0.6 | Write `jobs/weekly.py` (specced in `dev/tech-spec.md` §18, never built) | M | `jobs/weekly.py` | Was already fully designed — implementation only, no new design work |
| 0.7 | Write `jobs/monthly.py` (security master + fund enrichment + estimates) | M | `jobs/monthly.py` | Per `dev/tech-spec.md` §22.4 |
| 0.8 | Write `jobs/health_check.py` — staleness alerting against `job_log` | S | `jobs/health_check.py` | Per `dev/tech-spec.md` §22.5; this is the piece that was missing entirely and let the 44-day outage go unnoticed |
| 0.9 | Write 4 `launchd` `.plist` files (decided over cron per ADR-11 — catches up missed runs on wake) and install with `launchctl load` | S | `~/Library/LaunchAgents/com.cassiayue.investing-tool.*.plist` | Per `dev/arch-design.md` §11.4; actually run `launchctl load` for each — the v1 gap was documentation without installation, don't repeat that here |
| 0.10 | Verify end-to-end: let scheduled jobs run unattended for 1 week, confirm via `job_log` | — | — | This is the Phase 0 exit gate, not a build task |

### Track D — Fund data & estimates (FR-005, FR-006, FR-007)

| # | Task | Size | Output | Notes |
|---|------|------|--------|-------|
| 0.11 | `ALTER TABLE securities` — add fund/estimate columns | S | `db/schema.sql` | Per `dev/tech-spec.md` §22.6; hand-edited, no migration framework in this repo |
| 0.12 | Write `data/etf_info_ingestion.py` | M | `data/etf_info_ingestion.py` | Port of `mjac-yue/investment-tool:ingestion/etf_info.py`; reuse per-ticker fallback pattern (ADR-10) |
| 0.13 | Write `data/estimates_ingestion.py` | M | `data/estimates_ingestion.py` | Populates existing empty `estimates` table; scope to `sp500` tag first per Open Question #1 |
| 0.14 | (P2) Write `load_mutual_funds()` + user-maintained fund list support | S | `data/security_master.py`, `config/mutual_funds.txt` | Only if PRD Open Question #2 (real fund list) is resolved first |

### Critical path

`0.1 → 0.2 → 0.3` (universe expansion) unblocks nothing downstream directly, but **`0.6 → 0.7 → 0.9 → 0.10`** (weekly.py → monthly.py → scheduler → 1-week soak) is the true critical path — it's the Phase 0 exit gate, and monthly.py (0.7) depends on the universe loaders from Track A and the fund/estimates modules from Track D existing first. Track B (fundamentals) and Track D (fund data, estimates) can proceed in parallel with Track A/C once 0.1–0.2 land.

### Phase 0 exit criteria
- `all_us_equity` universe populated and stale-tag-safe (0.1–0.3)
- `jobs/weekly.py`, `jobs/monthly.py`, `jobs/health_check.py` exist and each pass a manual dry run
- Scheduler actually installed (`launchctl list | grep investing-tool` shows all 4 jobs loaded — not just documented)
- `job_log` shows unattended successful runs for a full week with zero manual triggers
- Fundamentals coverage ratio and fund-enrichment coverage ratio both improve measurably per `pm/prd.md` §2 success metrics (exact targets depend on Open Questions #1/#2 resolution)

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

### Week 4 — Signals (Security Trend)

| # | Task | Size | Output | Notes |
|---|------|------|--------|-------|
| 4.1 | Write `signals/security_trend.py` — `compute_batch` | L | `signals/security_trend.py` | MA/RSI/MACD via pandas-ta; RS vs sector; skip logic for < 60 days; ETF handling |
| 4.2 | Add security trend to `jobs/nightly.py` | S | update `jobs/nightly.py` | Called after price update completes |
| 4.3 | Unit tests — MA flags, RSI, MACD signal derivation | M | `tests/unit/test_security_trend.py` | Compare pandas-ta output to known reference values for a synthetic price series |
| 4.4 | Build fixture dataset | S | `tests/fixtures/` | 10 S&P 500 tickers, 1yr daily prices as CSV; SQL insert scripts; 4 quarters financials |

**Week 4 exit criteria**: Running `nightly.py` on fixture data populates `security_trend` for all 10 fixture tickers with no errors.

---

### Week 5 — Screener

| # | Task | Size | Output | Notes |
|---|------|------|--------|-------|
| 5.1 | Write `screener/profiles/growth_momentum.yaml` | S | `screener/profiles/growth_momentum.yaml` | Default profile per PRD SC-02; include invalidation conditions |
| 5.2 | Write `screener/explainer.py` — `explain` | S | `screener/explainer.py` | Per-filter pass/fail + actual value label |
| 5.3 | Write `screener/screener.py` — `run`, `get_invalidation_conditions` | M | `screener/screener.py` | SQL JOIN query; YAML config loading; composite score ranking; exclusion log write |
| 5.4 | Unit tests — filter evaluation + composite scoring | M | `tests/unit/test_screener.py` | Test each filter boundary; test ranking order with synthetic data |
| 5.5 | Integration test — screener on fixture data | S | `tests/integration/test_screener.py` | Assert shortlist len ≤ 10; assert all returned tickers pass all filters |

**Week 5 exit criteria**: `screener.run('growth_momentum', date)` returns a ranked shortlist in < 10s on S&P 500 fixture data. Exclusion log written for non-passing tickers.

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
| pandas-ta correctness | RSI/MACD values may diverge from reference implementations | Unit tests compare outputs to known reference values (task 4.3) |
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
