# Decision Support: Portfolio Recommendation via Modern Portfolio Theory Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Given capital, a risk tolerance, and a time horizon, produce a full portfolio recommendation — specific securities, weights, and dollar amounts — grounded in Modern Portfolio Theory's two-fund separation theorem, using the actual current Treasury risk-free rate.

**Architecture:** Two independent layers: a rules-based lookup (`portfolio/allocation_rules.py`) mapping risk tolerance + horizon to a risky/risk-free capital split, and a mean-variance optimizer (`portfolio/optimizer.py`, via `scipy.optimize`) computing the single "optimal risky portfolio" (max-Sharpe/tangency portfolio) over a candidate set — by default the 11 sector ETFs already tracked. `portfolio/recommend.py` orchestrates both into one recommendation, read-only. `portfolio/risk_metrics.py` provides the statistical building blocks (volatility, max drawdown, beta, Sharpe, Sortino, correlation) both the optimizer and interactive risk checks rely on. A new `data/fred_ingestion.py` function and a `jobs/nightly.py` wiring fix supply the real risk-free rate this all depends on. `portfolio/position_sizing.py` (already exists, untracked, fully tested) turns recommendation weights into actual position sizes on explicit request — never automatically.

**Tech Stack:** Python, SQLite, pandas, numpy, scipy (`scipy.optimize`), pytest with `unittest.mock`.

**Spec:** `dev/arch-design.md` §15 (ADR-24 through ADR-31), `dev/tech-spec.md` §26, `pm/prd.md`'s "PRD Addendum — Decision Support" (v2). Task tracker: `dev/dev-plan.md`'s "Decision Support" section (tasks DS.1–DS.14, which this plan implements).

## Global Constraints

- No new third-party dependencies — `numpy`/`scipy` (including `scipy.optimize`) are already installed.
- No automated writes to `portfolio_positions` from anything in this plan except `position_sizing.build_allocation()`, and only on an explicit, separate call — never from a scheduled job (ADR-26).
- No web UI, no brokerage integration, no trade execution — unchanged non-goals.
- Any metric requiring a minimum history window (`MIN_TRADING_DAYS = 60`) must degrade to an explicit `None` rather than a number computed on too little data (ADR-27).
- The optimizer's `max_weight` defaults to `1.0` — **no default per-position cap**. Cassia explicitly rejected a default cap ("let the math decide"); the parameter exists only for a caller who wants to apply one. Do not reintroduce a non-1.0 default anywhere in this plan.
- All DB access goes through `db/connection.py`'s `execute`/`fetchone`/`fetchall`/`executemany` — no raw `sqlite3.connect()` calls in new code.
- Tests use the `tmp_db` fixture pattern already established in `tests/unit/test_position_sizing.py`/`tests/unit/test_nightly.py` (temp SQLite file + `patch.object(config, "DB_PATH", ...)`) — no network access in any unit test.
- Wiring `fred_ingestion.fetch_latest()` into `jobs/nightly.py` (Task 3) **will make a live network call inside every existing test that calls `nightly.run(...)` unless those tests are updated to mock `jobs.nightly.fred_ingestion`** — `fetch_latest()` takes no ticker argument and isn't gated behind any universe check. Task 3 Step 1 fixes all four affected existing tests before the wiring step, mirroring the exact gotcha (and fix pattern) already handled for `corporate_actions_ingestion` in the Phase 0.7 plan.

---

### Task 1: Adopt `portfolio/position_sizing.py` into git

**Files:**
- Add (already exist, untracked): `portfolio/position_sizing.py`, `tests/unit/test_position_sizing.py`

**Interfaces:**
- Consumes: nothing new.
- Produces: `build_allocation(allocation_name, weights, total_capital, as_of_date, stop_loss_pct=0.25, rebalance_band_pct=0.20) -> list[dict]`, `check_positions(allocation_name, as_of_date) -> dict`, `close_position(allocation_name, ticker, closed_date, closed_price, status="closed") -> None`. Task 7's `recommend.py` documentation references `build_allocation()`'s signature exactly as above.

- [ ] **Step 1: Verify both files are still untracked and unchanged**

Run:
```bash
git status --short portfolio/position_sizing.py tests/unit/test_position_sizing.py
```
Expected: both show as `??` (untracked). If either is missing, stop and report — this task assumes they already exist on disk from prior work.

- [ ] **Step 2: Run the existing test suite to confirm it passes as-is**

Run: `python3 -m pytest tests/unit/test_position_sizing.py -v`
Expected: 11 tests, all PASS. No code changes are made in this task — if any test fails, stop and report the failure rather than editing the module (that would be a different, unplanned task).

- [ ] **Step 3: Run the full test suite to confirm no conflicts**

Run: `python3 -m pytest tests/unit tests/integration -q`
Expected: all PASS (adding these two files is purely additive).

- [ ] **Step 4: Commit**

```bash
git add portfolio/position_sizing.py tests/unit/test_position_sizing.py
git commit -m "feat: adopt portfolio/position_sizing.py — target-weight allocation sizing, stop-loss and rebalance-band flagging"
```

---

### Task 2: `data/fred_ingestion.py` — `get_risk_free_rate()`

**Files:**
- Modify: `data/fred_ingestion.py`
- Modify: `tests/unit/test_fred_ingestion.py` (new file — this module currently has no test coverage)

**Interfaces:**
- Consumes: `_latest_value(series_id, as_of_date)` (already defined in this module), `config.FRED_API_KEY`, `_FRED_2YR`, `_YF_3MO` (all already defined in this module).
- Produces: `get_risk_free_rate(as_of_date: str = None) -> float | None`. Task 4 (`risk_metrics.py`) and Task 6 (`optimizer.py`) both call this exact function.

- [ ] **Step 1: Write the failing tests**

Create `tests/unit/test_fred_ingestion.py`:

```python
"""
Unit tests for data/fred_ingestion.py's get_risk_free_rate().
No network access — reads directly from a seeded fred_data table.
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


def test_get_risk_free_rate_converts_percentage_to_decimal(tmp_db):
    import data.fred_ingestion as mod
    connection.execute(
        "INSERT INTO fred_data (date, series_id, value) VALUES (?, ?, ?)",
        ("2026-08-20", "^IRX", 4.25),
        db_path=tmp_db,
    )

    with patch.object(config, "FRED_API_KEY", ""):
        rate = mod.get_risk_free_rate("2026-08-26")

    assert rate == pytest.approx(0.0425)


def test_get_risk_free_rate_uses_latest_value_on_or_before_as_of_date(tmp_db):
    import data.fred_ingestion as mod
    connection.execute(
        "INSERT INTO fred_data (date, series_id, value) VALUES (?, ?, ?)",
        ("2026-08-10", "^IRX", 4.00),
        db_path=tmp_db,
    )
    connection.execute(
        "INSERT INTO fred_data (date, series_id, value) VALUES (?, ?, ?)",
        ("2026-08-20", "^IRX", 4.25),
        db_path=tmp_db,
    )
    connection.execute(
        "INSERT INTO fred_data (date, series_id, value) VALUES (?, ?, ?)",
        ("2026-09-01", "^IRX", 5.00),
        db_path=tmp_db,
    )

    with patch.object(config, "FRED_API_KEY", ""):
        rate = mod.get_risk_free_rate("2026-08-26")

    assert rate == pytest.approx(0.0425)  # the 08-20 value, not 09-01 (future) or 08-10 (stale)


def test_get_risk_free_rate_returns_none_when_no_data(tmp_db):
    import data.fred_ingestion as mod

    with patch.object(config, "FRED_API_KEY", ""):
        rate = mod.get_risk_free_rate("2026-08-26")

    assert rate is None


def test_get_risk_free_rate_uses_fred_series_when_api_key_set(tmp_db):
    import data.fred_ingestion as mod
    connection.execute(
        "INSERT INTO fred_data (date, series_id, value) VALUES (?, ?, ?)",
        ("2026-08-20", "DGS2", 3.90),
        db_path=tmp_db,
    )

    with patch.object(config, "FRED_API_KEY", "dummy_key_for_test"):
        rate = mod.get_risk_free_rate("2026-08-26")

    assert rate == pytest.approx(0.0390)


def test_get_risk_free_rate_defaults_to_today_when_as_of_date_omitted(tmp_db):
    import data.fred_ingestion as mod
    from datetime import date
    connection.execute(
        "INSERT INTO fred_data (date, series_id, value) VALUES (?, ?, ?)",
        (date.today().isoformat(), "^IRX", 4.10),
        db_path=tmp_db,
    )

    with patch.object(config, "FRED_API_KEY", ""):
        rate = mod.get_risk_free_rate()

    assert rate == pytest.approx(0.0410)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/unit/test_fred_ingestion.py -v`
Expected: FAIL — `AttributeError: module 'data.fred_ingestion' has no attribute 'get_risk_free_rate'`.

- [ ] **Step 3: Implement `get_risk_free_rate()`**

In `data/fred_ingestion.py`, add this function after `get_yield_curve()`:

```python
def get_risk_free_rate(as_of_date: str = None) -> float | None:
    """
    Annualized short-term risk-free rate (decimal, e.g. 0.0425 = 4.25%) as
    of as_of_date (today if not given), for use in Sharpe/Sortino ratios and
    mean-variance optimization. Sourced from the same short-maturity series
    get_yield_curve() already uses for its "short" leg — ^IRX (13-week
    T-bill) via yfinance, or FRED's DGS2 if FRED_API_KEY is set. Returns
    None if no data is available on or before as_of_date.
    """
    as_of = as_of_date or date.today().isoformat()
    series_short = _FRED_2YR if config.FRED_API_KEY else _YF_3MO
    pct = _latest_value(series_short, as_of)
    return round(pct / 100, 4) if pct is not None else None
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/unit/test_fred_ingestion.py -v`
Expected: all 5 tests PASS.

- [ ] **Step 5: Run the full test suite to confirm no regressions**

Run: `python3 -m pytest tests/unit tests/integration -q`
Expected: all PASS.

- [ ] **Step 6: Commit**

```bash
git add data/fred_ingestion.py tests/unit/test_fred_ingestion.py
git commit -m "feat: add fred_ingestion.get_risk_free_rate() — the real Treasury short rate as a decimal"
```

---

### Task 3: Wire `fred_ingestion.fetch_latest()` into `jobs/nightly.py`

**Files:**
- Modify: `jobs/nightly.py`
- Modify: `tests/unit/test_nightly.py`

**Interfaces:**
- Consumes: `fred_ingestion.fetch_latest() -> dict` (already exists, unchanged by this task).
- Produces: no new interface — `run()`'s behavior gains a new step, its signature is unchanged.

- [ ] **Step 1: Fix the four existing tests that would otherwise start making a live network call**

`fred_ingestion.fetch_latest()` takes no ticker argument and isn't gated behind any universe/tag check — once wired into `run()`, every existing test that calls `nightly.run(...)` without mocking `jobs.nightly.fred_ingestion` will hit a real `yf.download()` call. Fix all four before adding the new step.

In `tests/unit/test_nightly.py`, find (in `test_run_calls_fundamentals_and_estimates_every_night_not_just_monday`):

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

Replace with:

```python
    with patch("jobs.nightly.price_ingestion") as mock_price, \
         patch("jobs.nightly.financial_ingestion") as mock_fin, \
         patch("jobs.nightly.estimates_ingestion") as mock_est, \
         patch("jobs.nightly.fred_ingestion") as mock_fred:
        mock_price.incremental_update.return_value = {"updated": 0, "skipped": 0, "failed": []}
        mock_fin.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_est.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_fred.fetch_latest.return_value = {}

        nightly.run(as_of_date="2026-08-18")

    mock_fin.refresh.assert_called_once()
    mock_est.refresh.assert_called_once()
    fin_call_kwargs = mock_fin.refresh.call_args.kwargs
    assert fin_call_kwargs["max_tickers"] == nightly._FUNDAMENTALS_BUDGET
```

In `test_run_widens_price_update_to_full_universe`, find:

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
         patch("jobs.nightly.fred_ingestion") as mock_fred:
        mock_price.incremental_update.return_value = {"updated": 0, "skipped": 0, "failed": []}
        mock_fin.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_est.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_fred.fetch_latest.return_value = {}

        nightly.run(as_of_date="2026-08-18")

    called_tickers = mock_price.incremental_update.call_args.args[0]
```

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
         patch("jobs.nightly.fred_ingestion") as mock_fred:
        mock_price.incremental_update.return_value = {"updated": 0, "skipped": 0, "failed": []}
        mock_fin.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_est.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_news.refresh.return_value = {"inserted": 0, "skipped": 0, "failed": []}
        mock_fred.fetch_latest.return_value = {}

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
```

Replace with:

```python
    with patch("jobs.nightly.price_ingestion") as mock_price, \
         patch("jobs.nightly.financial_ingestion") as mock_fin, \
         patch("jobs.nightly.estimates_ingestion") as mock_est, \
         patch("jobs.nightly.news_ingestion") as mock_news, \
         patch("jobs.nightly.fred_ingestion") as mock_fred:
        mock_price.incremental_update.return_value = {"updated": 0, "skipped": 0, "failed": []}
        mock_fin.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_est.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_news.refresh.side_effect = Exception("yfinance down")
        mock_fred.fetch_latest.return_value = {}

        nightly.run(as_of_date="2026-08-25")

    row = connection.fetchone(
        "SELECT status FROM job_log WHERE job_name='nightly' ORDER BY id DESC LIMIT 1",
        db_path=tmp_db,
    )
```

- [ ] **Step 2: Write the new failing tests**

Add to `tests/unit/test_nightly.py`:

```python
def test_run_calls_fred_ingestion_fetch_latest(tmp_db):
    import jobs.nightly as nightly

    _seed_equity(tmp_db, "AAPL")

    with patch("jobs.nightly.price_ingestion") as mock_price, \
         patch("jobs.nightly.financial_ingestion") as mock_fin, \
         patch("jobs.nightly.estimates_ingestion") as mock_est, \
         patch("jobs.nightly.news_ingestion") as mock_news, \
         patch("jobs.nightly.fred_ingestion") as mock_fred:
        mock_price.incremental_update.return_value = {"updated": 0, "skipped": 0, "failed": []}
        mock_fin.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_est.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_news.refresh.return_value = {"inserted": 0, "skipped": 0, "failed": []}
        mock_fred.fetch_latest.return_value = {"^IRX": 1, "^TNX": 1}

        nightly.run(as_of_date="2026-08-26")

    mock_fred.fetch_latest.assert_called_once()


def test_run_marks_partial_when_fred_ingestion_fails(tmp_db):
    import jobs.nightly as nightly

    _seed_equity(tmp_db, "AAPL")

    with patch("jobs.nightly.price_ingestion") as mock_price, \
         patch("jobs.nightly.financial_ingestion") as mock_fin, \
         patch("jobs.nightly.estimates_ingestion") as mock_est, \
         patch("jobs.nightly.news_ingestion") as mock_news, \
         patch("jobs.nightly.fred_ingestion") as mock_fred:
        mock_price.incremental_update.return_value = {"updated": 0, "skipped": 0, "failed": []}
        mock_fin.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_est.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_news.refresh.return_value = {"inserted": 0, "skipped": 0, "failed": []}
        mock_fred.fetch_latest.side_effect = Exception("yfinance down")

        nightly.run(as_of_date="2026-08-26")

    row = connection.fetchone(
        "SELECT status FROM job_log WHERE job_name='nightly' ORDER BY id DESC LIMIT 1",
        db_path=tmp_db,
    )
    assert row["status"] == "partial"
```

- [ ] **Step 3: Run tests to verify the new ones fail**

Run: `python3 -m pytest tests/unit/test_nightly.py -v -k fred`
Expected: FAIL — `AttributeError: <module 'jobs.nightly'> does not have the attribute 'fred_ingestion'`.

- [ ] **Step 4: Wire it in**

In `jobs/nightly.py`, update the import line:

```python
from data import price_ingestion, security_master, financial_ingestion, estimates_ingestion, news_ingestion, fred_ingestion
```

Add the new step in `run()`, after the price-update step (§2) and before the fundamentals/estimates rotation (§3) — its own try/except, independent of the ticker budget:

```python
        # Yield curve / risk-free rate refresh — cheap, independent of the
        # ticker rotation; feeds signals/macro_regime.py's factors and
        # portfolio/risk_metrics.py + portfolio/optimizer.py's risk-free rate
        try:
            fred_result = fred_ingestion.fetch_latest()
            logger.info("Yield curve: %s", fred_result)
        except Exception as exc:
            job_status = "partial"
            logger.exception("fred_ingestion.fetch_latest failed: %s", exc)
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `python3 -m pytest tests/unit/test_nightly.py -v`
Expected: all PASS, including the two new tests.

- [ ] **Step 6: Run the full test suite to confirm no regressions**

Run: `python3 -m pytest tests/unit tests/integration -q`
Expected: all PASS.

- [ ] **Step 7: Commit**

```bash
git add jobs/nightly.py tests/unit/test_nightly.py
git commit -m "fix: wire fred_ingestion.fetch_latest() into the nightly job — fred_data was silently stale since a one-time setup.py load"
```

---

### Task 4: Write `portfolio/risk_metrics.py` with tests

**Files:**
- Create: `portfolio/risk_metrics.py`
- Create: `tests/unit/test_risk_metrics.py`

**Interfaces:**
- Consumes: `db/connection.py`'s `fetchall`; `data/fred_ingestion.py`'s `get_risk_free_rate(as_of_date)` (Task 2).
- Produces: `price_series(ticker, as_of_date=None, lookback_days=252) -> pd.Series`, `MIN_TRADING_DAYS = 60`, `TRADING_DAYS_PER_YEAR = 252` (all public — Task 6's `optimizer.py` imports these three names directly), `compute_risk_profile(ticker, as_of_date=None, lookback_days=252) -> dict | None`, `compute_correlation(ticker, other_tickers, as_of_date=None, lookback_days=252) -> dict`, `check_concentration(ticker, allocation_name, as_of_date=None, lookback_days=252) -> dict`.

- [ ] **Step 1: Write the failing tests**

Create `tests/unit/test_risk_metrics.py`:

```python
"""
Unit tests for portfolio/risk_metrics.py.
All expected values are computed independently in this file (via numpy on
the same raw synthetic arrays used to seed prices), not by re-deriving the
module's own formulas — a genuine hand/independent check, not a tautology.
No network access — prices/fred_data are seeded directly.
"""
from datetime import date, timedelta
from unittest.mock import patch

import numpy as np
import pytest

import config
from db import connection

TRADING_DAYS_PER_YEAR = 252


@pytest.fixture
def tmp_db(tmp_path):
    db_path = tmp_path / "test_research.db"
    connection.init_schema(db_path=str(db_path))
    with patch.object(config, "DB_PATH", str(db_path)):
        yield str(db_path)


def _seed_security(tmp_db, ticker):
    connection.execute(
        """INSERT OR IGNORE INTO securities (ticker, name, security_type, active, created_at, updated_at)
           VALUES (?, ?, 'equity', 1, '2026-01-01', '2026-01-01')""",
        (ticker, ticker),
        db_path=tmp_db,
    )


def _dates(n_days: int, end: str = "2026-08-26") -> list[str]:
    end_date = date.fromisoformat(end)
    return [(end_date - timedelta(days=n_days - 1 - i)).isoformat() for i in range(n_days)]


def _seed_prices(tmp_db, ticker: str, prices: list[float], end: str = "2026-08-26") -> None:
    _seed_security(tmp_db, ticker)
    for d, p in zip(_dates(len(prices), end), prices):
        connection.execute(
            """INSERT INTO prices (ticker, date, open, high, low, close, adj_close, volume)
               VALUES (?, ?, ?, ?, ?, ?, ?, 0)""",
            (ticker, d, p, p, p, p, p),
            db_path=tmp_db,
        )


def _seed_risk_free_rate(tmp_db, pct: float, end: str = "2026-08-26") -> None:
    connection.execute(
        "INSERT INTO fred_data (date, series_id, value) VALUES (?, ?, ?)",
        (end, "^IRX", pct),
        db_path=tmp_db,
    )


def _synthetic_returns(n: int, mean: float, std: float, seed: int) -> np.ndarray:
    """Deterministic pseudo-random daily returns, reproducible across runs."""
    rng = np.random.default_rng(seed)
    return rng.normal(loc=mean, scale=std, size=n)


def _prices_from_returns(returns: np.ndarray, start: float = 100.0) -> list[float]:
    prices = [start]
    for r in returns:
        prices.append(prices[-1] * (1 + r))
    return prices


# ─────────────────────────────────────────────────────────────────────────────
# compute_risk_profile — insufficient history
# ─────────────────────────────────────────────────────────────────────────────

def test_compute_risk_profile_returns_none_for_insufficient_history(tmp_db):
    import portfolio.risk_metrics as mod
    _seed_prices(tmp_db, "NEWCO", [100.0] * 30)  # only 30 rows, need 60

    result = mod.compute_risk_profile("NEWCO")

    assert result is None


def test_compute_risk_profile_returns_none_for_missing_ticker(tmp_db):
    import portfolio.risk_metrics as mod

    result = mod.compute_risk_profile("NOPRICE")

    assert result is None


# ─────────────────────────────────────────────────────────────────────────────
# compute_risk_profile — volatility, max drawdown, Sharpe, Sortino
# against independently-computed reference values
# ─────────────────────────────────────────────────────────────────────────────

def test_compute_risk_profile_matches_independently_computed_volatility_and_sharpe(tmp_db):
    import portfolio.risk_metrics as mod
    returns = _synthetic_returns(n=64, mean=0.0008, std=0.02, seed=1)
    prices = _prices_from_returns(returns)  # 65 prices -> 64 returns
    _seed_prices(tmp_db, "AAA", prices)
    _seed_risk_free_rate(tmp_db, pct=4.0)  # 0.04 decimal

    result = mod.compute_risk_profile("AAA")

    assert result is not None
    expected_vol = float(np.std(returns, ddof=1) * np.sqrt(TRADING_DAYS_PER_YEAR))
    expected_mean_annual = float(np.mean(returns) * TRADING_DAYS_PER_YEAR)
    expected_sharpe = (expected_mean_annual - 0.04) / expected_vol
    assert result["volatility"] == pytest.approx(expected_vol, rel=1e-3)
    assert result["sharpe"] == pytest.approx(expected_sharpe, rel=1e-3)
    assert result["risk_free_rate_used"] == pytest.approx(0.04)
    assert result["trading_days_used"] == 65


def test_compute_risk_profile_matches_independently_computed_max_drawdown(tmp_db):
    import portfolio.risk_metrics as mod
    # Deterministic: up to 120, down to 80, back to 110 -- 61 flat days first
    # to satisfy the 60-day minimum, then the peak/trough pattern.
    prices = [100.0] * 60 + [120.0, 80.0, 110.0]
    _seed_prices(tmp_db, "BBB", prices)

    result = mod.compute_risk_profile("BBB")

    assert result is not None
    # Peak 120 -> trough 80: drawdown = (80-120)/120 = -0.3333...
    assert result["max_drawdown"] == pytest.approx(-1 / 3, rel=1e-3)


def test_compute_risk_profile_sortino_uses_only_downside_returns(tmp_db):
    import portfolio.risk_metrics as mod
    returns = _synthetic_returns(n=64, mean=0.0005, std=0.015, seed=2)
    prices = _prices_from_returns(returns)
    _seed_prices(tmp_db, "CCC", prices)
    _seed_risk_free_rate(tmp_db, pct=2.0)

    result = mod.compute_risk_profile("CCC")

    downside = returns[returns < 0]
    expected_downside_dev = float(np.std(downside, ddof=1) * np.sqrt(TRADING_DAYS_PER_YEAR))
    expected_mean_annual = float(np.mean(returns) * TRADING_DAYS_PER_YEAR)
    expected_sortino = (expected_mean_annual - 0.02) / expected_downside_dev
    assert result["sortino"] == pytest.approx(expected_sortino, rel=1e-3)


def test_compute_risk_profile_falls_back_to_zero_when_no_risk_free_rate(tmp_db):
    import portfolio.risk_metrics as mod
    returns = _synthetic_returns(n=64, mean=0.0005, std=0.02, seed=3)
    prices = _prices_from_returns(returns)
    _seed_prices(tmp_db, "DDD", prices)
    # no fred_data seeded at all

    result = mod.compute_risk_profile("DDD")

    assert result is not None
    assert result["risk_free_rate_used"] == 0.0


# ─────────────────────────────────────────────────────────────────────────────
# compute_risk_profile — beta
# ─────────────────────────────────────────────────────────────────────────────

def test_beta_is_exactly_two_for_a_2x_leveraged_copy_of_spy(tmp_db):
    import portfolio.risk_metrics as mod
    spy_returns = _synthetic_returns(n=64, mean=0.0006, std=0.018, seed=4)
    spy_prices = _prices_from_returns(spy_returns)
    ticker_returns = 2.0 * spy_returns  # exact linear scaling -> beta == 2.0 algebraically
    ticker_prices = _prices_from_returns(ticker_returns)
    _seed_prices(tmp_db, "SPY", spy_prices)
    _seed_prices(tmp_db, "LEVERED", ticker_prices)

    result = mod.compute_risk_profile("LEVERED")

    assert result is not None
    assert result["beta"] == pytest.approx(2.0, rel=1e-3)


def test_beta_is_one_for_spy_itself(tmp_db):
    import portfolio.risk_metrics as mod
    spy_returns = _synthetic_returns(n=64, mean=0.0006, std=0.018, seed=5)
    spy_prices = _prices_from_returns(spy_returns)
    _seed_prices(tmp_db, "SPY", spy_prices)

    result = mod.compute_risk_profile("SPY")

    assert result["beta"] == 1.0


def test_beta_is_none_when_benchmark_itself_lacks_history(tmp_db):
    import portfolio.risk_metrics as mod
    returns = _synthetic_returns(n=64, mean=0.0005, std=0.02, seed=6)
    prices = _prices_from_returns(returns)
    _seed_prices(tmp_db, "SOLO", prices)
    # no SPY prices seeded at all

    result = mod.compute_risk_profile("SOLO")

    assert result is not None
    assert result["beta"] is None
    assert result["volatility"] is not None  # rest of the profile still populates


# ─────────────────────────────────────────────────────────────────────────────
# compute_correlation
# ─────────────────────────────────────────────────────────────────────────────

def test_compute_correlation_is_exactly_one_for_identical_series(tmp_db):
    import portfolio.risk_metrics as mod
    returns = _synthetic_returns(n=64, mean=0.0005, std=0.02, seed=7)
    prices = _prices_from_returns(returns)
    _seed_prices(tmp_db, "AAA", prices)
    _seed_prices(tmp_db, "BBB", prices)  # identical series

    result = mod.compute_correlation("AAA", ["BBB"])

    assert result["BBB"] == pytest.approx(1.0, abs=1e-6)


def test_compute_correlation_is_exactly_negative_one_for_inverted_series(tmp_db):
    import portfolio.risk_metrics as mod
    returns = _synthetic_returns(n=64, mean=0.0005, std=0.02, seed=8)
    prices_a = _prices_from_returns(returns)
    prices_b = _prices_from_returns(-returns)  # exact negation
    _seed_prices(tmp_db, "AAA", prices_a)
    _seed_prices(tmp_db, "BBB", prices_b)

    result = mod.compute_correlation("AAA", ["BBB"])

    assert result["BBB"] == pytest.approx(-1.0, abs=1e-6)


def test_compute_correlation_is_none_for_a_flat_zero_variance_series(tmp_db):
    import portfolio.risk_metrics as mod
    returns = _synthetic_returns(n=64, mean=0.0005, std=0.02, seed=9)
    prices_a = _prices_from_returns(returns)
    _seed_prices(tmp_db, "AAA", prices_a)
    _seed_prices(tmp_db, "FLAT", [100.0] * 65)

    result = mod.compute_correlation("AAA", ["FLAT"])

    assert result["FLAT"] is None


def test_compute_correlation_is_none_for_insufficient_aligned_history(tmp_db):
    import portfolio.risk_metrics as mod
    returns = _synthetic_returns(n=64, mean=0.0005, std=0.02, seed=10)
    prices_a = _prices_from_returns(returns)
    _seed_prices(tmp_db, "AAA", prices_a)
    _seed_prices(tmp_db, "SHORT", [100.0, 101.0, 99.0])

    result = mod.compute_correlation("AAA", ["SHORT"])

    assert result["SHORT"] is None


# ─────────────────────────────────────────────────────────────────────────────
# check_concentration
# ─────────────────────────────────────────────────────────────────────────────

def test_check_concentration_returns_correlation_against_each_open_position(tmp_db):
    import portfolio.risk_metrics as mod
    returns_a = _synthetic_returns(n=64, mean=0.0005, std=0.02, seed=11)
    returns_b = _synthetic_returns(n=64, mean=0.0004, std=0.018, seed=12)
    returns_c = _synthetic_returns(n=64, mean=0.0006, std=0.022, seed=13)
    _seed_prices(tmp_db, "AAA", _prices_from_returns(returns_a))
    _seed_prices(tmp_db, "BBB", _prices_from_returns(returns_b))
    _seed_prices(tmp_db, "CCC", _prices_from_returns(returns_c))
    connection.execute(
        """INSERT INTO portfolio_positions
           (allocation_name, ticker, target_weight, entry_date, entry_price, shares,
            dollar_amount, stop_loss_pct, stop_loss_price, rebalance_band_pct, status)
           VALUES ('test_alloc', 'BBB', 0.5, '2026-07-01', 100, 10, 1000, 0.25, 75, 0.2, 'open')""",
        db_path=tmp_db,
    )
    connection.execute(
        """INSERT INTO portfolio_positions
           (allocation_name, ticker, target_weight, entry_date, entry_price, shares,
            dollar_amount, stop_loss_pct, stop_loss_price, rebalance_band_pct, status)
           VALUES ('test_alloc', 'CCC', 0.5, '2026-07-01', 100, 10, 1000, 0.25, 75, 0.2, 'closed')""",
        db_path=tmp_db,
    )

    result = mod.check_concentration("AAA", "test_alloc")

    assert set(result.keys()) == {"BBB"}  # CCC excluded: status='closed', not open


def test_check_concentration_excludes_the_ticker_itself(tmp_db):
    import portfolio.risk_metrics as mod
    returns_a = _synthetic_returns(n=64, mean=0.0005, std=0.02, seed=14)
    _seed_prices(tmp_db, "AAA", _prices_from_returns(returns_a))
    connection.execute(
        """INSERT INTO portfolio_positions
           (allocation_name, ticker, target_weight, entry_date, entry_price, shares,
            dollar_amount, stop_loss_pct, stop_loss_price, rebalance_band_pct, status)
           VALUES ('test_alloc', 'AAA', 1.0, '2026-07-01', 100, 10, 1000, 0.25, 75, 0.2, 'open')""",
        db_path=tmp_db,
    )

    result = mod.check_concentration("AAA", "test_alloc")

    assert result == {}


def test_check_concentration_returns_empty_dict_for_allocation_with_no_open_positions(tmp_db):
    import portfolio.risk_metrics as mod

    result = mod.check_concentration("AAA", "nonexistent_alloc")

    assert result == {}
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/unit/test_risk_metrics.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'portfolio.risk_metrics'`.

- [ ] **Step 3: Implement `portfolio/risk_metrics.py`**

```python
"""
Statistical risk/return metrics — volatility, max drawdown, beta vs SPY,
Sharpe, Sortino, and pairwise price correlation — computed entirely from
prices already in the database, using the actual current risk-free rate
(data/fred_ingestion.py). No new API calls, no fundamental data.
Read-only: never writes to any table.
Minimum history: MIN_TRADING_DAYS. Below that, returns None rather than a
number computed on too little data.
price_series()/MIN_TRADING_DAYS/TRADING_DAYS_PER_YEAR are public — shared
with portfolio/optimizer.py, which needs the same price-fetching logic.
"""
import logging
from datetime import date

import numpy as np
import pandas as pd

from data import fred_ingestion
from db import connection

logger = logging.getLogger(__name__)

MIN_TRADING_DAYS = 60
TRADING_DAYS_PER_YEAR = 252
_BENCHMARK_TICKER = "SPY"


def price_series(ticker: str, as_of_date: str = None, lookback_days: int = TRADING_DAYS_PER_YEAR) -> pd.Series:
    """
    adj_close, oldest-first, up to lookback_days rows on/before as_of_date
    (today if not given). Index is the date string.
    """
    cutoff = as_of_date or date.today().isoformat()
    rows = connection.fetchall(
        """SELECT date, adj_close FROM prices
           WHERE ticker=? AND date<=?
           ORDER BY date DESC LIMIT ?""",
        (ticker, cutoff, lookback_days),
    )
    if not rows:
        return pd.Series(dtype=float)
    rows = list(reversed(rows))  # oldest first
    return pd.Series([r["adj_close"] for r in rows], index=[r["date"] for r in rows])


def _max_drawdown(prices: pd.Series) -> float:
    """Largest peak-to-trough decline over the series, as a negative fraction (e.g. -0.35 = -35%)."""
    running_max = prices.cummax()
    drawdown = (prices - running_max) / running_max
    return float(drawdown.min())


def _beta_vs_benchmark(ticker: str, as_of_date: str = None, lookback_days: int = TRADING_DAYS_PER_YEAR) -> float | None:
    """beta = cov(ticker_returns, benchmark_returns) / var(benchmark_returns), aligned by date."""
    if ticker == _BENCHMARK_TICKER:
        return 1.0
    ticker_prices = price_series(ticker, as_of_date, lookback_days)
    bench_prices = price_series(_BENCHMARK_TICKER, as_of_date, lookback_days)
    aligned = pd.DataFrame({"t": ticker_prices, "b": bench_prices}).dropna()
    if len(aligned) < MIN_TRADING_DAYS:
        return None
    t_returns = aligned["t"].pct_change().dropna()
    b_returns = aligned["b"].pct_change().dropna()
    variance = b_returns.var()
    if not variance:
        return None
    return round(float(t_returns.cov(b_returns) / variance), 4)


def _risk_free_rate(as_of_date: str = None) -> float:
    """Real rate if available; else 0.0 with a logged warning — never raises."""
    rate = fred_ingestion.get_risk_free_rate(as_of_date)
    if rate is None:
        logger.warning("No risk-free rate available as of %s — falling back to 0.0", as_of_date or date.today().isoformat())
        return 0.0
    return rate


def compute_risk_profile(ticker: str, as_of_date: str = None, lookback_days: int = TRADING_DAYS_PER_YEAR) -> dict | None:
    """
    Returns None if fewer than MIN_TRADING_DAYS rows of price history exist
    as of as_of_date. Otherwise:
    {volatility, max_drawdown, beta, sharpe, sortino, risk_free_rate_used, trading_days_used}.
    beta/sharpe/sortino individually fall back to None (not the whole
    result) if their own inputs are insufficient.
    """
    prices = price_series(ticker, as_of_date, lookback_days)
    if len(prices) < MIN_TRADING_DAYS:
        return None

    returns = prices.pct_change().dropna()
    volatility = float(returns.std() * np.sqrt(TRADING_DAYS_PER_YEAR))
    mean_annual_return = float(returns.mean() * TRADING_DAYS_PER_YEAR)
    rf = _risk_free_rate(as_of_date)

    beta = _beta_vs_benchmark(ticker, as_of_date, lookback_days)
    sharpe = round((mean_annual_return - rf) / volatility, 4) if volatility else None

    downside = returns[returns < 0]
    downside_dev = float(downside.std() * np.sqrt(TRADING_DAYS_PER_YEAR)) if len(downside) >= 2 else None
    sortino = round((mean_annual_return - rf) / downside_dev, 4) if downside_dev else None

    return {
        "volatility": round(volatility, 4),
        "max_drawdown": round(_max_drawdown(prices), 4),
        "beta": beta,
        "sharpe": sharpe,
        "sortino": sortino,
        "risk_free_rate_used": round(rf, 4),
        "trading_days_used": len(prices),
    }


def compute_correlation(ticker: str, other_tickers: list[str], as_of_date: str = None,
                         lookback_days: int = TRADING_DAYS_PER_YEAR) -> dict:
    """
    Pearson correlation of daily returns between ticker and each of
    other_tickers, over the same trailing window. Returns {other_ticker: float|None}.
    None per ticker if the aligned series has <MIN_TRADING_DAYS rows or
    either side has zero variance (a flat/non-trading price).
    """
    ticker_prices = price_series(ticker, as_of_date, lookback_days)
    result = {}
    for other in other_tickers:
        other_prices = price_series(other, as_of_date, lookback_days)
        aligned = pd.DataFrame({"a": ticker_prices, "b": other_prices}).dropna()
        if len(aligned) < MIN_TRADING_DAYS:
            result[other] = None
            continue
        a_returns = aligned["a"].pct_change().dropna()
        b_returns = aligned["b"].pct_change().dropna()
        corr = a_returns.corr(b_returns)
        result[other] = round(float(corr), 4) if pd.notna(corr) else None
    return result


def check_concentration(ticker: str, allocation_name: str, as_of_date: str = None,
                         lookback_days: int = TRADING_DAYS_PER_YEAR) -> dict:
    """
    Convenience wrapper: correlation of ticker against every OPEN position in
    allocation_name. Returns {} if the allocation has no open positions
    (or only holds ticker itself).
    """
    rows = connection.fetchall(
        "SELECT ticker FROM portfolio_positions WHERE allocation_name=? AND status='open'",
        (allocation_name,),
    )
    held_tickers = [r["ticker"] for r in rows if r["ticker"] != ticker]
    if not held_tickers:
        return {}
    return compute_correlation(ticker, held_tickers, as_of_date, lookback_days)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/unit/test_risk_metrics.py -v`
Expected: all 15 tests PASS. If a Sharpe/Sortino/beta assertion is off by more than the `rel=1e-3` tolerance, check that the seeded prices round-trip through SQLite `REAL` storage without precision loss before suspecting the formula — `pct_change()` on the seeded prices must exactly recover the original synthetic returns array.

- [ ] **Step 5: Run the full test suite to confirm no regressions**

Run: `python3 -m pytest tests/unit tests/integration -q`
Expected: all PASS.

- [ ] **Step 6: Commit**

```bash
git add portfolio/risk_metrics.py tests/unit/test_risk_metrics.py
git commit -m "feat: add portfolio/risk_metrics.py — volatility, max drawdown, beta, Sharpe, Sortino, correlation, using the real risk-free rate"
```

---

### Task 5: Write `portfolio/allocation_rules.py` with tests

**Files:**
- Create: `portfolio/allocation_rules.py`
- Create: `tests/unit/test_allocation_rules.py`

**Interfaces:**
- Consumes: nothing (pure function, no DB access).
- Produces: `recommend_split(risk_tolerance: str, horizon_years: int) -> float`. Task 7's `recommend.py` calls this exact function.

- [ ] **Step 1: Write the failing tests**

Create `tests/unit/test_allocation_rules.py`:

```python
"""
Unit tests for portfolio/allocation_rules.py.
Pure function, no DB, no mocking needed.
"""
import pytest


def test_recommend_split_conservative_by_horizon():
    from portfolio import allocation_rules
    assert allocation_rules.recommend_split("conservative", 20) == pytest.approx(0.40)  # 0.30 + 0.10
    assert allocation_rules.recommend_split("conservative", 10) == pytest.approx(0.30)  # 0.30 + 0.0
    assert allocation_rules.recommend_split("conservative", 5) == pytest.approx(0.20)   # 0.30 - 0.10
    assert allocation_rules.recommend_split("conservative", 1) == pytest.approx(0.10)   # 0.30 - 0.20


def test_recommend_split_moderate_by_horizon():
    from portfolio import allocation_rules
    assert allocation_rules.recommend_split("moderate", 20) == pytest.approx(0.70)  # 0.60 + 0.10
    assert allocation_rules.recommend_split("moderate", 10) == pytest.approx(0.60)  # 0.60 + 0.0
    assert allocation_rules.recommend_split("moderate", 5) == pytest.approx(0.50)   # 0.60 - 0.10
    assert allocation_rules.recommend_split("moderate", 1) == pytest.approx(0.40)   # 0.60 - 0.20


def test_recommend_split_aggressive_by_horizon():
    from portfolio import allocation_rules
    assert allocation_rules.recommend_split("aggressive", 20) == pytest.approx(0.95)  # 0.90 + 0.10, clamped to 0.95
    assert allocation_rules.recommend_split("aggressive", 10) == pytest.approx(0.90)  # 0.90 + 0.0
    assert allocation_rules.recommend_split("aggressive", 5) == pytest.approx(0.80)   # 0.90 - 0.10
    assert allocation_rules.recommend_split("aggressive", 1) == pytest.approx(0.70)   # 0.90 - 0.20


def test_recommend_split_horizon_boundaries():
    from portfolio import allocation_rules
    # exact boundary values: 15, 7, 3 are inclusive lower bounds for their tier
    assert allocation_rules.recommend_split("moderate", 15) == pytest.approx(0.70)
    assert allocation_rules.recommend_split("moderate", 14) == pytest.approx(0.60)  # just below 15 -> next tier down
    assert allocation_rules.recommend_split("moderate", 7) == pytest.approx(0.60)
    assert allocation_rules.recommend_split("moderate", 6) == pytest.approx(0.50)
    assert allocation_rules.recommend_split("moderate", 3) == pytest.approx(0.50)
    assert allocation_rules.recommend_split("moderate", 2) == pytest.approx(0.40)


def test_recommend_split_rejects_invalid_risk_tolerance():
    from portfolio import allocation_rules
    with pytest.raises(ValueError, match="risk_tolerance"):
        allocation_rules.recommend_split("yolo", 10)


def test_recommend_split_clamps_to_valid_range():
    from portfolio import allocation_rules
    # conservative + very short horizon: 0.30 - 0.20 = 0.10, still within [0.05, 0.95] -- no clamp needed here
    assert allocation_rules.recommend_split("conservative", 0) == pytest.approx(0.10)
    # aggressive + long horizon: 0.90 + 0.10 = 1.00 -> clamped to 0.95
    assert allocation_rules.recommend_split("aggressive", 30) == pytest.approx(0.95)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/unit/test_allocation_rules.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'portfolio.allocation_rules'`.

- [ ] **Step 3: Implement `portfolio/allocation_rules.py`**

```python
"""
Rules-based mapping from an investor's risk tolerance and time horizon to
the fraction of capital allocated to the optimal risky portfolio vs. the
risk-free asset (cash / T-bills, not purchased by this tool) — the
investor-specific half of the two-fund separation theorem. The risky
portfolio itself (same for every investor) is computed by
portfolio/optimizer.py, not here.
"""

_VALID_RISK_TOLERANCES = ("conservative", "moderate", "aggressive")

# risk_tolerance -> base risky fraction; adjusted by horizon below
_BASE_RISKY_FRACTION = {
    "conservative": 0.30,
    "moderate": 0.60,
    "aggressive": 0.90,
}


def _horizon_adjustment(horizon_years: int) -> float:
    """Longer horizon tolerates more risky-asset exposure; a short horizon
    pulls toward safety regardless of stated risk tolerance."""
    if horizon_years >= 15:
        return 0.10
    if horizon_years >= 7:
        return 0.0
    if horizon_years >= 3:
        return -0.10
    return -0.20


def recommend_split(risk_tolerance: str, horizon_years: int) -> float:
    """
    Returns the fraction (0.0-1.0) of capital to allocate to the optimal
    risky portfolio; the remainder goes to the risk-free asset. Clamped to
    [0.05, 0.95] so no investor profile results in an all-or-nothing split.
    Raises ValueError for an invalid risk_tolerance.
    """
    if risk_tolerance not in _VALID_RISK_TOLERANCES:
        raise ValueError(f"Invalid risk_tolerance {risk_tolerance!r} — must be one of {_VALID_RISK_TOLERANCES}")
    base = _BASE_RISKY_FRACTION[risk_tolerance]
    adjusted = base + _horizon_adjustment(horizon_years)
    return round(min(max(adjusted, 0.05), 0.95), 2)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/unit/test_allocation_rules.py -v`
Expected: all 6 tests PASS.

- [ ] **Step 5: Run the full test suite to confirm no regressions**

Run: `python3 -m pytest tests/unit tests/integration -q`
Expected: all PASS.

- [ ] **Step 6: Commit**

```bash
git add portfolio/allocation_rules.py tests/unit/test_allocation_rules.py
git commit -m "feat: add portfolio/allocation_rules.py — risk-tolerance/horizon to risky/risk-free split lookup"
```

---

### Task 6: Write `portfolio/optimizer.py` with tests

**Files:**
- Create: `portfolio/optimizer.py`
- Create: `tests/unit/test_optimizer.py`

**Interfaces:**
- Consumes: `portfolio.risk_metrics.price_series`, `.MIN_TRADING_DAYS`, `.TRADING_DAYS_PER_YEAR` (Task 4); `data.fred_ingestion.get_risk_free_rate` (Task 2).
- Produces: `compute_optimal_risky_portfolio(candidate_tickers, as_of_date=None, lookback_days=252, max_weight=1.0) -> dict | None`. Task 7's `recommend.py` calls this exact function.

- [ ] **Step 1: Write the failing tests**

Create `tests/unit/test_optimizer.py`:

```python
"""
Unit tests for portfolio/optimizer.py.
The 2-asset "equal excess return, equal volatility, zero correlation"
analytical test is a genuine closed-form check: for two long-only assets
with identical (mean - risk_free) and identical variance and zero
covariance, the Sharpe-maximizing portfolio is also the minimum-variance
portfolio (since portfolio return is constant across any split when the
two means are equal), and the minimum-variance weights for equal-variance,
zero-correlation assets are exactly 50/50 by the standard closed-form
w1 = var2 / (var1 + var2). A discrete sine/cosine pair over one full
period has exactly zero mean, exactly equal variance, and exactly zero
covariance by construction -- no floating-point luck required.
No network access — prices/fred_data are seeded directly.
"""
import math
from datetime import date, timedelta
from unittest.mock import patch

import numpy as np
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
        """INSERT OR IGNORE INTO securities (ticker, name, security_type, active, created_at, updated_at)
           VALUES (?, ?, 'equity', 1, '2026-01-01', '2026-01-01')""",
        (ticker, ticker),
        db_path=tmp_db,
    )


def _dates(n_days: int, end: str = "2026-08-26") -> list[str]:
    end_date = date.fromisoformat(end)
    return [(end_date - timedelta(days=n_days - 1 - i)).isoformat() for i in range(n_days)]


def _seed_prices(tmp_db, ticker: str, prices: list[float], end: str = "2026-08-26") -> None:
    _seed_security(tmp_db, ticker)
    for d, p in zip(_dates(len(prices), end), prices):
        connection.execute(
            """INSERT INTO prices (ticker, date, open, high, low, close, adj_close, volume)
               VALUES (?, ?, ?, ?, ?, ?, ?, 0)""",
            (ticker, d, p, p, p, p, p),
            db_path=tmp_db,
        )


def _prices_from_returns(returns, start: float = 100.0) -> list[float]:
    prices = [start]
    for r in returns:
        prices.append(prices[-1] * (1 + r))
    return prices


def _sine_cosine_pair(period: int = 60, base_return: float = 0.0006, amplitude: float = 0.01):
    """
    Two return series over one exact discrete period: sin and cos are
    exactly orthogonal (zero covariance), have exactly equal variance, and
    both have mean == base_return, for ANY integer period. base_return must
    be > risk-free rate for the Sharpe-maximizing solution to coincide with
    the minimum-variance solution (see module docstring).
    """
    t = np.arange(period)
    returns_a = base_return + amplitude * np.sin(2 * math.pi * t / period)
    returns_b = base_return + amplitude * np.cos(2 * math.pi * t / period)
    return returns_a, returns_b


def test_two_equal_uncorrelated_assets_optimize_to_fifty_fifty(tmp_db):
    import portfolio.optimizer as mod
    returns_a, returns_b = _sine_cosine_pair(period=60, base_return=0.0006, amplitude=0.01)
    _seed_prices(tmp_db, "AAA", _prices_from_returns(returns_a))
    _seed_prices(tmp_db, "BBB", _prices_from_returns(returns_b))
    connection.execute(
        "INSERT INTO fred_data (date, series_id, value) VALUES (?, ?, ?)",
        ("2026-08-26", "^IRX", 1.0),  # 0.01 decimal, well below base_return*252 ~= 0.15
        db_path=tmp_db,
    )

    result = mod.compute_optimal_risky_portfolio(["AAA", "BBB"])

    assert result is not None
    assert result["weights"]["AAA"] == pytest.approx(0.5, abs=0.02)
    assert result["weights"]["BBB"] == pytest.approx(0.5, abs=0.02)


def test_default_max_weight_allows_full_concentration_into_the_better_asset(tmp_db):
    """
    'Let the math decide' (ADR-29): with a clearly dominant asset among the
    candidates, the default max_weight=1.0 must NOT prevent the optimizer
    from concentrating into it — it should weight the dominant asset well
    above a naive equal-weight (1/3) baseline.
    """
    import portfolio.optimizer as mod
    rng = np.random.default_rng(20)
    good_returns = rng.normal(loc=0.003, scale=0.01, size=64)   # high return, low vol
    mediocre_returns = rng.normal(loc=0.0001, scale=0.025, size=64)
    poor_returns = rng.normal(loc=-0.0005, scale=0.03, size=64)
    _seed_prices(tmp_db, "GOOD", _prices_from_returns(good_returns))
    _seed_prices(tmp_db, "MEDIOCRE", _prices_from_returns(mediocre_returns))
    _seed_prices(tmp_db, "POOR", _prices_from_returns(poor_returns))
    connection.execute(
        "INSERT INTO fred_data (date, series_id, value) VALUES (?, ?, ?)",
        ("2026-08-26", "^IRX", 1.0),
        db_path=tmp_db,
    )

    result = mod.compute_optimal_risky_portfolio(["GOOD", "MEDIOCRE", "POOR"])

    assert result is not None
    assert result["weights"].get("GOOD", 0.0) > 1 / 3  # meaningfully above equal-weight


def test_returns_none_with_fewer_than_two_valid_candidates(tmp_db):
    import portfolio.optimizer as mod
    rng = np.random.default_rng(21)
    returns = rng.normal(loc=0.0005, scale=0.02, size=64)
    _seed_prices(tmp_db, "ONLY_ONE", _prices_from_returns(returns))
    _seed_security(tmp_db, "NO_PRICES")

    result = mod.compute_optimal_risky_portfolio(["ONLY_ONE", "NO_PRICES"])

    assert result is None


def test_zero_history_candidate_does_not_wipe_out_valid_candidates(tmp_db):
    """
    Regression test for the two-stage filtering fix: a candidate with zero
    price history must be excluded individually, not cause dropna() to
    drop every row of the whole aligned frame.
    """
    import portfolio.optimizer as mod
    returns_a, returns_b = _sine_cosine_pair(period=60, base_return=0.0006, amplitude=0.01)
    _seed_prices(tmp_db, "AAA", _prices_from_returns(returns_a))
    _seed_prices(tmp_db, "BBB", _prices_from_returns(returns_b))
    _seed_security(tmp_db, "EMPTY")  # security exists, but zero price rows
    connection.execute(
        "INSERT INTO fred_data (date, series_id, value) VALUES (?, ?, ?)",
        ("2026-08-26", "^IRX", 1.0),
        db_path=tmp_db,
    )

    result = mod.compute_optimal_risky_portfolio(["AAA", "BBB", "EMPTY"])

    assert result is not None
    assert set(result["weights"].keys()) <= {"AAA", "BBB"}
    assert "EMPTY" not in result["weights"]


def test_infeasible_caller_supplied_max_weight_returns_none(tmp_db):
    import portfolio.optimizer as mod
    returns_a, returns_b = _sine_cosine_pair(period=60, base_return=0.0006, amplitude=0.01)
    _seed_prices(tmp_db, "AAA", _prices_from_returns(returns_a))
    _seed_prices(tmp_db, "BBB", _prices_from_returns(returns_b))

    # 2 candidates, each capped at 0.3 -> max combined 0.6 < 1.0, infeasible
    result = mod.compute_optimal_risky_portfolio(["AAA", "BBB"], max_weight=0.3)

    assert result is None


def test_falls_back_to_zero_risk_free_rate_when_none_available(tmp_db):
    import portfolio.optimizer as mod
    returns_a, returns_b = _sine_cosine_pair(period=60, base_return=0.0006, amplitude=0.01)
    _seed_prices(tmp_db, "AAA", _prices_from_returns(returns_a))
    _seed_prices(tmp_db, "BBB", _prices_from_returns(returns_b))
    # no fred_data seeded at all

    result = mod.compute_optimal_risky_portfolio(["AAA", "BBB"])

    assert result is not None
    assert result["risk_free_rate_used"] == 0.0
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/unit/test_optimizer.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'portfolio.optimizer'`.

- [ ] **Step 3: Implement `portfolio/optimizer.py`**

```python
"""
Optimal risky portfolio (max-Sharpe / tangency portfolio) via mean-variance
optimization — the theory-grounded half of the two-fund separation theorem.
The risky portfolio's composition is the same for every investor; only
portfolio/allocation_rules.py's risky/risk-free split varies by risk
tolerance/horizon.
Long-only, weights sum to 1. No default per-position cap — max_weight
defaults to 1.0, so the optimizer's output stands unconstrained ("let the
math decide"). A cap can still be applied by passing a smaller max_weight
explicitly.
"""
import logging
from datetime import date

import numpy as np
import pandas as pd
from scipy.optimize import minimize

from data import fred_ingestion
from portfolio.risk_metrics import price_series, MIN_TRADING_DAYS, TRADING_DAYS_PER_YEAR

logger = logging.getLogger(__name__)


def _negative_sharpe(weights, mean_returns, cov_matrix, risk_free_rate) -> float:
    port_return = float(np.dot(weights, mean_returns))
    port_vol = float(np.sqrt(weights @ cov_matrix @ weights))
    return -(port_return - risk_free_rate) / port_vol if port_vol else 0.0


def compute_optimal_risky_portfolio(
    candidate_tickers: list[str], as_of_date: str = None,
    lookback_days: int = TRADING_DAYS_PER_YEAR, max_weight: float = 1.0,
) -> dict | None:
    """
    Returns {weights: {ticker: fraction}, expected_return, volatility, sharpe,
    risk_free_rate_used} for the max-Sharpe portfolio over candidate_tickers,
    or None if fewer than 2 candidates individually have >= MIN_TRADING_DAYS
    of price history, their aligned common window is too short, or the
    optimizer fails to converge (including the infeasible case where
    max_weight * valid_candidate_count < 1.0 -- only reachable if a caller
    passes a smaller max_weight explicitly, since the 1.0 default is never
    infeasible).
    """
    as_of = as_of_date or date.today().isoformat()

    # Filter by individual history FIRST — aligning before filtering would
    # let one empty-history ticker's all-NaN column wipe out every row via
    # dropna(), even for candidates with perfectly good history.
    price_frames = {}
    for t in candidate_tickers:
        s = price_series(t, as_of, lookback_days)
        if len(s) >= MIN_TRADING_DAYS:
            price_frames[t] = s
    if len(price_frames) < 2:
        logger.info("compute_optimal_risky_portfolio: fewer than 2 candidates with sufficient history")
        return None

    aligned = pd.DataFrame(price_frames).dropna()
    valid_tickers = list(aligned.columns)
    if len(aligned) < MIN_TRADING_DAYS or len(valid_tickers) < 2:
        logger.info(
            "compute_optimal_risky_portfolio: insufficient aligned history (%d days, %d candidates)",
            len(aligned), len(valid_tickers),
        )
        return None

    returns = aligned[valid_tickers].pct_change().dropna()
    mean_returns = returns.mean() * TRADING_DAYS_PER_YEAR
    cov_matrix = returns.cov() * TRADING_DAYS_PER_YEAR

    rate = fred_ingestion.get_risk_free_rate(as_of)
    if rate is None:
        logger.warning("No risk-free rate available as of %s — falling back to 0.0", as_of)
        rate = 0.0

    n = len(valid_tickers)
    initial_guess = np.repeat(1.0 / n, n)
    bounds = [(0.0, max_weight) for _ in range(n)]
    constraints = [{"type": "eq", "fun": lambda w: np.sum(w) - 1.0}]

    result = minimize(
        _negative_sharpe, initial_guess,
        args=(mean_returns.values, cov_matrix.values, rate),
        method="SLSQP", bounds=bounds, constraints=constraints,
    )
    if not result.success:
        logger.warning("Optimizer did not converge for %s: %s", valid_tickers, result.message)
        return None

    weights = {t: round(float(w), 4) for t, w in zip(valid_tickers, result.x) if w > 0.0001}
    port_return = float(np.dot(result.x, mean_returns.values))
    port_vol = float(np.sqrt(result.x @ cov_matrix.values @ result.x))
    sharpe = round((port_return - rate) / port_vol, 4) if port_vol else None

    return {
        "weights": weights,
        "expected_return": round(port_return, 4),
        "volatility": round(port_vol, 4),
        "sharpe": sharpe,
        "risk_free_rate_used": round(rate, 4),
    }
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/unit/test_optimizer.py -v`
Expected: all 6 tests PASS. If `test_two_equal_uncorrelated_assets_optimize_to_fifty_fifty` is flaky near the `abs=0.02` tolerance, widen it slightly (e.g. `abs=0.03`) rather than tightening the sine/cosine amplitude — SLSQP's numerical convergence, not the analytical result, is the source of any small deviation from exactly 0.5.

- [ ] **Step 5: Run the full test suite to confirm no regressions**

Run: `python3 -m pytest tests/unit tests/integration -q`
Expected: all PASS.

- [ ] **Step 6: Commit**

```bash
git add portfolio/optimizer.py tests/unit/test_optimizer.py
git commit -m "feat: add portfolio/optimizer.py — max-Sharpe tangency portfolio via scipy.optimize, no default position cap"
```

---

### Task 7: Write `portfolio/recommend.py` with tests, and run the live smoke test

**Files:**
- Create: `portfolio/recommend.py`
- Create: `tests/unit/test_recommend.py`

**Interfaces:**
- Consumes: `portfolio.allocation_rules.recommend_split` (Task 5), `portfolio.optimizer.compute_optimal_risky_portfolio` (Task 6), `config.SECTOR_ETFS` (already exists).
- Produces: `recommend_portfolio(capital, risk_tolerance, horizon_years, candidate_tickers=None, as_of_date=None, max_weight=1.0) -> dict`. This is the top-level entry point Cassia calls interactively — no later task consumes it, but a future digest integration (out of scope, PRD FR-011) would.

- [ ] **Step 1: Write the failing tests**

Create `tests/unit/test_recommend.py`:

```python
"""
Unit tests for portfolio/recommend.py.
allocation_rules and optimizer are mocked — this module is pure composition
logic, already covered independently by their own test suites.
"""
from unittest.mock import patch

import pytest


def test_recommend_portfolio_composes_split_and_optimizer_correctly():
    import portfolio.recommend as mod

    with patch("portfolio.recommend.allocation_rules") as mock_rules, \
         patch("portfolio.recommend.optimizer") as mock_opt:
        mock_rules.recommend_split.return_value = 0.6
        mock_opt.compute_optimal_risky_portfolio.return_value = {
            "weights": {"XLK": 0.7, "XLF": 0.3},
            "expected_return": 0.12,
            "volatility": 0.18,
            "sharpe": 0.5,
            "risk_free_rate_used": 0.04,
        }

        result = mod.recommend_portfolio(10_000, "moderate", 10)

    mock_rules.recommend_split.assert_called_once_with("moderate", 10)
    assert result["risky_fraction"] == 0.6
    assert result["risk_free_fraction"] == pytest.approx(0.4)
    assert result["risky_capital"] == pytest.approx(6_000.0)
    assert result["risk_free_capital"] == pytest.approx(4_000.0)
    assert result["risky_portfolio"]["weights"] == {"XLK": 0.7, "XLF": 0.3}

    positions_by_ticker = {p["ticker"]: p for p in result["positions"]}
    assert positions_by_ticker["XLK"]["dollar_amount"] == pytest.approx(4_200.0)   # 6000 * 0.7
    assert positions_by_ticker["XLF"]["dollar_amount"] == pytest.approx(1_800.0)   # 6000 * 0.3


def test_recommend_portfolio_falls_back_to_full_risk_free_when_optimizer_returns_none():
    import portfolio.recommend as mod

    with patch("portfolio.recommend.allocation_rules") as mock_rules, \
         patch("portfolio.recommend.optimizer") as mock_opt:
        mock_rules.recommend_split.return_value = 0.6
        mock_opt.compute_optimal_risky_portfolio.return_value = None

        result = mod.recommend_portfolio(10_000, "moderate", 10)

    assert result["risky_portfolio"] is None
    assert result["positions"] == []
    assert result["risky_capital"] == 0.0
    assert result["risk_free_capital"] == pytest.approx(10_000.0)


def test_recommend_portfolio_defaults_candidates_to_sector_etfs():
    import config
    import portfolio.recommend as mod

    with patch("portfolio.recommend.allocation_rules") as mock_rules, \
         patch("portfolio.recommend.optimizer") as mock_opt:
        mock_rules.recommend_split.return_value = 0.5
        mock_opt.compute_optimal_risky_portfolio.return_value = None

        mod.recommend_portfolio(5_000, "conservative", 5)

    call_args = mock_opt.compute_optimal_risky_portfolio.call_args
    passed_candidates = call_args.args[0]
    assert set(passed_candidates) == set(config.SECTOR_ETFS.values())
    assert len(passed_candidates) == 11


def test_recommend_portfolio_accepts_custom_candidate_list():
    import portfolio.recommend as mod

    with patch("portfolio.recommend.allocation_rules") as mock_rules, \
         patch("portfolio.recommend.optimizer") as mock_opt:
        mock_rules.recommend_split.return_value = 0.5
        mock_opt.compute_optimal_risky_portfolio.return_value = None

        mod.recommend_portfolio(5_000, "conservative", 5, candidate_tickers=["AAPL", "MSFT"])

    call_args = mock_opt.compute_optimal_risky_portfolio.call_args
    assert call_args.args[0] == ["AAPL", "MSFT"]


def test_recommend_portfolio_passes_max_weight_through():
    import portfolio.recommend as mod

    with patch("portfolio.recommend.allocation_rules") as mock_rules, \
         patch("portfolio.recommend.optimizer") as mock_opt:
        mock_rules.recommend_split.return_value = 0.5
        mock_opt.compute_optimal_risky_portfolio.return_value = None

        mod.recommend_portfolio(5_000, "conservative", 5, max_weight=0.4)

    call_kwargs = mock_opt.compute_optimal_risky_portfolio.call_args.kwargs
    assert call_kwargs["max_weight"] == 0.4
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/unit/test_recommend.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'portfolio.recommend'`.

- [ ] **Step 3: Implement `portfolio/recommend.py`**

```python
"""
Top-level entry point for a full portfolio recommendation: given capital,
risk tolerance, and time horizon, computes the risky/risk-free split
(allocation_rules.py) and the optimal risky portfolio (optimizer.py), then
turns the resulting weights into per-security dollar amounts.
Read-only / compute-only — to actually commit this recommendation as open
positions, pass the returned weights and risky_capital to
position_sizing.build_allocation() explicitly, a separate, deliberate step.
This module never writes to portfolio_positions.
"""
from datetime import date

import config
from portfolio import allocation_rules, optimizer

_DEFAULT_CANDIDATES = list(config.SECTOR_ETFS.values())  # 11 sector ETFs


def recommend_portfolio(
    capital: float,
    risk_tolerance: str,
    horizon_years: int,
    candidate_tickers: list[str] = None,
    as_of_date: str = None,
    max_weight: float = 1.0,
) -> dict:
    """
    Returns:
    {
        risky_fraction, risk_free_fraction,
        risky_capital, risk_free_capital,
        risky_portfolio: {weights, expected_return, volatility, sharpe, risk_free_rate_used} | None,
        positions: [{ticker, weight, dollar_amount}, ...],
    }
    risky_portfolio is None if the optimizer couldn't find a valid solution
    — in that case positions is [] and the full capital amount is reported
    as risk_free_capital.
    """
    as_of = as_of_date or date.today().isoformat()
    candidates = candidate_tickers or _DEFAULT_CANDIDATES

    risky_fraction = allocation_rules.recommend_split(risk_tolerance, horizon_years)
    risky_capital = round(capital * risky_fraction, 2)
    risk_free_capital = round(capital - risky_capital, 2)

    risky_portfolio = optimizer.compute_optimal_risky_portfolio(
        candidates, as_of_date=as_of, max_weight=max_weight,
    )

    positions = []
    if risky_portfolio:
        for ticker, weight in risky_portfolio["weights"].items():
            positions.append({
                "ticker": ticker,
                "weight": weight,
                "dollar_amount": round(risky_capital * weight, 2),
            })
    else:
        risky_capital = 0.0
        risk_free_capital = capital

    return {
        "risky_fraction": risky_fraction,
        "risk_free_fraction": round(1 - risky_fraction, 2),
        "risky_capital": risky_capital,
        "risk_free_capital": risk_free_capital,
        "risky_portfolio": risky_portfolio,
        "positions": positions,
    }
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/unit/test_recommend.py -v`
Expected: all 5 tests PASS.

- [ ] **Step 5: Run the full test suite to confirm no regressions**

Run: `python3 -m pytest tests/unit tests/integration -q`
Expected: all PASS (this task and Tasks 1–6 combined should now show roughly 200+ tests passing — a large jump from the 179 baseline is expected and correct, not a sign of a problem).

- [ ] **Step 6: Manual smoke test against live data**

This step runs against the real, live `db/research.db` — not a temp DB. Run:

```bash
python3 -c "
from portfolio import recommend
import json
result = recommend.recommend_portfolio(10000, 'moderate', 10)
print(json.dumps(result, indent=2))
"
```

Expected: a plausible result — `risky_fraction` around 0.6, `risky_capital` around 6000, `positions` listing some subset of the 11 sector ETFs with weights summing to ~1.0 and dollar amounts summing to `risky_capital`. If `risky_portfolio` is `None`, check that `db/research.db` actually has price history for the sector ETFs (`XLK`, `XLF`, etc.) going back at least 60 trading days — if it doesn't, that's a live-data gap to report, not a code bug in this plan.

Also run, to confirm `compute_risk_profile()` against a real, well-known ticker:

```bash
python3 -c "
from portfolio import risk_metrics
import json
print(json.dumps(risk_metrics.compute_risk_profile('AAPL'), indent=2))
"
```

Expected: a populated dict with a plausible `volatility` (roughly 0.15–0.45 for a large-cap stock), a `beta` near 1.0 (AAPL moves with the market), and a non-null `risk_free_rate_used` reflecting a real current short-term rate (not `0.0` — if it's `0.0`, that means `fred_data` is empty or stale; re-run `jobs/nightly.py` once, or check that Task 3's wiring is actually live, before treating this as a code bug).

- [ ] **Step 7: Commit**

```bash
git add portfolio/recommend.py tests/unit/test_recommend.py
git commit -m "feat: add portfolio/recommend.py — questionnaire-driven recommendation orchestrator (allocation_rules + optimizer + sizing)"
```

---

### Task 8: Update `dev/dev-plan.md` checkboxes

**Files:**
- Modify: `dev/dev-plan.md`

**Interfaces:** none — documentation only.

- [ ] **Step 1: Mark completed tasks**

In `dev/dev-plan.md`'s "Decision Support" section, change `DS.1` through `DS.14`'s `⬜` to `✅` with a one-line completion note each (e.g. "Done 2026-08-26 — N tests passing"). All 14 map to code delivered in Tasks 1–7 above, so all 14 can be marked complete once those tasks' tests pass and the full suite is green, including the manual smoke test (Task 7 Step 6).

- [ ] **Step 2: Commit**

```bash
git add dev/dev-plan.md
git commit -m "docs: mark Decision Support build tasks complete in dev-plan.md"
```

---

## Self-Review Notes

- **Spec coverage:** Task 1 → tech-spec §26.1 (dev-plan DS.1). Task 2 → tech-spec §26.2 (dev-plan DS.2, DS.4). Task 3 → tech-spec §26.3 (dev-plan DS.3). Task 4 → tech-spec §26.4 (dev-plan DS.5, DS.6, DS.7). Task 5 → tech-spec §26.5 (dev-plan DS.8, DS.9). Task 6 → tech-spec §26.6 (dev-plan DS.10, DS.11). Task 7 → tech-spec §26.7 (dev-plan DS.12, DS.13, DS.14). Task 8 closes the loop.
- **Global Constraint compliance:** every `max_weight` default checked and confirmed `1.0` throughout Tasks 6–7 (never reintroduced as `0.35` or any other non-1.0 value) — this was the most recent explicit correction from Cassia and the constraint most likely to regress if a task were implemented from stale memory of an earlier draft.
- **Network-call regression risk caught during planning:** wiring `fred_ingestion.fetch_latest()` into `jobs/nightly.py` (Task 3) would silently introduce a live network call into all four existing `test_nightly.py` tests that call `nightly.run(...)`, because `fetch_latest()` takes no arguments and isn't gated behind any ticker/universe check — the same class of gotcha the Phase 0.7 plan hit with `corporate_actions_ingestion`. Task 3 Step 1 fixes all four before the wiring step.
- **Type/interface consistency:** `price_series(ticker, as_of_date=None, lookback_days=252) -> pd.Series` and `MIN_TRADING_DAYS`/`TRADING_DAYS_PER_YEAR` are defined once in Task 4 and imported by name (not redefined) in Task 6 — verified the import line in Task 6's implementation (`from portfolio.risk_metrics import price_series, MIN_TRADING_DAYS, TRADING_DAYS_PER_YEAR`) matches Task 4's produced interface exactly. `recommend_portfolio()`'s `max_weight` parameter passes through to `compute_optimal_risky_portfolio()` unchanged — verified in Task 7's implementation and covered by `test_recommend_portfolio_passes_max_weight_through`.
- **Test independence verified:** every "hand-calculated reference value" test (Task 4's Sharpe/Sortino/beta, Task 6's 50/50 sine-cosine case) computes its expected value via a separate, direct `numpy` calculation in the test itself — never by re-deriving the module's own call chain — so a test can't pass merely because it duplicates a bug in the implementation.
