# Options Chain Ingestion Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Store a refreshable snapshot of near-term S&P 500 options chains (calls + puts) in the database so screening/recommendation work can query stored data instead of live yfinance calls.

**Architecture:** One new table (`options_chains`, snapshot semantics — delete+reinsert per ticker on refresh) and one new module (`data/options_ingestion.py`) that mirrors the existing `data/price_ingestion.py` / `data/security_master.py` conventions: per-ticker error isolation, `alerts` table on failure, plain functions with no persistent module state.

**Tech Stack:** Python 3.14, sqlite3 (via `db/connection.py`), `yfinance` 1.0, `pandas`, `pytest` 9.1.1.

## Global Constraints

- All dates stored as ISO 8601 TEXT: `YYYY-MM-DD` (from `db/schema.sql` header).
- All writes use upsert (`INSERT OR REPLACE`) — re-runs are always safe (from `db/schema.sql` header).
- Schema is Postgres-compatible standard SQL, no SQLite-specific syntax beyond what's already in `db/schema.sql`.
- Tests never make real network calls — all `yfinance`/HTTP calls are mocked, matching `tests/unit/test_security_master.py` and `tests/unit/test_connection.py`.
- Tests use the `tmp_db` fixture pattern (temp SQLite file + `patch.object(config, "DB_PATH", ...)`) already used across `tests/unit/`.
- Run tests with `python3 -m pytest tests/unit/<file> -q` from the repo root (confirmed working, no `PYTHONPATH` tweaks needed).

---

### Task 1: Schema — `options_chains` table

**Files:**
- Modify: `db/schema.sql` (add table in the PRICE DATA section, add indexes in the INDEXES section)
- Test: `tests/unit/test_options_ingestion.py` (new file)

**Interfaces:**
- Produces: `options_chains` table with columns `(ticker, expiration, option_type, strike, last_price, bid, ask, volume, open_interest, implied_volatility, in_the_money, snapshot_date)`, PRIMARY KEY `(ticker, expiration, option_type, strike)`. Later tasks insert/query this table by these exact column names.

- [ ] **Step 1: Write the failing test**

Create `tests/unit/test_options_ingestion.py`:

```python
"""
Unit tests for data/options_ingestion.py.
All yfinance calls are mocked — no network access.
"""
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

from db import connection
import config


@pytest.fixture
def tmp_db(tmp_path):
    db_path = tmp_path / "test_research.db"
    connection.init_schema(db_path=str(db_path))
    with patch.object(config, "DB_PATH", str(db_path)):
        yield str(db_path)


# ── schema ──────────────────────────────────────────────────────────────────

def test_options_chains_table_has_expected_columns(tmp_db):
    rows = connection.fetchall("PRAGMA table_info(options_chains)", db_path=tmp_db)
    columns = {r["name"] for r in rows}
    expected = {
        "ticker", "expiration", "option_type", "strike", "last_price", "bid",
        "ask", "volume", "open_interest", "implied_volatility", "in_the_money",
        "snapshot_date",
    }
    assert expected.issubset(columns)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/unit/test_options_ingestion.py -q`
Expected: FAIL — `sqlite3.OperationalError: no such table: options_chains` (or the columns set comes back empty and the assertion fails).

- [ ] **Step 3: Add the table to schema.sql**

In `db/schema.sql`, immediately after the existing `prices` table (still inside the `-- PRICE DATA --` section), add:

```sql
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
```

Then, in the `-- INDEXES --` section at the bottom of the file, alongside the other `CREATE INDEX` statements, add:

```sql
CREATE INDEX IF NOT EXISTS idx_options_chains_ticker
    ON options_chains(ticker, expiration);

CREATE INDEX IF NOT EXISTS idx_options_chains_snapshot
    ON options_chains(snapshot_date DESC);
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python3 -m pytest tests/unit/test_options_ingestion.py -q`
Expected: PASS (1 test)

- [ ] **Step 5: Verify existing schema tests still pass**

Run: `python3 -m pytest tests/unit/test_connection.py -q`
Expected: PASS — `test_init_schema_is_idempotent` uses `.issubset()` so the new table doesn't break it.

- [ ] **Step 6: Commit**

```bash
git add db/schema.sql tests/unit/test_options_ingestion.py
git commit -m "Add options_chains table to schema"
```

---

### Task 2: Expiration date-window filter

**Files:**
- Create: `data/options_ingestion.py`
- Test: `tests/unit/test_options_ingestion.py` (append)

**Interfaces:**
- Consumes: nothing (pure function, stdlib only).
- Produces: `_kept_expirations(available: list[str], as_of: date, max_days_out: int) -> list[str]`. Used by Task 4's `refresh()`.

- [ ] **Step 1: Write the failing tests**

Append to `tests/unit/test_options_ingestion.py`:

```python
from datetime import date

# ── _kept_expirations ────────────────────────────────────────────────────────

def test_kept_expirations_filters_by_day_window():
    from data.options_ingestion import _kept_expirations
    available = ["2026-07-22", "2026-07-31", "2026-08-07", "2026-08-25", "2026-11-20"]
    kept = _kept_expirations(available, date(2026, 7, 21), 30)
    assert kept == ["2026-07-22", "2026-07-31", "2026-08-07"]


def test_kept_expirations_excludes_past_dates():
    from data.options_ingestion import _kept_expirations
    available = ["2026-07-10", "2026-07-25"]
    kept = _kept_expirations(available, date(2026, 7, 21), 30)
    assert kept == ["2026-07-25"]


def test_kept_expirations_empty_when_none_within_window():
    from data.options_ingestion import _kept_expirations
    available = ["2026-12-01"]
    kept = _kept_expirations(available, date(2026, 7, 21), 30)
    assert kept == []


def test_kept_expirations_includes_expiration_on_as_of_date():
    from data.options_ingestion import _kept_expirations
    available = ["2026-07-21"]
    kept = _kept_expirations(available, date(2026, 7, 21), 30)
    assert kept == ["2026-07-21"]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/unit/test_options_ingestion.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'data.options_ingestion'` (file doesn't exist yet).

- [ ] **Step 3: Create the module with the minimal implementation**

Create `data/options_ingestion.py`:

```python
"""
Options chain snapshot ingestion.
Stores near-term calls + puts for a universe of tickers. Pure snapshot —
refreshing a ticker deletes its prior rows and inserts the current chain;
no historical accumulation.

Manual trigger only (not wired into jobs/nightly.py):
    python3 -c "from data import options_ingestion; print(options_ingestion.refresh())"
"""
import logging
from datetime import date, datetime, timedelta

import pandas as pd
import yfinance as yf

from data import security_master
from db import connection

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# Internal helpers
# ─────────────────────────────────────────────────────────────────────────────

def _kept_expirations(available: list[str], as_of: date, max_days_out: int) -> list[str]:
    """
    Filter expiration date strings to those within max_days_out calendar days
    of as_of (inclusive on both ends). A day-window is used instead of "first
    N expirations" because not every ticker has weekly options — for a
    monthly-only name, "first 3" could span 3 months, while for a
    weekly-optionable name it spans 3 weeks. A day window is consistent
    across the whole universe.
    """
    cutoff = as_of + timedelta(days=max_days_out)
    kept = []
    for exp_str in available:
        exp_date = datetime.strptime(exp_str, "%Y-%m-%d").date()
        if as_of <= exp_date <= cutoff:
            kept.append(exp_str)
    return kept
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/unit/test_options_ingestion.py -q`
Expected: PASS (5 tests total: 1 from Task 1 + 4 from this task)

- [ ] **Step 5: Commit**

```bash
git add data/options_ingestion.py tests/unit/test_options_ingestion.py
git commit -m "Add expiration date-window filter for options ingestion"
```

---

### Task 3: DataFrame → row conversion

**Files:**
- Modify: `data/options_ingestion.py`
- Test: `tests/unit/test_options_ingestion.py` (append)

**Interfaces:**
- Consumes: nothing new.
- Produces: `_chain_rows(ticker: str, expiration: str, option_type: str, df: pd.DataFrame, snapshot_date: str) -> list[tuple]`. Each tuple is `(ticker, expiration, option_type, strike, last_price, bid, ask, volume, open_interest, implied_volatility, in_the_money, snapshot_date)` — this exact column order is relied on by Task 4's `_UPSERT_OPTIONS` SQL.

- [ ] **Step 1: Write the failing tests**

Append to `tests/unit/test_options_ingestion.py`:

```python
# ── _chain_rows ──────────────────────────────────────────────────────────────

def test_chain_rows_converts_calls_dataframe():
    from data.options_ingestion import _chain_rows
    df = pd.DataFrame([
        {"strike": 180.0, "lastPrice": 4.5, "bid": 4.4, "ask": 4.6,
         "volume": 120, "openInterest": 500, "impliedVolatility": 0.28,
         "inTheMoney": False},
    ])
    rows = _chain_rows("XLK", "2026-08-07", "call", df, "2026-07-21")
    assert rows == [
        ("XLK", "2026-08-07", "call", 180.0, 4.5, 4.4, 4.6, 120, 500, 0.28, 0, "2026-07-21")
    ]


def test_chain_rows_handles_missing_volume_and_open_interest():
    from data.options_ingestion import _chain_rows
    df = pd.DataFrame([
        {"strike": 200.0, "lastPrice": 1.0, "bid": 0.9, "ask": 1.1,
         "volume": float("nan"), "openInterest": float("nan"),
         "impliedVolatility": 0.35, "inTheMoney": True},
    ])
    rows = _chain_rows("XLK", "2026-08-07", "call", df, "2026-07-21")
    assert rows[0][7] is None    # volume
    assert rows[0][8] is None    # open_interest
    assert rows[0][10] == 1      # in_the_money


def test_chain_rows_returns_empty_list_for_empty_dataframe():
    from data.options_ingestion import _chain_rows
    df = pd.DataFrame(columns=["strike", "lastPrice", "bid", "ask", "volume",
                                "openInterest", "impliedVolatility", "inTheMoney"])
    rows = _chain_rows("XLK", "2026-08-07", "put", df, "2026-07-21")
    assert rows == []
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/unit/test_options_ingestion.py -q`
Expected: FAIL — `ImportError: cannot import name '_chain_rows'`

- [ ] **Step 3: Add the implementation**

Append to `data/options_ingestion.py` (after `_kept_expirations`):

```python
def _chain_rows(
    ticker: str, expiration: str, option_type: str, df: pd.DataFrame, snapshot_date: str
) -> list[tuple]:
    """Convert a yfinance calls/puts DataFrame into DB row tuples."""
    rows = []
    for _, r in df.iterrows():
        rows.append((
            ticker,
            expiration,
            option_type,
            _safe_float(r.get("strike")),
            _safe_float(r.get("lastPrice")),
            _safe_float(r.get("bid")),
            _safe_float(r.get("ask")),
            _safe_int(r.get("volume")),
            _safe_int(r.get("openInterest")),
            _safe_float(r.get("impliedVolatility")),
            1 if bool(r.get("inTheMoney")) else 0,
            snapshot_date,
        ))
    return rows


def _safe_float(val) -> float | None:
    try:
        f = float(val)
        return f if not pd.isna(f) else None
    except (TypeError, ValueError):
        return None


def _safe_int(val) -> int | None:
    try:
        f = float(val)
        return int(f) if not pd.isna(f) else None
    except (TypeError, ValueError):
        return None
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/unit/test_options_ingestion.py -q`
Expected: PASS (8 tests total)

- [ ] **Step 5: Commit**

```bash
git add data/options_ingestion.py tests/unit/test_options_ingestion.py
git commit -m "Add DataFrame-to-row conversion for options chains"
```

---

### Task 4: `refresh()` orchestration

**Files:**
- Modify: `data/options_ingestion.py`
- Test: `tests/unit/test_options_ingestion.py` (append)

**Interfaces:**
- Consumes: `_kept_expirations` (Task 2), `_chain_rows` (Task 3), `security_master.get_active_tickers(universe, security_type)` (existing, `data/security_master.py:213`), `connection.execute`/`connection.executemany` (existing, `db/connection.py`).
- Produces: `refresh(universe: str = "sp500", max_days_out: int = 30) -> dict` returning `{"tickers_processed": int, "contracts_loaded": int, "failed": list[str]}`. Task 5 does not depend on this function directly but shares the same module.

- [ ] **Step 1: Write the failing tests**

Append to `tests/unit/test_options_ingestion.py`:

```python
# ── refresh ───────────────────────────────────────────────────────────────────

class _FakeChain:
    def __init__(self, calls_df, puts_df):
        self.calls = calls_df
        self.puts = puts_df


class _FakeYfTicker:
    """Stand-in for yf.Ticker(symbol) — .options and .option_chain(exp)."""

    def __init__(self, options, chains):
        self._options = options
        self._chains = chains  # dict: expiration -> _FakeChain

    @property
    def options(self):
        return self._options

    def option_chain(self, expiration):
        return self._chains[expiration]


def _seed_security(ticker, tmp_db):
    connection.execute(
        "INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at) "
        "VALUES (?,?,?,?,?,?)",
        (ticker, ticker, "equity", 1, "2026-01-01", "2026-01-01"),
        db_path=tmp_db,
    )


def _one_row_chain():
    calls = pd.DataFrame([
        {"strike": 100.0, "lastPrice": 2.0, "bid": 1.9, "ask": 2.1, "volume": 10,
         "openInterest": 50, "impliedVolatility": 0.3, "inTheMoney": False},
    ])
    puts = pd.DataFrame([
        {"strike": 95.0, "lastPrice": 1.5, "bid": 1.4, "ask": 1.6, "volume": 5,
         "openInterest": 20, "impliedVolatility": 0.32, "inTheMoney": False},
    ])
    return _FakeChain(calls, puts)


def test_refresh_loads_calls_and_puts_for_kept_expirations(tmp_db):
    _seed_security("AAA", tmp_db)
    fake_ticker = _FakeYfTicker(
        options=("2026-07-31",),
        chains={"2026-07-31": _one_row_chain()},
    )
    with patch("data.options_ingestion.security_master.get_active_tickers",
               return_value=["AAA"]), \
         patch("data.options_ingestion.yf.Ticker", return_value=fake_ticker), \
         patch("data.options_ingestion.date") as mock_date:
        mock_date.today.return_value = date(2026, 7, 21)
        from data.options_ingestion import refresh
        result = refresh(universe="sp500", max_days_out=30)

    assert result == {"tickers_processed": 1, "contracts_loaded": 2, "failed": []}
    rows = connection.fetchall(
        "SELECT option_type, strike FROM options_chains WHERE ticker='AAA' ORDER BY option_type",
        db_path=tmp_db,
    )
    assert [(r["option_type"], r["strike"]) for r in rows] == [("call", 100.0), ("put", 95.0)]


def test_refresh_skips_ticker_with_no_expirations_in_window(tmp_db):
    _seed_security("BBB", tmp_db)
    fake_ticker = _FakeYfTicker(options=("2026-12-01",), chains={})
    with patch("data.options_ingestion.security_master.get_active_tickers",
               return_value=["BBB"]), \
         patch("data.options_ingestion.yf.Ticker", return_value=fake_ticker), \
         patch("data.options_ingestion.date") as mock_date:
        mock_date.today.return_value = date(2026, 7, 21)
        from data.options_ingestion import refresh
        result = refresh(universe="sp500", max_days_out=30)

    assert result == {"tickers_processed": 1, "contracts_loaded": 0, "failed": []}


def test_refresh_records_failed_ticker_and_continues(tmp_db):
    _seed_security("CCC", tmp_db)
    _seed_security("DDD", tmp_db)

    def _ticker_factory(symbol):
        if symbol == "CCC":
            raise RuntimeError("no options listed")
        return _FakeYfTicker(options=("2026-07-31",), chains={"2026-07-31": _one_row_chain()})

    with patch("data.options_ingestion.security_master.get_active_tickers",
               return_value=["CCC", "DDD"]), \
         patch("data.options_ingestion.yf.Ticker", side_effect=_ticker_factory), \
         patch("data.options_ingestion.date") as mock_date:
        mock_date.today.return_value = date(2026, 7, 21)
        from data.options_ingestion import refresh
        result = refresh(universe="sp500", max_days_out=30)

    assert result["failed"] == ["CCC"]
    assert result["tickers_processed"] == 1
    assert result["contracts_loaded"] == 2

    alert = connection.fetchone(
        "SELECT alert_type, ticker FROM alerts WHERE ticker='CCC'", db_path=tmp_db
    )
    assert alert["alert_type"] == "api_error"


def test_refresh_replaces_prior_rows_on_rerun(tmp_db):
    _seed_security("EEE", tmp_db)
    fake_ticker = _FakeYfTicker(
        options=("2026-07-31",), chains={"2026-07-31": _one_row_chain()}
    )
    with patch("data.options_ingestion.security_master.get_active_tickers",
               return_value=["EEE"]), \
         patch("data.options_ingestion.yf.Ticker", return_value=fake_ticker), \
         patch("data.options_ingestion.date") as mock_date:
        mock_date.today.return_value = date(2026, 7, 21)
        from data.options_ingestion import refresh
        refresh(universe="sp500", max_days_out=30)
        refresh(universe="sp500", max_days_out=30)

    rows = connection.fetchall(
        "SELECT * FROM options_chains WHERE ticker='EEE'", db_path=tmp_db
    )
    assert len(rows) == 2  # 1 call + 1 put, not duplicated by the second run
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/unit/test_options_ingestion.py -q`
Expected: FAIL — `ImportError: cannot import name 'refresh'`

- [ ] **Step 3: Add the implementation**

Append to `data/options_ingestion.py`:

```python
_UPSERT_OPTIONS = """
INSERT OR REPLACE INTO options_chains
    (ticker, expiration, option_type, strike, last_price, bid, ask,
     volume, open_interest, implied_volatility, in_the_money, snapshot_date)
VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
"""


def refresh(universe: str = "sp500", max_days_out: int = 30) -> dict:
    """
    Upsert a snapshot of near-term calls + puts for every active ticker in
    universe. Each ticker's prior rows are deleted before its fresh rows are
    inserted — this is a point-in-time snapshot, not a historical log.
    Returns {tickers_processed, contracts_loaded, failed}.
    """
    tickers = security_master.get_active_tickers(universe=universe, security_type="equity")
    today = date.today()
    snapshot_date = today.isoformat()

    tickers_processed = 0
    contracts_loaded = 0
    failed = []

    for i, ticker in enumerate(tickers):
        try:
            yf_ticker = yf.Ticker(ticker)
            kept = _kept_expirations(list(yf_ticker.options), today, max_days_out)

            rows = []
            for expiration in kept:
                chain = yf_ticker.option_chain(expiration)
                rows.extend(_chain_rows(ticker, expiration, "call", chain.calls, snapshot_date))
                rows.extend(_chain_rows(ticker, expiration, "put", chain.puts, snapshot_date))

            connection.execute("DELETE FROM options_chains WHERE ticker=?", (ticker,))
            if rows:
                connection.executemany(_UPSERT_OPTIONS, rows)

            tickers_processed += 1
            contracts_loaded += len(rows)

        except Exception as exc:
            logger.warning("options_ingestion failed for %s: %s", ticker, exc)
            _log_alert("api_error", ticker, f"options refresh failed: {exc}")
            failed.append(ticker)

        if (i + 1) % 50 == 0:
            logger.info("options_ingestion: processed %d/%d tickers", i + 1, len(tickers))

    logger.info(
        "options_ingestion.refresh(%s): tickers_processed=%d contracts_loaded=%d failed=%d",
        universe, tickers_processed, contracts_loaded, len(failed),
    )
    return {
        "tickers_processed": tickers_processed,
        "contracts_loaded": contracts_loaded,
        "failed": failed,
    }


def _log_alert(alert_type: str, ticker: str | None, message: str) -> None:
    try:
        connection.execute(
            "INSERT INTO alerts (date, ticker, alert_type, message, delivered) VALUES (?,?,?,?,0)",
            (date.today().isoformat(), ticker, alert_type, message),
        )
    except Exception:
        pass
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/unit/test_options_ingestion.py -q`
Expected: PASS (12 tests total)

- [ ] **Step 5: Commit**

```bash
git add data/options_ingestion.py tests/unit/test_options_ingestion.py
git commit -m "Add refresh() orchestration for options chain ingestion"
```

---

### Task 5: `get_chain()` read helper

**Files:**
- Modify: `data/options_ingestion.py`
- Test: `tests/unit/test_options_ingestion.py` (append)

**Interfaces:**
- Consumes: `options_chains` table (Task 1), `connection.fetchall` (existing).
- Produces: `get_chain(ticker: str, expiration: str = None) -> list[dict]`. Public entry point for future screening code.

- [ ] **Step 1: Write the failing tests**

Append to `tests/unit/test_options_ingestion.py`:

```python
# ── get_chain ─────────────────────────────────────────────────────────────────

def _seed_chain_row(tmp_db, ticker, expiration, option_type, strike):
    connection.execute(
        "INSERT INTO options_chains "
        "(ticker, expiration, option_type, strike, last_price, bid, ask, "
        " volume, open_interest, implied_volatility, in_the_money, snapshot_date) "
        "VALUES (?,?,?,?,2.0,1.9,2.1,10,50,0.3,0,'2026-07-21')",
        (ticker, expiration, option_type, strike),
        db_path=tmp_db,
    )


def test_get_chain_filters_by_ticker(tmp_db):
    _seed_security("FFF", tmp_db)
    _seed_security("GGG", tmp_db)
    _seed_chain_row(tmp_db, "FFF", "2026-07-31", "call", 100.0)
    _seed_chain_row(tmp_db, "GGG", "2026-07-31", "call", 200.0)

    from data.options_ingestion import get_chain
    rows = get_chain("FFF")

    assert len(rows) == 1
    assert rows[0]["ticker"] == "FFF"
    assert rows[0]["strike"] == 100.0


def test_get_chain_filters_by_expiration_when_given(tmp_db):
    _seed_security("HHH", tmp_db)
    _seed_chain_row(tmp_db, "HHH", "2026-07-31", "call", 100.0)
    _seed_chain_row(tmp_db, "HHH", "2026-08-07", "call", 105.0)

    from data.options_ingestion import get_chain
    rows = get_chain("HHH", expiration="2026-08-07")

    assert len(rows) == 1
    assert rows[0]["expiration"] == "2026-08-07"


def test_get_chain_returns_empty_list_when_no_rows(tmp_db):
    _seed_security("III", tmp_db)
    from data.options_ingestion import get_chain
    rows = get_chain("III")

    assert rows == []
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/unit/test_options_ingestion.py -q`
Expected: FAIL — `ImportError: cannot import name 'get_chain'`

- [ ] **Step 3: Add the implementation**

Append to `data/options_ingestion.py`:

```python
def get_chain(ticker: str, expiration: str = None) -> list[dict]:
    """
    Read stored snapshot rows for ticker, optionally filtered to one
    expiration. No network calls — reads options_chains only.
    """
    if expiration:
        rows = connection.fetchall(
            "SELECT * FROM options_chains WHERE ticker=? AND expiration=? "
            "ORDER BY option_type, strike",
            (ticker, expiration),
        )
    else:
        rows = connection.fetchall(
            "SELECT * FROM options_chains WHERE ticker=? "
            "ORDER BY expiration, option_type, strike",
            (ticker,),
        )
    return [dict(r) for r in rows]
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/unit/test_options_ingestion.py -q`
Expected: PASS (15 tests total)

- [ ] **Step 5: Run the full test suite to confirm no regressions**

Run: `python3 -m pytest tests/unit -q`
Expected: PASS, all tests (existing + 15 new)

- [ ] **Step 6: Commit**

```bash
git add data/options_ingestion.py tests/unit/test_options_ingestion.py
git commit -m "Add get_chain() read helper for stored options snapshots"
```

---

## Self-Review Notes

- **Spec coverage:** Schema (Task 1), day-window expiration filter (Task 2), calls+puts DataFrame handling (Task 3), `refresh()` with per-ticker error isolation + alerts (Task 4), `get_chain()` read helper (Task 5). No manual-trigger CLI script was added — the spec's "manual only" decision means a plain importable function is sufficient, matching how `security_master.refresh()` itself has no dedicated CLI wrapper.
- **Placeholder scan:** No TBD/TODO; every step has complete, runnable code.
- **Type consistency:** `_chain_rows` return tuple order matches `_UPSERT_OPTIONS` column order exactly (`ticker, expiration, option_type, strike, last_price, bid, ask, volume, open_interest, implied_volatility, in_the_money, snapshot_date`) — checked against both Task 3 and Task 4. `refresh()`'s return dict keys (`tickers_processed`, `contracts_loaded`, `failed`) are used consistently in every Task 4 test.
