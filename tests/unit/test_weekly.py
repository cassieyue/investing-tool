# tests/unit/test_weekly.py
"""
Unit tests for jobs/weekly.py. All five steps (sector_rotation,
macro_regime, screener, options_ingestion, snapshot) are mocked — this
file tests weekly.py's own orchestration (call order/args, job_status
accumulation, job_log write), not the underlying signal/screener/
ingestion/snapshot logic, which has its own test suites.

jobs.weekly.date is also patched in every test so options_ingestion's
today-vs-as_of_date skip check (it has no historical-chain capability) is
driven by a controlled "wall clock" value, not whatever day the test suite
actually runs on.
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


AS_OF = "2026-08-31"


def _mocked_run(as_of_date=AS_OF, sector_side_effect=None, macro_side_effect=None,
                 screener_side_effect=None, options_side_effect=None, options_failed=None,
                 options_tickers_processed=1, snapshot_side_effect=None, wall_clock_date=None):
    """Runs jobs.weekly.run(as_of_date) with all five dependencies mocked, plus
    jobs.weekly.date.today() pinned to wall_clock_date (default: as_of_date,
    i.e. "this is a live, non-backfill run" — the common case). Returns the
    five dependency mocks for call-assertion."""
    import jobs.weekly as weekly

    with patch("jobs.weekly.sector_rotation") as mock_sector, \
         patch("jobs.weekly.macro_regime") as mock_macro, \
         patch("jobs.weekly.screener") as mock_screener, \
         patch("jobs.weekly.options_ingestion") as mock_options, \
         patch("jobs.weekly.snapshot") as mock_snapshot, \
         patch("jobs.weekly.date") as mock_date:
        mock_date.today.return_value.isoformat.return_value = wall_clock_date or as_of_date

        if sector_side_effect:
            mock_sector.compute.side_effect = sector_side_effect
        else:
            mock_sector.compute.return_value = [{"sector": "Technology", "rank": 1}]

        if macro_side_effect:
            mock_macro.compute.side_effect = macro_side_effect
        else:
            mock_macro.compute.return_value = {"regime_score": 4, "factors_used": 5, "regime": "Risk-On"}

        if screener_side_effect:
            mock_screener.run.side_effect = screener_side_effect
        else:
            mock_screener.run.return_value = [{"ticker": "AAA", "rank": 1}]

        if options_side_effect:
            mock_options.refresh.side_effect = options_side_effect
        else:
            mock_options.refresh.return_value = {
                "tickers_processed": options_tickers_processed, "contracts_loaded": 5,
                "failed": options_failed or [],
            }

        if snapshot_side_effect:
            mock_snapshot.build_snapshot_data.side_effect = snapshot_side_effect
        else:
            mock_snapshot.build_snapshot_data.return_value = {"date": as_of_date}
            mock_snapshot.render.return_value = f"/fake/reports/output/{as_of_date}-snapshot.md"

        weekly.run(as_of_date=as_of_date)

    return mock_sector, mock_macro, mock_screener, mock_options, mock_snapshot


def test_run_calls_all_five_steps_with_as_of_date(tmp_db):
    mock_sector, mock_macro, mock_screener, mock_options, mock_snapshot = _mocked_run()

    mock_sector.compute.assert_called_once_with(AS_OF)
    mock_macro.compute.assert_called_once_with(AS_OF)
    mock_screener.run.assert_called_once_with("growth_momentum", AS_OF)
    mock_options.refresh.assert_called_once_with(universe="sp500", max_days_out=30)
    mock_snapshot.build_snapshot_data.assert_called_once_with(AS_OF)
    mock_snapshot.render.assert_called_once_with(mock_snapshot.build_snapshot_data.return_value)


def test_run_logs_success_and_sums_rows_processed(tmp_db):
    _mocked_run()

    row = connection.fetchone(
        "SELECT status, rows_processed, error_message FROM job_log WHERE job_name='weekly' ORDER BY id DESC LIMIT 1",
        db_path=tmp_db,
    )
    assert row["status"] == "success"
    # 1 sector row + 1 macro row + 1 shortlisted ticker + 1 options ticker
    # processed + 1 snapshot written (flat 1, same convention as macro)
    assert row["rows_processed"] == 5
    assert row["error_message"] is None


def test_run_marks_partial_when_sector_rotation_fails(tmp_db):
    _mocked_run(sector_side_effect=Exception("boom"))

    row = connection.fetchone(
        "SELECT status, rows_processed, error_message FROM job_log WHERE job_name='weekly' ORDER BY id DESC LIMIT 1",
        db_path=tmp_db,
    )
    assert row["status"] == "partial"
    # macro (1) + screener (1) + options (1) + snapshot (1) still counted; sector contributed 0
    assert row["rows_processed"] == 4
    assert "sector_rotation" in row["error_message"]


def test_run_marks_partial_when_sector_rotation_returns_empty(tmp_db):
    """An empty (not exception) result from sector_rotation.compute() means
    sector_ranks didn't actually get refreshed — must not read as success."""
    import jobs.weekly as weekly

    with patch("jobs.weekly.sector_rotation") as mock_sector, \
         patch("jobs.weekly.macro_regime") as mock_macro, \
         patch("jobs.weekly.screener") as mock_screener, \
         patch("jobs.weekly.options_ingestion") as mock_options, \
         patch("jobs.weekly.snapshot") as mock_snapshot, \
         patch("jobs.weekly.date") as mock_date:
        mock_date.today.return_value.isoformat.return_value = AS_OF
        mock_sector.compute.return_value = []
        mock_macro.compute.return_value = {"regime_score": 4, "factors_used": 5, "regime": "Risk-On"}
        mock_screener.run.return_value = [{"ticker": "AAA", "rank": 1}]
        mock_options.refresh.return_value = {"tickers_processed": 1, "contracts_loaded": 5, "failed": []}
        mock_snapshot.build_snapshot_data.return_value = {"date": AS_OF}
        mock_snapshot.render.return_value = f"/fake/reports/output/{AS_OF}-snapshot.md"

        weekly.run(as_of_date=AS_OF)

    row = connection.fetchone(
        "SELECT status, rows_processed, error_message FROM job_log WHERE job_name='weekly' ORDER BY id DESC LIMIT 1",
        db_path=tmp_db,
    )
    assert row["status"] == "partial"
    assert row["rows_processed"] == 4
    assert "sector_rotation" in row["error_message"]


def test_run_continues_to_macro_and_screener_when_sector_rotation_fails(tmp_db):
    mock_sector, mock_macro, mock_screener, mock_options, mock_snapshot = _mocked_run(
        sector_side_effect=Exception("boom")
    )

    mock_macro.compute.assert_called_once_with(AS_OF)
    mock_screener.run.assert_called_once_with("growth_momentum", AS_OF)
    mock_options.refresh.assert_called_once_with(universe="sp500", max_days_out=30)
    mock_snapshot.render.assert_called_once()


def test_run_marks_partial_when_macro_regime_fails(tmp_db):
    _mocked_run(macro_side_effect=Exception("boom"))

    row = connection.fetchone(
        "SELECT status, rows_processed, error_message FROM job_log WHERE job_name='weekly' ORDER BY id DESC LIMIT 1",
        db_path=tmp_db,
    )
    assert row["status"] == "partial"
    # sector (1) + screener (1) + options (1) + snapshot (1) still counted; macro contributed 0
    assert row["rows_processed"] == 4
    assert "macro_regime" in row["error_message"]


def test_run_continues_to_screener_when_macro_regime_fails(tmp_db):
    mock_sector, mock_macro, mock_screener, mock_options, mock_snapshot = _mocked_run(
        macro_side_effect=Exception("boom")
    )

    mock_screener.run.assert_called_once_with("growth_momentum", AS_OF)
    mock_options.refresh.assert_called_once_with(universe="sp500", max_days_out=30)


def test_run_marks_partial_when_screener_fails(tmp_db):
    _mocked_run(screener_side_effect=Exception("boom"))

    row = connection.fetchone(
        "SELECT status, rows_processed, error_message FROM job_log WHERE job_name='weekly' ORDER BY id DESC LIMIT 1",
        db_path=tmp_db,
    )
    assert row["status"] == "partial"
    # sector (1) + macro (1) + options (1) + snapshot (1) still counted; screener contributed 0
    assert row["rows_processed"] == 4
    assert "screener" in row["error_message"]


def test_run_continues_to_options_when_screener_fails(tmp_db):
    mock_sector, mock_macro, mock_screener, mock_options, mock_snapshot = _mocked_run(
        screener_side_effect=Exception("boom")
    )

    mock_options.refresh.assert_called_once_with(universe="sp500", max_days_out=30)


def test_run_marks_partial_when_options_ingestion_fails(tmp_db):
    _mocked_run(options_side_effect=Exception("boom"))

    row = connection.fetchone(
        "SELECT status, rows_processed, error_message FROM job_log WHERE job_name='weekly' ORDER BY id DESC LIMIT 1",
        db_path=tmp_db,
    )
    assert row["status"] == "partial"
    # sector (1) + macro (1) + screener (1) + snapshot (1) still counted; options contributed 0
    assert row["rows_processed"] == 4
    assert "options_ingestion" in row["error_message"]


def test_run_marks_partial_when_some_options_tickers_fail(tmp_db):
    """A non-empty failed[] list from options_ingestion.refresh() is not an
    exception, but some tickers didn't actually get refreshed — must not
    read as silent success. Also verifies the exact failed-ticker count
    appears in error_message, not just the substring "options_ingestion"."""
    _mocked_run(options_failed=["AAPL", "MSFT"])

    row = connection.fetchone(
        "SELECT status, rows_processed, error_message FROM job_log WHERE job_name='weekly' ORDER BY id DESC LIMIT 1",
        db_path=tmp_db,
    )
    assert row["status"] == "partial"
    assert row["rows_processed"] == 5
    assert "options_ingestion: 2 tickers failed" in row["error_message"]


def test_run_marks_partial_when_options_ingestion_processes_zero_tickers(tmp_db):
    """tickers_processed == 0 with no exception and no failed[] entries (e.g.
    an empty universe) must not read as silent success either."""
    _mocked_run(options_tickers_processed=0)

    row = connection.fetchone(
        "SELECT status, rows_processed, error_message FROM job_log WHERE job_name='weekly' ORDER BY id DESC LIMIT 1",
        db_path=tmp_db,
    )
    assert row["status"] == "partial"
    assert row["rows_processed"] == 4
    assert "options_ingestion" in row["error_message"]


def test_run_marks_partial_when_snapshot_fails(tmp_db):
    _mocked_run(snapshot_side_effect=Exception("boom"))

    row = connection.fetchone(
        "SELECT status, rows_processed, error_message FROM job_log WHERE job_name='weekly' ORDER BY id DESC LIMIT 1",
        db_path=tmp_db,
    )
    assert row["status"] == "partial"
    # sector (1) + macro (1) + screener (1) + options (1) still counted; snapshot contributed 0
    assert row["rows_processed"] == 4
    assert "snapshot" in row["error_message"]


def test_run_writes_job_log_when_all_five_steps_fail(tmp_db):
    _mocked_run(
        sector_side_effect=Exception("a"),
        macro_side_effect=Exception("b"),
        screener_side_effect=Exception("c"),
        options_side_effect=Exception("d"),
        snapshot_side_effect=Exception("e"),
    )

    row = connection.fetchone(
        "SELECT status, rows_processed, error_message FROM job_log WHERE job_name='weekly' ORDER BY id DESC LIMIT 1",
        db_path=tmp_db,
    )
    assert row["status"] == "partial"
    assert row["rows_processed"] == 0
    assert "sector_rotation" in row["error_message"]
    assert "macro_regime" in row["error_message"]
    assert "screener" in row["error_message"]
    assert "options_ingestion" in row["error_message"]
    assert "snapshot" in row["error_message"]


def test_run_uses_todays_date_when_as_of_date_omitted(tmp_db):
    import jobs.weekly as weekly
    from datetime import date

    with patch("jobs.weekly.sector_rotation") as mock_sector, \
         patch("jobs.weekly.macro_regime") as mock_macro, \
         patch("jobs.weekly.screener") as mock_screener, \
         patch("jobs.weekly.options_ingestion") as mock_options, \
         patch("jobs.weekly.snapshot") as mock_snapshot:
        mock_sector.compute.return_value = []
        mock_macro.compute.return_value = {"regime_score": 0, "factors_used": 0, "regime": "Neutral"}
        mock_screener.run.return_value = []
        mock_options.refresh.return_value = {"tickers_processed": 0, "contracts_loaded": 0, "failed": []}
        mock_snapshot.build_snapshot_data.return_value = {"date": "irrelevant"}
        mock_snapshot.render.return_value = "/fake/path.md"

        weekly.run()

    today = date.today().isoformat()
    mock_sector.compute.assert_called_once_with(today)
    mock_macro.compute.assert_called_once_with(today)
    mock_screener.run.assert_called_once_with("growth_momentum", today)
    mock_options.refresh.assert_called_once_with(universe="sp500", max_days_out=30)
    mock_snapshot.build_snapshot_data.assert_called_once_with(today)


def test_run_skips_options_ingestion_when_as_of_date_is_not_today(tmp_db):
    """options_ingestion has no historical-chain capability (yfinance is
    live-quote only) — a --date backfill/test run must skip it rather than
    silently write today's live data under a job_log row tagged with a
    different date. Snapshot still runs regardless (it's independent)."""
    mock_sector, mock_macro, mock_screener, mock_options, mock_snapshot = _mocked_run(
        as_of_date="2026-07-01", wall_clock_date=AS_OF,
    )

    mock_options.refresh.assert_not_called()
    mock_snapshot.render.assert_called_once()

    row = connection.fetchone(
        "SELECT status, rows_processed, error_message FROM job_log WHERE job_name='weekly' ORDER BY id DESC LIMIT 1",
        db_path=tmp_db,
    )
    # skipping options is not a failure — sector/macro/screener/snapshot all succeeded
    assert row["status"] == "success"
    assert row["rows_processed"] == 4
    assert row["error_message"] is None
