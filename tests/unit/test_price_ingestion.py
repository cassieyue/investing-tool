"""
Unit tests for data/price_ingestion.py.
All yfinance/FMP network calls are mocked and time.sleep is patched out —
no network access, no real waiting.
"""
from datetime import date, timedelta
from unittest.mock import patch

import pandas as pd
import pytest

import config
from db import connection


@pytest.fixture
def tmp_db(tmp_path):
    db_path = tmp_path / "test_research.db"
    connection.init_schema(db_path=str(db_path))
    # FMP is inert in this pipeline (ADR-12) — pin it off so tests don't
    # depend on whether a key happens to be in the developer's environment.
    with patch.object(config, "DB_PATH", str(db_path)), \
         patch.object(config, "FMP_API_KEY", ""):
        yield str(db_path)


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

_FIELDS = ["Open", "High", "Low", "Close", "Adj Close", "Volume"]


def _fake_yf_df(tickers: list[str], dates: list[str]) -> pd.DataFrame:
    """A multi-ticker yfinance-shaped frame: MultiIndex (field, ticker) columns."""
    cols = pd.MultiIndex.from_product([_FIELDS, tickers])
    idx = pd.to_datetime(dates)
    data = [[100.0] * len(cols) for _ in dates]
    return pd.DataFrame(data, index=idx, columns=cols)


def _fake_yf_df_with_bad_ticker(good: list[str], bad: str, dates: list[str]) -> pd.DataFrame:
    """
    Same shape as _fake_yf_df, but every 'Adj Close' value for `bad` is 0.0 —
    which _to_price_tuple() rejects (adj_close <= 0). 0.0 is not NaN, so the
    dropna(subset=['Adj Close']) in _reshape_yfinance does not filter it out.
    """
    tickers = good + [bad]
    df = _fake_yf_df(tickers, dates)
    df[("Adj Close", bad)] = 0.0
    return df


def _download_side_effect(**kwargs):
    """Return a well-shaped frame covering exactly the tickers that were asked for."""
    tickers = kwargs["tickers"].split()
    return _fake_yf_df(tickers, ["2026-08-18", "2026-08-19"])


def _seed_security(tmp_db, ticker, security_type="equity"):
    connection.execute(
        """INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at)
           VALUES (?, ?, ?, 1, '2026-01-01', '2026-01-01')""",
        (ticker, ticker, security_type), db_path=tmp_db,
    )


def _seed_price(tmp_db, ticker, price_date):
    connection.execute(
        "INSERT INTO prices (ticker, date, open, high, low, close, adj_close, volume) "
        "VALUES (?, ?, 10, 10, 10, 10, 10, 100)",
        (ticker, price_date), db_path=tmp_db,
    )


def _seed_tag(tmp_db, ticker, tag):
    connection.execute(
        "INSERT INTO security_universe_tags (ticker, tag, added_date) VALUES (?, ?, '2026-01-01')",
        (ticker, tag), db_path=tmp_db,
    )


# ─────────────────────────────────────────────────────────────────────────────
# bulk_load — batching + retry
# ─────────────────────────────────────────────────────────────────────────────

def test_bulk_load_batches_one_download_call_per_batch(tmp_db):
    """150 tickers at _BATCH_SIZE=100 must be 2 yf.download calls, not 150."""
    import data.price_ingestion as mod

    tickers = [f"T{i:04d}" for i in range(150)]
    for t in tickers:
        _seed_security(tmp_db, t)

    with patch.object(mod, "yf") as mock_yf, patch.object(mod, "time") as mock_time:
        mock_yf.download.side_effect = _download_side_effect
        result = mod.bulk_load(tickers, years=1)

    assert mock_yf.download.call_count == 2
    assert result["failed"] == []
    assert result["loaded"] == 150 * 2  # 2 dates per ticker
    # one inter-batch pause between the 2 batches, no retry backoff
    assert mock_time.sleep.call_count == 1


def test_bulk_load_retries_once_and_succeeds_on_second_attempt(tmp_db):
    import data.price_ingestion as mod

    _seed_security(tmp_db, "AAPL")
    good_df = _fake_yf_df(["AAPL"], ["2026-08-18", "2026-08-19"])

    with patch.object(mod, "yf") as mock_yf, \
         patch.object(mod, "time") as mock_time, \
         patch.object(mod, "fetch_fmp_prices") as mock_fmp:
        mock_yf.download.side_effect = [Exception("rate limited"), good_df]
        result = mod.bulk_load(["AAPL"], years=1)

    assert mock_yf.download.call_count == 2
    assert result["loaded"] == 2
    assert result["failed"] == []
    mock_fmp.assert_not_called()  # never fell through to the FMP path
    # exactly one sleep: the retry backoff (single batch → no inter-batch pause)
    mock_time.sleep.assert_called_once_with(mod._BATCH_RETRY_SLEEP_SECS)

    rows = connection.fetchall("SELECT * FROM prices WHERE ticker='AAPL'", db_path=tmp_db)
    assert len(rows) == 2


def test_bulk_load_falls_back_to_fmp_when_both_attempts_fail(tmp_db):
    import data.price_ingestion as mod

    for t in ("AAPL", "MSFT"):
        _seed_security(tmp_db, t)

    with patch.object(mod, "yf") as mock_yf, patch.object(mod, "time"):
        mock_yf.download.side_effect = Exception("rate limited")
        result = mod.bulk_load(["AAPL", "MSFT"], years=1)

    assert mock_yf.download.call_count == 2  # 1 batch × 2 attempts
    # No FMP key configured, so every ticker lands in failed (pre-fix behavior preserved)
    assert sorted(result["failed"]) == ["AAPL", "MSFT"]
    assert result["loaded"] == 0


# ─────────────────────────────────────────────────────────────────────────────
# incremental_update — batching
# ─────────────────────────────────────────────────────────────────────────────

def test_incremental_update_batches_all_tickers_into_one_call(tmp_db):
    import data.price_ingestion as mod

    for t in ("AAPL", "MSFT", "NVDA"):
        _seed_security(tmp_db, t)
    _seed_price(tmp_db, "AAPL", "2026-08-14")
    _seed_price(tmp_db, "MSFT", "2026-08-17")
    _seed_price(tmp_db, "NVDA", "2026-08-12")

    with patch.object(mod, "yf") as mock_yf, patch.object(mod, "time"):
        mock_yf.download.side_effect = _download_side_effect
        result = mod.incremental_update(["AAPL", "MSFT", "NVDA"], as_of_date="2026-08-19")

    assert mock_yf.download.call_count == 1
    tickers_arg = mock_yf.download.call_args.kwargs["tickers"]
    assert tickers_arg.split() == ["AAPL", "MSFT", "NVDA"]
    assert result["failed"] == []
    assert result["updated"] == 6  # 3 tickers × 2 dates


def test_incremental_update_uses_earliest_start_across_the_batch(tmp_db):
    """The batch start must be the widest lookback any ticker in it needs."""
    import data.price_ingestion as mod

    for t in ("RECENT", "FRESH_TICKER"):
        _seed_security(tmp_db, t)
    _seed_price(tmp_db, "RECENT", "2026-08-17")  # start = 2026-08-18
    # FRESH_TICKER has no price history at all → start = today - 365d

    expected_start = (date.today() - timedelta(days=365)).isoformat()
    assert expected_start < "2026-08-18"

    with patch.object(mod, "yf") as mock_yf, patch.object(mod, "time"):
        mock_yf.download.side_effect = _download_side_effect
        mod.incremental_update(["RECENT", "FRESH_TICKER"], as_of_date="2026-08-19")

    assert mock_yf.download.call_args.kwargs["start"] == expected_start
    assert mock_yf.download.call_args.kwargs["end"] == "2026-08-20"


def test_incremental_update_skips_up_to_date_ticker_and_omits_it_from_the_batch(tmp_db):
    import data.price_ingestion as mod

    for t in ("UPTODATE", "STALE"):
        _seed_security(tmp_db, t)
    _seed_price(tmp_db, "UPTODATE", "2026-08-19")  # == as_of_date
    _seed_price(tmp_db, "STALE", "2026-08-10")

    with patch.object(mod, "yf") as mock_yf, patch.object(mod, "time"):
        mock_yf.download.side_effect = _download_side_effect
        result = mod.incremental_update(["UPTODATE", "STALE"], as_of_date="2026-08-19")

    assert result["skipped"] == 1
    tickers_arg = mock_yf.download.call_args.kwargs["tickers"]
    assert tickers_arg.split() == ["STALE"]


# ─────────────────────────────────────────────────────────────────────────────
# per-batch error isolation (regression: a bad row must not abort the run)
# ─────────────────────────────────────────────────────────────────────────────

def test_bulk_load_survives_a_bad_row_ticker_in_a_batch(tmp_db):
    """
    A ticker whose rows are all adj_close <= 0 used to make _reshape_yfinance
    append None into `rows`, so connection.executemany() raised
    sqlite3.ProgrammingError and aborted the whole bulk_load call.
    """
    import data.price_ingestion as mod

    tickers = ["GOODA", "GOODB", "BADT"]
    for t in tickers:
        _seed_security(tmp_db, t)

    dates = ["2026-08-18", "2026-08-19"]
    df = _fake_yf_df_with_bad_ticker(["GOODA", "GOODB"], "BADT", dates)

    with patch.object(mod, "yf") as mock_yf, patch.object(mod, "time"):
        mock_yf.download.return_value = df
        result = mod.bulk_load(tickers, years=1)  # must not raise

    # Only the good tickers' rows are written; the bad rows are dropped, not fatal
    assert result["loaded"] == 4  # 2 good tickers × 2 dates
    rows = connection.fetchall(
        "SELECT ticker, COUNT(*) AS n FROM prices GROUP BY ticker ORDER BY ticker",
        db_path=tmp_db,
    )
    counts = {r["ticker"]: r["n"] for r in rows}
    assert counts == {"GOODA": 2, "GOODB": 2}


def test_bulk_load_continues_remaining_batches_after_a_bad_row_batch(tmp_db):
    """The abort used to lose every batch after the offending one."""
    import data.price_ingestion as mod

    first_batch = [f"B1_{i:03d}" for i in range(99)] + ["BADT"]
    second_batch = ["LATER"]
    for t in first_batch + second_batch:
        _seed_security(tmp_db, t)

    dates = ["2026-08-18", "2026-08-19"]

    def side_effect(**kwargs):
        batch = kwargs["tickers"].split()
        if "BADT" in batch:
            return _fake_yf_df_with_bad_ticker(
                [t for t in batch if t != "BADT"], "BADT", dates
            )
        return _fake_yf_df(batch, dates)

    with patch.object(mod, "yf") as mock_yf, patch.object(mod, "time"):
        mock_yf.download.side_effect = side_effect
        result = mod.bulk_load(first_batch + second_batch, years=1)

    assert mock_yf.download.call_count == 2
    # 99 good in batch 1 + 1 in batch 2, × 2 dates
    assert result["loaded"] == 200
    later = connection.fetchall(
        "SELECT * FROM prices WHERE ticker='LATER'", db_path=tmp_db
    )
    assert len(later) == 2  # the batch after the bad one still landed


def test_incremental_update_survives_a_bad_row_ticker_in_a_batch(tmp_db):
    """Same regression via the nightly path — one bad row killed the whole job."""
    import data.price_ingestion as mod

    tickers = ["GOODA", "GOODB", "BADT"]
    for t in tickers:
        _seed_security(tmp_db, t)
        _seed_price(tmp_db, t, "2026-08-17")

    dates = ["2026-08-18", "2026-08-19"]
    df = _fake_yf_df_with_bad_ticker(["GOODA", "GOODB"], "BADT", dates)

    with patch.object(mod, "yf") as mock_yf, patch.object(mod, "time"):
        mock_yf.download.return_value = df
        result = mod.incremental_update(tickers, as_of_date="2026-08-19")  # must not raise

    assert result["updated"] == 4  # 2 good tickers × 2 dates
    bad_rows = connection.fetchall(
        "SELECT date FROM prices WHERE ticker='BADT' ORDER BY date", db_path=tmp_db
    )
    assert [r["date"] for r in bad_rows] == ["2026-08-17"]  # only the pre-seeded row


def test_bulk_load_falls_back_to_fmp_when_reshape_raises(tmp_db):
    """
    Defense in depth: any unexpected failure while reshaping/writing a batch
    must route the batch to the FMP per-ticker path, not propagate.
    """
    import data.price_ingestion as mod

    for t in ("AAPL", "MSFT"):
        _seed_security(tmp_db, t)

    fmp_rows = [("AAPL", "2026-08-19", 1.0, 1.0, 1.0, 1.0, 1.0, 100)]

    with patch.object(mod, "yf") as mock_yf, patch.object(mod, "time"), \
         patch.object(mod, "_reshape_yfinance", side_effect=RuntimeError("boom")), \
         patch.object(mod, "_load_fmp_fallback", return_value=fmp_rows) as mock_fmp:
        mock_yf.download.side_effect = _download_side_effect
        result = mod.bulk_load(["AAPL", "MSFT"], years=1)  # must not raise

    assert [c.args[0] for c in mock_fmp.call_args_list] == ["AAPL", "MSFT"]
    assert result["failed"] == []


def test_incremental_update_fmp_fallback_uses_each_tickers_own_start(tmp_db):
    """The FMP fallback must not widen every ticker to the batch-wide start."""
    import data.price_ingestion as mod

    for t in ("RECENT", "OLD"):
        _seed_security(tmp_db, t)
    _seed_price(tmp_db, "RECENT", "2026-08-17")  # own start = 2026-08-18
    _seed_price(tmp_db, "OLD", "2026-01-05")     # own start = 2026-01-06

    with patch.object(mod, "yf") as mock_yf, patch.object(mod, "time"), \
         patch.object(mod, "_load_fmp_fallback", return_value=[]) as mock_fmp:
        mock_yf.download.return_value = pd.DataFrame()  # empty → whole batch to FMP
        mod.incremental_update(["RECENT", "OLD"], as_of_date="2026-08-19")

    starts = {c.args[0]: c.args[1] for c in mock_fmp.call_args_list}
    assert starts == {"RECENT": "2026-08-18", "OLD": "2026-01-06"}


def test_incremental_update_passes_threads_false(tmp_db):
    """Rate-limit conservatism: match bulk_load's threads=False."""
    import data.price_ingestion as mod

    _seed_security(tmp_db, "AAPL")
    _seed_price(tmp_db, "AAPL", "2026-08-17")

    with patch.object(mod, "yf") as mock_yf, patch.object(mod, "time"):
        mock_yf.download.side_effect = _download_side_effect
        mod.incremental_update(["AAPL"], as_of_date="2026-08-19")

    assert mock_yf.download.call_args.kwargs["threads"] is False


# ─────────────────────────────────────────────────────────────────────────────
# gap_detection — priority-universe scoping
# ─────────────────────────────────────────────────────────────────────────────

def test_gap_detection_only_alerts_on_priority_universes(tmp_db):
    """
    A stale long-tail (all_us_equity-only) ticker must not raise a data_gap
    alert — otherwise the post-backfill universe floods the alerts table.
    """
    import data.price_ingestion as mod

    _seed_security(tmp_db, "SP500T")
    _seed_tag(tmp_db, "SP500T", "sp500")
    _seed_price(tmp_db, "SP500T", "2026-07-01")

    _seed_security(tmp_db, "LONGTAIL")
    _seed_tag(tmp_db, "LONGTAIL", "all_us_equity")
    _seed_price(tmp_db, "LONGTAIL", "2026-07-01")

    flagged = mod.gap_detection("2026-08-19")

    assert flagged == ["SP500T"]
    alert_tickers = [
        r["ticker"] for r in connection.fetchall(
            "SELECT ticker FROM alerts WHERE alert_type='data_gap'", db_path=tmp_db
        )
    ]
    assert alert_tickers == ["SP500T"]
