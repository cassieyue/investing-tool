# Structural Gaps Implementation Plan — Security Profile, Corporate Actions, News Classification Depth

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Close three structural gaps identified in a review of the security master and news tables: (1) `securities` is missing several profile fields (`country`, `currency`, `beta`, `shares_outstanding`, `listed_date`) that are already present in the yfinance `.info` payload the pipeline fetches nightly but currently discards; (2) there is no `corporate_actions` table, so splits and dividend payments are invisible to the system even though they can silently distort price-based signals; (3) `news_headlines` classification is shallow — no event-type taxonomy, no continuous sentiment score, and no way to mark a headline as noise rather than genuinely neutral.

**Architecture:** Six small `ALTER TABLE`/new-column additions across `securities` and `news_headlines` (via `db/connection.py`'s existing `_COLUMN_MIGRATIONS` idempotent-migration mechanism), one new event-shaped table (`corporate_actions`, keyed by `(ticker, action_date, action_type)`), one extension to the existing `_update_info_derived_fields()` in `data/financial_ingestion.py` (zero new API calls — all six new `securities` fields are read from the same `.info` dict already fetched), one new ingestion module (`data/corporate_actions_ingestion.py`) following the exact fetch/upsert/per-ticker-isolate/stale-gate shape already used by `data/financial_ingestion.py` and `data/estimates_ingestion.py`, one new step wired into `jobs/nightly.py`, and two extensions to `data/news_ingestion.py` (`record_classification()` gains required `event_type`/`sentiment_score` params, plus a new `dismiss_headline()`).

**Tech Stack:** Python, SQLite, yfinance, pytest with `unittest.mock`.

**Spec:** `dev/arch-design.md` §14 (ADR-20 through ADR-23) and `dev/tech-spec.md` §25. Task tracker: `dev/dev-plan.md` "Phase 0.7" section (tasks 0.7.1–0.7.8, which this plan implements).

## Global Constraints

- No new third-party dependencies — `yfinance` is already a dependency.
- **Permanent identifier (ISIN/CUSIP) is explicitly out of scope** (ADR-21, rejected after live testing showed yfinance's `.isin` wrong or missing for 7 of 8 mega-cap tickers tested). Do not add an `isin`/`cusip` column in this plan.
- **Buyback announcements are explicitly out of scope** (ADR-22 — no free data source). `corporate_actions` covers splits and dividends only.
- All new ingestion code follows the existing per-ticker try/except-continue pattern — one ticker's failure must never abort the batch.
- All DB access goes through `db/connection.py`'s `execute`/`fetchone`/`fetchall`/`executemany` — no raw `sqlite3.connect()` calls in new code.
- Tests use the `tmp_db` fixture pattern already established in `tests/unit/test_estimates_ingestion.py`/`test_news_ingestion.py` (temp SQLite file + `patch.object(config, "DB_PATH", ...)`, mock `yfinance` via `patch.object(mod, "yf")`) — no network access in any unit test.
- **New columns must be added in both places**: `db/schema.sql`'s `CREATE TABLE` (for fresh databases) *and* `db/connection.py`'s `_COLUMN_MIGRATIONS` (so already-existing databases pick them up on the next `init_schema()` call — `CREATE TABLE IF NOT EXISTS` cannot retroactively add columns to a table that already exists). `corporate_actions` is a brand-new table, so it only needs the `schema.sql` `CREATE TABLE IF NOT EXISTS` — no migration entry.
- Wiring `corporate_actions_ingestion` into `jobs/nightly.py` must not introduce a real network call into any existing `test_nightly.py` test — any test that seeds an active equity/ETF ticker without mocking `jobs.nightly.corporate_actions_ingestion` will otherwise trigger a live `yf.Ticker(...).actions` call, because `_corporate_actions_ordered_tickers()` is *not* gated by `security_universe_tags` (unlike `get_active_tickers()`).

---

### Task 1: Schema changes — `securities`/`news_headlines` columns, new `corporate_actions` table

**Files:**
- Modify: `db/schema.sql`
- Modify: `db/connection.py`

**Interfaces:**
- Consumes: nothing.
- Produces: `securities` gains `country, currency, beta, shares_outstanding, listed_date, corporate_actions_attempted_at`; `news_headlines` gains `event_type, sentiment_score, dismissed`; new table `corporate_actions(ticker, action_date, action_type, value, fetched_at)` PK `(ticker, action_date, action_type)`. Task 2 writes the `securities` columns, Task 3 writes `corporate_actions`, Task 5 writes the `news_headlines` columns.

- [ ] **Step 1: Add the six `securities` columns to `schema.sql`**

In `db/schema.sql`, find the end of the `securities` `CREATE TABLE` (the last two lines before its closing `);`):

```sql
    fundamentals_attempted_at TEXT,     -- stale-gate: last time financial_ingestion.refresh() attempted this ticker, success or failure
    estimates_attempted_at    TEXT      -- stale-gate: last time estimates_ingestion.refresh() attempted this ticker, success or failure
);
```

Replace with:

```sql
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
```

- [ ] **Step 2: Add the `corporate_actions` table to `schema.sql`**

Immediately after the `estimates` table's closing `);` and before the `-- NEWS DATA` section header, insert a new section:

```sql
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
```

- [ ] **Step 3: Add the three `news_headlines` columns to `schema.sql`**

Find the `news_headlines` `CREATE TABLE` block:

```sql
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
    PRIMARY KEY (ticker, story_id)
);
```

Replace with:

```sql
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
```

- [ ] **Step 4: Add the migration entries to `db/connection.py`**

In `db/connection.py`, find `_COLUMN_MIGRATIONS`:

```python
_COLUMN_MIGRATIONS = {
    "securities": [
        ("market_cap", "REAL"),
        ("fund_category", "TEXT"),
        ("fund_family", "TEXT"),
        ("ms_rating", "INTEGER"),
        ("expense_ratio", "REAL"),
        ("aum", "REAL"),
        ("dividend_rate", "REAL"),
        ("inception_date", "TEXT"),
        ("description", "TEXT"),
        ("fund_category_date", "TEXT"),
        ("fundamentals_attempted_at", "TEXT"),
        ("estimates_attempted_at", "TEXT"),
    ],
}
```

Replace with:

```python
_COLUMN_MIGRATIONS = {
    "securities": [
        ("market_cap", "REAL"),
        ("fund_category", "TEXT"),
        ("fund_family", "TEXT"),
        ("ms_rating", "INTEGER"),
        ("expense_ratio", "REAL"),
        ("aum", "REAL"),
        ("dividend_rate", "REAL"),
        ("inception_date", "TEXT"),
        ("description", "TEXT"),
        ("fund_category_date", "TEXT"),
        ("fundamentals_attempted_at", "TEXT"),
        ("estimates_attempted_at", "TEXT"),
        ("country", "TEXT"),
        ("currency", "TEXT"),
        ("beta", "REAL"),
        ("shares_outstanding", "REAL"),
        ("listed_date", "TEXT"),
        ("corporate_actions_attempted_at", "TEXT"),
    ],
    "news_headlines": [
        ("event_type", "TEXT"),
        ("sentiment_score", "REAL"),
        ("dismissed", "INTEGER NOT NULL DEFAULT 0"),
    ],
}
```

- [ ] **Step 5: Verify the schema loads cleanly**

Run:
```bash
python3 -c "
from db import connection
connection.init_schema(db_path='/tmp/schema_check.db')
"
sqlite3 /tmp/schema_check.db "PRAGMA table_info(securities);" | tail -6
sqlite3 /tmp/schema_check.db "PRAGMA table_info(corporate_actions);"
sqlite3 /tmp/schema_check.db "PRAGMA table_info(news_headlines);" | tail -3
rm /tmp/schema_check.db
```
Expected: no errors; `securities`' last six columns are `country, currency, beta, shares_outstanding, listed_date, corporate_actions_attempted_at`; `corporate_actions` has the 5 columns from Step 2; `news_headlines`' last three columns are `event_type, sentiment_score, dismissed`.

Also verify the migration path works against a database created *before* this change (simulating an existing production DB):
```bash
python3 -c "
from db import connection
import sqlite3
# Simulate a pre-Phase-0.7 securities table missing the new columns
conn = sqlite3.connect('/tmp/premigration_check.db')
conn.execute('''CREATE TABLE securities (
    ticker TEXT PRIMARY KEY, name TEXT NOT NULL, security_type TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
)''')
conn.commit(); conn.close()
connection.init_schema(db_path='/tmp/premigration_check.db')
"
sqlite3 /tmp/premigration_check.db "PRAGMA table_info(securities);" | tail -6
rm /tmp/premigration_check.db
```
Expected: no errors — `_migrate_columns()` adds all six columns via `ALTER TABLE` to the pre-existing table.

- [ ] **Step 6: Commit**

```bash
git add db/schema.sql db/connection.py
git commit -m "feat: add securities profile columns, corporate_actions table, news_headlines classification columns"
```

---

### Task 2: Extend `_update_info_derived_fields()` to populate the new `securities` profile columns

**Files:**
- Modify: `data/financial_ingestion.py`
- Modify: `tests/unit/test_financial_ingestion.py`

**Interfaces:**
- Consumes: the `info` dict already fetched by `_refresh_one()` (no new API calls); `_safe_float()` and `_parse_earnings_date()`, both already defined in this module.
- Produces: no new public function — `_update_info_derived_fields(ticker, info)`'s existing signature and callers are unchanged; it now also writes `country`/`currency`/`beta`/`shares_outstanding`/`dividend_rate`/`listed_date` onto `securities`.

- [ ] **Step 1: Write the failing tests**

In `tests/unit/test_financial_ingestion.py`, add these tests after `test_update_info_derived_fields_skips_earnings_calendar_when_missing` (before the `# refresh() staleness gate...` section divider):

```python
def test_update_info_derived_fields_writes_country_currency_beta_shares(tmp_db):
    from data.financial_ingestion import _update_info_derived_fields
    _seed_equity_for_info(tmp_db, "NEWCO")

    _update_info_derived_fields("NEWCO", {
        "country": "United States", "currency": "USD",
        "beta": 1.24, "sharesOutstanding": 15_000_000_000,
    })

    row = connection.fetchone(
        "SELECT country, currency, beta, shares_outstanding FROM securities WHERE ticker='NEWCO'",
        db_path=tmp_db,
    )
    assert row["country"] == "United States"
    assert row["currency"] == "USD"
    assert row["beta"] == pytest.approx(1.24)
    assert row["shares_outstanding"] == pytest.approx(15_000_000_000)


def test_update_info_derived_fields_writes_beta_zero(tmp_db):
    """beta=0.0 is a valid value and must be written, not treated as missing."""
    from data.financial_ingestion import _update_info_derived_fields
    _seed_equity_for_info(tmp_db, "NEWCO")

    _update_info_derived_fields("NEWCO", {"beta": 0.0})

    row = connection.fetchone("SELECT beta FROM securities WHERE ticker='NEWCO'", db_path=tmp_db)
    assert row["beta"] == pytest.approx(0.0)


def test_update_info_derived_fields_does_not_overwrite_country_currency_on_transient_miss(tmp_db):
    from data.financial_ingestion import _update_info_derived_fields
    _seed_equity_for_info(tmp_db, "NEWCO")
    connection.execute(
        "UPDATE securities SET country='Canada', currency='CAD' WHERE ticker='NEWCO'", db_path=tmp_db,
    )

    _update_info_derived_fields("NEWCO", {})

    row = connection.fetchone(
        "SELECT country, currency FROM securities WHERE ticker='NEWCO'", db_path=tmp_db,
    )
    assert row["country"] == "Canada"
    assert row["currency"] == "CAD"


def test_update_info_derived_fields_writes_dividend_rate(tmp_db):
    from data.financial_ingestion import _update_info_derived_fields
    _seed_equity_for_info(tmp_db, "NEWCO")

    _update_info_derived_fields("NEWCO", {"dividendRate": 1.08})

    row = connection.fetchone("SELECT dividend_rate FROM securities WHERE ticker='NEWCO'", db_path=tmp_db)
    assert row["dividend_rate"] == pytest.approx(1.08)


def test_update_info_derived_fields_writes_listed_date_from_milliseconds(tmp_db):
    from data.financial_ingestion import _update_info_derived_fields
    _seed_equity_for_info(tmp_db, "NEWCO")

    _update_info_derived_fields("NEWCO", {"firstTradeDateMilliseconds": 1787774400000})  # 2026-08-26 UTC

    row = connection.fetchone("SELECT listed_date FROM securities WHERE ticker='NEWCO'", db_path=tmp_db)
    assert row["listed_date"] == "2026-08-26"


def test_update_info_derived_fields_skips_profile_fields_when_info_empty(tmp_db):
    """An empty info dict must leave all new profile columns untouched (None), not error."""
    from data.financial_ingestion import _update_info_derived_fields
    _seed_equity_for_info(tmp_db, "NEWCO")

    _update_info_derived_fields("NEWCO", {})

    row = connection.fetchone(
        "SELECT country, currency, beta, shares_outstanding, listed_date FROM securities WHERE ticker='NEWCO'",
        db_path=tmp_db,
    )
    assert row["country"] is None
    assert row["currency"] is None
    assert row["beta"] is None
    assert row["shares_outstanding"] is None
    assert row["listed_date"] is None
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/unit/test_financial_ingestion.py -v -k "country or beta or dividend_rate or listed_date or profile_fields"`
Expected: FAIL — `sqlite3.OperationalError: no such column` (schema exists from Task 1, but `_update_info_derived_fields()` doesn't write these columns yet, so this actually depends on which assertion fails first; if columns already exist from Task 1, the failure is an assertion mismatch — `row["country"]` is `None` when a value was expected).

- [ ] **Step 3: Implement the extension**

In `data/financial_ingestion.py`, inside `_update_info_derived_fields()`, add the following after the existing `description` block and before the `next_earnings_date` block (order doesn't matter — each block is independent):

```python
    country = info.get("country")
    currency = info.get("currency")
    if country or currency:
        connection.execute(
            """UPDATE securities
               SET country=COALESCE(?, country), currency=COALESCE(?, currency)
               WHERE ticker=?""",
            (country, currency, ticker),
        )

    beta = _safe_float(info.get("beta"))
    if beta is not None:
        connection.execute("UPDATE securities SET beta=? WHERE ticker=?", (beta, ticker))

    shares_outstanding = _safe_float(info.get("sharesOutstanding"))
    if shares_outstanding:
        connection.execute(
            "UPDATE securities SET shares_outstanding=? WHERE ticker=?",
            (shares_outstanding, ticker),
        )

    dividend_rate = _safe_float(info.get("dividendRate"))
    if dividend_rate is not None:
        connection.execute(
            "UPDATE securities SET dividend_rate=? WHERE ticker=?",
            (dividend_rate, ticker),
        )

    first_trade_ms = info.get("firstTradeDateMilliseconds")
    if first_trade_ms:
        listed_date = _parse_earnings_date(first_trade_ms / 1000)
        if listed_date:
            connection.execute(
                "UPDATE securities SET listed_date=? WHERE ticker=?",
                (listed_date, ticker),
            )
```

Update the function's docstring to mention the new fields:

```python
def _update_info_derived_fields(ticker: str, info: dict) -> None:
    """
    Populate sector/industry/market_cap/market_cap_band/description/
    country/currency/beta/shares_outstanding/dividend_rate/listed_date on
    securities, and next_earnings_date on earnings_calendar, from the same
    yfinance .info payload already fetched in _refresh_one() — independent
    of whether quarterly financials/TTM computation succeeds, since none of
    these fields need TTM data. Only writes a field when info actually has
    it; never nulls out a previously-good value on a transient info miss.
    """
```

`country`/`currency` use `COALESCE(?, column)` (null-safe on `None`, not the `NULLIF`-on-empty-string variant used for `sector`/`industry`) since `.info` returns these as `None`, not `""`, when absent. `beta` is written even when `0.0` (a valid beta), hence the explicit `is not None` check rather than truthiness. `_parse_earnings_date()` is reused as-is for `listed_date` — it's a generic Unix-timestamp-to-`YYYY-MM-DD` converter despite the name — and `firstTradeDateMilliseconds` is divided by 1000 first since it's in milliseconds, unlike `earningsTimestampStart` which is already in seconds.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/unit/test_financial_ingestion.py -v`
Expected: all PASS.

- [ ] **Step 5: Run the full test suite to confirm no regressions**

Run: `python3 -m pytest tests/unit tests/integration -v`
Expected: all PASS.

- [ ] **Step 6: Commit**

```bash
git add data/financial_ingestion.py tests/unit/test_financial_ingestion.py
git commit -m "feat: populate country/currency/beta/shares_outstanding/dividend_rate/listed_date from existing .info payload"
```

---

### Task 3: Write `data/corporate_actions_ingestion.py` with tests

**Files:**
- Create: `data/corporate_actions_ingestion.py`
- Create: `tests/unit/test_corporate_actions_ingestion.py`

**Interfaces:**
- Consumes: `db/connection.py`'s `execute`/`fetchone` (Task 1's `corporate_actions` table and `securities.corporate_actions_attempted_at` column); `yf.Ticker(ticker).actions` (a DataFrame with `Dividends`/`Stock Splits` columns, indexed by date).
- Produces: `refresh(tickers: list[str], max_tickers: int = None) -> dict` returning `{"updated": int, "skipped": int, "failed": list[str], "budget_hit": bool}` — Task 4 calls this.

- [ ] **Step 1: Write the failing tests**

Create `tests/unit/test_corporate_actions_ingestion.py`:

```python
"""
Unit tests for data/corporate_actions_ingestion.py.
All yfinance calls are mocked — no network access.
"""
from datetime import date, timedelta
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

import config
from db import connection


@pytest.fixture
def tmp_db(tmp_path):
    db_path = tmp_path / "test_research.db"
    connection.init_schema(db_path=str(db_path))
    with patch.object(config, "DB_PATH", str(db_path)):
        yield str(db_path)


def _seed_security(tmp_db, ticker):
    connection.execute(
        """INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at)
           VALUES (?, ?, 'equity', 1, '2026-01-01', '2026-01-01')""",
        (ticker, ticker),
        db_path=tmp_db,
    )


def _fake_actions_df(rows: dict) -> pd.DataFrame:
    """rows: {date_str: (dividend, split_ratio)}"""
    dates = list(rows.keys())
    dividends = [rows[d][0] for d in dates]
    splits = [rows[d][1] for d in dates]
    return pd.DataFrame(
        {"Dividends": dividends, "Stock Splits": splits},
        index=pd.to_datetime(dates),
    )


def _fake_ticker(actions_df: pd.DataFrame) -> MagicMock:
    mock = MagicMock()
    mock.actions = actions_df
    return mock


def test_refresh_inserts_split_and_dividend_rows(tmp_db):
    import data.corporate_actions_ingestion as mod
    _seed_security(tmp_db, "AAPL")
    actions = _fake_actions_df({
        "2026-02-15": (0.0, 4.0),   # a 4:1 split, no dividend that day
        "2026-05-10": (0.24, 0.0),  # a dividend, no split that day
    })

    with patch.object(mod, "yf") as mock_yf:
        mock_yf.Ticker.return_value = _fake_ticker(actions)
        result = mod.refresh(["AAPL"])

    assert result["updated"] == 1
    assert result["failed"] == []
    rows = connection.fetchall(
        "SELECT action_date, action_type, value FROM corporate_actions WHERE ticker='AAPL' ORDER BY action_date",
        db_path=tmp_db,
    )
    assert len(rows) == 2
    assert rows[0]["action_date"] == "2026-02-15"
    assert rows[0]["action_type"] == "split"
    assert rows[0]["value"] == pytest.approx(4.0)
    assert rows[1]["action_date"] == "2026-05-10"
    assert rows[1]["action_type"] == "dividend"
    assert rows[1]["value"] == pytest.approx(0.24)


def test_refresh_ignores_zero_rows(tmp_db):
    """A date with neither a split nor a dividend (both 0.0) must not insert a row."""
    import data.corporate_actions_ingestion as mod
    _seed_security(tmp_db, "AAPL")
    actions = _fake_actions_df({"2026-02-15": (0.0, 0.0)})

    with patch.object(mod, "yf") as mock_yf:
        mock_yf.Ticker.return_value = _fake_ticker(actions)
        mod.refresh(["AAPL"])

    rows = connection.fetchall("SELECT * FROM corporate_actions WHERE ticker='AAPL'", db_path=tmp_db)
    assert rows == []


def test_stale_gate_skips_recently_attempted_ticker(tmp_db):
    import data.corporate_actions_ingestion as mod
    _seed_security(tmp_db, "MSFT")
    connection.execute(
        "UPDATE securities SET corporate_actions_attempted_at=? WHERE ticker='MSFT'",
        (date.today().isoformat(),),
        db_path=tmp_db,
    )

    with patch.object(mod, "yf") as mock_yf:
        result = mod.refresh(["MSFT"])

    mock_yf.Ticker.assert_not_called()
    assert result["skipped"] == 1


def test_insert_or_ignore_prevents_duplicate_rows_on_reattempt(tmp_db):
    """
    A ticker re-attempted after the stale window has passed must not create
    duplicate corporate_actions rows for an action already recorded.
    """
    import data.corporate_actions_ingestion as mod
    _seed_security(tmp_db, "AAPL")
    stale_date = (date.today() - timedelta(days=91)).isoformat()
    connection.execute(
        "UPDATE securities SET corporate_actions_attempted_at=? WHERE ticker='AAPL'",
        (stale_date,), db_path=tmp_db,
    )
    actions = _fake_actions_df({"2026-02-15": (0.0, 4.0)})

    with patch.object(mod, "yf") as mock_yf:
        mock_yf.Ticker.return_value = _fake_ticker(actions)
        mod.refresh(["AAPL"])
        # Reset the attempted_at back past the stale window to force a second real attempt
        connection.execute(
            "UPDATE securities SET corporate_actions_attempted_at=? WHERE ticker='AAPL'",
            (stale_date,), db_path=tmp_db,
        )
        mod.refresh(["AAPL"])

    rows = connection.fetchall("SELECT * FROM corporate_actions WHERE ticker='AAPL'", db_path=tmp_db)
    assert len(rows) == 1


def test_failed_ticker_still_gets_attempt_stamped(tmp_db):
    """
    Regression: a ticker that fails every time must still have
    corporate_actions_attempted_at stamped, otherwise it stays at the front
    of the never-attempted queue forever and permanently stalls the rotation.
    """
    import data.corporate_actions_ingestion as mod
    _seed_security(tmp_db, "DELISTED")

    with patch.object(mod, "yf") as mock_yf:
        mock_yf.Ticker.side_effect = Exception("network error")
        result = mod.refresh(["DELISTED"])

    assert result["failed"] == ["DELISTED"]
    row = connection.fetchone(
        "SELECT corporate_actions_attempted_at FROM securities WHERE ticker='DELISTED'",
        db_path=tmp_db,
    )
    assert row["corporate_actions_attempted_at"] == date.today().isoformat()


def test_successful_ticker_gets_attempt_stamped(tmp_db):
    import data.corporate_actions_ingestion as mod
    _seed_security(tmp_db, "AAPL")
    actions = _fake_actions_df({"2026-02-15": (0.0, 4.0)})

    with patch.object(mod, "yf") as mock_yf:
        mock_yf.Ticker.return_value = _fake_ticker(actions)
        mod.refresh(["AAPL"])

    row = connection.fetchone(
        "SELECT corporate_actions_attempted_at FROM securities WHERE ticker='AAPL'",
        db_path=tmp_db,
    )
    assert row["corporate_actions_attempted_at"] == date.today().isoformat()


def test_max_tickers_budget_stops_early(tmp_db):
    import data.corporate_actions_ingestion as mod
    for t in ("A", "B", "C"):
        _seed_security(tmp_db, t)
    actions = _fake_actions_df({"2026-02-15": (0.0, 4.0)})

    with patch.object(mod, "yf") as mock_yf:
        mock_yf.Ticker.return_value = _fake_ticker(actions)
        result = mod.refresh(["A", "B", "C"], max_tickers=2)

    assert result["updated"] == 2
    assert result["budget_hit"] is True
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/unit/test_corporate_actions_ingestion.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'data.corporate_actions_ingestion'`.

- [ ] **Step 3: Implement `data/corporate_actions_ingestion.py`**

```python
"""
Corporate actions ingestion — fetches yf.Ticker(ticker).actions (splits +
dividends) and upserts into corporate_actions. Buybacks are out of scope —
no free data source exists for buyback announcements (see ADR-22).
Staleness gate: skip tickers *attempted* within _STALE_DAYS, tracked on
securities.corporate_actions_attempted_at — same pattern as
financial_ingestion.py's fundamentals_attempted_at.
"""
import logging
from datetime import date, timedelta

import yfinance as yf

from db import connection

logger = logging.getLogger(__name__)

_STALE_DAYS = 90

_INSERT_SQL = """
INSERT OR IGNORE INTO corporate_actions
    (ticker, action_date, action_type, value, fetched_at)
VALUES (?, ?, ?, ?, ?)
"""


def refresh(tickers: list[str], max_tickers: int = None) -> dict:
    """
    For each ticker, fetch yf.Ticker(ticker).actions (a DataFrame with
    'Dividends' and 'Stock Splits' columns, indexed by date) and upsert any
    non-zero rows. Mirrors financial_ingestion.refresh()'s oldest-first,
    attempt-stamped rotation exactly.
    Returns {updated, skipped, failed, budget_hit}.
    """
    updated = skipped = 0
    failed = []
    budget_hit = False
    stale_cutoff = (date.today() - timedelta(days=_STALE_DAYS)).isoformat()
    today = date.today().isoformat()

    for ticker in tickers:
        row = connection.fetchone(
            "SELECT corporate_actions_attempted_at FROM securities WHERE ticker=?",
            (ticker,),
        )
        last_attempt = row["corporate_actions_attempted_at"] if row else None
        if last_attempt and last_attempt > stale_cutoff:
            skipped += 1
            continue

        if max_tickers is not None and updated + len(failed) >= max_tickers:
            budget_hit = True
            break

        try:
            actions = yf.Ticker(ticker).actions
            for action_date, row_data in actions.iterrows():
                iso_date = action_date.strftime("%Y-%m-%d")
                split_ratio = row_data.get("Stock Splits", 0.0)
                dividend = row_data.get("Dividends", 0.0)
                if split_ratio:
                    connection.execute(
                        _INSERT_SQL, (ticker, iso_date, "split", float(split_ratio), today)
                    )
                if dividend:
                    connection.execute(
                        _INSERT_SQL, (ticker, iso_date, "dividend", float(dividend), today)
                    )
            updated += 1
        except Exception as exc:
            logger.warning("corporate_actions_ingestion failed for %s: %s", ticker, exc)
            failed.append(ticker)
        finally:
            connection.execute(
                "UPDATE securities SET corporate_actions_attempted_at=? WHERE ticker=?",
                (today, ticker),
            )

    logger.info(
        "corporate_actions_ingestion.refresh: updated=%d skipped=%d failed=%d budget_hit=%s",
        updated, skipped, len(failed), budget_hit,
    )
    return {"updated": updated, "skipped": skipped, "failed": failed, "budget_hit": budget_hit}
```

The entire per-ticker body (fetch + row loop + inserts) is inside one `try/except`, matching the per-ticker/per-item full-body isolation pattern established in `price_ingestion.py` and `news_ingestion.py` — one malformed row can't abort the rest of the ticker's actions or the batch.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/unit/test_corporate_actions_ingestion.py -v`
Expected: all 7 tests PASS.

- [ ] **Step 5: Run the full test suite to confirm no regressions**

Run: `python3 -m pytest tests/unit tests/integration -v`
Expected: all PASS.

- [ ] **Step 6: Commit**

```bash
git add data/corporate_actions_ingestion.py tests/unit/test_corporate_actions_ingestion.py
git commit -m "feat: add corporate_actions_ingestion module — fetch splits and dividends via yfinance"
```

---

### Task 4: Wire `corporate_actions_ingestion.refresh()` into `jobs/nightly.py`

**Files:**
- Modify: `jobs/nightly.py`
- Modify: `tests/unit/test_nightly.py`

**Interfaces:**
- Consumes: `corporate_actions_ingestion.refresh(tickers: list[str], max_tickers: int) -> dict` (Task 3).
- Produces: no new interface — `run()`'s behavior gains a new step, its signature is unchanged. `_corporate_actions_ordered_tickers()` is a new module-level helper, same shape as `_financials_ordered_tickers()`.

- [ ] **Step 1: Update the two existing tests that would otherwise start making a live network call**

`_corporate_actions_ordered_tickers()` (added in Step 3 below) selects on `active = 1 AND security_type IN ('equity', 'etf')` directly — unlike `get_active_tickers()`, it does **not** require a `security_universe_tags` row. Two existing tests seed an active equity ticker without mocking `corporate_actions_ingestion`, and would otherwise trigger a real `yf.Ticker(...).actions` network call once this task wires the step in. Fix both before adding the new step.

In `tests/unit/test_nightly.py`, find:

```python
    with patch("jobs.nightly.price_ingestion") as mock_price, \
         patch("jobs.nightly.financial_ingestion") as mock_fin, \
         patch("jobs.nightly.estimates_ingestion") as mock_est:
        mock_price.incremental_update.return_value = {"updated": 0, "skipped": 0, "failed": []}
        mock_fin.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_est.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}

        nightly.run(as_of_date="2026-08-18")

    mock_fin.refresh.assert_called_once()
    mock_est.refresh.assert_called_once()
    fin_call_kwargs = mock_fin.refresh.call_args.kwargs
    assert fin_call_kwargs["max_tickers"] == nightly._FUNDAMENTALS_BUDGET
```

(this is `test_run_calls_fundamentals_and_estimates_every_night_not_just_monday`) — replace with:

```python
    with patch("jobs.nightly.price_ingestion") as mock_price, \
         patch("jobs.nightly.financial_ingestion") as mock_fin, \
         patch("jobs.nightly.estimates_ingestion") as mock_est, \
         patch("jobs.nightly.corporate_actions_ingestion") as mock_ca:
        mock_price.incremental_update.return_value = {"updated": 0, "skipped": 0, "failed": []}
        mock_fin.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_est.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_ca.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}

        nightly.run(as_of_date="2026-08-18")

    mock_fin.refresh.assert_called_once()
    mock_est.refresh.assert_called_once()
    fin_call_kwargs = mock_fin.refresh.call_args.kwargs
    assert fin_call_kwargs["max_tickers"] == nightly._FUNDAMENTALS_BUDGET
```

Then, in `test_run_widens_price_update_to_full_universe`, find:

```python
    with patch("jobs.nightly.price_ingestion") as mock_price, \
         patch("jobs.nightly.financial_ingestion") as mock_fin, \
         patch("jobs.nightly.estimates_ingestion") as mock_est:
        mock_price.incremental_update.return_value = {"updated": 0, "skipped": 0, "failed": []}
        mock_fin.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_est.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}

        nightly.run(as_of_date="2026-08-18")

    called_tickers = mock_price.incremental_update.call_args.args[0]
```

Replace with:

```python
    with patch("jobs.nightly.price_ingestion") as mock_price, \
         patch("jobs.nightly.financial_ingestion") as mock_fin, \
         patch("jobs.nightly.estimates_ingestion") as mock_est, \
         patch("jobs.nightly.corporate_actions_ingestion") as mock_ca:
        mock_price.incremental_update.return_value = {"updated": 0, "skipped": 0, "failed": []}
        mock_fin.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_est.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_ca.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}

        nightly.run(as_of_date="2026-08-18")

    called_tickers = mock_price.incremental_update.call_args.args[0]
```

The other two `test_nightly.py` tests that exercise `run()` already patch `financial_ingestion`/`estimates_ingestion` but not `corporate_actions_ingestion` either — fix both for the same reason.

In `test_run_calls_news_ingestion_refresh_with_sp500_and_sector_macro_index_tickers`, find:

```python
    with patch("jobs.nightly.price_ingestion") as mock_price, \
         patch("jobs.nightly.financial_ingestion") as mock_fin, \
         patch("jobs.nightly.estimates_ingestion") as mock_est, \
         patch("jobs.nightly.news_ingestion") as mock_news:
        mock_price.incremental_update.return_value = {"updated": 0, "skipped": 0, "failed": []}
        mock_fin.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_est.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_news.refresh.return_value = {"inserted": 0, "skipped": 0, "failed": []}

        nightly.run(as_of_date="2026-08-25")

    mock_news.refresh.assert_called_once()
    called_tickers = mock_news.refresh.call_args.args[0]
    assert "AAPL" in called_tickers
    assert "XLK" in called_tickers
    assert "^GSPC" in called_tickers
```

Replace with:

```python
    with patch("jobs.nightly.price_ingestion") as mock_price, \
         patch("jobs.nightly.financial_ingestion") as mock_fin, \
         patch("jobs.nightly.estimates_ingestion") as mock_est, \
         patch("jobs.nightly.news_ingestion") as mock_news, \
         patch("jobs.nightly.corporate_actions_ingestion") as mock_ca:
        mock_price.incremental_update.return_value = {"updated": 0, "skipped": 0, "failed": []}
        mock_fin.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_est.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_news.refresh.return_value = {"inserted": 0, "skipped": 0, "failed": []}
        mock_ca.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}

        nightly.run(as_of_date="2026-08-25")

    mock_news.refresh.assert_called_once()
    called_tickers = mock_news.refresh.call_args.args[0]
    assert "AAPL" in called_tickers
    assert "XLK" in called_tickers
    assert "^GSPC" in called_tickers
```

In `test_run_marks_partial_when_news_ingestion_fails`, find:

```python
    with patch("jobs.nightly.price_ingestion") as mock_price, \
         patch("jobs.nightly.financial_ingestion") as mock_fin, \
         patch("jobs.nightly.estimates_ingestion") as mock_est, \
         patch("jobs.nightly.news_ingestion") as mock_news:
        mock_price.incremental_update.return_value = {"updated": 0, "skipped": 0, "failed": []}
        mock_fin.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_est.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_news.refresh.side_effect = Exception("yfinance down")

        nightly.run(as_of_date="2026-08-25")

    row = connection.fetchone(
        "SELECT status FROM job_log WHERE job_name='nightly' ORDER BY id DESC LIMIT 1",
        db_path=tmp_db,
    )
    assert row["status"] == "partial"
```

Replace with:

```python
    with patch("jobs.nightly.price_ingestion") as mock_price, \
         patch("jobs.nightly.financial_ingestion") as mock_fin, \
         patch("jobs.nightly.estimates_ingestion") as mock_est, \
         patch("jobs.nightly.news_ingestion") as mock_news, \
         patch("jobs.nightly.corporate_actions_ingestion") as mock_ca:
        mock_price.incremental_update.return_value = {"updated": 0, "skipped": 0, "failed": []}
        mock_fin.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_est.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_news.refresh.side_effect = Exception("yfinance down")
        mock_ca.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}

        nightly.run(as_of_date="2026-08-25")

    row = connection.fetchone(
        "SELECT status FROM job_log WHERE job_name='nightly' ORDER BY id DESC LIMIT 1",
        db_path=tmp_db,
    )
    assert row["status"] == "partial"
```

- [ ] **Step 2: Write the new failing tests**

Add to `tests/unit/test_nightly.py`:

```python
def test_corporate_actions_ordered_tickers_puts_never_fetched_first(tmp_db):
    import jobs.nightly as nightly

    _seed_equity(tmp_db, "OLD")
    _seed_equity(tmp_db, "NEW")
    _stamp_attempt(tmp_db, "OLD", "corporate_actions_attempted_at", "2025-01-01")

    result = nightly._corporate_actions_ordered_tickers()

    assert result == ["NEW", "OLD"]


def test_corporate_actions_ordered_tickers_includes_etf_excludes_inactive(tmp_db):
    import jobs.nightly as nightly

    _seed_equity(tmp_db, "ACTIVE")
    _seed_equity(tmp_db, "INACTIVE", active=0)
    connection.execute(
        """INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at)
           VALUES ('SPY', 'SPDR S&P 500', 'etf', 1, '2026-01-01', '2026-01-01')""",
        db_path=tmp_db,
    )

    result = nightly._corporate_actions_ordered_tickers()

    assert "ACTIVE" in result
    assert "SPY" in result
    assert "INACTIVE" not in result


def test_run_calls_corporate_actions_refresh_with_budget(tmp_db):
    import jobs.nightly as nightly

    _seed_equity(tmp_db, "AAPL")

    with patch("jobs.nightly.price_ingestion") as mock_price, \
         patch("jobs.nightly.financial_ingestion") as mock_fin, \
         patch("jobs.nightly.estimates_ingestion") as mock_est, \
         patch("jobs.nightly.news_ingestion") as mock_news, \
         patch("jobs.nightly.corporate_actions_ingestion") as mock_ca:
        mock_price.incremental_update.return_value = {"updated": 0, "skipped": 0, "failed": []}
        mock_fin.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_est.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_news.refresh.return_value = {"inserted": 0, "skipped": 0, "failed": []}
        mock_ca.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}

        nightly.run(as_of_date="2026-08-25")

    mock_ca.refresh.assert_called_once()
    ca_call_kwargs = mock_ca.refresh.call_args.kwargs
    assert ca_call_kwargs["max_tickers"] == nightly._FUNDAMENTALS_BUDGET
    called_tickers = mock_ca.refresh.call_args.args[0]
    assert "AAPL" in called_tickers


def test_run_marks_partial_when_corporate_actions_ingestion_fails(tmp_db):
    import jobs.nightly as nightly

    _seed_equity(tmp_db, "AAPL")

    with patch("jobs.nightly.price_ingestion") as mock_price, \
         patch("jobs.nightly.financial_ingestion") as mock_fin, \
         patch("jobs.nightly.estimates_ingestion") as mock_est, \
         patch("jobs.nightly.news_ingestion") as mock_news, \
         patch("jobs.nightly.corporate_actions_ingestion") as mock_ca:
        mock_price.incremental_update.return_value = {"updated": 0, "skipped": 0, "failed": []}
        mock_fin.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_est.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_news.refresh.return_value = {"inserted": 0, "skipped": 0, "failed": []}
        mock_ca.refresh.side_effect = Exception("yfinance down")

        nightly.run(as_of_date="2026-08-25")

    row = connection.fetchone(
        "SELECT status FROM job_log WHERE job_name='nightly' ORDER BY id DESC LIMIT 1",
        db_path=tmp_db,
    )
    assert row["status"] == "partial"
```

- [ ] **Step 3: Run tests to verify they fail**

Run: `python3 -m pytest tests/unit/test_nightly.py -v -k corporate_actions`
Expected: FAIL — `AttributeError: <module 'jobs.nightly'> does not have the attribute 'corporate_actions_ingestion'` / `_corporate_actions_ordered_tickers` not defined.

- [ ] **Step 4: Wire it in**

In `jobs/nightly.py`, update the import line:

```python
from data import price_ingestion, security_master, financial_ingestion, estimates_ingestion, news_ingestion, corporate_actions_ingestion
```

Add the ordering helper after `_estimates_ordered_tickers()`:

```python
def _corporate_actions_ordered_tickers() -> list[str]:
    """Same ordering as _financials_ordered_tickers(), keyed off
    corporate_actions_attempted_at, covering equity + etf security types
    (funds can split/pay dividends too, unlike mutual funds' NAV-based pricing)."""
    rows = connection.fetchall(
        """SELECT ticker
           FROM securities
           WHERE active = 1 AND security_type IN ('equity', 'etf')
           ORDER BY (corporate_actions_attempted_at IS NOT NULL),
                    corporate_actions_attempted_at ASC, ticker ASC"""
    )
    return [r["ticker"] for r in rows]
```

Add the new step in `run()`, after the fundamentals/estimates rotation block (after the `estimates_ingestion.refresh(...)` try/except) and before the `# 4. News headline ingestion` comment:

```python
        # Corporate actions (splits/dividends) — equity + ETF tickers,
        # oldest-corporate_actions_attempted_at-first, same budget as fundamentals
        try:
            ca_tickers = _corporate_actions_ordered_tickers()
            ca_result = corporate_actions_ingestion.refresh(ca_tickers, max_tickers=_FUNDAMENTALS_BUDGET)
            rows_processed += ca_result["updated"]
            logger.info(
                "Corporate actions: updated=%d skipped=%d failed=%d budget_hit=%s",
                ca_result["updated"], ca_result["skipped"],
                len(ca_result["failed"]), ca_result["budget_hit"],
            )
        except Exception as exc:
            job_status = "partial"
            logger.exception("corporate_actions_ingestion.refresh failed: %s", exc)
```

Reuses `_FUNDAMENTALS_BUDGET` — no new budget constant needed.

- [ ] **Step 5: Run tests to verify they pass**

Run: `python3 -m pytest tests/unit/test_nightly.py -v`
Expected: all PASS.

- [ ] **Step 6: Run the full test suite to confirm no regressions**

Run: `python3 -m pytest tests/unit tests/integration -v`
Expected: all PASS.

- [ ] **Step 7: Commit**

```bash
git add jobs/nightly.py tests/unit/test_nightly.py
git commit -m "feat: wire corporate_actions_ingestion.refresh() into the nightly job"
```

---

### Task 5: Extend `data/news_ingestion.py` — event type, sentiment score, dismissal

**Files:**
- Modify: `data/news_ingestion.py`
- Modify: `tests/unit/test_news_ingestion.py`

**Interfaces:**
- Consumes: Task 1's `news_headlines.event_type`/`sentiment_score`/`dismissed` columns.
- Produces (breaking change to an existing function, deliberate per exit criteria): `record_classification(ticker, story_id, sentiment, relevance, event_type, sentiment_score) -> None` — gains two new required positional params, raises `ValueError` before any write if `sentiment`, `event_type`, `relevance`, or `sentiment_score` is invalid. New: `dismiss_headline(ticker, story_id) -> None`. `get_unclassified_headlines()`'s query gains `AND dismissed=0`.

- [ ] **Step 1: Update the existing tests that call the old `record_classification()` signature**

In `tests/unit/test_news_ingestion.py`, find:

```python
def test_record_classification_writes_sentiment_relevance_and_timestamp(tmp_db):
    import data.news_ingestion as mod
    _seed_security(tmp_db, "AAPL")
    connection.execute(
        """INSERT INTO news_headlines (ticker, story_id, headline, published_at, fetched_at)
           VALUES ('AAPL', 's1', 'Some story', '2026-08-20T00:00:00Z', '2026-08-24')""",
        db_path=tmp_db,
    )

    mod.record_classification("AAPL", "s1", "positive", 0.85)

    row = connection.fetchone(
        "SELECT sentiment, relevance, classified_at FROM news_headlines WHERE ticker='AAPL' AND story_id='s1'",
        db_path=tmp_db,
    )
    assert row["sentiment"] == "positive"
    assert row["relevance"] == pytest.approx(0.85)
    assert row["classified_at"] is not None
```

Replace with:

```python
def test_record_classification_writes_sentiment_relevance_event_type_score_and_timestamp(tmp_db):
    import data.news_ingestion as mod
    _seed_security(tmp_db, "AAPL")
    connection.execute(
        """INSERT INTO news_headlines (ticker, story_id, headline, published_at, fetched_at)
           VALUES ('AAPL', 's1', 'Some story', '2026-08-20T00:00:00Z', '2026-08-24')""",
        db_path=tmp_db,
    )

    mod.record_classification("AAPL", "s1", "positive", 0.85, "earnings", 0.6)

    row = connection.fetchone(
        """SELECT sentiment, relevance, event_type, sentiment_score, classified_at
           FROM news_headlines WHERE ticker='AAPL' AND story_id='s1'""",
        db_path=tmp_db,
    )
    assert row["sentiment"] == "positive"
    assert row["relevance"] == pytest.approx(0.85)
    assert row["event_type"] == "earnings"
    assert row["sentiment_score"] == pytest.approx(0.6)
    assert row["classified_at"] is not None
```

Find:

```python
def test_record_classification_rejects_invalid_sentiment(tmp_db):
    import data.news_ingestion as mod
    _seed_security(tmp_db, "AAPL")
    connection.execute(
        """INSERT INTO news_headlines (ticker, story_id, headline, published_at, fetched_at)
           VALUES ('AAPL', 's1', 'Some story', '2026-08-20T00:00:00Z', '2026-08-24')""",
        db_path=tmp_db,
    )

    with pytest.raises(ValueError, match="sentiment"):
        mod.record_classification("AAPL", "s1", "bullish", 0.5)

    row = connection.fetchone(
        "SELECT sentiment FROM news_headlines WHERE ticker='AAPL' AND story_id='s1'",
        db_path=tmp_db,
    )
    assert row["sentiment"] is None
```

Replace with:

```python
def test_record_classification_rejects_invalid_sentiment(tmp_db):
    import data.news_ingestion as mod
    _seed_security(tmp_db, "AAPL")
    connection.execute(
        """INSERT INTO news_headlines (ticker, story_id, headline, published_at, fetched_at)
           VALUES ('AAPL', 's1', 'Some story', '2026-08-20T00:00:00Z', '2026-08-24')""",
        db_path=tmp_db,
    )

    with pytest.raises(ValueError, match="sentiment"):
        mod.record_classification("AAPL", "s1", "bullish", 0.5, "earnings", 0.3)

    row = connection.fetchone(
        "SELECT sentiment FROM news_headlines WHERE ticker='AAPL' AND story_id='s1'",
        db_path=tmp_db,
    )
    assert row["sentiment"] is None


def test_record_classification_rejects_invalid_event_type(tmp_db):
    import data.news_ingestion as mod
    _seed_security(tmp_db, "AAPL")
    connection.execute(
        """INSERT INTO news_headlines (ticker, story_id, headline, published_at, fetched_at)
           VALUES ('AAPL', 's1', 'Some story', '2026-08-20T00:00:00Z', '2026-08-24')""",
        db_path=tmp_db,
    )

    with pytest.raises(ValueError, match="event_type"):
        mod.record_classification("AAPL", "s1", "positive", 0.5, "rumor", 0.3)

    row = connection.fetchone(
        "SELECT event_type FROM news_headlines WHERE ticker='AAPL' AND story_id='s1'",
        db_path=tmp_db,
    )
    assert row["event_type"] is None


def test_record_classification_rejects_out_of_range_sentiment_score(tmp_db):
    import data.news_ingestion as mod
    _seed_security(tmp_db, "AAPL")
    connection.execute(
        """INSERT INTO news_headlines (ticker, story_id, headline, published_at, fetched_at)
           VALUES ('AAPL', 's1', 'Some story', '2026-08-20T00:00:00Z', '2026-08-24')""",
        db_path=tmp_db,
    )

    with pytest.raises(ValueError, match="sentiment_score"):
        mod.record_classification("AAPL", "s1", "positive", 0.5, "earnings", 1.5)
    with pytest.raises(ValueError, match="sentiment_score"):
        mod.record_classification("AAPL", "s1", "positive", 0.5, "earnings", -1.5)

    row = connection.fetchone(
        "SELECT sentiment_score FROM news_headlines WHERE ticker='AAPL' AND story_id='s1'",
        db_path=tmp_db,
    )
    assert row["sentiment_score"] is None
```

Find:

```python
def test_record_classification_rejects_out_of_range_relevance(tmp_db):
    import data.news_ingestion as mod
    _seed_security(tmp_db, "AAPL")
    connection.execute(
        """INSERT INTO news_headlines (ticker, story_id, headline, published_at, fetched_at)
           VALUES ('AAPL', 's1', 'Some story', '2026-08-20T00:00:00Z', '2026-08-24')""",
        db_path=tmp_db,
    )

    with pytest.raises(ValueError, match="relevance"):
        mod.record_classification("AAPL", "s1", "positive", 1.5)
    with pytest.raises(ValueError, match="relevance"):
        mod.record_classification("AAPL", "s1", "positive", -0.1)

    row = connection.fetchone(
        "SELECT sentiment, relevance, classified_at FROM news_headlines WHERE ticker='AAPL' AND story_id='s1'",
        db_path=tmp_db,
    )
    assert row["relevance"] is None
    assert row["sentiment"] is None
    assert row["classified_at"] is None
```

Replace with:

```python
def test_record_classification_rejects_out_of_range_relevance(tmp_db):
    import data.news_ingestion as mod
    _seed_security(tmp_db, "AAPL")
    connection.execute(
        """INSERT INTO news_headlines (ticker, story_id, headline, published_at, fetched_at)
           VALUES ('AAPL', 's1', 'Some story', '2026-08-20T00:00:00Z', '2026-08-24')""",
        db_path=tmp_db,
    )

    with pytest.raises(ValueError, match="relevance"):
        mod.record_classification("AAPL", "s1", "positive", 1.5, "earnings", 0.3)
    with pytest.raises(ValueError, match="relevance"):
        mod.record_classification("AAPL", "s1", "positive", -0.1, "earnings", 0.3)

    row = connection.fetchone(
        "SELECT sentiment, relevance, classified_at FROM news_headlines WHERE ticker='AAPL' AND story_id='s1'",
        db_path=tmp_db,
    )
    assert row["relevance"] is None
    assert row["sentiment"] is None
    assert row["classified_at"] is None
```

- [ ] **Step 2: Add new tests for `dismiss_headline()` and the `dismissed=0` filter**

Add to `tests/unit/test_news_ingestion.py`, after the (now-updated) `record_classification` tests:

```python
def test_dismiss_headline_sets_dismissed_and_classified_at(tmp_db):
    import data.news_ingestion as mod
    _seed_security(tmp_db, "AAPL")
    connection.execute(
        """INSERT INTO news_headlines (ticker, story_id, headline, published_at, fetched_at)
           VALUES ('AAPL', 's1', 'Charity press release', '2026-08-20T00:00:00Z', '2026-08-24')""",
        db_path=tmp_db,
    )

    mod.dismiss_headline("AAPL", "s1")

    row = connection.fetchone(
        "SELECT dismissed, sentiment, event_type, classified_at FROM news_headlines WHERE ticker='AAPL' AND story_id='s1'",
        db_path=tmp_db,
    )
    assert row["dismissed"] == 1
    assert row["sentiment"] is None
    assert row["event_type"] is None
    assert row["classified_at"] is not None


def test_get_unclassified_headlines_excludes_dismissed(tmp_db):
    import data.news_ingestion as mod
    _seed_security(tmp_db, "AAPL")
    connection.execute(
        """INSERT INTO news_headlines (ticker, story_id, headline, published_at, fetched_at)
           VALUES ('AAPL', 'kept', 'Real news', ?, '2026-08-24')""",
        (_days_ago(1),), db_path=tmp_db,
    )
    connection.execute(
        """INSERT INTO news_headlines (ticker, story_id, headline, published_at, fetched_at)
           VALUES ('AAPL', 'noise', 'Charity press release', ?, '2026-08-24')""",
        (_days_ago(2),), db_path=tmp_db,
    )

    mod.dismiss_headline("AAPL", "noise")
    result = mod.get_unclassified_headlines(limit=50)

    story_ids = [r["story_id"] for r in result]
    assert "kept" in story_ids
    assert "noise" not in story_ids
```

- [ ] **Step 3: Run tests to verify they fail**

Run: `python3 -m pytest tests/unit/test_news_ingestion.py -v`
Expected: FAIL — `TypeError: record_classification() takes 4 positional arguments but 6 were given` for the updated tests, `AttributeError: module 'data.news_ingestion' has no attribute 'dismiss_headline'` for the new ones.

- [ ] **Step 4: Implement the extension**

In `data/news_ingestion.py`, add the event-type constant near `_VALID_SENTIMENTS`:

```python
_VALID_SENTIMENTS = ("positive", "negative", "neutral")
_VALID_EVENT_TYPES = (
    "earnings", "guidance", "ma", "regulatory", "litigation",
    "management", "analyst_rating", "product", "macro", "other",
)
```

Replace `record_classification()`:

```python
def record_classification(
    ticker: str, story_id: str, sentiment: str, relevance: float,
    event_type: str, sentiment_score: float,
) -> None:
    """
    Record a full classification for one headline. sentiment must be one of
    'positive'/'negative'/'neutral'; event_type must be one of
    _VALID_EVENT_TYPES; relevance is 0.0-1.0; sentiment_score is -1.0 to 1.0
    (negative = bearish). Raises ValueError before any write if any field
    is invalid.
    """
    if sentiment not in _VALID_SENTIMENTS:
        raise ValueError(
            f"Invalid sentiment {sentiment!r} — must be one of {_VALID_SENTIMENTS}"
        )
    if event_type not in _VALID_EVENT_TYPES:
        raise ValueError(
            f"Invalid event_type {event_type!r} — must be one of {_VALID_EVENT_TYPES}"
        )
    if not (0.0 <= relevance <= 1.0):
        raise ValueError(
            f"Invalid relevance {relevance!r} — must be between 0.0 and 1.0"
        )
    if not (-1.0 <= sentiment_score <= 1.0):
        raise ValueError(
            f"Invalid sentiment_score {sentiment_score!r} — must be between -1.0 and 1.0"
        )
    connection.execute(
        """UPDATE news_headlines
           SET sentiment=?, relevance=?, event_type=?, sentiment_score=?, classified_at=?
           WHERE ticker=? AND story_id=?""",
        (sentiment, relevance, event_type, sentiment_score, date.today().isoformat(), ticker, story_id),
    )


def dismiss_headline(ticker: str, story_id: str) -> None:
    """
    Mark a headline as reviewed-and-not-relevant, without recording any
    sentiment/event_type/relevance — for headlines that are noise (e.g. a
    charity press release) rather than genuinely neutral investment news.
    """
    connection.execute(
        "UPDATE news_headlines SET dismissed=1, classified_at=? WHERE ticker=? AND story_id=?",
        (date.today().isoformat(), ticker, story_id),
    )
```

Update `get_unclassified_headlines()`'s query — find:

```python
    rows = connection.fetchall(
        """SELECT ticker, story_id, headline, summary, source, url, published_at
           FROM news_headlines
           WHERE sentiment IS NULL AND published_at >= ?
           ORDER BY published_at ASC
           LIMIT ?""",
        (cutoff, limit),
    )
```

Replace with:

```python
    rows = connection.fetchall(
        """SELECT ticker, story_id, headline, summary, source, url, published_at
           FROM news_headlines
           WHERE sentiment IS NULL AND dismissed=0 AND published_at >= ?
           ORDER BY published_at ASC
           LIMIT ?""",
        (cutoff, limit),
    )
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `python3 -m pytest tests/unit/test_news_ingestion.py -v`
Expected: all PASS.

- [ ] **Step 6: Run the full test suite to confirm no regressions**

Run: `python3 -m pytest tests/unit tests/integration -v`
Expected: all PASS.

- [ ] **Step 7: Commit**

```bash
git add data/news_ingestion.py tests/unit/test_news_ingestion.py
git commit -m "feat: add event_type/sentiment_score to record_classification(), add dismiss_headline()"
```

---

### Task 6: Update `dev/dev-plan.md` checkboxes

**Files:**
- Modify: `dev/dev-plan.md`

**Interfaces:** none — documentation only.

- [ ] **Step 1: Mark completed tasks**

In `dev/dev-plan.md`'s "Phase 0.7" section, change `0.7.1` through `0.7.8`'s `⬜` to `✅` with a one-line completion note each (e.g. "Done 2026-08-25 — 7 tests passing"). There is no equivalent of Phase 0.6's held-back "live verification" row in this phase's table — all 8 rows map to code delivered in Tasks 1–5 above, so all 8 can be marked complete once those tasks' tests pass and the full suite is green.

- [ ] **Step 2: Commit**

```bash
git add dev/dev-plan.md
git commit -m "docs: mark Phase 0.7 build tasks complete in dev-plan.md"
```

---

## Self-Review Notes

- **Spec coverage:** Task 1 → tech-spec §25.1–§25.3 (dev-plan 0.7.1–0.7.3). Task 2 → tech-spec §25.4 (dev-plan 0.7.4). Task 3 → tech-spec §25.5 (dev-plan 0.7.5). Task 4 → tech-spec §25.7 (dev-plan 0.7.6). Task 5 → tech-spec §25.6 (dev-plan 0.7.7). Test coverage for all of the above (dev-plan 0.7.8) is folded into each implementing task's own Step 1/Step 2, rather than a standalone task, matching how Phase 0.6's plan handled testing.
- **Out-of-scope items respected:** no task adds an `isin`/`cusip` column (ADR-21) or a buyback-tracking table/column (ADR-22); no task builds ownership/institutional-flow, analyst-rating-change-event, or index-membership-history tracking (flagged but explicitly deferred).
- **Regression risk caught during planning:** wiring `corporate_actions_ingestion` into `jobs/nightly.py` would silently introduce a live network call into two *existing* `test_nightly.py` tests (`test_run_calls_fundamentals_and_estimates_every_night_not_just_monday`, `test_run_widens_price_update_to_full_universe`) and the two `news_ingestion`-focused tests, because `_corporate_actions_ordered_tickers()` is unconditional on `active`/`security_type` and doesn't require a `security_universe_tags` row the way `get_active_tickers()` does. Task 4 Step 1 fixes all four before the new step is added, so the wiring step itself never breaks the "no network access in unit tests" invariant.
- **Type consistency:** `corporate_actions_ingestion.refresh(tickers, max_tickers) -> dict` with keys `updated`/`skipped`/`failed`/`budget_hit` is used identically in Task 3's implementation, Task 3's tests, and Task 4's wiring/tests — matching the existing `financial_ingestion.refresh()`/`estimates_ingestion.refresh()` shape exactly. `record_classification()`'s new 6-arg signature is used identically in Task 5's implementation and all of its tests (updated + new).
- **Schema/migration discipline:** every new column in Task 1 is added to both `schema.sql` (fresh DBs) and `_COLUMN_MIGRATIONS` (existing DBs), per the project's established pattern — verified live in Step 5 against a simulated pre-Phase-0.7 table, not just a fresh one.
