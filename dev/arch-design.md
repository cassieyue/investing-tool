# Architecture Design — Investment Tool
> Version: 1.1 | Created: 2026-06-22 | Updated: 2026-06-22 | Status: Active
> PRD: `pm/prd.md` v1.2 | Roadmap: `pm/roadmap.md`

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
| `security_master` | FMP API | `securities`, `security_universe_tags` | monthly.py |
| `price_ingestion` | yfinance / FMP | `prices` | nightly.py, setup.py |
| `financial_ingestion` | FMP API | `financials`, `estimates` | nightly.py (weekly cadence) |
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

```bash
# scheduler/crontab.txt
# Copy entries into: crontab -e

# Nightly: price update + daily signals (6:30 PM ET Mon–Fri)
30 18 * * 1-5  cd /path/to/investing-tool && python jobs/nightly.py >> logs/nightly.log 2>&1

# Weekly: full Monday pipeline + digest (7:00 AM ET Monday)
0 7 * * 1      cd /path/to/investing-tool && python jobs/weekly.py >> logs/weekly.log 2>&1

# Monthly: security master refresh (1st of month, 6:00 AM ET)
0 6 1 * *      cd /path/to/investing-tool && python jobs/monthly.py >> logs/monthly.log 2>&1
```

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
