"""
Unit tests for jobs/weekly.py. All three steps (sector_rotation, macro_regime,
screener) are mocked — this file tests weekly.py's own orchestration
(call order/args, job_status accumulation, job_log write), not the
underlying signal/screener logic, which has its own test suites.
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


def _mocked_run(as_of_date=AS_OF, sector_side_effect=None, macro_side_effect=None, screener_side_effect=None):
    """Runs jobs.weekly.run(as_of_date) with all three dependencies mocked.
    Returns the three mocks for call-assertion."""
    import jobs.weekly as weekly

    with patch("jobs.weekly.sector_rotation") as mock_sector, \
         patch("jobs.weekly.macro_regime") as mock_macro, \
         patch("jobs.weekly.screener") as mock_screener:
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

        weekly.run(as_of_date=as_of_date)

    return mock_sector, mock_macro, mock_screener


def test_run_calls_all_three_steps_with_as_of_date(tmp_db):
    mock_sector, mock_macro, mock_screener = _mocked_run()

    mock_sector.compute.assert_called_once_with(AS_OF)
    mock_macro.compute.assert_called_once_with(AS_OF)
    mock_screener.run.assert_called_once_with("growth_momentum", AS_OF)


def test_run_logs_success_and_sums_rows_processed(tmp_db):
    _mocked_run()

    row = connection.fetchone(
        "SELECT status, rows_processed, error_message FROM job_log WHERE job_name='weekly' ORDER BY id DESC LIMIT 1",
        db_path=tmp_db,
    )
    assert row["status"] == "success"
    # 1 sector row + 1 macro row + 1 shortlisted ticker
    assert row["rows_processed"] == 3
    assert row["error_message"] is None


def test_run_marks_partial_when_sector_rotation_fails(tmp_db):
    _mocked_run(sector_side_effect=Exception("boom"))

    row = connection.fetchone(
        "SELECT status, rows_processed, error_message FROM job_log WHERE job_name='weekly' ORDER BY id DESC LIMIT 1",
        db_path=tmp_db,
    )
    assert row["status"] == "partial"
    # macro (1) + screener (1) still counted; sector contributed 0
    assert row["rows_processed"] == 2
    assert "sector_rotation" in row["error_message"]


def test_run_marks_partial_when_sector_rotation_returns_empty(tmp_db):
    """An empty (not exception) result from sector_rotation.compute() means
    sector_ranks didn't actually get refreshed — must not read as success."""
    import jobs.weekly as weekly

    with patch("jobs.weekly.sector_rotation") as mock_sector, \
         patch("jobs.weekly.macro_regime") as mock_macro, \
         patch("jobs.weekly.screener") as mock_screener:
        mock_sector.compute.return_value = []
        mock_macro.compute.return_value = {"regime_score": 4, "factors_used": 5, "regime": "Risk-On"}
        mock_screener.run.return_value = [{"ticker": "AAA", "rank": 1}]

        weekly.run(as_of_date=AS_OF)

    row = connection.fetchone(
        "SELECT status, rows_processed, error_message FROM job_log WHERE job_name='weekly' ORDER BY id DESC LIMIT 1",
        db_path=tmp_db,
    )
    assert row["status"] == "partial"
    assert row["rows_processed"] == 2
    assert "sector_rotation" in row["error_message"]


def test_run_continues_to_macro_and_screener_when_sector_rotation_fails(tmp_db):
    mock_sector, mock_macro, mock_screener = _mocked_run(sector_side_effect=Exception("boom"))

    mock_macro.compute.assert_called_once_with(AS_OF)
    mock_screener.run.assert_called_once_with("growth_momentum", AS_OF)


def test_run_marks_partial_when_macro_regime_fails(tmp_db):
    _mocked_run(macro_side_effect=Exception("boom"))

    row = connection.fetchone(
        "SELECT status, rows_processed, error_message FROM job_log WHERE job_name='weekly' ORDER BY id DESC LIMIT 1",
        db_path=tmp_db,
    )
    assert row["status"] == "partial"
    # sector (1) + screener (1) still counted; macro contributed 0
    assert row["rows_processed"] == 2
    assert "macro_regime" in row["error_message"]


def test_run_continues_to_screener_when_macro_regime_fails(tmp_db):
    mock_sector, mock_macro, mock_screener = _mocked_run(macro_side_effect=Exception("boom"))

    mock_screener.run.assert_called_once_with("growth_momentum", AS_OF)


def test_run_marks_partial_when_screener_fails(tmp_db):
    _mocked_run(screener_side_effect=Exception("boom"))

    row = connection.fetchone(
        "SELECT status, rows_processed, error_message FROM job_log WHERE job_name='weekly' ORDER BY id DESC LIMIT 1",
        db_path=tmp_db,
    )
    assert row["status"] == "partial"
    # sector (1) + macro (1) still counted; screener contributed 0
    assert row["rows_processed"] == 2
    assert "screener" in row["error_message"]


def test_run_writes_job_log_when_all_three_steps_fail(tmp_db):
    _mocked_run(
        sector_side_effect=Exception("a"),
        macro_side_effect=Exception("b"),
        screener_side_effect=Exception("c"),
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


def test_run_uses_todays_date_when_as_of_date_omitted(tmp_db):
    import jobs.weekly as weekly
    from datetime import date

    with patch("jobs.weekly.sector_rotation") as mock_sector, \
         patch("jobs.weekly.macro_regime") as mock_macro, \
         patch("jobs.weekly.screener") as mock_screener:
        mock_sector.compute.return_value = []
        mock_macro.compute.return_value = {"regime_score": 0, "factors_used": 0, "regime": "Neutral"}
        mock_screener.run.return_value = []

        weekly.run()

    today = date.today().isoformat()
    mock_sector.compute.assert_called_once_with(today)
    mock_macro.compute.assert_called_once_with(today)
    mock_screener.run.assert_called_once_with("growth_momentum", today)
