# Architecture Design — Investment Tool
> Version: 1.5 | Created: 2026-06-22 | Updated: 2026-08-25 | Status: Active
> PRD: `pm/prd.md` (Phase 1: Security Master Foundation) | Roadmap: `pm/roadmap.md` v2.0
> §1–10 cover the original screener pipeline (unchanged). §11 is the 2026-08-19 Phase 1 addendum. §12 is the 2026-08-20 full-universe coverage addendum. §13 is the 2026-08-25 news/sentiment addendum. §14 is the 2026-08-25 structural-gaps addendum (Phase 0.7).

---

## 1. System Overview

```
┌─────────────────────────────────────────────────────────────────┐
│                        SCHEDULER (cron)                         │
│  nightly 6:30PM ET ──► nightly.py    Monday 7AM ET ──► weekly.py│
└────────────┬───────────────────────────────────┬────────────────┘
             │                                   │
             ▼                                   ▼
┌────────────────────────┐         ┌─────────────────────────────┐
│   DATA INGESTION       │         │   WEEKLY PIPELINE           │
│                        │         │                             │
│  price_ingestion.py    │         │  fred_ingestion.py          │
│   yfinance → FMP       │         │  macro_regime.py            │
│                        │         │  sector_rotation.py         │
│  financial_ingestion.py│         │  screener.py                │
│   FMP API              │         │   → writes screener_runs    │
│                        │         │  performance.py             │
│  fred_ingestion.py     │         │  thesis_integrity.py        │
│   FRED API             │         │  earnings_calendar.py       │
│                        │         │  snapshot.py                │
│  security_master.py    │         │   → YYYY-MM-DD-snapshot.md  │
│   FMP + manual         │         │                             │
└────────────┬───────────┘         └──────────────┬──────────────┘
             │                                    │
             ▼                                    ▼
┌────────────────────────────────────────────────────────────────┐
│                   SQLite DATABASE (db/research.db)              │
│                                                                │
│  securities          security_universe_tags    prices           │
│  financials          estimates                 fred_data        │
│  macro_signals       sector_ranks              security_trend   │
│  screener_runs       theses                    recommendations  │
│  earnings_calendar   alerts                    job_log          │
└────────────────────────────┬───────────────────────────────────┘
                             │
                             │  read-only (WAL)
                             ▼
┌────────────────────────────────────────────────────────────────┐
│                    MCP SERVER (mcp_server/server.py)            │
│                                                                │
│  get_macro_regime()        get_sector_rankings()               │
│  get_screener_output()     get_signals(ticker)                 │
│  get_financials(ticker)    get_prices(ticker, start, end)      │
│  get_active_recommendations()   get_pipeline_health()          │
│  store_thesis(ticker, text)     run_screener_now()             │
└────────────────────────────┬───────────────────────────────────┘
                             │  MCP protocol (stdio)
                             ▼
┌────────────────────────────────────────────────────────────────┐
│              CLAUDE CODE (primary analysis interface)           │
│                                                                │
│  On-demand: thesis generation, DCF, comparative analysis,      │
│  sector deep-dive, natural language screener exploration,       │
│  backtest interpretation, pipeline health check                │
└────────────────────────────────────────────────────────────────┘
```

---

## 2. Module Structure

```
investing-tool/
├── config.py                       # API keys, constants, signal params
├── setup.py                        # First-run: DB init + bulk load
├── .mcp.json                       # MCP server registration for Claude Code
├── db/
│   ├── schema.sql                  # Full DDL (Postgres-compatible)
│   ├── connection.py               # DB connection manager
│   └── migrations/                 # Future schema changes
├── data/
│   ├── security_master.py          # Universe management, monthly refresh
│   ├── price_ingestion.py          # OHLCV: yfinance primary, FMP fallback
│   ├── financial_ingestion.py      # Quarterly fundamentals + TTM via FMP
│   └── fred_ingestion.py           # DGS10, DGS2 yield curve via FRED API
├── signals/
│   ├── macro_regime.py             # 5-factor regime score (weekly)
│   ├── sector_rotation.py          # Sector RS ranking (weekly)
│   └── security_trend.py           # MA, RSI, MACD, RS per stock (daily)
├── screener/
│   ├── screener.py                 # Filter engine — reads YAML config
│   ├── explainer.py                # Per-ticker pass/fail with values
│   └── profiles/
│       └── growth_momentum.yaml    # Default screener profile
├── ai/
│   ├── formatter.py                # Signal rows → structured JSON payload + hash
│   └── thesis.py                   # Thesis cache check + store_thesis handler
├── mcp_server/
│   ├── server.py                   # MCP server entry point (stdio transport)
│   ├── tools/
│   │   ├── read_tools.py           # All 8 read tool handlers
│   │   └── write_tools.py          # store_thesis + run_screener_now handlers
│   └── README.md                   # Startup instructions + tool reference
├── tracking/
│   ├── performance.py              # Entry/exit recording + return calc
│   ├── thesis_integrity.py         # Invalidation condition checks
│   └── earnings_calendar.py        # Earnings date fetch + event risk flag
├── reports/
│   ├── snapshot.py                 # Assembles + writes automated Monday snapshot
│   ├── digest.py                   # Assembles + renders full digest (on demand)
│   ├── templates/
│   │   ├── snapshot.md.j2          # Jinja2 snapshot template (no AI theses)
│   │   ├── digest.md.j2            # Jinja2 full digest template
│   │   └── digest.html.j2          # Jinja2 HTML template (inline CSS)
│   └── output/                     # Generated snapshot/digest files (gitignored)
├── backtesting/
│   ├── engine.py                   # Signal replay + forward return calc
│   └── results/                    # CSV + markdown output (gitignored)
├── jobs/
│   ├── nightly.py                  # Price update + daily signals
│   ├── weekly.py                   # Full Monday pipeline + snapshot
│   └── monthly.py                  # Security master refresh
├── scheduler/
│   └── crontab.txt                 # Cron schedule definitions
└── tests/
    ├── unit/
    ├── integration/
    └── fixtures/
```

### Module responsibilities

| Module | Reads from | Writes to | Triggered by |
|--------|-----------|-----------|-------------|
| `security_master` | Wikipedia, iShares CSVs, NASDAQ Trader files (§11.3) | `securities`, `security_universe_tags` | monthly.py |
| `price_ingestion` | yfinance (FMP fallback code exists but inert — no key held, see ADR-12) | `prices` | nightly.py, setup.py |
| `financial_ingestion` | yfinance | `financials` | nightly.py (weekly cadence) |
| `estimates_ingestion` (§22.3) | yfinance | `estimates` | monthly.py |
| `fred_ingestion` | FRED API | `fred_data` | weekly.py |
| `macro_regime` | `prices`, `fred_data` | `macro_signals` | weekly.py |
| `sector_rotation` | `prices` | `sector_ranks` | weekly.py |
| `security_trend` | `prices` | `security_trend` | nightly.py |
| `screener` | `security_trend`, `sector_ranks`, `financials`, `securities` | `screener_runs` (materialized) + JSON shortlist | weekly.py, on-demand |
| `ai/formatter` | screener JSON, `security_trend` | signal hash (computed) | MCP `store_thesis`, on-demand |
| `ai/thesis` | `theses` (cache check) | `theses` | MCP `store_thesis` call |
| `mcp_server` | DB (read-only), `ai/formatter` (for hash) | `theses` (via store_thesis), `screener_runs` (via run_screener_now) | Claude Code (on demand) |
| `performance` | `recommendations`, `prices` | `recommendations` | weekly.py |
| `thesis_integrity` | `security_trend`, `sector_ranks` | `alerts` | weekly.py |
| `earnings_calendar` | FMP API | `earnings_calendar` | weekly.py |
| `snapshot` | `macro_signals`, `sector_ranks`, `screener_runs`, `alerts`, `job_log` | `reports/output/YYYY-MM-DD-snapshot.md` | weekly.py |
| `digest` | all signal/screener/thesis/tracking tables | `reports/output/YYYY-MM-DD.{md,html,pdf}` | on-demand (Claude Code skill) |

---

## 3. Database Schema

Full DDL lives in `db/schema.sql`. Key tables below.

### Core tables

```sql
CREATE TABLE securities (
    ticker          TEXT PRIMARY KEY,
    name            TEXT NOT NULL,
    exchange        TEXT,
    sector          TEXT,
    industry        TEXT,
    market_cap_band TEXT,           -- micro / small / mid / large / mega
    security_type   TEXT NOT NULL,  -- equity / etf / adr / reit
    active          INTEGER NOT NULL DEFAULT 1,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

-- Many-to-many: ticker <-> universe membership
CREATE TABLE security_universe_tags (
    ticker      TEXT NOT NULL REFERENCES securities(ticker),
    tag         TEXT NOT NULL,      -- sp500 / russell1000 / russell3000 / all_us_equity / etf
    added_date  TEXT NOT NULL,
    PRIMARY KEY (ticker, tag)
);

CREATE TABLE prices (
    ticker      TEXT NOT NULL REFERENCES securities(ticker),
    date        TEXT NOT NULL,      -- ISO 8601: YYYY-MM-DD
    open        REAL,
    high        REAL,
    low         REAL,
    close       REAL,
    adj_close   REAL NOT NULL,
    volume      INTEGER,
    PRIMARY KEY (ticker, date)
);

CREATE TABLE financials (
    ticker          TEXT NOT NULL REFERENCES securities(ticker),
    period          TEXT NOT NULL,  -- e.g. 2024-Q3
    period_type     TEXT NOT NULL,  -- quarterly / ttm
    report_date     TEXT NOT NULL,
    revenue         REAL,
    gross_profit    REAL,
    ebitda          REAL,
    net_income      REAL,
    eps_basic       REAL,
    eps_diluted     REAL,
    fcf             REAL,
    total_debt      REAL,
    cash            REAL,
    pe_ttm          REAL,
    ev_ebitda_ttm   REAL,
    ev_revenue_ttm  REAL,
    p_fcf_ttm       REAL,
    PRIMARY KEY (ticker, period, period_type)
);

CREATE TABLE estimates (
    ticker          TEXT NOT NULL REFERENCES securities(ticker),
    period_type     TEXT NOT NULL,  -- next_quarter / next_year
    eps_est         REAL,
    revenue_est     REAL,
    updated_date    TEXT NOT NULL,
    PRIMARY KEY (ticker, period_type)
);

CREATE TABLE fred_data (
    date        TEXT NOT NULL,
    series_id   TEXT NOT NULL,      -- DGS10 / DGS2
    value       REAL,               -- NULL on non-business days
    PRIMARY KEY (date, series_id)
);
```

### Signal tables

```sql
CREATE TABLE macro_signals (
    date            TEXT PRIMARY KEY,
    spx_vs_200ma    INTEGER,        -- 1 = above, 0 = below
    breadth_pct     REAL,           -- % S&P 500 stocks above 50MA
    vix             REAL,
    yield_curve     REAL,           -- DGS10 - DGS2
    hy_spread       REAL,           -- HYG-derived proxy
    regime_score    INTEGER,        -- 0–5
    regime          TEXT,           -- Risk-On / Neutral / Risk-Off
    factors_used    INTEGER         -- 4 if FRED unavailable, else 5
);

CREATE TABLE sector_ranks (
    date            TEXT NOT NULL,
    sector          TEXT NOT NULL,
    rs_4w           REAL,
    rs_13w          REAL,
    rs_26w          REAL,
    composite_score REAL,
    rank            INTEGER,
    rank_change     INTEGER,        -- positive = improving vs prior week
    PRIMARY KEY (date, sector)
);

CREATE TABLE security_trend (
    date            TEXT NOT NULL,
    ticker          TEXT NOT NULL REFERENCES securities(ticker),
    above_50ma      INTEGER,        -- 1 / 0
    above_200ma     INTEGER,        -- 1 / 0
    ma_alignment    INTEGER,        -- 1 if 50MA > 200MA
    rsi             REAL,
    macd_signal     TEXT,           -- bullish / bearish / neutral
    rs_vs_sector    REAL,           -- 13w RS ratio vs sector ETF
    PRIMARY KEY (date, ticker)
);
```

### Application tables

```sql
-- Materialized screener output — written by weekly pipeline, read by MCP get_screener_output
CREATE TABLE screener_runs (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    run_date        TEXT NOT NULL,       -- ISO 8601: YYYY-MM-DD
    profile         TEXT NOT NULL,       -- e.g. growth_momentum
    shortlist_json  TEXT NOT NULL,       -- JSON array of shortlist rows (full signal snapshot)
    computed_at     TEXT NOT NULL,       -- UTC timestamp of when this run was written
    UNIQUE (run_date, profile)
);

CREATE TABLE theses (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker          TEXT NOT NULL REFERENCES securities(ticker),
    date            TEXT NOT NULL,
    signal_hash     TEXT NOT NULL,
    thesis_text     TEXT NOT NULL,
    UNIQUE (ticker, signal_hash)    -- cache key: no regen if hash unchanged
);

CREATE TABLE recommendations (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker          TEXT NOT NULL REFERENCES securities(ticker),
    entry_date      TEXT NOT NULL,
    entry_price     REAL NOT NULL,
    exit_date       TEXT,           -- NULL = still active
    exit_price      REAL,
    return_pct      REAL,
    spy_return_pct  REAL,
    UNIQUE (ticker, entry_date)
);

CREATE TABLE earnings_calendar (
    ticker              TEXT PRIMARY KEY REFERENCES securities(ticker),
    next_earnings_date  TEXT,
    source              TEXT,
    updated_date        TEXT NOT NULL
);

CREATE TABLE alerts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    date        TEXT NOT NULL,
    ticker      TEXT,
    alert_type  TEXT NOT NULL,      -- data_gap / job_failure / thesis_integrity / api_error
    message     TEXT NOT NULL,
    delivered   INTEGER DEFAULT 0
);

CREATE TABLE job_log (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    job_name        TEXT NOT NULL,
    run_date        TEXT NOT NULL,
    status          TEXT NOT NULL,  -- success / failure / partial
    rows_processed  INTEGER,
    duration_ms     INTEGER,
    error_message   TEXT
);
```

### Indexes

```sql
CREATE INDEX idx_prices_ticker_date   ON prices(ticker, date DESC);
CREATE INDEX idx_financials_ticker    ON financials(ticker, period_type);
CREATE INDEX idx_security_trend_date  ON security_trend(date DESC, ticker);
CREATE INDEX idx_sector_ranks_date    ON sector_ranks(date DESC);
CREATE INDEX idx_theses_ticker        ON theses(ticker, date DESC);
CREATE INDEX idx_recommendations_open ON recommendations(ticker) WHERE exit_date IS NULL;
CREATE INDEX idx_alerts_undelivered   ON alerts(delivered) WHERE delivered = 0;
CREATE INDEX idx_fred_series          ON fred_data(series_id, date DESC);
```

---

## 4. Data Flow — Weekly Pipeline (Monday 7AM ET)

```
1. fred_ingestion.fetch_latest()
      └── writes fred_data (DGS10, DGS2)

2. macro_regime.compute(date)
      reads:  prices (SPY, ^VIX, HYG, all S&P 500 for breadth)
              fred_data (DGS10, DGS2)
      writes: macro_signals

3. sector_rotation.compute(date)
      reads:  prices (11 sector ETFs + SPY)
      writes: sector_ranks

4. screener.run(profile, date)
      reads:  security_trend (latest date), sector_ranks (latest date),
              financials (TTM), securities, security_universe_tags
      returns: shortlist[] — ranked signal snapshots, top N
      writes: screener_runs (materialized; read by MCP get_screener_output)

5. performance.update(date)   ← (thesis generation removed from pipeline; now on-demand via MCP)
      reads:  recommendations (open), prices (adj_close)
      writes: return_pct + spy_return_pct for all open positions
              new entry rows for first-time shortlist appearances
              exit rows for tickers absent 2+ consecutive weeks

6. thesis_integrity.check(shortlist, date)
      reads:  security_trend, sector_ranks, screener config invalidation rules
      writes: alerts (thesis_integrity type) for each triggered condition

7. earnings_calendar.refresh(shortlist_tickers)
      reads:  FMP earnings calendar API
      writes: earnings_calendar

8. snapshot.render(date)
      reads:  macro_signals, sector_ranks, screener_runs (latest),
              recommendations (entries ~4wk ago), alerts (undelivered),
              job_log (current week)
      writes: reports/output/YYYY-MM-DD-snapshot.md  (no AI theses)
      marks:  alerts.delivered = 1

--- On-demand (Claude Code via MCP, any time) ---

MCP: get_pipeline_health()
      reads:  alerts (delivered=0), job_log (last 7 rows)
      returns: pipeline status + undelivered alerts + data freshness

MCP: get_screener_output(date?)
      reads:  screener_runs (latest or specified date)
      returns: shortlist JSON + computed_at timestamp

MCP: store_thesis(ticker, thesis_text, as_of_date?)
      reads:  security_trend, sector_ranks, financials (to compute hash server-side)
      writes: theses (if hash not already present)
      returns: signal_hash stored, or cached thesis if hash matched
```

---

## 5. External API Integration

### Retry pattern — applied to all external API calls

```python
def fetch_with_retry(fetch_fn, *args, max_retries=3, backoff_base=2, **kwargs):
    for attempt in range(max_retries):
        try:
            return fetch_fn(*args, **kwargs)
        except RateLimitError:
            time.sleep(backoff_base ** attempt)
        except Exception as e:
            log_alert(alert_type="api_error", message=str(e))
            return None  # caller skips ticker and continues pipeline
    return None
```

### API summary

| API | Module | Auth env var | Fallback behaviour |
|-----|--------|-------------|-------------------|
| yfinance | price_ingestion | None | FMP prices per ticker |
| FMP | financial_ingestion, security_master, earnings_calendar | `FMP_API_KEY` | Log + skip; no halt |
| FRED | fred_ingestion | `FRED_API_KEY` | 4-factor macro score; caveat in snapshot |
| Anthropic | *(none — no direct API calls)* | *(not required)* | Analysis runs via Claude Code subscription |
| MCP | mcp_server (local) | None — stdio transport | If server not running, Claude Code tools return "MCP server unavailable" |

---

## 6. Scheduling

**Historical / superseded by §11 (launchd, ADR-11) — kept for reference only, never installed.**

```bash
# scheduler/crontab.txt
# Copy entries into: crontab -e

# Nightly: price update + daily signals (6:30 PM ET Mon–Fri)
30 18 * * 1-5  cd /path/to/investing-tool && python -m jobs.nightly >> logs/nightly.log 2>&1

# Weekly: full Monday pipeline + digest (7:00 AM ET Monday)
0 7 * * 1      cd /path/to/investing-tool && python -m jobs.weekly >> logs/weekly.log 2>&1

# Monthly: security master refresh (1st of month, 6:00 AM ET)
0 6 1 * *      cd /path/to/investing-tool && python -m jobs.monthly >> logs/monthly.log 2>&1
```

**Corrected 2026-08-19:** originally written as `python jobs/nightly.py` — that fails with
`ModuleNotFoundError` (config/db/data aren't importable that way; Python only adds the
*script's own* directory to sys.path, not the repo root). Must be `python -m jobs.nightly`
instead. This means even if this crontab had been installed as originally designed, every
run would have failed immediately — a second, independent reason nothing was ever running,
on top of §11.1's finding that it was never installed at all. `setup.py`'s own final log
message already used the correct `-m jobs.weekly` form, so the right convention existed
elsewhere in the codebase, just not applied here.

GitHub Actions alternative: `.github/workflows/` with `schedule: cron:` triggers and `secrets` for API keys.

---

## 7. Architecture Decision Records

### ADR-01 — SQLite with Postgres-compatible SQL
**Decision**: SQLite for local dev; all DDL written to Postgres standard (no SQLite-isms).
**Rationale**: Zero infrastructure for a solo local build. Postgres migration = connection string change only.
**Consequences**: No concurrent writes from multiple processes — acceptable since the pipeline is sequential.

---

### ADR-02 — Raw SQL via connection manager, no ORM
**Decision**: Thin `db/connection.py` over `sqlite3`; no SQLAlchemy ORM.
**Rationale**: Schema is fully defined upfront. ORM adds model classes and session overhead for no benefit on a well-defined, stable schema. Raw SQL is portable and keeps the Postgres path clear.
**Consequences**: No automatic migration tooling. Migrations tracked manually in `db/migrations/`.

---

### ADR-03 — yfinance primary, FMP fallback for prices
**Decision**: yfinance as default; FMP as per-ticker fallback on failure.
**Rationale**: yfinance is free and covers S&P 500 + ETFs. FMP is already paid (fundamentals) — price fallback adds no cost. Satisfies NF-08.
**Consequences**: yfinance is unofficial and can break on Yahoo Finance changes. FMP fallback mitigates per-ticker failures but not bulk rate-limiting events.

---

### ADR-04 — Jinja2 for snapshot and digest templating
**Decision**: Jinja2 templates for Markdown snapshot (automated) and full Markdown/HTML/PDF digest (on-demand).
**Rationale**: Separates layout from data. Same rendering path usable for both automated snapshot and on-demand full digest. HTML template is self-contained (inline CSS) and converts to PDF via `weasyprint`.
**Consequences**: PDF requires `weasyprint` system dependencies (libpango, libcairo). Must be documented in setup instructions. `snapshot.py` and `digest.py` both call the same Jinja2 render path with different template files.

---

### ADR-05 — On-demand thesis via MCP, not automated API calls
**Decision**: Thesis generation removed from the automated weekly pipeline. Theses are generated on demand when the user asks Claude Code, which calls the `store_thesis` MCP tool to persist them.
**Rationale**: No Anthropic API key is required — the user's Claude Code subscription is the AI layer. This eliminates the API cost and dependency while enabling richer on-demand analysis (DCF, comparisons, sector deep-dives) that the original fixed-prompt approach could not support.
**Consequences**: SC-1 (zero manual triggers) applies to data pipeline + screener snapshot only; thesis generation requires user initiation. `ai/thesis.py` is retained as a library for hash computation and cache lookup — it is called by the `store_thesis` MCP handler, not by `weekly.py`. `asyncio.gather()` parallel generation is no longer used in the automated path.

---

### ADR-06 — SHA256 signal hash for thesis cache invalidation
**Decision**: `signal_hash = SHA256(json.dumps(payload, sort_keys=True))` over fields: `ticker`, `above_50ma`, `above_200ma`, `ma_alignment`, `rsi`, `macd_signal`, `rs_vs_sector`, `sector_rank`, `ev_ebitda_ttm`, `revenue_growth_ttm`.
**Rationale**: Deterministic cache key — no regeneration if signals are unchanged (AI-03). `sort_keys=True` prevents field-order variance from producing different hashes.
**Consequences**: Any new field added to the Claude prompt must also be added to the hash or stale theses will be reused incorrectly.

---

### ADR-07 — pandas-ta for technical indicators
**Decision**: `pandas-ta` for RSI, MACD, and moving average calculations.
**Rationale**: Pure Python (no C build unlike `ta-lib`). Integrates directly with DataFrames. Covers all indicators in §2.6.
**Consequences**: Less battle-tested than `ta-lib` at scale. Unit tests must verify RSI and MACD outputs against known reference values.
**Superseded 2026-08-29 — see §16 (ADR-32).** `pandas-ta` cannot be installed at all on this project's Python 3.14 (a transitive dependency, `numba`, only supports `<3.14`) — found live when Week 4 build work actually started, not a hypothetical. Reversed to plain-pandas formulas, no third-party TA library.

---

### ADR-08 — MCP server as interactive analysis layer
**Decision**: Build a local MCP server (`mcp_server/server.py`) using stdio transport. Register in `.mcp.json` at project root. Expose 8 read tools + 1 write tool (`store_thesis`) + 1 refresh tool (`run_screener_now`). All read tool handlers use read-only SQLite connections; WAL mode on `research.db` allows concurrent reads during pipeline writes.
**Rationale**: The user has Claude Code but no Anthropic API key. MCP is the supported protocol for giving Claude Code access to local data sources. Coarse-grained tools (6–10 total) keep context window overhead minimal (~3,000–5,000 tokens of tool schemas). The `query_db(sql)` escape hatch allows ad-hoc queries without adding new tool definitions.
**Consequences**: MCP server must be running as a background process for Claude Code tools to function. If the server is not running, Claude Code operates on general knowledge only — no DB access. Startup is documented in `mcp_server/README.md` with a one-line launch command. Server process model: long-running daemon launched manually or via `launchd` on macOS. `store_thesis` computes signal hash server-side (not caller-supplied) to preserve ADR-06 cache integrity.

---

## 8. Error Handling Strategy

| Failure mode | Detection | Behaviour | Recorded in |
|--------------|-----------|-----------|-------------|
| yfinance fetch fails | Exception | FMP fallback; if both fail, skip ticker | `alerts` (data_gap) |
| FMP API 429 | HTTP 429 | Exponential backoff × 3; skip if still failing | `alerts` (api_error) |
| FRED API unavailable | Exception | 4-factor macro score; snapshot shows caveat | `alerts` (api_error) |
| MCP server not running | Claude Code tool call fails | Claude Code receives "MCP server unavailable" — user must start server manually | None (user-visible) |
| `store_thesis` hash mismatch | Signal hash validation in MCP handler | Return cached thesis if hash matches; write new thesis if hash differs | None |
| Ticker missing 2+ trading days | Gap detection in nightly.py | Flagged; surfaced in digest Pipeline Health | `alerts` (data_gap) |
| Job fails entirely | Unhandled exception | Logged as `failure`; next run retries cleanly (all writes are upserts) | `job_log` |
| DB write fails mid-job | Exception | Partial failure logged; re-run is safe | `job_log` |

**Principle**: No single-ticker failure halts the pipeline. Errors accumulate in `alerts` and `job_log` and are surfaced once per week in the digest Pipeline Health section.

---

## 9. Testing Strategy

| Layer | Scope | Tooling |
|-------|-------|---------|
| Unit | Signal calculations (RSI, MA, sector RS), regime scoring, hash computation, screener filter logic | `pytest` |
| Integration | DB read/write round-trips, yfinance + FMP response parsing, FRED fetch + storage | `pytest` + in-memory SQLite |
| End-to-end | Full weekly pipeline on fixture dataset (10 tickers, 1yr prices) — verify digest is generated | `pytest` + `tests/fixtures/` |
| Regression | Digest output for a known fixture date matches expected markdown snapshot | `pytest` + snapshot |

**Fixture data**: 10 S&P 500 tickers, 1yr daily prices, 4 quarters financials, stored as CSV + SQL inserts in `tests/fixtures/`. No live API calls in any test.

---

## 10. Performance Targets

| Operation | Target | Approach |
|-----------|--------|---------|
| Nightly job (500 tickers) | < 5 min | Batch yfinance calls; upsert only |
| Daily signal computation | < 60 sec | Vectorised pandas; no row loops |
| Screener on S&P 500 | < 10 sec | Single SQL JOIN; Python filter pass; result materialized to screener_runs |
| MCP read tools (all) | < 3 sec | Indexed DB reads; no computation in tool handlers |
| Full weekly pipeline (no AI) | < 5 min | Sequential jobs; screener + snapshot only |
| Any single DB query | < 1 sec | Covered by (ticker, date DESC) indexes |

---

## 11. Phase 1 Addendum (2026-08-19) — Security Master Foundation

The project's goal expanded from "one screener app" to "a security master foundation that supports multiple future applications" (see `pm/prd.md`, `pm/roadmap.md`). This addendum covers what changes architecturally to support that, without altering anything in §1–10 above — the original screener design remains valid as the first application built on top of this foundation.

### 11.1 Root cause: why automation stopped running

Investigated as part of this addendum. **§6 Scheduling above was always aspirational, never installed.** Concretely:
- `crontab -l` returns no crontab for the user — the cron entries in §6 were never copied in via `crontab -e`
- `scheduler/crontab.txt`, referenced in §6 and in `dev/dev-plan.md` task 7.6, does not exist as a file — the `scheduler/` directory is empty
- `jobs/weekly.py`, specced in `dev/tech-spec.md` §18, was never implemented
- `jobs/monthly.py`, referenced in §2 and §6 for security master refresh, was never implemented
- Only `jobs/nightly.py` and `jobs/financial_catchup.py` exist and were run manually; `job_log` shows the last successful `nightly` run was 2026-07-06 (44+ days stale as of this writing), consistent with manual-only invocation that stopped once regular check-ins stopped

**Conclusion:** there is nothing to "fix" in the sense of a regression — Week 7 of the original dev plan (pipeline orchestration + scheduling) was never finished. This addendum treats scheduling as net-new build work, not a bug fix.

**Second, independent finding (2026-08-19, during implementation):** even if §6's crontab had been installed, every run would have failed anyway — `python jobs/nightly.py` raises `ModuleNotFoundError` for `config`/`db`/`data` (confirmed by reproducing it), because Python only adds the *script's own directory* to `sys.path` when run that way, not the repo root. The correct invocation is `python -m jobs.nightly`. All three `launchd` plists in §11.4 and `scheduler/crontab.txt`'s historical reference in §6 use the corrected form.

### 11.2 Module structure additions

```
data/
├── security_master.py         # + load_all_us_equity(), load_all_us_etfs()
├── etf_info_ingestion.py      # NEW — fund/ETF metadata enrichment (Morningstar-style)
├── estimates_ingestion.py     # NEW — analyst estimates, populates existing `estimates` table
jobs/
├── nightly.py                 # unchanged
├── monthly.py                 # NEW — full-universe security master + fund enrichment + estimates refresh
├── health_check.py            # NEW — staleness alerting (§11.4 below)
                                # weekly.py (dev/tech-spec.md §18) is OUT of Phase 0 scope — it's the
                                # Screener & Digest app's orchestrator, built when that app phase starts
scheduler/
├── *.plist                     # NEW — nightly/monthly/health_check only; weekly deferred with jobs/weekly.py
```

### 11.3 Data source additions

| Source | Used for | Auth | Notes |
|--------|----------|------|-------|
| NASDAQ Trader `nasdaqlisted.txt` / `otherlisted.txt` | Full US equity + ETF universe (FR-001, FR-004) | None | Same pattern as `mjac-yue/investment-tool`'s `fetch_exchange_listed()`; pipe-delimited, footer row must be stripped |
| yfinance `Ticker(ticker).info` | Fund/ETF metadata enrichment (FR-005) | None (unofficial) | Same reliability caveats as ADR-03 — ticker-level failures expected, must not block the batch (see §11.5 ADR-10) |
| yfinance `Ticker(ticker).info` | Analyst estimates (FR-006) | None (unofficial) | Decided 2026-08-19: yfinance only, no FMP dependency — see ADR-12. Thinner field coverage than a dedicated estimates API, gated by yfinance's own rate-limit behavior instead of API tier |

### 11.4 Scheduling — corrected plan (launchd, per ADR-11)

Four jobs, four `.plist` files in `~/Library/LaunchAgents/`, each loaded once via `launchctl load <path>`. Naming convention: `com.cassiayue.investing-tool.<job>.plist`.

```xml
<!-- ~/Library/LaunchAgents/com.cassiayue.investing-tool.nightly.plist -->
<!-- Nightly: price update + daily signals (6:30 PM local, Mon–Fri) -->
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>com.cassiayue.investing-tool.nightly</string>
  <key>ProgramArguments</key>
  <array>
    <string>/usr/bin/python3</string>
    <string>/path/to/investing-tool/jobs/nightly.py</string>
  </array>
  <key>WorkingDirectory</key><string>/path/to/investing-tool</string>
  <key>StandardOutPath</key><string>/path/to/investing-tool/logs/nightly.log</string>
  <key>StandardErrorPath</key><string>/path/to/investing-tool/logs/nightly.log</string>
  <key>StartCalendarInterval</key>
  <array>
    <dict><key>Weekday</key><integer>1</integer><key>Hour</key><integer>18</integer><key>Minute</key><integer>30</integer></dict>
    <dict><key>Weekday</key><integer>2</integer><key>Hour</key><integer>18</integer><key>Minute</key><integer>30</integer></dict>
    <dict><key>Weekday</key><integer>3</integer><key>Hour</key><integer>18</integer><key>Minute</key><integer>30</integer></dict>
    <dict><key>Weekday</key><integer>4</integer><key>Hour</key><integer>18</integer><key>Minute</key><integer>30</integer></dict>
    <dict><key>Weekday</key><integer>5</integer><key>Hour</key><integer>18</integer><key>Minute</key><integer>30</integer></dict>
  </array>
</dict>
</plist>
```

Same shape for the other two Phase 0 jobs, differing only in `Label`, the script path, and the `StartCalendarInterval` entries:
- **`monthly`** — day 1 of month, 6:00 AM (full security master refresh — all universes + fund enrichment + estimates)
- **`health_check`** — Mon–Fri, 7:00 PM (30 min after nightly's scheduled time)

(A fourth — `weekly`, Monday 7:00 AM, full pipeline + digest — follows the same pattern but is built when the Screener & Digest app phase starts, not here; see §11.2.)

**Catch-up behavior (ADR-11):** if the laptop is asleep or off at any of these times, `launchd` runs the missed job once as soon as the machine wakes — no cron-style silent skip. Combined with each job's own incremental/staleness-gated logic (already in place — `incremental_update()`, `financial_ingestion.py`'s `_STALE_DAYS`, `etf_info_ingestion.py`'s `fund_category_date` gate), a laptop that's been off for days will simply catch everything up to current on the next wake, exactly as requested — no special "catch-up mode" needs to be written into the job scripts themselves.

**New: `jobs/health_check.py`** — queries `job_log` for the most recent `run_date` per `job_name`; if `nightly` is >2 days stale or `weekly`/`monthly` are stale relative to their cadence, writes a `pipeline_stale` row to the existing `alerts` table (reusing the schema, no new table needed). This is the piece that was missing entirely before — §6's original design had no way to *notice* a silent outage, which is exactly what let the 44-day gap go undetected until this session's manual check. Note: since `launchd` itself now self-heals missed runs on wake, `health_check.py`'s job shrinks to "alert if something is *actually* broken" (e.g., the laptop was on and jobs still didn't run) rather than "alert because the laptop was asleep" — it should not fire false positives for ordinary overnight sleep.

**macOS note:** since this runs on a single local machine (not a server), consider `launchd` instead of cron for resilience across sleep/wake cycles — cron entries don't fire if the machine is asleep at the scheduled time, which is a real risk for a personal laptop. Captured as ADR-11 below; final choice deferred to implementation.

### 11.5 New Architecture Decision Records

**ADR-09 — NASDAQ Trader files as the full-market source, not FMP or an exchange API**
**Decision:** Source `all_us_equity` and the broad ETF universe from NASDAQ Trader's `nasdaqlisted.txt`/`otherlisted.txt`, not FMP's stock-list endpoint or a paid exchange data feed.
**Rationale:** No auth required, matches the pattern already proven to work in `mjac-yue/investment-tool`, and avoids adding FMP-tier dependency risk to a foundation that should work even if `FMP_API_KEY` is never obtained (currently unset per this session's memory notes).
**Consequences:** NASDAQ Trader's ticker formatting differs from iShares' (this session's dual-class ticker bug came from iShares CSVs specifically) — must independently verify NASDAQ Trader's own dual-class/suffix conventions rather than assuming the existing `_DUAL_CLASS_TICKER_FIX` table covers it.

**ADR-10 — yfinance `.info` per-ticker fallback pattern reused for fund enrichment**
**Decision:** `etf_info_ingestion.py` reuses the same per-ticker try/except-continue pattern already fixed in `price_ingestion.bulk_load()` this session (batch failure must not silently drop all tickers in the batch), plus mjac's stale-gate (`fund_category_date`) and per-ticker throttle.
**Rationale:** Same failure class already observed twice this session (yfinance batch/ticker-level unofficial-API instability) — reusing a proven pattern instead of writing new error handling from scratch.
**Consequences:** Full-universe fund enrichment (~5,000 tickers — 23 curated + ~4,922 broad `all_us_etf` + ~71 mutual funds, confirmed during the first real monthly run 2026-08-19) takes proportionally longer than the 23-ticker curated set (~75-90 min at ~90-100 tickers/min); needs its own stale-gate cadence (monthly, not nightly) — already how `refresh_etf_info()`'s 30-day gate and `jobs/monthly.py`'s cadence are designed.

**Explicit scope decision (confirmed by Cassia, 2026-08-19):** all ETFs stay in full scope for enrichment — no phased/limited rollout the way estimates and fundamentals are scoped to sp500/russell1000. The *only* intentionally limited universe is `mutual_fund` (the user-maintained `config/mutual_funds.txt` list, by design — there's no "all US mutual funds" loader, nor should there be one; mutual funds aren't exchange-traded/listed the way equities and ETFs are, so a NASDAQ-Trader-style full-market loader doesn't apply to them).

**ADR-11 — Scheduler mechanism: `launchd`, not cron (decided 2026-08-19)**
**Decision:** Use macOS `launchd` with `StartCalendarInterval`, not cron.
**Rationale:** Cassia's explicit requirement: "no worries when the laptop is off — when it's back on, just update." Cron silently *skips* a run if the machine is asleep/off at the scheduled time — there is no catch-up. `launchd`'s `StartCalendarInterval` has the opposite, documented behavior on macOS: if the machine was asleep/off through a scheduled time, `launchd` fires that job once as soon as the machine wakes, treating it as a missed event to catch up on. This is native OS behavior, not something the job scripts need to implement themselves.
**Consequences:**
- Each job (`nightly`, `monthly`, `health_check` — `weekly` deferred to the Screener & Digest app phase, see §11.2) needs its own `.plist` in `~/Library/LaunchAgents/`, not a single `crontab.txt` — see §11.4 for the concrete plist shape
- The ingestion functions' own incremental/staleness-gated logic (`incremental_update()`'s "from day after last stored date," `financial_ingestion.py`'s `_STALE_DAYS`, `etf_info_ingestion.py`'s `fund_category_date` gate) still does the *data* catch-up once a run fires — `launchd` only solves *triggering* the run; the ingestion code was already written to backfill whatever gap exists once it runs, no changes needed there
- `launchd` jobs must be loaded once via `launchctl load ~/Library/LaunchAgents/com.cassiayue.investing-tool.<job>.plist` — same one-time "actually install it" step that was skipped for cron in the original design (§11.1)

---

**ADR-12 — Yahoo Finance (yfinance) only; no FMP dependency**
**Decision (2026-08-19):** Drop FMP as a planned dependency for Phase 1. `estimates_ingestion.py` (§22.3) sources purely from `yfinance.Ticker(ticker).info`, not FMP's analyst-estimates endpoint. `FMP_API_KEY` will not be obtained.
**Rationale:** Avoids a paid-API dependency for a foundation meant to support multiple future applications — everything should work end-to-end on free, no-auth sources. `financial_ingestion.py` was already yfinance-only in practice (its own docstring says so) despite the original §2 module table listing "FMP API" — this decision makes that the explicit, permanent choice rather than a documentation gap.
**Consequences:**
- Estimates data is thinner than a dedicated analyst-estimates API (no per-analyst breakdown, no revision history) — accepted tradeoff
- The existing FMP fallback code in `price_ingestion.fetch_fmp_prices()` (ADR-03) stays in the codebase but is permanently inert without a key — the ~101 tickers in the `CRDO`→`DGII` batch-failure gap (found this session) will **not** self-heal via that path; recovering them now requires either a yfinance-only retry strategy (e.g., sequential per-ticker `yf.download` instead of a batched call) or accepting the gap
- `load_sp500()`'s FMP-primary path in `data/security_master.py` also stays permanently on its Wikipedia fallback — no change needed there since it already degrades gracefully

---

## 12. Phase 0.5 Addendum (2026-08-20) — Full-Universe Coverage Expansion

Confirmed by Cassia during a post-Phase-0 data-gap review: the security master should contain identity data, fundamentals/estimates, and price history for **all** securities in `securities` (~11,345 tickers), not just the `sp500 ∪ russell1000` subset (~1,025 tickers) Phase 0 delivered. This addendum covers the bug found during that review and the design for closing the coverage gap without tripping yfinance's unofficial rate limits. §1–11 above are unchanged.

### 12.1 Bug found: sector/industry silently wiped on every `monthly.py` run

Discovered during a live-DB gap review, not a regression report: `AAPL`, `MSFT`, `JPM`, `XOM` — core S&P 500 names — had **blank `sector`/`industry`**, `updated_at` = the same day as the most recent `monthly` run. Only 60/504 `sp500` and 118/1019 `russell1000` tickers retained any sector value at all.

**Root cause:** `refresh()` (`data/security_master.py:214-222`) does an unconditional `UPDATE ... SET sector=?, industry=?` from whatever the calling universe's loader returns. `jobs/monthly.py`'s `_UNIVERSES` loop runs `("sp500", "russell1000", "russell3000", "all_us_equity", "all_us_etf", "mutual_fund")` in that order. `all_us_equity`/`all_us_etf` are sourced from NASDAQ Trader files, which carry no sector/industry data at all — the loader explicitly returns `"sector": ""`. Because most `sp500`/Russell tickers are *also* members of `all_us_equity`, every monthly run writes good sector data early in the loop, then blanks it a few steps later in the same run. This has been happening since `all_us_equity` was added in Phase 0 — not "never populated," but "populated and erased monthly."

### 12.2 ADR-13 — Coalescing UPDATE instead of loader reordering

**Decision:** Change `refresh()`'s UPDATE to `sector = COALESCE(NULLIF(?, ''), sector)` (and same for `industry`), rather than fixing this by reordering `_UNIVERSES` so richer sources run last.
**Rationale:** Reordering only works as long as no future universe loader is added between the richer and poorer sources — it's a run-order contract with no enforcement. A coalescing write makes a blank value structurally unable to overwrite a real one, independent of call order, and generalizes to any future loader added to `_UNIVERSE_LOADERS`.
**Consequences:** One-time repair needed after deploy — re-run `refresh()` for `sp500`/`russell1000`/`russell3000` to restore the ~440 tickers wiped by the bug before the fix landed. No schema change.

### 12.3 ADR-14 — `market_cap`/`market_cap_band` sourced from data already fetched, zero new API calls

**Decision:** Populate `securities.market_cap` from the `market_cap` value `financial_ingestion.py:182-186` already computes locally (`price × sharesOutstanding` from the `t.info` call it already makes per ticker) and derive `market_cap_band` (micro/small/mid/large/mega) from standard thresholds in the same write, instead of adding a separate yfinance call.
**Rationale:** `financial_ingestion.py` already fetches `.info` per equity ticker for fundamentals; the market-cap figure is computed and then discarded (`db/schema.sql`'s `market_cap`/`market_cap_band` columns have been dead since the Phase 0 addendum added them in §22.6 of `dev/tech-spec.md` — nothing has ever written to them). Reusing an existing fetch avoids adding load to an already rate-limit-sensitive pipeline.
**Consequences:** Scoped to `security_type='equity'` only — ETFs/mutual funds have `aum` (already populated by `etf_info_ingestion.py`), not `market_cap`, so no change needed there.

### 12.4 ADR-15 — Fundamentals/estimates rotation moves from `monthly.py` to `nightly.py`, full equity universe, oldest-first

**Decision:** Expand `financial_ingestion.refresh()`/`estimates_ingestion.refresh()`'s ticker scope from `sp500 ∪ russell1000` (~1,025) to all active equities (~6,297), add a `max_tickers` budget to bound each run, order the input ticker list oldest-refreshed-first (NULL/never-fetched first), and move the call site from `jobs/monthly.py` (1 batch window/month) to `jobs/nightly.py` (~20 batch windows/month, Mon–Fri).
**Rationale:** Cassia's explicit call, given no faster/priority lane for `sp500`/`russell1000` (considered and rejected — "pool everything, oldest-first" was the simpler choice): a single unified staleness queue across all equities is easier to reason about than a two-speed system, and nightly cadence reaches full coverage in ~3-4 weeks at a conservative ~300-400 tickers/run rather than waiting on a single monthly window. The existing staleness-gate + budget-cutoff mechanism (`financial_ingestion.py:33-47`) already implements "rotate through in stable order, skip what's fresh" — this just widens its input and gives it a real ceiling and deterministic ordering.
**Consequences:** `sp500`/`russell1000` tickers may occasionally wait behind a backlog of never-before-fetched long-tail tickers immediately after this ships, since there's no priority lane — accepted tradeoff. `jobs/monthly.py` keeps security-master/ETF-info refresh (already unphased per ADR-10) but drops the fundamentals/estimates calls entirely.

### 12.5 ADR-16 — Price backfill via existing batched `yf.download()`, not a new throttling mechanism

**Decision:** Backfill full price history for the ~10,300 currently-uncovered tickers (`all_us_etf`, `mutual_fund`, non-Russell3000 equities) as a single one-time job using `price_ingestion.bulk_load()`'s existing 100-ticker-per-call `yf.download()` batching, then widen `nightly.py`'s `incremental_update()` ticker scope to the full active universe (~11,345) going forward.
**Rationale:** Unlike fundamentals/estimates (one `yf.Ticker()` call per ticker), `price_ingestion.py` already batches — the ~10,300-ticker backfill is ~103 batch calls, not 10,300 individual ones, and the nightly incremental step (one day's OHLCV per ticker) is ~114 batch calls/night. Both are low enough volume that the "spread over many nights" mitigation used for fundamentals isn't needed here; the batching already absorbs the rate-limit risk. Depth: full history (matching what `sp500`/Russell tickers already have back to 2021), not a shortened window, so lookback-dependent signals (200MA, 52-week range) work uniformly regardless of which universe a ticker originated from.
**Consequences:** Backfill job needs basic retry/backoff between batches as a safety margin, reusing the per-ticker try/except-continue pattern already fixed in `bulk_load()` (ADR-10). No new table or schema change — same `prices` table, just more rows.

### 12.6 Module structure changes

```
data/
├── security_master.py         # refresh() UPDATE changed to coalescing writes (§12.2)
├── financial_ingestion.py     # + persists market_cap/market_cap_band (§12.3)
jobs/
├── nightly.py                 # + fundamentals/estimates rotation (moved from monthly.py, §12.4);
│                               #   incremental_update() ticker scope widened to full universe (§12.5)
├── monthly.py                 # − fundamentals/estimates calls removed (moved to nightly.py)
scripts/ (or one-off, not scheduled)
├── backfill_prices.py          # NEW — one-time full-history backfill for ~10,300 tickers (§12.5)
```

---

## 13. Phase 0.6 Addendum (2026-08-25) — News Headline Ingestion & Sentiment

Pulled forward from `pm/brainstorm.md`'s "News/Sentiment Signal" (previously scoped Post-v1/P2) at Cassia's request — the current signal stack is entirely price + fundamentals, with no leading indicator. Scoped down from the original brainstorm note in two ways: (1) no shortlist mechanism exists yet (that's M1's screener), so this scopes to `sp500` instead; (2) sentiment classification runs through an interactive Claude Code session rather than an automated API call — see ADR-18.

### 13.1 ADR-17 — yfinance `Ticker.news` as the headline source, not NewsAPI

**Decision:** Fetch headlines via `yf.Ticker(ticker).news` (already a dependency, no new key) rather than NewsAPI's free tier (the brainstorm doc's original suggestion).
**Rationale:** Confirmed live (2026-08-25) that `.news` returns a usable shape — `content.title`, `content.summary`, `content.pubDate`, `content.provider.displayName`, `content.canonicalUrl.url`, keyed by a stable `id` — with zero new setup. Matches the project's established preference (ADR-09, ADR-12) for free, no-auth sources over adding a new API-key dependency.
**Consequences:** Coverage and depth are whatever Yahoo Finance surfaces per ticker (10 most recent stories observed in testing) — no control over source diversity the way a dedicated news aggregator would offer. Acceptable for a first pass; revisit if coverage proves too thin once this is in daily use.

### 13.2 ADR-18 — Sentiment classification via interactive Claude Code, not the Anthropic API

**Decision:** Headline sentiment/relevance classification happens when Cassia asks Claude Code to do it during a session — reading pending headlines from `news_headlines` and writing results back — not via a standalone `ANTHROPIC_API_KEY`-authenticated API call inside an unattended job.
**Rationale:** Explicit choice by Cassia ("I want something just through Claude Code") — avoids provisioning and paying for a separate Anthropic API key for a project that otherwise runs entirely on free, no-key data sources. `CLAUDE.md`'s "AI components" line (thesis generation, earnings summarization, news sentiment — all "Claude API") is reinterpreted for this feature as "Claude Code, invoked interactively" rather than a programmatic API integration.
**Consequences:** Classification is not real-time or guaranteed-fresh — headlines sit with `sentiment IS NULL` until a session classifies them. The "digest flag on spikes" and "sentiment trend in signal snapshot" ideas from the original brainstorm note depend on always-fresh classification and a digest system that doesn't exist yet (M1) — both explicitly deferred, not built here. This decision should be revisited if/when M1's automated weekly digest is built, since an unattended digest can't invoke an interactive Claude Code session.

### 13.3 ADR-19 — Scoped to `sp500`, not a shortlist or the full universe

**Decision:** `data/news_ingestion.py`'s nightly fetch targets the `sp500` tag (503 tickers), not the full active-equity universe (~6,297) and not a "shortlist" (doesn't exist yet).
**Rationale:** The original brainstorm note scoped this to screener shortlist names, which don't exist until M1's `screener.py` is built. `sp500` is the closest existing stand-in — liquid, well-covered names most likely to have meaningful news, without the wasted-call volume of scanning the full long-tail universe (most of which rarely has news worth surfacing, per the same reasoning already applied to `gap_detection()`'s priority-universe scoping in the Phase 0.5 addendum, §12.5).
**Consequences:** Once M1's screener produces a real shortlist, this should narrow further to just shortlisted names — smaller, more targeted, and better aligned with the original design intent. Tracked as follow-up work, not blocking this build.

### 13.4 Module structure

```
data/
├── news_ingestion.py           # NEW — fetches yf.Ticker(ticker).news, upserts into news_headlines;
│                                #   also exposes get_unclassified_headlines() / record_classification()
│                                #   for the interactive classification workflow (no automated caller)
jobs/
├── nightly.py                  # + new step: news_ingestion.refresh(sp500 tickers)
db/
├── schema.sql                  # + news_headlines table
```

---

## 14. Phase 0.7 Addendum (2026-08-25) — Structural Gaps: Security Profile, Corporate Actions, News Classification Depth

Triggered by Cassia's request to review the security master and news tables "from a structure standpoint" — i.e. schema-level gaps (missing columns/tables), not population-percentage gaps (already covered by §12/§13). Nine candidate items were identified; one (a permanent identifier independent of ticker, via ISIN/CUSIP) was investigated and rejected — see ADR-21. The remaining eight, plus a new `corporate_actions` table, are in scope here.

### 14.1 ADR-20 — Security profile fields sourced from the `.info` payload already fetched, zero new API calls

**Decision:** Add `country`, `currency`, `beta`, `shares_outstanding`, `listed_date` to `securities`, and extend `dividend_rate` (already present, previously fund-only) to also populate for equities. All six are written inside the existing `_update_info_derived_fields()` in `data/financial_ingestion.py`, from the same `.info` dict already fetched for every ticker in the nightly fundamentals rotation.
**Rationale:** Verified live (2026-08-25) that `.info` carries `country`, `currency`, `beta`, `sharesOutstanding`, and `firstTradeDateMilliseconds` (converted to `listed_date`) for AAPL. Same "zero new API calls" reasoning as ADR-14's `market_cap` decoupling — these fields ride an already-scheduled fetch instead of justifying a new one.
**Consequences:** Same coverage ceiling as every other `.info`-derived field (only populates once a ticker is reached by the fundamentals rotation, oldest-first, budget-capped) — no faster than `sector`/`market_cap` filled in. `dividend_rate` now has two writers (`etf_info_ingestion.py` for funds, `financial_ingestion.py` for equities) but they operate on disjoint `security_type` sets, so no coalescing conflict is expected; write only when the value is present (never null out a good value on a transient miss), matching the `market_cap` pattern.

### 14.2 ADR-21 — Permanent identifier (ISIN/CUSIP) investigated and rejected this round

**Decision:** Do not add an `isin` or `cusip` column or any fetching pipeline for them in this phase.
**Rationale:** `yf.Ticker(x).isin` was tested live against 8 well-known tickers. Only AAPL returned a real, checksum-valid ISIN (`US0378331005`, from which a valid CUSIP `037833100` can be derived — confirmed via the CUSIP mod-10 check-digit algorithm). MSFT, JPM, AMZN, TSLA, NVDA, and BRK-B all returned `"-"` (not found). GOOGL returned `CA02080M1005` — a Canadian-prefixed ISIN, which is wrong (Alphabet's real ISIN is `US02079K3059`), indicating a symbol-lookup collision rather than a missing-data gap. The call is also ~3x slower than `.info` (1.2s vs 0.44s), so it can't ride the existing per-ticker fetch the way ADR-20's fields do.
**Consequences:** The underlying problem this would have solved — ticker renames/reuse breaking continuity across time (e.g. FB→META) — remains unaddressed. Revisit only if it causes an actual incident (a real rename event creating confusion), and only with a more reliable identifier source than yfinance's `.isin` lookup.

### 14.3 ADR-22 — `corporate_actions` table scoped to splits + dividends; buybacks excluded

**Decision:** New `corporate_actions` table stores stock splits and dividend payments only, sourced from `yf.Ticker(x).actions` (one call returns both as a dated DataFrame). Buyback announcements are explicitly out of scope.
**Rationale:** Verified live that `.actions`/`.splits`/`.dividends` return real historical event data (confirmed against AAPL's known 2005/2014/2020 splits and recent quarterly dividends). No equivalent free data source exists for buyback announcements — consistent with ADR-12's no-paid-API stance, this isn't a data source the project will pay for just for this field.
**Consequences:** A `corporate_actions_attempted_at` column on `securities` and a new `data/corporate_actions_ingestion.py` module reuse the exact oldest-first/budget-capped rotation pattern from `financial_ingestion.py` (ADR-15), scoped to equity + ETF tickers (not macro indices or mutual funds, which don't split/pay per-share dividends the same way). `INSERT OR IGNORE` on `(ticker, action_date, action_type)` keeps re-runs idempotent, matching every other ingestion module in this project.

### 14.4 ADR-23 — `news_headlines` classification depth: `event_type`, `sentiment_score`, `dismissed`

**Decision:** Extend the interactive classification workflow (ADR-18) with three additions: (1) `event_type TEXT`, validated against a 10-value enum (`earnings, guidance, ma, regulatory, litigation, management, analyst_rating, product, macro, other`); (2) `sentiment_score REAL`, a continuous companion to the existing 3-value `sentiment` label; (3) `dismissed INTEGER NOT NULL DEFAULT 0`, a separate boolean rather than a 4th sentiment value, set via a new `dismiss_headline(ticker, story_id)` function that skips sentiment/event_type entirely.
**Rationale:** `event_type` and `sentiment_score` ride the same interactive classification pass Cassia already does under ADR-18 — no new workflow, just two more fields to fill in per headline. `dismissed` as a separate column (rather than folding "not relevant" into the sentiment enum) keeps `sentiment`/`sentiment_score` clean for any future trend computation (M1) that averages or slopes them — a 4th fake-sentiment value would force every future consumer to remember to filter it out.
**Consequences:** `get_unclassified_headlines()` must exclude `dismissed=1` rows (`AND dismissed=0`) in addition to the existing `sentiment IS NULL` and recency-window filters — otherwise a dismissed headline would keep resurfacing in the review queue, defeating the point of dismissing it. `record_classification()`'s signature grows to include `event_type` and `sentiment_score`, both required alongside the existing `sentiment`/`relevance` params.

### 14.5 Module structure

```
data/
├── financial_ingestion.py       # MODIFIED — _update_info_derived_fields() also writes
│                                 #   country/currency/beta/shares_outstanding/listed_date/
│                                 #   dividend_rate (equities) from the already-fetched .info dict
├── corporate_actions_ingestion.py  # NEW — fetches yf.Ticker(x).actions (splits + dividends),
│                                 #   same oldest-first/attempted_at rotation as financial_ingestion.py
├── news_ingestion.py             # MODIFIED — record_classification() gains event_type/sentiment_score;
│                                 #   new dismiss_headline(); get_unclassified_headlines() excludes dismissed=1
jobs/
├── nightly.py                    # + new budget-capped step: corporate_actions_ingestion.refresh()
db/
├── schema.sql                    # + securities: country, currency, beta, shares_outstanding, listed_date,
│                                 #   corporate_actions_attempted_at
│                                 # + corporate_actions table
│                                 # + news_headlines: event_type, sentiment_score, dismissed
```

## 15. Decision Support Addendum (2026-08-26) — Portfolio Recommendation via Modern Portfolio Theory

Scoped per `pm/prd.md`'s "PRD Addendum — Decision Support" (2026-08-26, v2). Runs in parallel with the Screener & Digest application phase (M1), not queued behind it — its dependencies (`prices`, `portfolio_positions`, `fred_data`) are all already live. Scoped to Cassia's own account; her parents' accounts remain a separate, distinct roadmap item, not folded into this one. Expanded from a single-stock risk/sizing tool (ADR-24–27, retained below) into a full questionnaire-driven portfolio recommendation (ADR-28–31, new) after Cassia asked for the bigger version, grounded in the two-fund separation theorem.

### 15.1 ADR-24 — Adopt `portfolio/position_sizing.py` and its existing test suite as-is; no rewrite

**Decision:** Formally commit the untracked `portfolio/position_sizing.py` (`build_allocation()`, `check_positions()`, `close_position()`) and `tests/unit/test_position_sizing.py` unchanged.
**Rationale:** Both files already existed, untracked, from a prior independent attempt at this same problem (dated July, predating this project's active build phase — see PRD Problem Statement). Verified live 2026-08-26: all 11 existing tests pass as-is against the current schema, with zero code changes required. `portfolio_positions`'s columns (`target_weight`, `entry_price`, `shares`, `stop_loss_price`, `rebalance_band_pct`, `status`, etc.) already match the module's read/write patterns exactly.
**Consequences:** Position sizing, stop-loss flagging, and rebalance-drift flagging (PRD FR-003/FR-004) require no new build work — only adoption. The only genuinely new code this initiative needs is the risk/return metrics module (ADR-25).

### 15.2 ADR-25 — Statistical risk metrics computed directly via pandas/numpy from `prices`; no new dependency

**Decision:** Volatility, max drawdown, beta vs. SPY, Sharpe, Sortino, and pairwise correlation are computed with plain pandas/numpy math in a new `portfolio/risk_metrics.py`. No TA/quant library (`empyrical`, `quantstats`, etc.) is added.
**Rationale:** Only five well-defined formulas are needed, each a straightforward function of daily returns; `numpy`/`scipy` are already installed (verified 2026-08-26 — both ship as pandas dependencies already in use). A dedicated library would be overkill for this scope and adds a dependency for functionality this project can implement directly in ~80 lines. (`signals/security_trend.py`'s MA/RSI/MACD — Week 4 — later also went plain-pandas rather than a dependency; see §16, ADR-32.)
**Consequences:** Formulas must be tested against hand-calculated reference values (see `dev/tech-spec.md` §26.5) since there's no library to trust them against. Sharpe/Sortino use the actual risk-free rate (ADR-30), not a placeholder — superseded from this ADR's original 0%-placeholder consequence once the recommendation feature (ADR-28) made a real rate a hard requirement rather than a nice-to-have.

### 15.3 ADR-26 — Interactive-only access; no automated job or digest wiring in this round

**Decision:** `risk_metrics.py` and `position_sizing.py` are called directly (e.g. from a Claude Code session) — not wired into `jobs/nightly.py` or any scheduled job. No automated writes beyond `build_allocation()`'s explicit, manually-triggered call.
**Rationale:** Mirrors ADR-18's interactive-not-automated pattern for news classification — sizing and committing a position is inherently a human-judgment step, not something that should run unattended. Digest integration (PRD FR-007) is explicitly deferred until `reports/digest.py` (Week 7) exists.
**Consequences:** No new `jobs/` file, no new `job_log` entries, no staleness/health-check monitoring needed — this feature has no scheduled cadence to go stale.

### 15.4 ADR-27 — 60-trading-day minimum history; explicit `None` instead of a number computed on too little data

**Decision:** Any metric (`compute_risk_profile()`, `compute_correlation()`, the internal beta helper) that would be computed on fewer than 60 aligned trading days returns `None` — for `compute_risk_profile()`, the whole result is `None`; for `compute_correlation()`, only that ticker's entry in the result dict is `None`.
**Rationale:** Consistent with the skip-logic pattern already planned for `signals/security_trend.py` (`dev/dev-plan.md` Week 4.1) — a volatility or beta figure computed on 10 days of data is misleading, not just imprecise, and a decision-support tool showing a falsely-confident number is worse than showing nothing.
**Consequences:** Callers (interactive sessions, and eventually the digest) must handle `None` gracefully in display logic — documented in every function's docstring, not left implicit.

### 15.5 ADR-28 — Two-fund separation theorem as the explicit architecture: one optimal risky portfolio, a rules-based investor-specific split

**Decision:** The recommendation is built from two independent layers: (1) a single "optimal risky portfolio" — the max-Sharpe (tangency) portfolio over a candidate set, computed once per candidate-set/date, identical for every investor; (2) a rules-based lookup (`portfolio/allocation_rules.py`) mapping risk tolerance + horizon to the *fraction* of capital split between that risky portfolio and the risk-free asset. Layer 2 never changes layer 1's composition.
**Rationale:** This is the literal two-fund separation theorem from Modern Portfolio Theory, not an approximation — risk tolerance is a preference question (which optimization can't answer for someone), while "what's the best available risky portfolio" is an optimization question (which a rules table shouldn't try to answer). Keeping them as two independent modules mirrors that theoretical separation directly, and keeps each piece independently testable.
**Consequences:** `portfolio/recommend.py` is a thin orchestrator over `allocation_rules.py` (the split) and `optimizer.py` (the risky portfolio) — it contains no risk/optimization logic of its own, only composition. Any future addition of more candidate sets, more risk-tolerance buckets, or a different optimization objective is isolated to one layer without touching the other.

### 15.6 ADR-29 — Optimizer solved via `scipy.optimize`, long-only, no default position cap; default candidate set is the 11 sector ETFs

**Decision:** The optimal risky portfolio is computed by maximizing Sharpe ratio via `scipy.optimize.minimize` (SLSQP), subject to weights summing to 1 and long-only (`0 ≤ w ≤ max_weight`), with `max_weight` defaulting to `1.0` — i.e. no cap beyond long-only by default. The candidate set defaults to `config.SECTOR_ETFS`'s 11 sector ETFs, with an explicit override parameter for a caller-supplied list.
**Rationale:** `scipy` is already installed — no new dependency (a `cvxpy`-style dedicated convex-optimization library was considered and rejected as unnecessary for a problem this small). A per-position cap (originally proposed at 0.35, as a guardrail against mean-variance optimization's known sensitivity to estimation error in returns/covariances — the "error-maximizing" critique) was explicitly rejected by Cassia in favor of letting the optimizer's output stand unconstrained: "let the math decide." The `max_weight` parameter is retained (not removed) so a cap can still be applied by an explicit caller — the *default* is simply no cap.
**Consequences:** With 11 correlated sector ETFs and roughly a year of daily history, the unconstrained optimizer can legitimately concentrate heavily into one or two sectors if that's what the estimated inputs favor — including, in principle, a 100%-single-ETF result. This is accepted as the intended behavior, not a bug: the recommendation reflects what the math says is optimal given the data, full stop. Optimizing over the full ~11,000-ticker security master remains out of scope until a smaller, deliberate candidate set exists (PRD Non-Goals) — that constraint is about optimizer *stability at scale*, not about limiting concentration, which is now explicitly not guarded against. If fewer than 2 candidates have sufficient aligned price history, the optimizer returns `None` and the recommendation falls back to 100% risk-free rather than erroring.

**Default-candidate-set portion superseded 2026-09-01 — see §19 (ADR-42).** The `scipy.optimize`/no-position-cap decisions above remain accurate and unchanged; only "the candidate set defaults to `config.SECTOR_ETFS`'s 11 sector ETFs" is reversed — a live run concentrated ~94% into Healthcare+Energy+Tech, which is a sector-momentum bet, not a diversified strategic asset allocation. The default now comes from `config.ASSET_CLASS_ETFS` instead.

### 15.7 ADR-30 — Real risk-free rate from `data/fred_ingestion.py`'s existing short-rate series

**Decision:** A new `get_risk_free_rate(as_of_date)` function in `data/fred_ingestion.py` returns the latest short-term rate (as of a date) as a decimal, reusing the exact series selection `get_yield_curve()` already uses for its "short" leg (`^IRX` via yfinance, or FRED's `DGS2` if `FRED_API_KEY` is set) — no new data source, no new ingestion code. Used by both `risk_metrics.py` (Sharpe/Sortino) and `optimizer.py` (the tangency-portfolio calculation itself, not just its Sharpe reporting).
**Rationale:** `fred_data` already carries this data; the only gap was a read function. Reusing `get_yield_curve()`'s exact series choice (rather than adding a new FRED series like `DTB3`, the textbook-precise 3-month bill under the FRED path) keeps this to zero new ingestion — accepted as a pragmatic v1 tradeoff (see PRD Dependencies & Risks; `^IRX`, the default no-FRED-key path, *is* already a true 3-month bill, so this mismatch only affects the optional `FRED_API_KEY` path).
**Consequences:** If no rate is available at all (empty `fred_data`), `get_risk_free_rate()` returns `None`, and callers fall back to `0.0` with a logged warning rather than failing — consistent with this project's general degrade-gracefully-don't-crash discipline.

### 15.8 ADR-31 — Fix a discovered automation gap: wire `fred_ingestion.fetch_latest()` into `jobs/nightly.py`

**Decision:** Add a new, unbudgeted (cheap, ticker-count-independent) step to `jobs/nightly.py` that calls `fred_ingestion.fetch_latest()`, wrapped in the same try/except-sets-partial pattern as every other nightly step.
**Rationale:** Discovered while scoping this feature: `fred_ingestion` is currently called only once, from `setup.py`'s one-time bulk load — never from any recurring job. `fred_data` has been silently stale ever since (same class of gap as the Phase 1 PRD's 6-week nightly-automation outage). A "real" risk-free rate used in Sharpe ratios and portfolio optimization is only meaningful if it's actually current — this fix is a hard prerequisite for ADR-30 to deliver what it promises, not optional polish.
**Consequences:** One more small step in `jobs/nightly.py`; no new budget constant needed (the fetch is two small series, not a per-ticker rotation). `signals/macro_regime.py` (which also reads yield-curve data, per its F1/spread factors) benefits from the same freshness fix as a side effect, though it isn't itself wired into any job yet (a separate, pre-existing gap, out of scope here).

### 15.9 Module structure

```
portfolio/
├── position_sizing.py       # ADOPTED AS-IS — build_allocation(), check_positions(),
│                             #   close_position() — currently untracked, zero changes needed
├── risk_metrics.py           # NEW — compute_risk_profile(), compute_correlation(),
│                             #   check_concentration() — read-only, no writes; now uses
│                             #   the real risk-free rate (ADR-30) instead of a placeholder
├── allocation_rules.py       # NEW — recommend_split(risk_tolerance, horizon_years) -> float
│                             #   rules-based risky/risk-free split (ADR-28)
├── optimizer.py              # NEW — compute_optimal_risky_portfolio() — the tangency
│                             #   portfolio via scipy.optimize (ADR-29)
├── recommend.py              # NEW — recommend_portfolio() orchestrator, ties together
│                             #   allocation_rules + optimizer + position sizing (ADR-28)
data/
├── fred_ingestion.py          # MODIFIED — + get_risk_free_rate() (ADR-30)
jobs/
├── nightly.py                 # MODIFIED — + fred_ingestion.fetch_latest() step (ADR-31)
```
No changes to `db/schema.sql` or `db/connection.py` — this addendum is read/compute logic over data that already exists, plus one small fix to an existing ingestion job's wiring.

## 16. Security Trend Addendum (2026-08-29) — Plain-Pandas Technical Indicators

Scoped per `dev/tech-spec.md` §8 and `dev/dev-plan.md`'s Week 4 — Signals (Security Trend) tasks (4.1–4.4). Populates the pre-existing `security_trend` table (unchanged; see Phase 1 `db/schema.sql`) with moving-average structure, RSI, MACD, and relative strength vs. sector ETF for each ticker. This addendum exists because the technology named in the original spec — `pandas-ta` — turned out to be uninstallable on this project's runtime, discovered live at the start of Week 4 build work, not anticipated during original scoping.

### 16.1 ADR-32 — Plain-pandas technical indicators, not `pandas-ta`

**Decision:** Implement SMA, RSI, and MACD directly with plain `pandas` (`.rolling()` and `.ewm()`), replacing the `pandas-ta` dependency named in ADR-07. No new third-party TA/quant library is introduced in its place.

**Rationale:** `pandas-ta` cannot be installed on this project's Python 3.14.2 — confirmed live via `pip3 install pandas_ta`, which fails with `RuntimeError: Cannot install on Python version 3.14.2; only versions >=3.10,<3.14 are supported`, because its transitive dependency `numba` does not yet support 3.14. This is not a hypothetical constraint; it blocks Week 4 build work outright. Rather than pin the project to an older Python or vet a second alternative library, this reuses the precedent already established by ADR-25 (Decision Support's `risk_metrics.py`): well-defined statistical formulas are implemented directly against `pandas`/`numpy`, with correctness demonstrated by tests against independently-derived reference values, instead of adding a dependency for well-known math.

The three indicators, computed per ticker over the last 210 trading days of `adj_close` (unchanged from the existing spec — 210 days covers the 200-day MA plus MACD's ~35-day warmup):

- **SMA (50/200):** `df['adj_close'].rolling(window=50).mean()` and `.rolling(window=200).mean()`. `above_50ma`/`above_200ma`/`ma_alignment` are derived from the latest close vs. the last rolling value exactly as in the original spec — only the computation of the moving average itself changes.
- **RSI (14):** Wilder's smoothing, not a simple rolling mean of gains/losses — this is what `pandas-ta`'s default `rsi()` also uses, so the output is equivalent, not just "an RSI":
  ```python
  delta = df['adj_close'].diff()
  gain = delta.where(delta > 0, 0.0)
  loss = -delta.where(delta < 0, 0.0)
  avg_gain = gain.ewm(alpha=1/14, min_periods=14, adjust=False).mean()
  avg_loss = loss.ewm(alpha=1/14, min_periods=14, adjust=False).mean()
  rs = avg_gain / avg_loss
  rsi = 100 - (100 / (1 + rs))
  ```
- **MACD (12/26/9):** dual EMA, `adjust=False` (matches `pandas-ta`'s recursive/Wilder-style EMA, not pandas' default adjusted EMA — using `adjust=True` here would silently produce different values for the same window):
  ```python
  ema_fast = df['adj_close'].ewm(span=12, adjust=False).mean()
  ema_slow = df['adj_close'].ewm(span=26, adjust=False).mean()
  macd_line = ema_fast - ema_slow
  signal_line = macd_line.ewm(span=9, adjust=False).mean()
  macd_signal = 'bullish' if macd_line.iloc[-1] > signal_line.iloc[-1] else 'bearish'
  ```

All three formulas were run live against a synthetic 250-day price series during scoping to confirm they execute and produce plausible, non-NaN tail values before being written into this ADR.

**Consequences:** No new dependency; one less thing that can go uninstallable on a future Python bump. Unit tests (`tests/unit/test_security_trend.py`, task 4.3) must verify RSI and MACD outputs against independently hand-calculated or otherwise-derived reference values — the same rigor already established for `risk_metrics.py`/`optimizer.py` in the Decision Support addendum — rather than "compare to `pandas-ta` output," since `pandas-ta` cannot run in this environment to generate that comparison. The RS-vs-sector calculation (§8's step 5) is unaffected — it was already plain-pandas price-ratio arithmetic, not a `pandas-ta` call. ETF-ticker MACD/RS skip logic and the <60-trading-day skip logic (§8 edge cases) are unaffected by this change.

### 16.2 ADR-07 status

Superseded by ADR-32 above. See the superseded note appended to §7's ADR-07 entry.

## 17. Screener Addendum (2026-08-29) — Week 5, plus a discovered `jobs/weekly.py` gap

Scoped per `dev/tech-spec.md` §9-10 and `dev/dev-plan.md`'s Week 5 — Screener tasks. Builds `screener/explainer.py`, `screener/screener.py`, and the default `growth_momentum.yaml` profile against the `screener_runs`/`security_trend`/`sector_ranks`/`financials` tables that already exist (§2, §11, §14). This addendum also covers a structural gap found while scoping: `jobs/weekly.py` — named as the caller of `screener.run()` in §4's "Data Flow — Weekly Pipeline" — was never actually written, and neither `signals/macro_regime.py::compute()` nor `signals/sector_rotation.py::compute()` is called from any job. Both have been fully built and unit-tested since Week 3, but nothing has ever invoked them outside tests — the same class of gap as ADR-31's `fred_ingestion` finding and the Phase 1 PRD's original 6-week nightly-automation outage.

### 17.1 ADR-33 — Write `jobs/weekly.py`, wiring `sector_rotation.compute()` → `macro_regime.compute()` → `screener.run()`

**Decision:** Add `jobs/weekly.py`, following `jobs/nightly.py`'s exact structure (per-step `try/except Exception` → `job_status="partial"`, one `job_log` row per run) and a matching `launchd` plist (`scheduler/com.cassiayue.investing-tool.weekly.plist`, Monday 7:00 AM local time — per §4's "Weekly Pipeline (Monday 7AM ET)" header, using the same ET-equals-local-time convention already established by `nightly.plist`'s "6:30 PM local time").

**Rationale:** §4's original architecture already fully specifies this pipeline's steps 1-4 (fred fetch, macro regime, sector rotation, screener) — it was simply never implemented as an actual job. Confirmed live (not assumed) via `grep -rn "macro_regime\|sector_rotation" jobs/` returning zero call sites outside `jobs/nightly.py`'s doc-comment mentions, and `ls scheduler/` showing only `nightly`/`monthly`/`health-check` plists — `weekly` was never installed. Without this fix, `sector_ranks` — which the screener's own SQL joins against for `sector_rank_max`/`sector_rank_score` — would stay permanently empty in production, silently degrading two of the default profile's five ranking factors and one of its eight filters to a permanent no-op, exactly the kind of "looks done, isn't actually running" gap this project has hit twice before this session.

**Consequences:** §4's original step 1 (`fred_ingestion.fetch_latest()`) is dropped from `jobs/weekly.py` — it's now redundant with ADR-31's nightly wiring, which already guarantees `fred_data` freshness before this job runs. §4's steps 5-6 (`performance.update()`, `thesis_integrity.check()`) are not included either — those modules don't exist yet (later weeks); `jobs/weekly.py` will need a follow-up edit when they're built, the same incremental-wiring pattern `jobs/nightly.py` has already gone through across every phase this project has shipped.

### 17.2 ADR-34 — Screener candidate query joins on the latest available date, not an exact match

**Decision:** `screener.screener.py`'s candidate SQL joins `security_trend` and `sector_ranks` on `date = (SELECT MAX(date) FROM <table> WHERE date <= :as_of_date)`, not `tech-spec.md` §9's literal `st.date = :as_of_date` / `sr.date = :as_of_date`.

**Rationale:** `jobs/weekly.py` (ADR-33) runs Monday 7:00 AM, before market open — but `jobs/nightly.py` only writes `security_trend` rows dated with whatever `as_of_date` it ran under (i.e. Friday evening's run writes rows dated Friday; nothing writes a Monday-dated row until Monday evening). An exact `st.date = :as_of_date` join, called with `as_of_date` = the Monday morning the weekly job actually runs, would match zero `security_trend` rows every single week — an empty candidate set, every run, with no error raised to reveal it. `signals/macro_regime.py` and `signals/sector_rotation.py` already avoid this exact failure mode themselves (their own price-fetch helpers use `date <= ?`, never an exact match), so this fix brings `screener.py` in line with the pattern its own sibling signal modules already use, rather than introducing a new one.

**Consequences:** `sector_ranks` doesn't strictly need this same-run robustness — `jobs/weekly.py` writes it (via `sector_rotation.compute()`) immediately before `screener.run()` reads it, under the same `as_of_date` — but the fix is applied to both joins for consistency and so `screener.run()` stays correct if called standalone (ad hoc, or for a historical date) rather than only inside the exact sequence `jobs/weekly.py` happens to use. If both tables are completely empty (no row at all `<= as_of_date`), the `MAX(date)` subquery returns `NULL`, the join matches nothing, and `screener.run()` returns an empty shortlist rather than raising — consistent with this project's degrade-gracefully-don't-crash discipline (ADR-30's risk-free-rate fallback, `security_trend.py`'s per-ticker `try/except`).

## 18. Investor Profile v2 Addendum (2026-08-31) — Multi-Dimensional Risk Scoring, Goals, Versioned History

Scoped per `pm/prd.md`'s "PRD Addendum — Investor Profile v2" (2026-08-31). Replaces v1's `investor_profile` table and `portfolio/investor_profile.py`/`allocation_rules.py` interfaces entirely — not an additive change. Designed through a structured brainstorming session that included two independent domain-expert reviews (investment-advisory suitability practice; behavioral-finance/survey-methodology) before finalizing; both reviews' key findings are cited by name in the relevant ADRs below rather than summarized generically, so the rationale traces back to a concrete, checkable source.

### 18.1 ADR-35 — Two-dimensional risk score (tolerance × capacity), combined via `min()`, smoothed across versions

**Decision:** Replace v1's single self-picked `risk_tolerance` string (conservative/moderate/aggressive) with two independently-scored 0-100 dimensions — psychological **tolerance** (from `portfolio/risk_questionnaire.py`'s survey) and financial **capacity** (from a separate, deterministic-band survey) — combined via `effective_risk_score_raw = min(tolerance_score, capacity_score)`, then smoothed against the profile's prior version: `effective_risk_score = 0.6 * raw + 0.4 * prior` (first-ever version uses the raw score unmodified). The bound-by dimension (`"tolerance"` or `"capacity"`) is stored and surfaced, not hidden.

**Rationale:** The suitability review (see PRD addendum Appendix) confirmed tolerance/capacity separation and "more conservative wins" combining is not an invented rule — it mirrors the reasoning behind FinaMetrica's psychometric methodology and standard CFP-curriculum practice: never let stated risk appetite override financial ability to absorb loss, and never let strong finances override genuine psychological inability to tolerate volatility (which predicts panic-selling at the worst time). The smoothing term exists because the behavioral-finance review cited documented findings (Yao, Sharpe & Wang 2011; Bucciol & Miniaci 2011) that self-reported risk tolerance shifts with recent market conditions independent of any real change in the person — a single point-in-time re-take taken right after a crash or rally would otherwise fully swing the allocation on state-dependent noise, not a genuine change in risk profile.

**Consequences:** A profile's very first scoring has no prior version to smooth against, so `effective_risk_score = raw_effective` in that case only — this is the one place the smoothing formula branches. Surfacing `bound_by` means the tool must always display both sub-scores, not just the combined number, adding a small amount of presentation surface area but directly addressing the suitability review's transparency concern (silently applying `min()` without explanation risks the investor not understanding, disagreeing with, and eventually overriding or abandoning the recommendation).

### 18.2 ADR-36 — Three new append-only version tables replace the single mutable `investor_profile` row

**Decision:** Add `investor_profile_versions`, `investor_goal_versions`, and `goal_funding_checks` (see `pm/prd.md`'s Technical Considerations for full column lists) as insert-only tables — every profile re-scoring, every goal edit, and every funding-reconciliation check writes a new row; none of the three tables is ever the target of an `UPDATE` or `DELETE`. Drop the v1 `investor_profile` table entirely (not kept alongside).

**Rationale:** This follows the exact pattern this codebase already established for `sector_ranks` (date-keyed, append-only, `PRIMARY KEY (date, sector)`) rather than inventing a new one. `goal_funding_checks` specifically ties to the profile-version and goal-version IDs it was computed against (foreign keys to both), so a stored reconciliation result is traceable to exactly what inputs produced it — this was a deliberate choice over recomputing it fresh on every `recommend_portfolio()` call, since the reconciliation depends on market-derived return estimates that change daily independent of any real profile or goal edit; tying writes to actual version-change events (plus an explicit on-demand check) keeps the history meaningful rather than noisy.

**Consequences:** SQLite has no first-class immutability enforcement — "insert-only" is a codebase convention (no `UPDATE`/`DELETE` statements against these three tables anywhere in the code), not a database-level guarantee, the same tradeoff already accepted for `sector_ranks`. `investor_goals` was considered as a simpler mutable table (update-in-place, matching v1's `investor_profile` pattern) but rejected once Cassia asked for goal history explicitly during brainstorming — the extra `investor_goal_versions` row-per-edit cost is small for a single-user tool with an expected low edit frequency.

### 18.3 ADR-37 — Deterministic threshold-banded capacity scoring; frozen-wording tolerance survey, not re-derived per session

**Decision:** Capacity's four factors (income stability, emergency-fund months, dependents, debt-to-income) score via fixed threshold bands (e.g. DTI < 15% = 100, 15-35% = 70, 35-50% = 40, > 50% = 10), not a Likert "rate your agreement" scale. Tolerance's four scored items (plus the informational-only experience/objective questions) use **exact, frozen wording** stored as constants in `portfolio/risk_questionnaire.py` — the assistant must present them verbatim in every session, never paraphrase.

**Rationale:** The behavioral-finance review's single most load-bearing finding: the originally-proposed "the market fell 20%, what would you do?" hypothetical question is a well-documented unreliable question style (affective-forecasting/impact bias — people calmly answering a survey cannot accurately predict their reaction to a real, emotionally-charged loss; List & Gallet's hypothetical-bias meta-analysis finds the same pattern generally). Neither Grable & Lytton's validated 13-item scale nor FinaMetrica ask this style of question for exactly this reason. The replacement — recalled actual behavior ("what did you actually do in a real downturn you lived through?") falling back to a forced-choice trade-off (not another hypothetical) for investors with no relevant history — is better-grounded in the literature on past-behavior-predicts-future-behavior. Freezing wording addresses a second, separate finding: if the assistant paraphrases questions differently across sessions (a real risk in a chat-based, un-scripted interface), a score from month 1 and month 12 aren't measuring the same instrument, breaking the entire point of the versioned-history design (ADR-36). Capacity's deterministic bands were chosen over Likert scoring because capacity factors are objective, verifiable facts (income, savings, debt), not attitudes — a threshold rule is more defensible for a fact with a real right/wrong answer than a subjective agreement scale.

**Consequences:** The exact item wording (4 tolerance items, the forced-choice fallback, and the 4 capacity bands) is fully specified verbatim in `pm/prd.md` §10's "Frozen question bank" and must be copied as-is into `risk_questionnaire.py`, not re-derived during implementation. Investing experience and investment objective are asked but explicitly excluded from the scored sum — the behavioral review found self-reported experience correlates with overconfidence (Barber & Odean's "Boys Will Be Boys" finding on self-reported-experience-driven overtrading), not genuinely higher risk tolerance, so folding it into the score would reward overconfidence with a more aggressive allocation.

### 18.4 ADR-38 — Continuous risk-score-driven allocation curve, replacing the 3-bucket lookup, with a near-term hard ceiling

**Decision:** `allocation_rules.recommend_split()`'s signature changes from `(risk_tolerance: str, horizon_years: int) -> float` to `(effective_risk_score: float, horizon_years: float) -> float`. The 3-bucket dict (conservative=0.30/moderate=0.60/aggressive=0.90 base fraction) is replaced by `base_risky_fraction = 0.10 + (rounded_score / 100) * 0.85`, where `rounded_score` is `effective_risk_score` rounded to the nearest 5 (a deadband). Horizon adjustment becomes piecewise-linear through the same four anchor points the old discrete buckets used (0y: -0.20, 3y: -0.10, 7y: 0.0, 15y+: +0.10) instead of jumping between them. Goals with a derived horizon under 3 years get a hard ceiling of ~0.30 max risky fraction applied after the curve, regardless of the computed score-driven value. Final result is clamped to `[0.05, 0.95]`, unchanged from v1.

**Rationale:** Moving from 3 discrete buckets to a continuous score-driven curve directly serves the redesign's own goal of avoiding coarse self-selected categories, but the suitability review specifically warned this makes false precision *consequential* rather than cosmetic once a few points of score noise can move a continuous allocation — the rounding-to-nearest-5 deadband exists specifically to bound that. The near-term hard ceiling exists because the suitability review's single most direct critique of the whole design was that a shared, person-level score with only a horizon *adjustment* (rather than a hard floor/ceiling) would under-derisk near-term goals for anyone with a generally high score: "a house down payment due in 2 years should run near-cash exposure almost regardless of the person's overall risk persona, because the capacity to absorb loss for that specific pool of money is close to zero no matter how emotionally tolerant the person is generally" — mirroring how target-date/529 glide paths converge to conservative allocations near the goal date irrespective of family risk tolerance. Anchoring the piecewise-linear horizon adjustment at the old bucket boundaries (rather than picking new numbers) preserves v1's already-tuned behavior at those specific points while removing the cliff-edge jumps between them.

**Consequences:** The near-term ceiling is a hard cap applied *after* the continuous curve, not folded into the curve's own math — this means a goal's allocation can be discontinuous right at the 3-year boundary (a curve-computed 0.51 at 3.1 years vs. a ceiling-capped 0.30 at 2.9 years), a deliberate, accepted cliff at exactly one boundary rather than smoothing away all discreteness everywhere. `allocation_rules.py`'s public interface change means every caller (`recommend.py`, tests) must be updated in the same change — this is not an additive, backward-compatible edit.

### 18.5 ADR-39 — Goal funding reconciliation ("required risk") is deterministic, not simulated; Monte Carlo explicitly deferred

**Decision:** `check_goal_funding(goal_version, profile_version, as_of_date)` computes the single fixed annual return that would compound `capital_allocated` to `target_amount` by `target_date` (a compound-growth solve, not a simulation), compares it against the risky portfolio's estimated `expected_return` at the profile's effective risk score, and returns a warning if the goal is underfunded. This result is persisted to `goal_funding_checks` (ADR-36). Monte Carlo simulation (a probability-of-success estimate across many simulated return paths) is explicitly out of scope for this addendum — logged as a deferred follow-on decision, not silently dropped.

**Rationale:** The suitability review identified the missing "required risk / risk need" concept as a real gap (tolerance and capacity say what risk an investor *can* take; neither says what risk a goal *needs*) — this ADR adds that third leg as a reconciliation check, per Kitces' writing on risk tolerance vs. capacity vs. required risk. Monte Carlo was deliberately scoped out after direct discussion during brainstorming: it introduces its own real design decisions (return/volatility sampling model — historical bootstrap vs. parametric vs. block-bootstrap for autocorrelation; path count; how to handle multiple goals sharing one capital pool) that deserve their own brainstorming round rather than being bolted onto an already-substantial redesign. The goals data model this addendum builds (`target_amount`/`target_date`/`capital_allocated`, all real, already-collected fields) is exactly what a future Monte Carlo layer would need, so deferring it sequences the work correctly rather than creating rework later.

**Consequences:** The reconciliation is a single-point estimate, not a probability — it can say "you need 8.2% and your profile supports 6%" but not "you have a 72% chance of reaching this goal." This is an accepted, explicit limitation (see `pm/prd.md`'s Dependencies & Risks and Open Question #1), not an oversight. `check_goal_funding()`'s `supported_return` input depends on `optimizer.py`'s live expected-return estimate, so two calls on different days for the same goal/profile-version pair can legitimately produce different `goal_funding_checks` rows — this is intended (market conditions genuinely changed the answer), not a bug.

### 18.6 ADR-40 — Staleness/review triggers extend `jobs/health_check.py`'s existing pattern; alerts only, never automatic edits

**Decision:** Extend `jobs/health_check.py` with three new checks writing to the existing `alerts` table under three new `alert_type` values: `profile_review_due` (a profile's latest version is >12 months old), `goal_approaching` (any active goal's `target_date` is within 12-24 months), and `market_shock_review_suggested` (SPY's trailing-90-day return has moved >±15% since a profile's last stored `market_context` snapshot). No new table, no schema change to `alerts`.

**Rationale:** `health_check.py` already has exactly this shape of check (`_EXPECTED_CADENCE`, a job-name → max-staleness-days dict, checked daily) — extending it is more consistent than inventing a parallel mechanism. The three trigger types map directly to the behavioral-finance review's finding that a fixed calendar cadence alone is insufficient (self-reported risk tolerance is state-dependent on market conditions, not just elapsed time) and the suitability review's finding that goal-proximity is "essentially required, not a nice-to-have" given goals now carry real target dates.

**Consequences:** These are prompts only — none of the three triggers modifies `investor_profile_versions`, `investor_goal_versions`, or the allocation curve automatically, matching this codebase's existing, deliberate "no automated trading/sizing" design philosophy (position_sizing.check_positions() flags, never executes; this follows the same principle for profile/goal staleness).

### 18.7 ADR-41 (2026-09-01) — Multi-account support via `profile_name` convention; no access-control layer, ever

**Decision:** Support Cassia's own account and other accounts she personally manages (starting with her parents') using the exact same `profile_name`/`goal_name` scoping already built for §18.1-18.6 (e.g. `profile_name="parents-jean"` instead of only ever `"default"`) — no new table, no schema change, no authentication/authorization layer of any kind. The staleness check (ADR-40) is extended to loop over every distinct `profile_name` in `investor_profile_versions` rather than a single hardcoded name, and can report a rollup across all of them.

**Rationale:** A third domain-expert review (`pm/prd.md`'s Appendix) evaluated §18's design against a "financial advisor with a multi-client book" persona and correctly found that persona's requirements absent: client isolation, staff-access audit logging, delegated/joint access, client-facing document generation. Cassia clarified in response that this was never the target persona — the tool has exactly one operator (Cassia) across every account it manages, including her parents', with no second real person ever interacting with it directly. Given that, the reviewed gaps don't apply: there is no "another client" to isolate data from, because every account this tool ever manages belongs to the same trust boundary (one person's own judgment and access). Building access control for a threat model that doesn't exist would be pure, unjustified complexity — the opposite of this project's `CLAUDE.md`-stated preference for "only make changes that are directly requested or clearly necessary."

**Consequences:** Every account managed by this tool is equally readable/writable through the same functions, with zero enforcement preventing a mistake (e.g., accidentally passing the wrong `profile_name` and computing a recommendation against the wrong account's saved risk score) beyond ordinary code correctness — this is an accepted risk given the single-operator threat model, not an oversight. If a genuinely different person (not Cassia) ever needs to operate an account independently, this ADR would need to be revisited from scratch — it does not degrade gracefully into a multi-tenant design, it would need one built alongside it. Capacity questions (income, dependents, debt) must be answered about the actual account holder each time a profile version is saved — `save_profile_version()` has no mechanism to verify this (it persists whatever answers it's given), so this remains a usage discipline enforced by Cassia herself, not by code.

## 19. Asset-Class Allocation Addendum (2026-09-01)

Scoped per a direct conversation with Cassia (no separate PRD addendum — see `pm/prd.md`'s FR-006 note, updated in place rather than duplicated into a new addendum for a change this small).

### 19.1 ADR-42 — `recommend_portfolio()`'s default candidate set changed from sector ETFs to strategic asset classes

**Decision:** `portfolio/recommend.py`'s `_DEFAULT_CANDIDATES` now comes from a new `config.ASSET_CLASS_ETFS` map (US Large-Cap: VOO, US Mid-Cap: VO, US Small-Cap: VB, International Developed: VEA, Emerging Markets: VWO, US Bonds: BND, REITs: VNQ — all already ingested, no new data work) instead of `config.SECTOR_ETFS`'s 11 GICS sector ETFs (ADR-29, superseded in part — see §15.6). `optimizer.py` is untouched — it remains a pure ticker-in/weights-out optimizer with no concept of "asset class." `recommend.py` is the translation layer: it builds the optimizer's candidate list from `config.ASSET_CLASS_ETFS.values()`, and labels each returned position with both `asset_class` (via a reverse-lookup dict) and `ticker` — `asset_class` is `None` for any ticker outside the known map (e.g. a caller-supplied override).

**Rationale:** Reusing `config.SECTOR_ETFS` — built for `signals/sector_rotation.py`'s tactical sector-momentum ranking, a fundamentally different purpose — as the default input to a risk-based *strategic* allocation was conceptually wrong, not merely narrow. Confirmed live: a real recommendation run concentrated ~94% of the risky sleeve into Healthcare + Energy + Technology, which is a sector-momentum bet, not a diversified allocation across genuine asset classes. Cassia specifically requested the classic large-cap/mid-cap/small-cap/international/bonds asset-class breakdown (the traditional CFP-curriculum/Ibbotson-style strategic asset allocation model, as opposed to a simpler 3-4 fund total-market approach), with an explicit requirement that the asset-class abstraction be kept separate from which specific security represents it: `config.ASSET_CLASS_ETFS`'s values are documented as a representative pricing/optimization proxy only, not a purchase recommendation — selecting the actual best fund per slice (expense ratio, tax efficiency, what's already held) is called out as a separate, not-yet-built decision.

**Consequences:** `config.SECTOR_ETFS` itself, and every one of its existing consumers (`signals/sector_rotation.py`, `signals/security_trend.py`, `data/security_master.py`), are completely untouched — this change only affects `recommend.py`'s default. The `asset_class` key added to each position dict is purely additive (existing consumers checking `position["ticker"]`/`["weight"]`/`["dollar_amount"]` are unaffected). No schema change, no new dependency. `pm/prd.md`'s FR-006 (Decision Support addendum) is updated in place to reflect the new default, with a note pointing back to this ADR, rather than a full new PRD addendum — the change is small enough (one config swap + one output field) not to warrant duplicating the PRD's structure.
