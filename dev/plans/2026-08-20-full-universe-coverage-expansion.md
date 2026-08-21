# Full-Universe Coverage Expansion Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Close the gap between the security master's ~11,345 tracked tickers and the ~1,025 (`sp500 ∪ russell1000`) that currently have identity, fundamentals/estimates, and price coverage — without tripping yfinance's unofficial rate limits.

**Architecture:** Four independent-ish tracks against the existing ingestion modules: (A) fix a live data-corruption bug in `security_master.refresh()`, (B) persist a value `financial_ingestion.py` already computes but discards, (C) move fundamentals/estimates ingestion from a monthly, narrow-scope call into a nightly, full-scope, budget-capped rotation, (D) run a one-time price backfill using the batching `price_ingestion.py` already has, then widen the nightly incremental scope. No schema changes — `market_cap`/`market_cap_band` columns already exist.

**Tech Stack:** Python, SQLite, yfinance, pandas, pytest with `unittest.mock`.

**Spec:** `dev/arch-design.md` §12 (ADR-13 through ADR-16) and `dev/tech-spec.md` §23. Task tracker: `dev/dev-plan.md` "Phase 0.5" section (tasks 0.5.1–0.5.13, which this plan implements).

## Global Constraints

- No new third-party dependencies — everything uses `yfinance`, `pandas`, `requests`, `sqlite3` already in the codebase.
- No schema changes — `securities.market_cap`/`market_cap_band` already exist (added in Phase 0, never populated).
- All new/modified ingestion code must follow the existing per-ticker try/except-continue pattern — one ticker's failure must never abort a batch.
- All DB access goes through `db/connection.py`'s `execute`/`fetchone`/`fetchall`/`executemany` — no raw `sqlite3.connect()` calls in new code.
- Tests use the `tmp_db` fixture pattern already established in `tests/unit/test_security_master.py`/`test_estimates_ingestion.py` (temp SQLite file + `patch.object(config, "DB_PATH", ...)`) — no network access in any unit test.
- Two steps in this plan (Task 2, Task 11) write to the **live** `db/research.db`, not a test fixture — confirm with the user before running either.

---

### Task 1: Fix the sector/industry overwrite bug in `security_master.refresh()`

**Files:**
- Modify: `data/security_master.py:214-222`
- Test: `tests/unit/test_security_master.py`

**Interfaces:**
- Consumes: nothing new — same `refresh(universe: str) -> dict` signature.
- Produces: `refresh()`'s existing-ticker UPDATE no longer accepts a blank `sector`/`industry` as a value to write. No signature change, so nothing downstream needs to change.

- [ ] **Step 1: Write the failing regression test**

Add to `tests/unit/test_security_master.py`, in the `## refresh` section (near `test_refresh_all_us_etf_sets_etf_security_type`):

```python
def test_refresh_does_not_blank_existing_sector(tmp_db):
    """
    A universe whose loader returns sector="" (e.g. all_us_equity, sourced from
    NASDAQ Trader) must NOT overwrite a real sector value already written by a
    richer source (e.g. sp500, sourced from Wikipedia's GICS table).
    Replays the bug found 2026-08-20: AAPL/MSFT/JPM/XOM had sector/industry
    wiped because all_us_equity's refresh ran after sp500's in the same
    monthly.py loop.
    """
    import data.security_master as sm

    # Seed AAPL with a real sector/industry, as if sp500's refresh already ran.
    connection.execute(
        """INSERT INTO securities
           (ticker, name, exchange, sector, industry, security_type, active, created_at, updated_at)
           VALUES ('AAPL', 'Apple Inc.', 'NASDAQ', 'Technology', 'Technology Hardware', 'equity', 1, '2026-01-01', '2026-01-01')""",
        db_path=tmp_db,
    )

    # all_us_equity's loader always returns sector="", industry="" (NASDAQ Trader
    # has no GICS data) — mock requests so refresh("all_us_equity") sees AAPL.
    fake_listed = (
        "Symbol|Security Name|Market Category|Test Issue|Financial Status|ETF|Round Lot Size\n"
        "AAPL|Apple Inc. - Common Stock|Q|N|N|N|100\n"
        "0000001|Record Count\n"
    )
    fake_other = (
        "ACT Symbol|Security Name|Exchange|CQS Symbol|ETF|Round Lot Size|Test Issue|NASDAQ Symbol\n"
        "0000001|Record Count\n"
    )

    def _get(url, **kwargs):
        mock = MagicMock()
        mock.raise_for_status = MagicMock()
        mock.text = fake_listed if "nasdaqlisted" in url else fake_other
        return mock

    with patch.object(sm, "requests") as mock_req:
        mock_req.get.side_effect = _get
        sm.refresh("all_us_equity")

    row = connection.fetchone(
        "SELECT sector, industry FROM securities WHERE ticker='AAPL'", db_path=tmp_db
    )
    assert row["sector"] == "Technology"
    assert row["industry"] == "Technology Hardware"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/unit/test_security_master.py::test_refresh_does_not_blank_existing_sector -v`
Expected: FAIL — `assert '' == 'Technology'` (the bug: `all_us_equity`'s blank sector overwrote AAPL's real one).

- [ ] **Step 3: Fix the UPDATE statement**

In `data/security_master.py`, inside `refresh()`, replace:

```python
            if existing:
                conn.execute(
                    """UPDATE securities
                       SET name=?, exchange=?, sector=?, industry=?,
                           security_type=?, active=1, updated_at=?
                       WHERE ticker=?""",
                    (row["name"], row["exchange"], row["sector"],
                     row["industry"], security_type, today, ticker),
                )
```

with:

```python
            if existing:
                conn.execute(
                    """UPDATE securities
                       SET name=?, exchange=?,
                           sector=COALESCE(NULLIF(?, ''), sector),
                           industry=COALESCE(NULLIF(?, ''), industry),
                           security_type=?, active=1, updated_at=?
                       WHERE ticker=?""",
                    (row["name"], row["exchange"], row["sector"],
                     row["industry"], security_type, today, ticker),
                )
```

`NULLIF(?, '')` turns an incoming blank into SQL `NULL`; `COALESCE` then falls back to the column's current value. A blank from any universe's loader can now only leave `sector`/`industry` unchanged, never overwrite a real value — independent of which order `_UNIVERSES` runs in.

- [ ] **Step 4: Run test to verify it passes**

Run: `python3 -m pytest tests/unit/test_security_master.py::test_refresh_does_not_blank_existing_sector -v`
Expected: PASS

- [ ] **Step 5: Run the full existing test_security_master.py suite to confirm no regressions**

Run: `python3 -m pytest tests/unit/test_security_master.py -v`
Expected: all tests PASS (the coalescing change must not break `test_refresh_adds_new_securities`, `test_refresh_marks_removed_as_inactive`, etc. — those all pass non-empty sector/industry values already, so `NULLIF` is a no-op for them).

- [ ] **Step 6: Commit**

```bash
git add data/security_master.py tests/unit/test_security_master.py
git commit -m "fix: prevent refresh() from blanking sector/industry with an empty value from a lower-quality universe source"
```

---

### Task 2: One-time live-DB repair — restore sector/industry wiped by the pre-fix bug

**Files:** none (operational task against the live `db/research.db`)

**Interfaces:**
- Consumes: `data.security_master.refresh(universe: str) -> dict` (unchanged signature, now with Task 1's fix applied).
- Produces: nothing for later tasks — this is a standalone data-repair step.

**This step writes to the live database — confirm with the user before running.**

- [ ] **Step 1: Confirm Task 1 is deployed**

Verify the fix from Task 1 is present in the running code (not just committed) — the repair is pointless if run before the fix, since a subsequent `monthly.py` run would just re-wipe the data.

- [ ] **Step 2: Spot-check current wiped state**

```bash
sqlite3 db/research.db "SELECT ticker, sector, industry FROM securities WHERE ticker IN ('AAPL','MSFT','JPM','XOM');"
```
Expected (pre-repair): all four rows show empty `sector`/`industry`.

- [ ] **Step 3: Run the repair**

```bash
python3 -c "
from data import security_master
for universe in ('sp500', 'russell1000', 'russell3000'):
    result = security_master.refresh(universe=universe)
    print(universe, result)
"
```

Run in this order (`sp500` first) since it's the richest source (Wikipedia GICS, includes `industry`); `russell1000`/`russell3000` (iShares, `sector` only) fill in the rest without overwriting what `sp500` just set, thanks to Task 1's coalescing fix.

- [ ] **Step 4: Verify the repair**

```bash
sqlite3 db/research.db "SELECT ticker, sector, industry FROM securities WHERE ticker IN ('AAPL','MSFT','JPM','XOM');"
```
Expected: all four rows now show non-empty `sector` (and `industry` for AAPL/MSFT/JPM/XOM, since they're all S&P 500 members).

```bash
sqlite3 db/research.db "SELECT COUNT(*) FROM securities WHERE security_type='equity' AND active=1 AND sector != '';"
```
Expected: count is well above the pre-repair baseline of 272 (ideally close to the ~1,025-ticker `sp500 ∪ russell1000 ∪ russell3000` total, since those are the only sources that supply sector today).

- [ ] **Step 5: No commit needed** — this step changes only the live database, not tracked files.

---

### Task 3: Populate `market_cap`/`market_cap_band` in `financial_ingestion.py`

**Files:**
- Modify: `data/financial_ingestion.py:166-206` (`_update_valuation_ratios`)
- Create: `tests/unit/test_financial_ingestion.py` (new file — no test file exists for this module today)

**Interfaces:**
- Consumes: `info: dict` (yfinance `.info` payload, already fetched in `_refresh_one`), `ticker: str`.
- Produces: `_band_for(market_cap: float | None) -> str | None` — a module-level helper other future callers could reuse (kept private/underscore-prefixed for now, no external consumers).

- [ ] **Step 1: Write the failing test for `_band_for`**

Create `tests/unit/test_financial_ingestion.py`:

```python
"""
Unit tests for data/financial_ingestion.py.
All yfinance/network calls are mocked — no network access.
"""
from unittest.mock import patch

import pytest

import config
from db import connection


@pytest.fixture
def tmp_db(tmp_path):
    db_path = tmp_path / "test_research.db"
    connection.init_schema(db_path=str(db_path))
    with patch.object(config, "DB_PATH", str(db_path)):
        yield str(db_path)


def test_band_for_thresholds():
    from data.financial_ingestion import _band_for

    assert _band_for(None) is None
    assert _band_for(299_999_999) == "micro"
    assert _band_for(300_000_000) == "small"
    assert _band_for(1_999_999_999) == "small"
    assert _band_for(2_000_000_000) == "mid"
    assert _band_for(9_999_999_999) == "mid"
    assert _band_for(10_000_000_000) == "large"
    assert _band_for(199_999_999_999) == "large"
    assert _band_for(200_000_000_000) == "mega"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/unit/test_financial_ingestion.py::test_band_for_thresholds -v`
Expected: FAIL — `ImportError: cannot import name '_band_for'`.

- [ ] **Step 3: Implement `_band_for`**

In `data/financial_ingestion.py`, add this function near `_update_valuation_ratios` (below it, in the same file):

```python
def _band_for(market_cap: float | None) -> str | None:
    """Bucket a numeric market cap into micro/small/mid/large/mega."""
    if market_cap is None:
        return None
    if market_cap < 300e6:
        return "micro"
    if market_cap < 2e9:
        return "small"
    if market_cap < 10e9:
        return "mid"
    if market_cap < 200e9:
        return "large"
    return "mega"
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python3 -m pytest tests/unit/test_financial_ingestion.py::test_band_for_thresholds -v`
Expected: PASS

- [ ] **Step 5: Write the failing test for the write-through**

Add to `tests/unit/test_financial_ingestion.py`:

```python
def _seed_for_valuation(tmp_db, ticker, adj_close, total_debt=0, cash=0,
                         revenue=None, ebitda=None, eps_diluted=None, fcf=None):
    connection.execute(
        """INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at)
           VALUES (?, ?, 'equity', 1, '2026-01-01', '2026-01-01')""",
        (ticker, ticker), db_path=tmp_db,
    )
    connection.execute(
        "INSERT INTO prices (ticker, date, adj_close) VALUES (?, '2026-08-01', ?)",
        (ticker, adj_close), db_path=tmp_db,
    )
    connection.execute(
        """INSERT INTO financials
           (ticker, period, period_type, report_date, revenue, ebitda,
            net_income, eps_diluted, fcf, total_debt, cash)
           VALUES (?, 'TTM', 'ttm', '2026-06-30', ?, ?, 0, ?, ?, ?, ?)""",
        (ticker, revenue, ebitda, eps_diluted, fcf, total_debt, cash),
        db_path=tmp_db,
    )


def test_update_valuation_ratios_persists_market_cap_and_band(tmp_db):
    from data.financial_ingestion import _update_valuation_ratios

    _seed_for_valuation(tmp_db, "AAPL", adj_close=200.0, revenue=4e11,
                         ebitda=1.3e11, eps_diluted=6.5, fcf=1e11)

    _update_valuation_ratios("AAPL", {"sharesOutstanding": 15_000_000_000})

    row = connection.fetchone(
        "SELECT market_cap, market_cap_band FROM securities WHERE ticker='AAPL'",
        db_path=tmp_db,
    )
    assert row["market_cap"] == pytest.approx(200.0 * 15_000_000_000)
    assert row["market_cap_band"] == "mega"


def test_update_valuation_ratios_leaves_market_cap_untouched_when_no_shares(tmp_db):
    """A transient info miss (no sharesOutstanding) must not null out a previously-good value."""
    from data.financial_ingestion import _update_valuation_ratios

    _seed_for_valuation(tmp_db, "AAPL", adj_close=200.0, revenue=4e11,
                         ebitda=1.3e11, eps_diluted=6.5, fcf=1e11)
    connection.execute(
        "UPDATE securities SET market_cap=3e12, market_cap_band='mega' WHERE ticker='AAPL'",
        db_path=tmp_db,
    )

    _update_valuation_ratios("AAPL", {})  # no sharesOutstanding this time

    row = connection.fetchone(
        "SELECT market_cap, market_cap_band FROM securities WHERE ticker='AAPL'",
        db_path=tmp_db,
    )
    assert row["market_cap"] == pytest.approx(3e12)
    assert row["market_cap_band"] == "mega"
```

- [ ] **Step 6: Run tests to verify they fail**

Run: `python3 -m pytest tests/unit/test_financial_ingestion.py -v`
Expected: `test_update_valuation_ratios_persists_market_cap_and_band` FAILS (no write to `securities` happens yet — `market_cap`/`market_cap_band` are still `NULL`). The "leaves untouched" test currently PASSES vacuously (nothing writes at all yet) — that's fine, Step 8 must keep it passing for the right reason.

- [ ] **Step 7: Implement the write-through**

In `data/financial_ingestion.py`, inside `_update_valuation_ratios`, immediately after the existing line `market_cap = price * shares`, add:

```python
    connection.execute(
        "UPDATE securities SET market_cap=?, market_cap_band=? WHERE ticker=?",
        (market_cap, _band_for(market_cap), ticker),
    )
```

The existing early-return `if not shares: return` (a few lines above) already guarantees this only runs when `market_cap` was actually computable — so a transient `info` miss (no `sharesOutstanding`) hits the early return and never touches `securities.market_cap`, leaving any previously-written value alone. No extra guard needed.

- [ ] **Step 8: Run tests to verify they pass**

Run: `python3 -m pytest tests/unit/test_financial_ingestion.py -v`
Expected: all PASS.

- [ ] **Step 9: Run the full test suite to confirm no regressions**

Run: `python3 -m pytest tests/unit -v`
Expected: all PASS (in particular, no existing test in `test_security_master.py`/`test_estimates_ingestion.py`/etc. exercises `_update_valuation_ratios`, so this should be additive-only).

- [ ] **Step 10: Commit**

```bash
git add data/financial_ingestion.py tests/unit/test_financial_ingestion.py
git commit -m "feat: persist market_cap/market_cap_band using data already fetched from yfinance"
```

---

### Task 4: Add oldest-first ticker ordering helpers to `jobs/nightly.py`

**Files:**
- Modify: `jobs/nightly.py`
- Create: `tests/unit/test_nightly.py` (new file — no test file exists for this module today)

**Interfaces:**
- Consumes: `db/connection.py`'s `fetchall(sql, params, db_path) -> list`.
- Produces: `_financials_ordered_tickers() -> list[str]` and `_estimates_ordered_tickers() -> list[str]` — both take no arguments (query `securities`/`financials`/`estimates` directly), both return active-equity tickers ordered never-fetched-first then oldest-first. Task 5 consumes both.

- [ ] **Step 1: Write the failing test for `_financials_ordered_tickers`**

Create `tests/unit/test_nightly.py`:

```python
"""
Unit tests for jobs/nightly.py's ticker-ordering helpers.
No network access — these are pure SQL-query functions.
"""
from unittest.mock import patch

import pytest

import config
from db import connection


@pytest.fixture
def tmp_db(tmp_path):
    db_path = tmp_path / "test_research.db"
    connection.init_schema(db_path=str(db_path))
    with patch.object(config, "DB_PATH", str(db_path)):
        yield str(db_path)


def _seed_equity(tmp_db, ticker, active=1):
    connection.execute(
        """INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at)
           VALUES (?, ?, 'equity', ?, '2026-01-01', '2026-01-01')""",
        (ticker, ticker, active), db_path=tmp_db,
    )


def test_financials_ordered_tickers_puts_never_fetched_first(tmp_db):
    import jobs.nightly as nightly

    _seed_equity(tmp_db, "OLD")   # has a stale financials row
    _seed_equity(tmp_db, "NEW")   # never fetched
    _seed_equity(tmp_db, "RECENT")  # has a recent financials row
    connection.execute(
        "INSERT INTO financials (ticker, period, period_type, report_date) VALUES ('OLD', '2025-Q1', 'quarterly', '2025-01-01')",
        db_path=tmp_db,
    )
    connection.execute(
        "INSERT INTO financials (ticker, period, period_type, report_date) VALUES ('RECENT', '2026-Q2', 'quarterly', '2026-06-01')",
        db_path=tmp_db,
    )

    result = nightly._financials_ordered_tickers()

    assert result == ["NEW", "OLD", "RECENT"]


def test_financials_ordered_tickers_excludes_inactive_and_non_equity(tmp_db):
    import jobs.nightly as nightly

    _seed_equity(tmp_db, "ACTIVE")
    _seed_equity(tmp_db, "INACTIVE", active=0)
    connection.execute(
        """INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at)
           VALUES ('SPY', 'SPDR S&P 500', 'etf', 1, '2026-01-01', '2026-01-01')""",
        db_path=tmp_db,
    )

    result = nightly._financials_ordered_tickers()

    assert result == ["ACTIVE"]


def test_estimates_ordered_tickers_puts_never_fetched_first(tmp_db):
    import jobs.nightly as nightly

    _seed_equity(tmp_db, "OLD")
    _seed_equity(tmp_db, "NEW")
    connection.execute(
        "INSERT INTO estimates (ticker, period_type, updated_date) VALUES ('OLD', 'next_quarter', '2026-01-01')",
        db_path=tmp_db,
    )

    result = nightly._estimates_ordered_tickers()

    assert result == ["NEW", "OLD"]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/unit/test_nightly.py -v`
Expected: FAIL — `AttributeError: module 'jobs.nightly' has no attribute '_financials_ordered_tickers'`.

- [ ] **Step 3: Implement both helpers**

In `jobs/nightly.py`, add after the existing imports (after `from data import price_ingestion, security_master`):

```python
def _financials_ordered_tickers() -> list[str]:
    """
    Active equities, ordered never-fetched-first then oldest-report-first.
    Feeds financial_ingestion.refresh()'s input list so the nightly budget
    rotates through the full universe instead of always hitting the same
    alphabetically-first tickers.
    """
    rows = connection.fetchall(
        """SELECT s.ticker
           FROM securities s
           LEFT JOIN (
               SELECT ticker, MAX(report_date) AS last_report
               FROM financials
               WHERE period_type = 'quarterly'
               GROUP BY ticker
           ) f ON f.ticker = s.ticker
           WHERE s.active = 1 AND s.security_type = 'equity'
           ORDER BY (f.last_report IS NOT NULL), f.last_report ASC, s.ticker ASC"""
    )
    return [r["ticker"] for r in rows]


def _estimates_ordered_tickers() -> list[str]:
    """Same ordering as _financials_ordered_tickers(), keyed off estimates.updated_date."""
    rows = connection.fetchall(
        """SELECT s.ticker
           FROM securities s
           LEFT JOIN (
               SELECT ticker, MAX(updated_date) AS last_updated
               FROM estimates
               GROUP BY ticker
           ) e ON e.ticker = s.ticker
           WHERE s.active = 1 AND s.security_type = 'equity'
           ORDER BY (e.last_updated IS NOT NULL), e.last_updated ASC, s.ticker ASC"""
    )
    return [r["ticker"] for r in rows]
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/unit/test_nightly.py -v`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add jobs/nightly.py tests/unit/test_nightly.py
git commit -m "feat: add oldest-first ticker ordering helpers for the fundamentals/estimates rotation"
```

---

### Task 5: Wire the fundamentals/estimates rotation into `jobs/nightly.py`, remove the old Monday-only gate

**Files:**
- Modify: `jobs/nightly.py`
- Modify: `tests/unit/test_nightly.py`

**Interfaces:**
- Consumes: `_financials_ordered_tickers()`, `_estimates_ordered_tickers()` (Task 4); `financial_ingestion.refresh(tickers: list[str], max_tickers: int = None) -> dict`; `estimates_ingestion.refresh(tickers: list[str], max_tickers: int = None) -> dict` (both already exist, unchanged).
- Produces: `run(as_of_date: str = None) -> None` keeps its return type; the `force_financials` parameter and `--force-financials` CLI flag are removed (no longer meaningful once the rotation runs every night unconditionally).

- [ ] **Step 1: Write the failing test for unconditional nightly execution**

Add to `tests/unit/test_nightly.py`:

```python
def test_run_calls_fundamentals_and_estimates_every_night_not_just_monday(tmp_db):
    """
    A Tuesday (2026-08-18 is a Tuesday) must still trigger the fundamentals/
    estimates rotation — this replaces the old is_monday-gated behavior.
    """
    import jobs.nightly as nightly

    _seed_equity(tmp_db, "AAPL")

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

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/unit/test_nightly.py::test_run_calls_fundamentals_and_estimates_every_night_not_just_monday -v`
Expected: FAIL — `ModuleNotFoundError` or `AttributeError` on `jobs.nightly.financial_ingestion` (it's currently imported inline inside the `is_monday` branch, not at module level, and there's no `estimates_ingestion` import at all).

- [ ] **Step 3: Rewrite `jobs/nightly.py`'s imports and `run()` body**

Replace the module docstring and imports at the top of `jobs/nightly.py`:

```python
"""
Nightly job — runs after market close (scheduled 6:30 PM ET Mon–Fri).
1. Incremental price update for all active securities
2. Fundamentals + estimates rotation — full equity universe, oldest-first,
   budget-capped per run (Phase 0.5 — replaces the old Monday-only sp500 call)
3. Daily security trend signals
4. Gap detection (runs inside price incremental update)
Logs all activity to job_log table.
"""
import argparse
import logging
import sys
import time
from datetime import date

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(name)s — %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("nightly")

import config
from db import connection
from data import price_ingestion, security_master, financial_ingestion, estimates_ingestion

_FUNDAMENTALS_BUDGET = 350  # starting point — tune against observed yfinance throughput
```

Then replace the entire `run()` function body:

```python
def run(as_of_date: str = None) -> None:
    today = as_of_date or date.today().isoformat()

    start_ms = int(time.time() * 1000)
    job_status = "success"
    rows_processed = 0
    error_message = None

    try:
        # 1. Get active tickers (equities + ETFs + macro instruments)
        equity_tickers = security_master.get_active_tickers(universe="sp500")
        etf_tickers = security_master.get_active_tickers(universe="etf")
        macro_tickers = security_master.get_active_tickers(universe="macro")
        index_tickers = security_master.get_active_tickers(universe="index")
        all_tickers = list(set(equity_tickers + etf_tickers + macro_tickers + index_tickers))
        logger.info("Updating prices for %d tickers (as_of=%s)", len(all_tickers), today)

        # 2. Incremental price update + gap detection
        price_result = price_ingestion.incremental_update(all_tickers, as_of_date=today)
        rows_processed += price_result["updated"]
        if price_result["failed"]:
            logger.warning(
                "Price update failed for %d tickers: %s",
                len(price_result["failed"]),
                price_result["failed"][:10],
            )
            job_status = "partial"

        logger.info(
            "Prices: updated=%d skipped=%d failed=%d",
            price_result["updated"], price_result["skipped"], len(price_result["failed"]),
        )

        # 3. Fundamentals + estimates rotation — full equity universe,
        #    oldest-first, budget-capped. Runs every night (no weekday gate).
        try:
            fin_tickers = _financials_ordered_tickers()
            fin_result = financial_ingestion.refresh(fin_tickers, max_tickers=_FUNDAMENTALS_BUDGET)
            rows_processed += fin_result["updated"]
            logger.info(
                "Financials: updated=%d skipped=%d failed=%d budget_hit=%s",
                fin_result["updated"], fin_result["skipped"],
                len(fin_result["failed"]), fin_result["budget_hit"],
            )
        except Exception as exc:
            job_status = "partial"
            logger.exception("financial_ingestion.refresh failed: %s", exc)

        try:
            est_tickers = _estimates_ordered_tickers()
            est_result = estimates_ingestion.refresh(est_tickers, max_tickers=_FUNDAMENTALS_BUDGET)
            rows_processed += est_result["updated"]
            logger.info(
                "Estimates: updated=%d skipped=%d failed=%d budget_hit=%s",
                est_result["updated"], est_result["skipped"],
                len(est_result["failed"]), est_result["budget_hit"],
            )
        except Exception as exc:
            job_status = "partial"
            logger.exception("estimates_ingestion.refresh failed: %s", exc)

        # 4. Security trend signals
        logger.info("Computing daily security trend signals...")
        try:
            from signals import security_trend
            trend_result = security_trend.compute_batch(equity_tickers + etf_tickers, today)
            rows_processed += trend_result.get("computed", 0)
            logger.info("Security trend: %s", trend_result)
        except ImportError:
            logger.info("security_trend not yet available — skipping.")

    except Exception as exc:
        job_status = "failure"
        error_message = str(exc)
        logger.exception("Nightly job failed: %s", exc)

    finally:
        duration_ms = int(time.time() * 1000) - start_ms
        connection.execute(
            """INSERT INTO job_log (job_name, run_date, status, rows_processed, duration_ms, error_message)
               VALUES (?,?,?,?,?,?)""",
            ("nightly", today, job_status, rows_processed, duration_ms, error_message),
        )
        logger.info(
            "Nightly job complete: status=%s rows=%d duration=%.1fs",
            job_status, rows_processed, duration_ms / 1000,
        )
```

Note: `equity_tickers` (the `sp500` tag list) is kept — it still feeds the security-trend step, which is out of scope for this addendum. Only the fundamentals/estimates step changes to use the new full-universe, ordered ticker lists.

Finally, update the `if __name__ == "__main__":` block to drop the removed flag:

```python
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Nightly price update + daily signals.")
    parser.add_argument("--date", default=None, help="As-of date (YYYY-MM-DD, default: today)")
    args = parser.parse_args()

    try:
        run(as_of_date=args.date)
    except KeyboardInterrupt:
        logger.info("Interrupted.")
        sys.exit(1)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python3 -m pytest tests/unit/test_nightly.py -v`
Expected: all PASS, including the new unconditional-execution test.

- [ ] **Step 5: Run the full test suite to confirm no regressions**

Run: `python3 -m pytest tests/unit -v`
Expected: all PASS.

- [ ] **Step 6: Commit**

```bash
git add jobs/nightly.py tests/unit/test_nightly.py
git commit -m "feat: run fundamentals/estimates rotation every night across the full equity universe, replacing the Monday-only sp500 call"
```

---

### Task 6: Remove the redundant fundamentals/estimates calls from `jobs/monthly.py`

**Files:**
- Modify: `jobs/monthly.py`

**Interfaces:**
- Consumes: nothing new.
- Produces: `run(as_of_date: str = None) -> None` — same signature, now only refreshes security-master universes and ETF/fund metadata.

- [ ] **Step 1: Remove the financial_ingestion/estimates_ingestion calls**

In `jobs/monthly.py`, update the module docstring:

```python
"""
Monthly job — full security master refresh across every universe, plus
fund/ETF metadata enrichment.
Scheduled 1st of month, 6:00 AM ET (see scheduler/monthly.plist).

Fundamentals and estimates refresh moved to jobs/nightly.py as of the
Phase 0.5 addendum (2026-08-20) — see dev/arch-design.md ADR-15. They now
rotate through the full equity universe every night instead of running
here monthly, scoped to sp500 ∪ russell1000.
"""
```

Update the import line — remove `estimates_ingestion, financial_ingestion`:

```python
from data import security_master, etf_info_ingestion
```

Delete the `equity_tickers` variable and the two `try/except` blocks (steps 3 and 4) that call `financial_ingestion.refresh(...)` and `estimates_ingestion.refresh(...)`. The resulting `run()` body keeps only:

```python
def run(as_of_date: str = None) -> None:
    today = as_of_date or date.today().isoformat()
    start_ms = int(time.time() * 1000)
    job_status = "success"
    rows_processed = 0
    error_message = None

    try:
        # 1. Refresh every universe — each wrapped individually so one
        #    universe's failure doesn't prevent the others from running.
        for universe in _UNIVERSES:
            try:
                result = security_master.refresh(universe=universe)
                rows_processed += result["added"] + result["removed"]
                logger.info("security_master.refresh(%s): %s", universe, result)
            except Exception as exc:
                job_status = "partial"
                logger.exception("security_master.refresh(%s) failed: %s", universe, exc)

        # 2. Fund/ETF metadata enrichment (all active etf/mutual_fund securities)
        try:
            fund_result = etf_info_ingestion.refresh_etf_info()
            rows_processed += fund_result["enriched"]
            logger.info("etf_info_ingestion: %s", fund_result)
        except Exception as exc:
            job_status = "partial"
            logger.exception("etf_info_ingestion failed: %s", exc)

    except Exception as exc:
        job_status = "failure"
        error_message = str(exc)
        logger.exception("Monthly job failed: %s", exc)

    finally:
        duration_ms = int(time.time() * 1000) - start_ms
        connection.execute(
            """INSERT INTO job_log (job_name, run_date, status, rows_processed, duration_ms, error_message)
               VALUES (?,?,?,?,?,?)""",
            ("monthly", today, job_status, rows_processed, duration_ms, error_message),
        )
        logger.info(
            "Monthly job complete: status=%s rows=%d duration=%.1fs",
            job_status, rows_processed, duration_ms / 1000,
        )
```

- [ ] **Step 2: Verify no orphaned references remain**

```bash
grep -n "financial_ingestion\|estimates_ingestion\|equity_tickers" jobs/monthly.py
```
Expected: no output (all references removed).

- [ ] **Step 3: Run the full test suite to confirm no regressions**

Run: `python3 -m pytest tests/unit -v`
Expected: all PASS (`jobs/monthly.py` has no dedicated unit test file today, so this is a smoke check via the rest of the suite plus the manual import check above).

- [ ] **Step 4: Manual dry run against the live DB**

```bash
python3 -m jobs.monthly
```
Expected: completes without exceptions; `job_log` gets a new `monthly` row with `status='success'` (or `'partial'` if any single universe/ETF-enrichment step fails, which is expected behavior, not a bug).

- [ ] **Step 5: Commit**

```bash
git add jobs/monthly.py
git commit -m "refactor: remove fundamentals/estimates calls from monthly.py, now handled by nightly.py's full-universe rotation"
```

---

### Task 7: Write the one-time price backfill script

**Files:**
- Create: `backfill_prices.py` (repo root, alongside `setup.py` — not scheduled, run manually once)
- Create: `tests/unit/test_backfill_prices.py`

**Interfaces:**
- Consumes: `security_master.get_active_tickers(universe: str) -> list[str]` (unchanged); `price_ingestion.bulk_load(tickers: list[str], years: int = 5) -> dict` (unchanged).
- Produces: `find_price_gap_tickers() -> list[str]` and `run(years: int = 5) -> dict` — both importable for Task 8's live run and any future re-run.

- [ ] **Step 1: Write the failing test for gap detection**

Create `tests/unit/test_backfill_prices.py`:

```python
"""
Unit tests for backfill_prices.py's gap-detection query.
No network access — price_ingestion.bulk_load() is mocked in run()'s test.
"""
from unittest.mock import patch

import pytest

import config
from db import connection


@pytest.fixture
def tmp_db(tmp_path):
    db_path = tmp_path / "test_research.db"
    connection.init_schema(db_path=str(db_path))
    with patch.object(config, "DB_PATH", str(db_path)):
        yield str(db_path)


def _seed_security(tmp_db, ticker, tag):
    connection.execute(
        """INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at)
           VALUES (?, ?, 'equity', 1, '2026-01-01', '2026-01-01')""",
        (ticker, ticker), db_path=tmp_db,
    )
    connection.execute(
        "INSERT INTO security_universe_tags (ticker, tag, added_date) VALUES (?, ?, '2026-01-01')",
        (ticker, tag), db_path=tmp_db,
    )


def test_find_price_gap_tickers_excludes_covered(tmp_db):
    import backfill_prices

    _seed_security(tmp_db, "COVERED", "all_us_equity")
    _seed_security(tmp_db, "GAP", "all_us_equity")
    connection.execute(
        "INSERT INTO prices (ticker, date, adj_close) VALUES ('COVERED', '2026-08-01', 100.0)",
        db_path=tmp_db,
    )

    result = backfill_prices.find_price_gap_tickers()

    assert result == ["GAP"]


def test_find_price_gap_tickers_covers_all_three_universes(tmp_db):
    import backfill_prices

    _seed_security(tmp_db, "EQUITY_GAP", "all_us_equity")
    _seed_security(tmp_db, "ETF_GAP", "all_us_etf")
    _seed_security(tmp_db, "FUND_GAP", "mutual_fund")

    result = backfill_prices.find_price_gap_tickers()

    assert set(result) == {"EQUITY_GAP", "ETF_GAP", "FUND_GAP"}
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/unit/test_backfill_prices.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'backfill_prices'`.

- [ ] **Step 3: Implement `backfill_prices.py`**

Create `backfill_prices.py` at the repo root:

```python
"""
One-time price history backfill for tickers with zero price coverage —
all_us_etf, mutual_fund, and non-Russell3000 equities (per dev/arch-design.md
ADR-16 / dev/tech-spec.md §23.5). Not scheduled — run manually once:

    python3 -m backfill_prices

jobs/nightly.py's incremental_update() picks up ongoing daily updates for
these tickers once this backfill completes (Task 8 widens its scope).
"""
import logging

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(name)s — %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("backfill_prices")

from data import security_master, price_ingestion
from db import connection

_GAP_UNIVERSES = ("all_us_equity", "all_us_etf", "mutual_fund")


def find_price_gap_tickers() -> list[str]:
    """
    Return active securities in the full-market universes that have zero
    price history at all. This targets the one-time backfill gap, not
    ordinary staleness (a ticker with a few stale days is incremental_
    update()'s job, not this script's).
    """
    covered = connection.fetchall("SELECT DISTINCT ticker FROM prices")
    covered_set = {r["ticker"] for r in covered}

    gap_tickers = set()
    for universe in _GAP_UNIVERSES:
        gap_tickers.update(security_master.get_active_tickers(universe=universe))

    return sorted(gap_tickers - covered_set)


def run(years: int = 5) -> dict:
    gap = find_price_gap_tickers()
    logger.info("backfill_prices: %d tickers with zero price history", len(gap))
    result = price_ingestion.bulk_load(gap, years=years)
    logger.info(
        "backfill_prices done: loaded=%d failed=%d",
        result["loaded"], len(result["failed"]),
    )
    return result


if __name__ == "__main__":
    run()
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/unit/test_backfill_prices.py -v`
Expected: all PASS.

- [ ] **Step 5: Run the full test suite to confirm no regressions**

Run: `python3 -m pytest tests/unit -v`
Expected: all PASS.

- [ ] **Step 6: Commit**

```bash
git add backfill_prices.py tests/unit/test_backfill_prices.py
git commit -m "feat: add one-time price backfill script for the ~10,300-ticker coverage gap"
```

---

### Task 8: Run the price backfill against the live database

**Files:** none (operational task against the live `db/research.db`)

**Interfaces:**
- Consumes: `backfill_prices.run(years: int = 5) -> dict` (Task 7).
- Produces: nothing for later tasks except a populated `prices` table, which Task 9 depends on being complete before widening `incremental_update()`'s scope.

**This step writes to the live database and makes ~103 batched yfinance calls — confirm with the user before running.**

- [ ] **Step 1: Spot-check current gap size**

```bash
python3 -c "
from backfill_prices import find_price_gap_tickers
gap = find_price_gap_tickers()
print(len(gap), 'tickers with zero price history')
"
```
Expected: a number in the ~9,000-10,300 range, consistent with the gap review (all_us_etf, mutual_fund, non-Russell3000 equities).

- [ ] **Step 2: Run the backfill**

```bash
python3 -m backfill_prices
```

This runs in the foreground and may take a while (~103 batches of up to 100 tickers each, 5 years of daily history per batch) — consider running with `run_in_background` if using a tool that supports it, or `nohup python3 -m backfill_prices > logs/backfill_prices.log 2>&1 &` from a plain shell.

- [ ] **Step 3: Verify coverage improved**

```bash
sqlite3 db/research.db "
SELECT t.tag, COUNT(DISTINCT p.ticker) AS have_prices, COUNT(DISTINCT t.ticker) AS in_tag
FROM security_universe_tags t
LEFT JOIN prices p ON p.ticker = t.ticker
WHERE t.tag IN ('all_us_etf', 'mutual_fund', 'all_us_equity')
GROUP BY t.tag;
"
```
Expected: `have_prices` for each tag is now close to `in_tag` (previously `all_us_etf` was 21/4930 and `mutual_fund` was 0/71).

- [ ] **Step 4: Check for a meaningful failure rate**

`find_price_gap_tickers()` excludes tickers that already have a price row, so re-running `backfill_prices.run()` after Step 2 only touches whatever's still uncovered — a safe, idempotent-ish retry rather than a full reload:

```bash
python3 -c "
from backfill_prices import run
result = run()
print('failed:', len(result['failed']))
print(result['failed'][:20])
"
```

Expected: a small number (this run only processes leftover gap tickers from Step 2, not the full ~10,300). Some failures (delisted/thinly-traded tickers with no yfinance data) are expected and acceptable — cross-check against `_load_fmp_fallback`'s behavior (inert without an FMP key, so these tickers simply won't get price data via that path either, per ADR-12).

- [ ] **Step 5: No commit needed** — this step changes only the live database.

---

### Task 9: Widen `jobs/nightly.py`'s `incremental_update()` scope to the full active universe

**Files:**
- Modify: `jobs/nightly.py`
- Modify: `tests/unit/test_nightly.py`

**Interfaces:**
- Consumes: `security_master.get_active_tickers(universe: str) -> list[str]` (unchanged).
- Produces: no new interface — `run()`'s ticker list for `price_ingestion.incremental_update()` grows; nothing downstream depends on the old narrower list.

**Do not run this in production until Task 8's backfill has completed** — widening `incremental_update()`'s scope before the backfill runs would mean seeing tens of thousands of "first ever" gap-fill fetches nightly instead of once, defeating the point of doing it as a batched one-time job.

- [ ] **Step 1: Write the failing test**

Add to `tests/unit/test_nightly.py`:

```python
def test_run_widens_price_update_to_full_universe(tmp_db):
    """
    incremental_update() must be called with tickers from all_us_equity/
    all_us_etf/mutual_fund too, not just sp500/etf/macro/index.
    """
    import jobs.nightly as nightly

    _seed_equity(tmp_db, "SP500_TICKER")
    connection.execute(
        "INSERT INTO security_universe_tags (ticker, tag, added_date) VALUES ('SP500_TICKER', 'sp500', '2026-01-01')",
        db_path=tmp_db,
    )
    connection.execute(
        """INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at)
           VALUES ('LONGTAIL', 'Longtail Co', 'equity', 1, '2026-01-01', '2026-01-01')""",
        db_path=tmp_db,
    )
    connection.execute(
        "INSERT INTO security_universe_tags (ticker, tag, added_date) VALUES ('LONGTAIL', 'all_us_equity', '2026-01-01')",
        db_path=tmp_db,
    )

    with patch("jobs.nightly.price_ingestion") as mock_price, \
         patch("jobs.nightly.financial_ingestion") as mock_fin, \
         patch("jobs.nightly.estimates_ingestion") as mock_est:
        mock_price.incremental_update.return_value = {"updated": 0, "skipped": 0, "failed": []}
        mock_fin.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_est.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}

        nightly.run(as_of_date="2026-08-18")

    called_tickers = mock_price.incremental_update.call_args.args[0]
    assert "SP500_TICKER" in called_tickers
    assert "LONGTAIL" in called_tickers
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/unit/test_nightly.py::test_run_widens_price_update_to_full_universe -v`
Expected: FAIL — `LONGTAIL` not in `called_tickers` (current `all_tickers` construction only pulls `sp500`/`etf`/`macro`/`index`).

- [ ] **Step 3: Widen the ticker list in `run()`**

In `jobs/nightly.py`, replace:

```python
        equity_tickers = security_master.get_active_tickers(universe="sp500")
        etf_tickers = security_master.get_active_tickers(universe="etf")
        macro_tickers = security_master.get_active_tickers(universe="macro")
        index_tickers = security_master.get_active_tickers(universe="index")
        all_tickers = list(set(equity_tickers + etf_tickers + macro_tickers + index_tickers))
```

with:

```python
        equity_tickers = security_master.get_active_tickers(universe="sp500")
        etf_tickers = security_master.get_active_tickers(universe="etf")
        macro_tickers = security_master.get_active_tickers(universe="macro")
        index_tickers = security_master.get_active_tickers(universe="index")
        all_us_equity_tickers = security_master.get_active_tickers(universe="all_us_equity")
        all_us_etf_tickers = security_master.get_active_tickers(universe="all_us_etf")
        mutual_fund_tickers = security_master.get_active_tickers(universe="mutual_fund")
        all_tickers = list(set(
            equity_tickers + etf_tickers + macro_tickers + index_tickers
            + all_us_equity_tickers + all_us_etf_tickers + mutual_fund_tickers
        ))
```

`macro_tickers`/`index_tickers` stay in the union deliberately — instruments like `^VIX` aren't real listed securities and won't appear in the NASDAQ-Trader-sourced `all_us_etf`/`all_us_equity` tags, so dropping them would silently lose VIX price data.

- [ ] **Step 4: Run test to verify it passes**

Run: `python3 -m pytest tests/unit/test_nightly.py -v`
Expected: all PASS.

- [ ] **Step 5: Run the full test suite to confirm no regressions**

Run: `python3 -m pytest tests/unit -v`
Expected: all PASS.

- [ ] **Step 6: Commit**

```bash
git add jobs/nightly.py tests/unit/test_nightly.py
git commit -m "feat: widen nightly incremental price update to the full active universe"
```

---

### Task 10: Update `dev/dev-plan.md` checkboxes to reflect completion

**Files:**
- Modify: `dev/dev-plan.md`

**Interfaces:** none — documentation only.

- [ ] **Step 1: Mark completed tasks**

In `dev/dev-plan.md`'s "Phase 0.5" section, change each of `0.5.1` through `0.5.13`'s `⬜` to `✅` as they're completed (Tasks 1–2 above cover 0.5.1–0.5.3; Task 3 covers 0.5.4–0.5.5; Tasks 4–6 cover 0.5.6–0.5.9; Tasks 7–9 cover 0.5.10–0.5.13), and add a one-line completion note to each row's Notes column (e.g. "Done 2026-08-20 — regression test passing, live DB repaired").

- [ ] **Step 2: Commit**

```bash
git add dev/dev-plan.md
git commit -m "docs: mark Phase 0.5 tasks complete in dev-plan.md"
```

---

## Self-Review Notes

- **Spec coverage:** Task 1–2 → ADR-13 / tech-spec §23.1 (dev-plan 0.5.1–0.5.3). Task 3 → ADR-14 / §23.2 (0.5.4–0.5.5). Tasks 4–6 → ADR-15 / §23.3–23.4 (0.5.6–0.5.9). Tasks 7–9 → ADR-16 / §23.5 (0.5.10–0.5.13). Task 10 closes the loop back to the task tracker. No spec section is without a task.
- **Critical path respected:** Task 1 (fix) must land before Task 2 (repair) — enforced by Task 2's Step 1. Tasks 3, 4–6, and 7–9 are independent of each other and of Task 2, matching `dev-plan.md`'s "Tracks B, C, D are independent" note — a subagent-driven execution could run them in parallel after Task 1 lands.
- **Live-DB operations flagged:** Task 2 and Task 8 are explicitly called out as writing to `db/research.db`, not a test fixture, with an explicit confirm-before-running note, consistent with how the scheduler installation was handled earlier in this project.
