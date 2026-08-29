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


def _stamp_attempt(tmp_db, ticker, column, when):
    connection.execute(
        f"UPDATE securities SET {column}=? WHERE ticker=?",
        (when, ticker), db_path=tmp_db,
    )


def test_financials_ordered_tickers_puts_never_fetched_first(tmp_db):
    import jobs.nightly as nightly

    _seed_equity(tmp_db, "OLD")   # attempted long ago
    _seed_equity(tmp_db, "NEW")   # never attempted
    _seed_equity(tmp_db, "RECENT")  # attempted recently
    _stamp_attempt(tmp_db, "OLD", "fundamentals_attempted_at", "2025-01-01")
    _stamp_attempt(tmp_db, "RECENT", "fundamentals_attempted_at", "2026-06-01")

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
    _stamp_attempt(tmp_db, "OLD", "estimates_attempted_at", "2026-01-01")

    result = nightly._estimates_ordered_tickers()

    assert result == ["NEW", "OLD"]


def test_run_calls_fundamentals_and_estimates_every_night_not_just_monday(tmp_db):
    """
    A Tuesday (2026-08-18 is a Tuesday) must still trigger the fundamentals/
    estimates rotation — this replaces the old is_monday-gated behavior.
    """
    import jobs.nightly as nightly

    _seed_equity(tmp_db, "AAPL")

    with patch("jobs.nightly.price_ingestion") as mock_price, \
         patch("jobs.nightly.financial_ingestion") as mock_fin, \
         patch("jobs.nightly.estimates_ingestion") as mock_est, \
         patch("jobs.nightly.corporate_actions_ingestion") as mock_ca, \
         patch("jobs.nightly.fred_ingestion") as mock_fred, \
         patch("jobs.nightly.security_trend") as mock_trend:
        mock_price.incremental_update.return_value = {"updated": 0, "skipped": 0, "failed": []}
        mock_fin.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_est.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_ca.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_fred.fetch_latest.return_value = {}
        mock_trend.compute_batch.return_value = {"computed": 0, "skipped": 0, "failed": []}

        nightly.run(as_of_date="2026-08-18")

    mock_fin.refresh.assert_called_once()
    mock_est.refresh.assert_called_once()
    fin_call_kwargs = mock_fin.refresh.call_args.kwargs
    assert fin_call_kwargs["max_tickers"] == nightly._FUNDAMENTALS_BUDGET


def test_run_widens_price_update_to_full_universe(tmp_db):
    """
    incremental_update() must be called with tickers from all_us_equity/
    all_us_etf/mutual_fund/global_index too, not just sp500/etf/macro/index.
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
    connection.execute(
        """INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at)
           VALUES ('^GSPC', 'S&P 500', 'etf', 1, '2026-01-01', '2026-01-01')""",
        db_path=tmp_db,
    )
    connection.execute(
        "INSERT INTO security_universe_tags (ticker, tag, added_date) VALUES ('^GSPC', 'global_index', '2026-01-01')",
        db_path=tmp_db,
    )

    with patch("jobs.nightly.price_ingestion") as mock_price, \
         patch("jobs.nightly.financial_ingestion") as mock_fin, \
         patch("jobs.nightly.estimates_ingestion") as mock_est, \
         patch("jobs.nightly.corporate_actions_ingestion") as mock_ca, \
         patch("jobs.nightly.fred_ingestion") as mock_fred, \
         patch("jobs.nightly.security_trend") as mock_trend:
        mock_price.incremental_update.return_value = {"updated": 0, "skipped": 0, "failed": []}
        mock_fin.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_est.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_ca.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_fred.fetch_latest.return_value = {}
        mock_trend.compute_batch.return_value = {"computed": 0, "skipped": 0, "failed": []}

        nightly.run(as_of_date="2026-08-18")

    called_tickers = mock_price.incremental_update.call_args.args[0]
    assert "SP500_TICKER" in called_tickers
    assert "LONGTAIL" in called_tickers
    assert "^GSPC" in called_tickers


def test_run_calls_news_ingestion_refresh_with_sp500_and_sector_macro_index_tickers(tmp_db):
    """
    News ingestion must run every night, covering sp500 (company-specific
    news) plus curated sector/macro/index/global-index tickers (sector and
    market-wide news) — the same refresh() call, just a wider ticker list.
    """
    import jobs.nightly as nightly

    _seed_equity(tmp_db, "AAPL")
    connection.execute(
        "INSERT INTO security_universe_tags (ticker, tag, added_date) VALUES ('AAPL', 'sp500', '2026-01-01')",
        db_path=tmp_db,
    )
    connection.execute(
        """INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at)
           VALUES ('XLK', 'Technology ETF', 'etf', 1, '2026-01-01', '2026-01-01')""",
        db_path=tmp_db,
    )
    connection.execute(
        "INSERT INTO security_universe_tags (ticker, tag, added_date) VALUES ('XLK', 'etf', '2026-01-01')",
        db_path=tmp_db,
    )
    connection.execute(
        """INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at)
           VALUES ('^GSPC', 'S&P 500', 'etf', 1, '2026-01-01', '2026-01-01')""",
        db_path=tmp_db,
    )
    connection.execute(
        "INSERT INTO security_universe_tags (ticker, tag, added_date) VALUES ('^GSPC', 'global_index', '2026-01-01')",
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
        mock_fred.fetch_latest.return_value = {}
        mock_trend.compute_batch.return_value = {"computed": 0, "skipped": 0, "failed": []}

        nightly.run(as_of_date="2026-08-25")

    mock_news.refresh.assert_called_once()
    called_tickers = mock_news.refresh.call_args.args[0]
    assert "AAPL" in called_tickers
    assert "XLK" in called_tickers
    assert "^GSPC" in called_tickers


def test_run_marks_partial_when_news_ingestion_fails(tmp_db):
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
        mock_news.refresh.side_effect = Exception("yfinance down")
        mock_ca.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_fred.fetch_latest.return_value = {}
        mock_trend.compute_batch.return_value = {"computed": 0, "skipped": 0, "failed": []}

        nightly.run(as_of_date="2026-08-25")

    row = connection.fetchone(
        "SELECT status FROM job_log WHERE job_name='nightly' ORDER BY id DESC LIMIT 1",
        db_path=tmp_db,
    )
    assert row["status"] == "partial"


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


def test_corporate_actions_ordered_tickers_excludes_index_and_macro_tickers(tmp_db):
    """
    Index benchmarks and macro instruments (e.g. ^GSPC, ^VIX) are stored with
    security_type='etf' but can never split or pay a dividend — they must not
    burn a ticker-slot in the corporate-actions rotation.
    """
    import jobs.nightly as nightly

    _seed_equity(tmp_db, "ACTIVE")
    connection.execute(
        """INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at)
           VALUES ('^GSPC', 'S&P 500', 'etf', 1, '2026-01-01', '2026-01-01')""",
        db_path=tmp_db,
    )

    result = nightly._corporate_actions_ordered_tickers()

    assert "ACTIVE" in result
    assert "^GSPC" not in result


def test_run_calls_corporate_actions_refresh_with_budget(tmp_db):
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
        mock_fred.fetch_latest.return_value = {}
        mock_trend.compute_batch.return_value = {"computed": 0, "skipped": 0, "failed": []}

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
         patch("jobs.nightly.corporate_actions_ingestion") as mock_ca, \
         patch("jobs.nightly.fred_ingestion") as mock_fred, \
         patch("jobs.nightly.security_trend") as mock_trend:
        mock_price.incremental_update.return_value = {"updated": 0, "skipped": 0, "failed": []}
        mock_fin.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_est.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_news.refresh.return_value = {"inserted": 0, "skipped": 0, "failed": []}
        mock_ca.refresh.side_effect = Exception("yfinance down")
        mock_fred.fetch_latest.return_value = {}
        mock_trend.compute_batch.return_value = {"computed": 0, "skipped": 0, "failed": []}

        nightly.run(as_of_date="2026-08-25")

    row = connection.fetchone(
        "SELECT status FROM job_log WHERE job_name='nightly' ORDER BY id DESC LIMIT 1",
        db_path=tmp_db,
    )
    assert row["status"] == "partial"


def test_run_calls_fred_ingestion_fetch_latest(tmp_db):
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
        mock_trend.compute_batch.return_value = {"computed": 0, "skipped": 0, "failed": []}

        nightly.run(as_of_date="2026-08-26")

    mock_fred.fetch_latest.assert_called_once()


def test_run_marks_partial_when_fred_ingestion_fails(tmp_db):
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
        mock_fred.fetch_latest.side_effect = Exception("yfinance down")
        mock_trend.compute_batch.return_value = {"computed": 0, "skipped": 0, "failed": []}

        nightly.run(as_of_date="2026-08-26")

    row = connection.fetchone(
        "SELECT status FROM job_log WHERE job_name='nightly' ORDER BY id DESC LIMIT 1",
        db_path=tmp_db,
    )
    assert row["status"] == "partial"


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
