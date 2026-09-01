-- Investment Tool — Database Schema
-- Postgres-compatible standard SQL (no SQLite-specific syntax)
-- All dates stored as ISO 8601 TEXT: YYYY-MM-DD
-- All booleans stored as INTEGER: 1 / 0
-- All writes use upsert — re-runs are always safe

PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

-- ─────────────────────────────────────────────────────────────────
-- UNIVERSE
-- ─────────────────────────────────────────────────────────────────

CREATE TABLE IF NOT EXISTS securities (
    ticker              TEXT PRIMARY KEY,
    name                TEXT NOT NULL,
    exchange            TEXT,
    sector              TEXT,
    industry            TEXT,
    market_cap_band     TEXT,           -- micro / small / mid / large / mega
    market_cap          REAL,           -- numeric market cap, distinct from the band above
    security_type       TEXT NOT NULL,  -- equity / etf / adr / reit / mutual_fund
    active              INTEGER NOT NULL DEFAULT 1,
    created_at          TEXT NOT NULL,
    updated_at          TEXT NOT NULL,
    -- Fund/ETF enrichment (Phase 1 addendum — data/etf_info_ingestion.py, yfinance-sourced per ADR-12)
    fund_category       TEXT,           -- Morningstar-style category, e.g. "Large Blend"
    fund_family         TEXT,           -- fund family / issuer, e.g. "Vanguard"
    ms_rating           INTEGER,        -- Morningstar overall rating, 1-5
    expense_ratio       REAL,
    aum                 REAL,           -- assets under management (USD)
    dividend_rate       REAL,
    inception_date      TEXT,
    description         TEXT,
    fund_category_date  TEXT,           -- stale-gate: last time fund enrichment was attempted for this ticker
    fundamentals_attempted_at TEXT,     -- stale-gate: last time financial_ingestion.refresh() attempted this ticker, success or failure
    estimates_attempted_at    TEXT,     -- stale-gate: last time estimates_ingestion.refresh() attempted this ticker, success or failure
    -- Security profile (Phase 0.7 addendum — sourced from the same .info dict already fetched by financial_ingestion.py)
    country                    TEXT,
    currency                   TEXT,
    beta                        REAL,
    shares_outstanding          REAL,
    listed_date                 TEXT,    -- first-trade date, from .info firstTradeDateMilliseconds
    corporate_actions_attempted_at TEXT  -- stale-gate: last time corporate_actions_ingestion.refresh() attempted this ticker, success or failure
);

-- Many-to-many: ticker <-> universe membership
-- A ticker can appear in multiple universes (e.g. sp500 + russell1000)
CREATE TABLE IF NOT EXISTS security_universe_tags (
    ticker      TEXT NOT NULL REFERENCES securities(ticker),
    tag         TEXT NOT NULL,      -- sp500 / russell1000 / russell3000 / all_us_equity / etf
    added_date  TEXT NOT NULL,
    PRIMARY KEY (ticker, tag)
);

-- ─────────────────────────────────────────────────────────────────
-- PRICE DATA
-- ─────────────────────────────────────────────────────────────────

CREATE TABLE IF NOT EXISTS prices (
    ticker      TEXT NOT NULL REFERENCES securities(ticker),
    date        TEXT NOT NULL,
    open        REAL,
    high        REAL,
    low         REAL,
    close       REAL,
    adj_close   REAL NOT NULL,
    volume      INTEGER,
    PRIMARY KEY (ticker, date)
);

CREATE TABLE IF NOT EXISTS options_chains (
    ticker              TEXT NOT NULL REFERENCES securities(ticker),
    expiration          TEXT NOT NULL,   -- YYYY-MM-DD
    option_type         TEXT NOT NULL,   -- call / put
    strike              REAL NOT NULL,
    last_price          REAL,
    bid                 REAL,
    ask                 REAL,
    volume              INTEGER,
    open_interest       INTEGER,
    implied_volatility  REAL,
    in_the_money        INTEGER,         -- 1 / 0
    snapshot_date       TEXT NOT NULL,   -- date this row was last refreshed
    PRIMARY KEY (ticker, expiration, option_type, strike)
);

-- ─────────────────────────────────────────────────────────────────
-- FUNDAMENTAL DATA
-- ─────────────────────────────────────────────────────────────────

CREATE TABLE IF NOT EXISTS financials (
    ticker              TEXT NOT NULL REFERENCES securities(ticker),
    period              TEXT NOT NULL,  -- e.g. 2024-Q3 or TTM
    period_type         TEXT NOT NULL,  -- quarterly / ttm
    report_date         TEXT NOT NULL,
    revenue             REAL,
    gross_profit        REAL,
    ebitda              REAL,
    net_income          REAL,
    eps_basic           REAL,
    eps_diluted         REAL,
    fcf                 REAL,
    total_debt          REAL,
    cash                REAL,
    pe_ttm              REAL,
    ev_ebitda_ttm       REAL,
    ev_revenue_ttm      REAL,
    p_fcf_ttm           REAL,
    revenue_growth_ttm  REAL,          -- YoY TTM revenue growth as decimal (0.23 = 23%)
    PRIMARY KEY (ticker, period, period_type)
);

CREATE TABLE IF NOT EXISTS estimates (
    ticker          TEXT NOT NULL REFERENCES securities(ticker),
    period_type     TEXT NOT NULL,  -- next_quarter / next_year
    eps_est         REAL,
    revenue_est     REAL,
    updated_date    TEXT NOT NULL,
    PRIMARY KEY (ticker, period_type)
);

-- ─────────────────────────────────────────────────────────────────
-- CORPORATE ACTIONS
-- ─────────────────────────────────────────────────────────────────

CREATE TABLE IF NOT EXISTS corporate_actions (
    ticker       TEXT NOT NULL REFERENCES securities(ticker),
    action_date  TEXT NOT NULL,        -- ISO date the split/dividend took effect
    action_type  TEXT NOT NULL,        -- split / dividend
    value        REAL NOT NULL,        -- split ratio (e.g. 4.0 for a 4:1 split) or dividend $/share
    fetched_at   TEXT NOT NULL,
    PRIMARY KEY (ticker, action_date, action_type)
);

-- ─────────────────────────────────────────────────────────────────
-- NEWS DATA
-- ─────────────────────────────────────────────────────────────────

CREATE TABLE IF NOT EXISTS news_headlines (
    ticker          TEXT NOT NULL REFERENCES securities(ticker),
    story_id        TEXT NOT NULL,        -- yfinance's content.id — stable across tickers sharing a story
    headline        TEXT NOT NULL,        -- content.title
    summary         TEXT,                 -- content.summary
    source          TEXT,                 -- content.provider.displayName
    url             TEXT,                 -- content.canonicalUrl.url
    published_at    TEXT NOT NULL,        -- content.pubDate, ISO 8601
    fetched_at      TEXT NOT NULL,
    sentiment       TEXT,                 -- positive / negative / neutral — NULL until classified
    relevance       REAL,                 -- 0.0-1.0 — NULL until classified
    classified_at   TEXT,                 -- NULL until classified
    event_type      TEXT,                 -- earnings/guidance/ma/regulatory/litigation/management/analyst_rating/product/macro/other
    sentiment_score REAL,                 -- -1.0 to 1.0, continuous companion to the sentiment label
    dismissed       INTEGER NOT NULL DEFAULT 0,  -- 1 = reviewed-and-not-relevant (noise), excluded from the classification queue
    PRIMARY KEY (ticker, story_id)
);

-- ─────────────────────────────────────────────────────────────────
-- MACRO DATA
-- ─────────────────────────────────────────────────────────────────

CREATE TABLE IF NOT EXISTS fred_data (
    date        TEXT NOT NULL,
    series_id   TEXT NOT NULL,      -- DGS10 / DGS2
    value       REAL,               -- NULL on non-business days ("." from FRED)
    PRIMARY KEY (date, series_id)
);

-- ─────────────────────────────────────────────────────────────────
-- SIGNAL TABLES
-- ─────────────────────────────────────────────────────────────────

CREATE TABLE IF NOT EXISTS macro_signals (
    date            TEXT PRIMARY KEY,
    spx_vs_200ma    INTEGER,        -- 1 = SPX above 200MA, 0 = below
    breadth_pct     REAL,           -- % of S&P 500 stocks above their 50MA
    vix             REAL,
    yield_curve     REAL,           -- DGS10 - DGS2 spread
    hy_spread       REAL,           -- HYG-derived proxy
    regime_score    INTEGER,        -- 0–5
    regime          TEXT,           -- Risk-On / Neutral / Risk-Off
    factors_used    INTEGER         -- 4 if FRED unavailable, else 5
);

CREATE TABLE IF NOT EXISTS sector_ranks (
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

CREATE TABLE IF NOT EXISTS security_trend (
    date            TEXT NOT NULL,
    ticker          TEXT NOT NULL REFERENCES securities(ticker),
    above_50ma      INTEGER,        -- 1 / 0
    above_200ma     INTEGER,        -- 1 / 0
    ma_alignment    INTEGER,        -- 1 if 50MA > 200MA (golden cross structure)
    rsi             REAL,           -- 14-period RSI
    macd_signal     TEXT,           -- bullish / bearish / neutral
    rs_vs_sector    REAL,           -- 13w RS ratio vs sector ETF (>1.0 = outperforming)
    PRIMARY KEY (date, ticker)
);

-- ─────────────────────────────────────────────────────────────────
-- SCREENER OUTPUT (MATERIALIZED)
-- Written by weekly pipeline; read by MCP get_screener_output tool.
-- Prevents re-running the full screener on every MCP tool call.
-- ─────────────────────────────────────────────────────────────────

CREATE TABLE IF NOT EXISTS screener_runs (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    run_date        TEXT NOT NULL,
    profile         TEXT NOT NULL,
    shortlist_json  TEXT NOT NULL,  -- JSON array of full shortlist rows
    computed_at     TEXT NOT NULL,  -- UTC ISO 8601 timestamp
    UNIQUE (run_date, profile)
);

-- ─────────────────────────────────────────────────────────────────
-- APPLICATION TABLES
-- ─────────────────────────────────────────────────────────────────

CREATE TABLE IF NOT EXISTS theses (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker          TEXT NOT NULL REFERENCES securities(ticker),
    date            TEXT NOT NULL,
    signal_hash     TEXT NOT NULL,
    thesis_text     TEXT NOT NULL,
    UNIQUE (ticker, signal_hash)    -- cache key: same hash = same thesis, no rewrite
);

CREATE TABLE IF NOT EXISTS recommendations (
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

CREATE TABLE IF NOT EXISTS earnings_calendar (
    ticker              TEXT PRIMARY KEY REFERENCES securities(ticker),
    next_earnings_date  TEXT,
    source              TEXT,
    updated_date        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS portfolio_positions (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    allocation_name     TEXT NOT NULL,      -- groups positions into a named basket, e.g. 'ai_infra_2026_07'
    ticker              TEXT NOT NULL REFERENCES securities(ticker),
    target_weight       REAL NOT NULL,      -- e.g. 0.25 = 25% of allocation_name's capital
    entry_date          TEXT NOT NULL,
    entry_price         REAL NOT NULL,
    shares              REAL NOT NULL,
    dollar_amount       REAL NOT NULL,      -- shares * entry_price at entry
    stop_loss_pct       REAL NOT NULL,      -- e.g. 0.25 = stop at 25% below entry
    stop_loss_price     REAL NOT NULL,
    rebalance_band_pct  REAL NOT NULL,      -- flag when current weight drifts this far (relative) from target
    status              TEXT NOT NULL DEFAULT 'open',  -- open / stopped_out / closed
    closed_date         TEXT,
    closed_price        REAL,
    UNIQUE (allocation_name, ticker)
);

CREATE TABLE IF NOT EXISTS investor_profile_versions (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    name                 TEXT NOT NULL,
    tolerance_score      REAL NOT NULL,
    capacity_score       REAL NOT NULL,
    effective_risk_score REAL NOT NULL,
    bound_by             TEXT NOT NULL,          -- 'tolerance' or 'capacity'
    experience_level     TEXT,                    -- informational only, not scored
    answers_json         TEXT NOT NULL,           -- raw Q->A capture, all questions incl. investment_objective
    market_context       REAL,                    -- trailing 13-week SPY return (decimal fraction) at scoring time
    created_at           TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS investor_goal_versions (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_name       TEXT NOT NULL,
    goal_name          TEXT NOT NULL,
    target_amount      REAL NOT NULL,
    target_date        TEXT NOT NULL,             -- ISO date; horizon_years is always derived, never stored
    capital_allocated  REAL NOT NULL,
    status             TEXT NOT NULL DEFAULT 'active',  -- active / achieved / abandoned
    created_at         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS goal_funding_checks (
    id                       INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_name             TEXT NOT NULL,
    goal_name                TEXT NOT NULL,
    profile_version_id       INTEGER NOT NULL REFERENCES investor_profile_versions(id),
    goal_version_id          INTEGER NOT NULL REFERENCES investor_goal_versions(id),
    as_of_date               TEXT NOT NULL,
    implied_required_return  REAL NOT NULL,
    supported_return         REAL,
    is_underfunded           INTEGER NOT NULL,     -- 0/1
    warning                  TEXT,
    created_at               TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS alerts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    date        TEXT NOT NULL,
    ticker      TEXT,               -- NULL for pipeline-level alerts
    alert_type  TEXT NOT NULL,      -- data_gap / job_failure / thesis_integrity / api_error
    message     TEXT NOT NULL,
    delivered   INTEGER DEFAULT 0   -- 0 = pending, 1 = included in snapshot/digest
);

CREATE TABLE IF NOT EXISTS job_log (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    job_name        TEXT NOT NULL,
    run_date        TEXT NOT NULL,
    status          TEXT NOT NULL,  -- success / failure / partial
    rows_processed  INTEGER,
    duration_ms     INTEGER,
    error_message   TEXT
);

-- ─────────────────────────────────────────────────────────────────
-- INDEXES
-- ─────────────────────────────────────────────────────────────────

CREATE INDEX IF NOT EXISTS idx_prices_ticker_date
    ON prices(ticker, date DESC);

CREATE INDEX IF NOT EXISTS idx_financials_ticker
    ON financials(ticker, period_type);

CREATE INDEX IF NOT EXISTS idx_security_trend_date
    ON security_trend(date DESC, ticker);

CREATE INDEX IF NOT EXISTS idx_sector_ranks_date
    ON sector_ranks(date DESC);

CREATE INDEX IF NOT EXISTS idx_theses_ticker
    ON theses(ticker, date DESC);

CREATE INDEX IF NOT EXISTS idx_recommendations_open
    ON recommendations(ticker) WHERE exit_date IS NULL;

CREATE INDEX IF NOT EXISTS idx_alerts_undelivered
    ON alerts(delivered) WHERE delivered = 0;

CREATE INDEX IF NOT EXISTS idx_portfolio_positions_open
    ON portfolio_positions(allocation_name) WHERE status = 'open';

CREATE INDEX IF NOT EXISTS idx_fred_series
    ON fred_data(series_id, date DESC);

CREATE INDEX IF NOT EXISTS idx_options_chains_ticker
    ON options_chains(ticker, expiration);

CREATE INDEX IF NOT EXISTS idx_options_chains_snapshot
    ON options_chains(snapshot_date DESC);

CREATE INDEX IF NOT EXISTS idx_screener_runs_date
    ON screener_runs(run_date DESC, profile);

CREATE INDEX IF NOT EXISTS idx_news_headlines_unclassified
    ON news_headlines(published_at) WHERE sentiment IS NULL;

CREATE INDEX IF NOT EXISTS idx_investor_profile_versions_name_date
    ON investor_profile_versions(name, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_investor_goal_versions_name_date
    ON investor_goal_versions(profile_name, goal_name, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_goal_funding_checks_name_date
    ON goal_funding_checks(profile_name, goal_name, created_at DESC);
