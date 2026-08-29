# Security Trend Signals Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build `signals/security_trend.py`'s `compute_batch(tickers, as_of_date) -> dict`, which computes MA structure, RSI, MACD, and relative strength vs. sector ETF for each ticker and upserts the result into the pre-existing `security_trend` table, then wire it into `jobs/nightly.py`'s already-present (but currently dead, `ImportError`-guarded) step 7.

**Architecture:** One new module, `signals/security_trend.py`, following the same local-helper pattern already used by its sibling `signals/macro_regime.py` (own `_price_series`-style DB helpers, no cross-package import into `portfolio/`). All three indicators are computed directly via `pandas` `.rolling()`/`.ewm()` — no `pandas-ta` — per `dev/arch-design.md` §16 (ADR-32), since `pandas-ta` cannot be installed on this project's Python 3.14. `jobs/nightly.py` already contains a call site for this function (`trend_result.get("computed", 0)`, added ahead of this module's existence) — this plan's wiring task replaces its temporary `ImportError`-guard with a real top-level import and the same try/except-sets-partial pattern used by every other nightly step.

**Tech Stack:** Python, `pandas` (`.rolling()`, `.ewm()`, `.diff()`), SQLite via `db/connection.py`. No new dependencies.

**Spec:** `dev/tech-spec.md` §8, `dev/dev-plan.md` Week 4 (tasks 4.1–4.2; see Global Constraints for why 4.3/4.4 are folded in rather than separate tasks), `dev/arch-design.md` §16 (ADR-32).

## Global Constraints

- No `pandas-ta` and no new third-party TA/quant dependency — SMA via `.rolling(window=n).mean()`, RSI via Wilder's smoothing (`ewm(alpha=1/14, min_periods=14, adjust=False)`), MACD via dual EMA (`ewm(span=n, adjust=False)` — must be `adjust=False`; pandas' default `adjust=True` silently produces different values for the same window). Per `dev/arch-design.md` ADR-32.
- Load the last 210 trading days of `adj_close` per ticker (200MA window + ~35-day MACD/RSI warmup), oldest-first — same convention as `portfolio/risk_metrics.py::price_series()` and `signals/macro_regime.py`'s local price helpers.
- Skip a ticker entirely (no `security_trend` row written) if fewer than 60 trading days of price history are available; log one `alerts` row with `alert_type='data_gap'` for each skip.
- ETF tickers (`securities.security_type = 'etf'`) skip MACD and relative-strength-vs-sector; MA structure and RSI are still computed for them (macro/breadth use, per `signals/macro_regime.py`'s F2 factor).
- `security_trend`'s schema (`db/schema.sql`, unchanged by this plan) has columns: `date, ticker, above_50ma, above_200ma, ma_alignment, rsi, macd_signal, rs_vs_sector`, PK `(date, ticker)`. Only these booleans/values are persisted — raw MA values themselves are never stored, only used internally for comparison.
- Relative strength vs. sector uses the last 65 trading days (`ticker_price_today / ticker_price_65d_ago) / (etf_price_today / etf_price_65d_ago)`, where "65 days ago" means the oldest row of a 65-row, oldest-first window (i.e. `series.iloc[0]` is 65 trading days ago, `series.iloc[-1]` is today) — round to 4 decimal places. `None` if the ticker's `securities.sector` isn't in `config.SECTOR_ETFS`, or if either the ticker or its sector ETF has fewer than 65 trading days of history.
- Sibling-module test-fixture convention: this codebase's existing ingestion/signal tests (`tests/unit/test_corporate_actions_ingestion.py`, `tests/unit/test_risk_metrics.py`, `tests/unit/test_optimizer.py`) all seed a `tmp_path`-backed SQLite DB inline via Python helper functions — never static CSV fixture files. Dev-plan.md's original task 4.4 ("Build fixture dataset... as CSV; SQL insert scripts") describes a fixture approach no other module in this codebase actually uses; this plan follows the established inline-seeding pattern instead and folds fixture data into each test directly. Dev-plan.md task 4.3 (tests) is folded into Task 1 below rather than kept separate, consistent with how every other ingestion module in this codebase was built (implementation + its own tests as one task).
- `compute_batch`'s return dict must have key `"computed"` (an int) — `jobs/nightly.py`'s existing call site already does `trend_result.get("computed", 0)`. Match the shape of sibling `refresh()`-style dicts elsewhere in this codebase (`{"computed": int, "skipped": int, "failed": list[str]}`) rather than inventing new key names.

---

### Task 1: `signals/security_trend.py` — `compute_batch()`

**Files:**
- Create: `signals/security_trend.py`
- Test: `tests/unit/test_security_trend.py`

**Interfaces:**
- Consumes: `db.connection.fetchall/fetchone/execute` (existing); `config.SECTOR_ETFS` (existing dict, sector name → sector ETF ticker, e.g. `"Technology": "XLK"`); `securities.security_type`, `securities.sector`; `prices.adj_close`.
- Produces: `compute_batch(tickers: list[str], as_of_date: str) -> dict` returning `{"computed": int, "skipped": int, "failed": list[str]}`. This is what `jobs/nightly.py` (Task 2) imports and calls.

- [ ] **Step 1: Write the failing tests**

Create `tests/unit/test_security_trend.py`:

```python
"""
Unit tests for signals/security_trend.py.
Expected RSI/MACD/SMA/RS values below were independently verified via a
loop-based reference implementation (Wilder's recurrence for RSI, explicit
EMA recurrence for MACD) run against the same synthetic price series used
here, confirming exact agreement with the pandas rolling()/ewm() formulas
before being written into this file — not just re-deriving the module's
own formulas. No network access — prices/securities are seeded directly.
"""
import math
from datetime import date, timedelta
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


def _dates(n_days: int, end: str = "2026-08-26") -> list[str]:
    end_date = date.fromisoformat(end)
    return [(end_date - timedelta(days=n_days - 1 - i)).isoformat() for i in range(n_days)]


def _seed_security(tmp_db, ticker: str, security_type: str = "equity", sector: str = None) -> None:
    connection.execute(
        """INSERT OR IGNORE INTO securities
           (ticker, name, security_type, sector, active, created_at, updated_at)
           VALUES (?, ?, ?, ?, 1, '2026-01-01', '2026-01-01')""",
        (ticker, ticker, security_type, sector),
        db_path=tmp_db,
    )


def _seed_prices(tmp_db, ticker: str, prices: list[float], end: str = "2026-08-26") -> None:
    for d, p in zip(_dates(len(prices), end), prices):
        connection.execute(
            """INSERT INTO prices (ticker, date, open, high, low, close, adj_close, volume)
               VALUES (?, ?, ?, ?, ?, ?, ?, 0)""",
            (ticker, d, p, p, p, p, p),
            db_path=tmp_db,
        )


def _trend_series(n: int) -> list[float]:
    """Deterministic synthetic series — reproducible without a stored literal list."""
    return [100 + 10 * math.sin(i / 10) + i * 0.05 for i in range(n)]


def _sector_etf_series(n: int) -> list[float]:
    return [50 + 3 * math.sin(i / 14) + i * 0.02 for i in range(n)]


def _get_trend_row(tmp_db, ticker: str, as_of_date: str):
    return connection.fetchone(
        "SELECT * FROM security_trend WHERE date=? AND ticker=?",
        (as_of_date, ticker),
        db_path=tmp_db,
    )


def test_compute_batch_full_history_matches_independently_verified_reference_values(tmp_db):
    from signals import security_trend

    _seed_security(tmp_db, "TREND", sector="Technology")
    _seed_security(tmp_db, "XLK", security_type="etf")
    _seed_prices(tmp_db, "TREND", _trend_series(210))
    _seed_prices(tmp_db, "XLK", _sector_etf_series(210))

    result = security_trend.compute_batch(["TREND"], "2026-08-26")

    assert result == {"computed": 1, "skipped": 0, "failed": []}
    row = _get_trend_row(tmp_db, "TREND", "2026-08-26")
    assert row["above_50ma"] == 1
    assert row["above_200ma"] == 1
    assert row["ma_alignment"] == 1
    assert row["rsi"] == pytest.approx(81.30, abs=0.01)
    assert row["macd_signal"] == "bearish"
    assert row["rs_vs_sector"] == pytest.approx(0.9179, abs=0.0001)


def test_compute_batch_ma200_and_alignment_none_with_partial_history(tmp_db):
    """100 days clears the 60-day gate and the 50MA/RSI/MACD warmups, but not
    the 200-day MA window — above_200ma and ma_alignment must be None, not
    False, since there is no valid 200MA to compare against."""
    from signals import security_trend

    _seed_security(tmp_db, "PARTIAL", sector="Technology")
    _seed_security(tmp_db, "XLK", security_type="etf")
    _seed_prices(tmp_db, "PARTIAL", _trend_series(100))
    _seed_prices(tmp_db, "XLK", _sector_etf_series(100))

    result = security_trend.compute_batch(["PARTIAL"], "2026-08-26")

    assert result == {"computed": 1, "skipped": 0, "failed": []}
    row = _get_trend_row(tmp_db, "PARTIAL", "2026-08-26")
    assert row["above_50ma"] in (0, 1)
    assert row["above_200ma"] is None
    assert row["ma_alignment"] is None
    assert row["rsi"] is not None
    assert row["macd_signal"] is not None


def test_compute_batch_etf_ticker_skips_macd_and_rs(tmp_db):
    from signals import security_trend

    _seed_security(tmp_db, "XLK", security_type="etf", sector=None)
    _seed_prices(tmp_db, "XLK", _sector_etf_series(210))

    result = security_trend.compute_batch(["XLK"], "2026-08-26")

    assert result == {"computed": 1, "skipped": 0, "failed": []}
    row = _get_trend_row(tmp_db, "XLK", "2026-08-26")
    assert row["above_50ma"] is not None
    assert row["rsi"] is not None
    assert row["macd_signal"] is None
    assert row["rs_vs_sector"] is None


def test_compute_batch_skips_ticker_with_insufficient_history_and_logs_alert(tmp_db):
    from signals import security_trend

    _seed_security(tmp_db, "NEWCO", sector="Technology")
    _seed_prices(tmp_db, "NEWCO", _trend_series(30))  # only 30 days, need 60

    result = security_trend.compute_batch(["NEWCO"], "2026-08-26")

    assert result == {"computed": 0, "skipped": 1, "failed": []}
    assert _get_trend_row(tmp_db, "NEWCO", "2026-08-26") is None
    alert = connection.fetchone(
        "SELECT * FROM alerts WHERE ticker='NEWCO' AND alert_type='data_gap'",
        db_path=tmp_db,
    )
    assert alert is not None


def test_compute_batch_rs_none_when_sector_not_in_config(tmp_db):
    from signals import security_trend

    _seed_security(tmp_db, "ORPHAN", sector="Unmapped Sector")
    _seed_prices(tmp_db, "ORPHAN", _trend_series(210))

    result = security_trend.compute_batch(["ORPHAN"], "2026-08-26")

    assert result == {"computed": 1, "skipped": 0, "failed": []}
    row = _get_trend_row(tmp_db, "ORPHAN", "2026-08-26")
    assert row["rs_vs_sector"] is None
    assert row["macd_signal"] is not None  # not an ETF — MACD still computed


def test_compute_batch_mixed_batch_counts(tmp_db):
    from signals import security_trend

    _seed_security(tmp_db, "FULL", sector="Technology")
    _seed_security(tmp_db, "XLK", security_type="etf")
    _seed_prices(tmp_db, "FULL", _trend_series(210))
    _seed_prices(tmp_db, "XLK", _sector_etf_series(210))

    _seed_security(tmp_db, "TOOSHORT", sector="Technology")
    _seed_prices(tmp_db, "TOOSHORT", _trend_series(10))

    result = security_trend.compute_batch(["FULL", "XLK", "TOOSHORT"], "2026-08-26")

    assert result == {"computed": 2, "skipped": 1, "failed": []}


def test_compute_batch_upserts_on_rerun(tmp_db):
    """Re-running for the same (date, ticker) updates the existing row rather
    than raising a PK-conflict error."""
    from signals import security_trend

    _seed_security(tmp_db, "FULL", sector="Technology")
    _seed_security(tmp_db, "XLK", security_type="etf")
    _seed_prices(tmp_db, "FULL", _trend_series(210))
    _seed_prices(tmp_db, "XLK", _sector_etf_series(210))

    security_trend.compute_batch(["FULL"], "2026-08-26")
    result = security_trend.compute_batch(["FULL"], "2026-08-26")

    assert result == {"computed": 1, "skipped": 0, "failed": []}
    rows = connection.fetchall(
        "SELECT * FROM security_trend WHERE date='2026-08-26' AND ticker='FULL'",
        db_path=tmp_db,
    )
    assert len(rows) == 1
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/unit/test_security_trend.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'signals.security_trend'` (or similar import error) for every test.

- [ ] **Step 3: Write the implementation**

Create `signals/security_trend.py`:

```python
"""
Daily per-security trend signals: MA structure, RSI, MACD, and relative
strength vs. sector ETF. Populates security_trend, which feeds
signals/macro_regime.py's breadth factor (F2) and any future screener rules.

Indicators are computed directly via pandas rolling()/ewm() — Wilder's
smoothing for RSI, dual-EMA (adjust=False) for MACD — rather than
pandas-ta, which cannot be installed on this project's Python 3.14 (a
transitive numba constraint). See dev/arch-design.md §16 (ADR-32).

Read-only over prices/securities; only writes to security_trend and, for
tickers with insufficient history, alerts.
"""
import logging

import pandas as pd

import config
from db import connection

logger = logging.getLogger(__name__)

_LOOKBACK_DAYS = 210      # 200MA window + ~35-day MACD/RSI warmup
_MIN_TRADING_DAYS = 60    # below this, skip the ticker entirely
_RS_LOOKBACK_DAYS = 65    # ~13 weeks, for relative strength vs sector
_RSI_PERIOD = 14
_MACD_FAST, _MACD_SLOW, _MACD_SIGNAL = 12, 26, 9


def compute_batch(tickers: list[str], as_of_date: str) -> dict:
    """
    For each ticker, upsert a security_trend row for as_of_date.
    Returns {"computed": int, "skipped": int, "failed": list[str]}.
    "skipped" = fewer than _MIN_TRADING_DAYS trading days of price history
    (a data_gap alert is logged for each). "failed" = an unexpected
    exception while processing that ticker.
    """
    computed = 0
    skipped = 0
    failed = []

    for ticker in tickers:
        try:
            prices = _price_series(ticker, as_of_date, _LOOKBACK_DAYS)
            if len(prices) < _MIN_TRADING_DAYS:
                skipped += 1
                connection.execute(
                    """INSERT INTO alerts (date, ticker, alert_type, message)
                       VALUES (?,?,?,?)""",
                    (
                        as_of_date, ticker, "data_gap",
                        f"security_trend: only {len(prices)} trading days available "
                        f"(need {_MIN_TRADING_DAYS})",
                    ),
                )
                continue

            is_etf = _is_etf(ticker)

            ma50 = prices.rolling(window=50).mean()
            ma200 = prices.rolling(window=200).mean()
            latest = prices.iloc[-1]

            above_50ma = None if pd.isna(ma50.iloc[-1]) else bool(latest > ma50.iloc[-1])
            above_200ma = None if pd.isna(ma200.iloc[-1]) else bool(latest > ma200.iloc[-1])
            ma_alignment = (
                None
                if pd.isna(ma50.iloc[-1]) or pd.isna(ma200.iloc[-1])
                else bool(ma50.iloc[-1] > ma200.iloc[-1])
            )

            rsi = _rsi(prices)

            if is_etf:
                macd_signal = None
                rs_vs_sector = None
            else:
                macd_signal = _macd_signal(prices)
                rs_vs_sector = _rs_vs_sector(ticker, as_of_date)

            connection.execute(
                """INSERT OR REPLACE INTO security_trend
                   (date, ticker, above_50ma, above_200ma, ma_alignment, rsi, macd_signal, rs_vs_sector)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (as_of_date, ticker, above_50ma, above_200ma, ma_alignment, rsi, macd_signal, rs_vs_sector),
            )
            computed += 1
        except Exception as exc:
            failed.append(ticker)
            logger.exception("security_trend.compute_batch failed for %s: %s", ticker, exc)

    return {"computed": computed, "skipped": skipped, "failed": failed}


def _price_series(ticker: str, as_of_date: str, lookback_days: int) -> pd.Series:
    """adj_close, oldest-first, up to lookback_days rows on/before as_of_date."""
    rows = connection.fetchall(
        """SELECT date, adj_close FROM prices
           WHERE ticker=? AND date<=?
           ORDER BY date DESC LIMIT ?""",
        (ticker, as_of_date, lookback_days),
    )
    if not rows:
        return pd.Series(dtype=float)
    rows = list(reversed(rows))
    return pd.Series([r["adj_close"] for r in rows], index=[r["date"] for r in rows])


def _is_etf(ticker: str) -> bool:
    row = connection.fetchone("SELECT security_type FROM securities WHERE ticker=?", (ticker,))
    return bool(row and row["security_type"] == "etf")


def _rsi(prices: pd.Series) -> float | None:
    """Wilder's smoothing RSI — ewm(alpha=1/period, adjust=False), not a
    simple rolling mean of gains/losses."""
    delta = prices.diff()
    gain = delta.where(delta > 0, 0.0)
    loss = -delta.where(delta < 0, 0.0)
    avg_gain = gain.ewm(alpha=1 / _RSI_PERIOD, min_periods=_RSI_PERIOD, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / _RSI_PERIOD, min_periods=_RSI_PERIOD, adjust=False).mean()
    last_gain, last_loss = avg_gain.iloc[-1], avg_loss.iloc[-1]
    if pd.isna(last_gain) or pd.isna(last_loss):
        return None
    if last_loss == 0:
        return 100.0
    rs = last_gain / last_loss
    return round(100 - (100 / (1 + rs)), 2)


def _macd_signal(prices: pd.Series) -> str | None:
    """Dual EMA, adjust=False (matches Wilder-style recursive EMA — pandas'
    default adjust=True would silently produce different values)."""
    ema_fast = prices.ewm(span=_MACD_FAST, adjust=False).mean()
    ema_slow = prices.ewm(span=_MACD_SLOW, adjust=False).mean()
    macd_line = ema_fast - ema_slow
    signal_line = macd_line.ewm(span=_MACD_SIGNAL, adjust=False).mean()
    if pd.isna(macd_line.iloc[-1]) or pd.isna(signal_line.iloc[-1]):
        return None
    return "bullish" if macd_line.iloc[-1] > signal_line.iloc[-1] else "bearish"


def _rs_vs_sector(ticker: str, as_of_date: str) -> float | None:
    """(ticker_today/ticker_65d_ago) / (etf_today/etf_65d_ago), >1.0 means
    the ticker outperformed its sector ETF over the trailing 13 weeks."""
    row = connection.fetchone("SELECT sector FROM securities WHERE ticker=?", (ticker,))
    sector = row["sector"] if row else None
    sector_etf = config.SECTOR_ETFS.get(sector)
    if not sector_etf:
        return None

    ticker_prices = _price_series(ticker, as_of_date, _RS_LOOKBACK_DAYS)
    etf_prices = _price_series(sector_etf, as_of_date, _RS_LOOKBACK_DAYS)
    if len(ticker_prices) < _RS_LOOKBACK_DAYS or len(etf_prices) < _RS_LOOKBACK_DAYS:
        return None

    ticker_return = ticker_prices.iloc[-1] / ticker_prices.iloc[0]
    etf_return = etf_prices.iloc[-1] / etf_prices.iloc[0]
    return round(ticker_return / etf_return, 4)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/unit/test_security_trend.py -v`
Expected: PASS — all 7 tests green.

- [ ] **Step 5: Commit**

```bash
git add signals/security_trend.py tests/unit/test_security_trend.py
git commit -m "feat: add signals/security_trend.py — MA/RSI/MACD/RS via plain pandas"
```

---

### Task 2: Wire `security_trend.compute_batch()` into `jobs/nightly.py`

**Files:**
- Modify: `jobs/nightly.py` (imports block near line 33; step 7 block near line 197)
- Modify: `tests/unit/test_nightly.py`

**Interfaces:**
- Consumes: `signals.security_trend.compute_batch(tickers: list[str], as_of_date: str) -> dict` from Task 1, returning `{"computed": int, "skipped": int, "failed": list[str]}`.
- Produces: nothing new for later tasks — this is the last task in this plan.

`jobs/nightly.py` currently has a temporary stub for this step, added before `signals/security_trend.py` existed:

```python
        # 7. Security trend signals
        logger.info("Computing daily security trend signals...")
        try:
            from signals import security_trend
            trend_result = security_trend.compute_batch(equity_tickers + etf_tickers, today)
            rows_processed += trend_result.get("computed", 0)
            logger.info("Security trend: %s", trend_result)
        except ImportError:
            logger.info("security_trend not yet available — skipping.")
```

This only catches `ImportError` (module doesn't exist yet), unlike every other step in this job, which imports its module at the top of the file and catches `Exception` around the call so one failing step doesn't take down the whole run (and marks the job `"partial"` rather than `"failure"`). Now that the module exists, replace the stub with the same top-level-import + try/except-Exception pattern used by steps 3–6.

- [ ] **Step 1: Write the failing tests**

Add to `tests/unit/test_nightly.py` (after the existing `test_run_marks_partial_when_fred_ingestion_fails`, following the exact same mocking pattern used for every other step — every `nightly.run(...)` call in this file must mock every ingestion module, including this new one, or it will attempt live network/API calls):

```python
def test_run_calls_security_trend_compute_batch(tmp_db):
    import jobs.nightly as nightly

    _seed_equity(tmp_db, "AAPL")
    connection.execute(
        "INSERT INTO security_universe_tags (ticker, tag, added_date) VALUES ('AAPL', 'sp500', '2026-01-01')",
        db_path=tmp_db,
    )

    with patch("jobs.nightly.price_ingestion") as mock_price, \
         patch("jobs.nightly.financial_ingestion") as mock_fin, \
         patch("jobs.nightly.estimates_ingestion") as mock_est, \
         patch("jobs.nightly.news_ingestion") as mock_news, \
         patch("jobs.nightly.corporate_actions_ingestion") as mock_ca, \
         patch("jobs.nightly.fred_ingestion") as mock_fred, \
         patch("jobs.nightly.security_trend") as mock_trend:
        mock_price.incremental_update.return_value = {"updated": 0, "skipped": 0, "failed": []}
        mock_fin.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_est.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_news.refresh.return_value = {"inserted": 0, "skipped": 0, "failed": []}
        mock_ca.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_fred.fetch_latest.return_value = {"^IRX": 1, "^TNX": 1}
        mock_trend.compute_batch.return_value = {"computed": 1, "skipped": 0, "failed": []}

        nightly.run(as_of_date="2026-08-26")

    mock_trend.compute_batch.assert_called_once()
    call_args = mock_trend.compute_batch.call_args.args
    assert call_args[1] == "2026-08-26"
    assert "AAPL" in call_args[0]


def test_run_marks_partial_when_security_trend_fails(tmp_db):
    import jobs.nightly as nightly

    _seed_equity(tmp_db, "AAPL")

    with patch("jobs.nightly.price_ingestion") as mock_price, \
         patch("jobs.nightly.financial_ingestion") as mock_fin, \
         patch("jobs.nightly.estimates_ingestion") as mock_est, \
         patch("jobs.nightly.news_ingestion") as mock_news, \
         patch("jobs.nightly.corporate_actions_ingestion") as mock_ca, \
         patch("jobs.nightly.fred_ingestion") as mock_fred, \
         patch("jobs.nightly.security_trend") as mock_trend:
        mock_price.incremental_update.return_value = {"updated": 0, "skipped": 0, "failed": []}
        mock_fin.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_est.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_news.refresh.return_value = {"inserted": 0, "skipped": 0, "failed": []}
        mock_ca.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_fred.fetch_latest.return_value = {"^IRX": 1, "^TNX": 1}
        mock_trend.compute_batch.side_effect = Exception("boom")

        nightly.run(as_of_date="2026-08-26")

    row = connection.fetchone(
        "SELECT status FROM job_log WHERE job_name='nightly' ORDER BY id DESC LIMIT 1",
        db_path=tmp_db,
    )
    assert row["status"] == "partial"
```

Also update every pre-existing test in this file that calls `nightly.run(...)` (`test_run_widens_price_update_to_full_universe`, `test_run_calls_news_ingestion_refresh_with_sp500_and_sector_macro_index_tickers`, `test_run_marks_partial_when_news_ingestion_fails`, `test_run_calls_corporate_actions_refresh_with_budget`, `test_run_marks_partial_when_corporate_actions_ingestion_fails`, `test_run_calls_fred_ingestion_fetch_latest`, `test_run_marks_partial_when_fred_ingestion_fails`) to add `patch("jobs.nightly.security_trend") as mock_trend:` to their `with` block (alongside the existing patches) and `mock_trend.compute_batch.return_value = {"computed": 0, "skipped": 0, "failed": []}` alongside their other mock setup — once `security_trend` becomes a real top-level import in `jobs/nightly.py`, any test that doesn't mock it will make a real (slow, DB-dependent-on-real-price-history) call.

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/unit/test_nightly.py -v`
Expected: The two new tests FAIL with `AttributeError` or similar (`jobs.nightly` has no attribute `security_trend` yet — it's still a lazy in-function import). The pre-existing tests you just modified should currently PASS (adding an unused patch doesn't break them) — if any fail, investigate before proceeding.

- [ ] **Step 3: Update the implementation**

In `jobs/nightly.py`, add `security_trend` to the top-level imports (the module-level import line, not inside `run()`):

```python
from signals import security_trend
```
placed on its own line directly after the existing `from data import ...` line (this module lives in a different top-level package than the `data` ingestion modules, so it gets its own `from` line rather than being folded into that one).

Replace the step 7 block:

```python
        # 7. Security trend signals
        logger.info("Computing daily security trend signals...")
        try:
            from signals import security_trend
            trend_result = security_trend.compute_batch(equity_tickers + etf_tickers, today)
            rows_processed += trend_result.get("computed", 0)
            logger.info("Security trend: %s", trend_result)
        except ImportError:
            logger.info("security_trend not yet available — skipping.")
```

with:

```python
        # 7. Security trend signals — MA structure, RSI, MACD, RS vs sector
        #    (signals/security_trend.py; pure computation over existing
        #    prices, no external API calls, so no budget cap needed)
        try:
            trend_result = security_trend.compute_batch(equity_tickers + etf_tickers, today)
            rows_processed += trend_result["computed"]
            logger.info("Security trend: %s", trend_result)
            if trend_result["failed"]:
                job_status = "partial"
        except Exception as exc:
            job_status = "partial"
            logger.exception("security_trend.compute_batch failed: %s", exc)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/unit/test_nightly.py tests/unit/test_security_trend.py -v`
Expected: PASS — all tests green, including the full pre-existing `test_nightly.py` suite (confirming the added mocks didn't break anything) and the two new tests.

Then run the full project test suite to confirm nothing elsewhere regressed:

Run: `pytest -q`
Expected: PASS, 0 failures.

- [ ] **Step 5: Commit**

```bash
git add jobs/nightly.py tests/unit/test_nightly.py
git commit -m "feat: wire security_trend.compute_batch() into the nightly job"
```
