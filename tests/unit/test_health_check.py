"""
Unit tests for jobs/health_check.py.
"""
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


def _log_job(tmp_db, job_name, run_date, status="success"):
    connection.execute(
        "INSERT INTO job_log (job_name, run_date, status, rows_processed, duration_ms) VALUES (?,?,?,?,?)",
        (job_name, run_date, status, 0, 0),
        db_path=tmp_db,
    )


def test_flags_stale_nightly_job(tmp_db):
    from jobs import health_check
    stale_date = (date.today() - timedelta(days=10)).isoformat()
    _log_job(tmp_db, "nightly", stale_date)

    flagged = health_check.run()

    assert "nightly" in flagged
    row = connection.fetchone(
        "SELECT message FROM alerts WHERE alert_type='pipeline_stale' AND message LIKE 'nightly:%'",
        db_path=tmp_db,
    )
    assert row is not None
    assert "10d ago" in row["message"] or "exceeds" in row["message"]


def test_does_not_flag_fresh_nightly_job(tmp_db):
    from jobs import health_check
    _log_job(tmp_db, "nightly", date.today().isoformat())
    _log_job(tmp_db, "weekly", date.today().isoformat())
    _log_job(tmp_db, "monthly", date.today().isoformat())

    flagged = health_check.run()

    assert flagged == []


def test_flags_job_that_never_ran(tmp_db):
    from jobs import health_check
    flagged = health_check.run()
    assert set(flagged) == {"nightly", "weekly", "monthly"}


def test_partial_status_counts_as_a_successful_run(tmp_db):
    """A 'partial' run still counts — only 'failure' status wouldn't."""
    from jobs import health_check
    _log_job(tmp_db, "nightly", date.today().isoformat(), status="partial")
    _log_job(tmp_db, "weekly", date.today().isoformat())
    _log_job(tmp_db, "monthly", date.today().isoformat())

    flagged = health_check.run()
    assert "nightly" not in flagged


def test_run_flags_profile_review_due_after_twelve_months(tmp_db):
    from db import connection as conn_mod
    from portfolio import investor_profile
    import jobs.health_check as health_check

    investor_profile.save_profile_version(
        "default", {"q1": "B", "q2": "C", "q3": "B", "q4": "B"},
        {"income_stability": "stable", "emergency_fund_months": "6+", "dependents": "0", "debt_to_income": "<15%"},
        "some", "growth", as_of_date="2025-01-01",
    )

    flagged = health_check.run()

    assert any("profile_review_due" in f or "default" in f for f in flagged)
    row = conn_mod.fetchone(
        "SELECT * FROM alerts WHERE alert_type='profile_review_due'", db_path=tmp_db,
    )
    assert row is not None


def test_run_does_not_flag_profile_review_due_when_recently_scored(tmp_db):
    from datetime import date
    from portfolio import investor_profile
    import jobs.health_check as health_check

    investor_profile.save_profile_version(
        "default", {"q1": "B", "q2": "C", "q3": "B", "q4": "B"},
        {"income_stability": "stable", "emergency_fund_months": "6+", "dependents": "0", "debt_to_income": "<15%"},
        "some", "growth", as_of_date=date.today().isoformat(),
    )

    health_check.run()

    from db import connection as conn_mod
    row = conn_mod.fetchone(
        "SELECT * FROM alerts WHERE alert_type='profile_review_due'", db_path=tmp_db,
    )
    assert row is None


def test_run_flags_goal_approaching_within_24_months(tmp_db):
    from datetime import date, timedelta
    from portfolio import investor_profile, investor_goals
    import jobs.health_check as health_check

    investor_profile.save_profile_version(
        "default", {"q1": "B", "q2": "C", "q3": "B", "q4": "B"},
        {"income_stability": "stable", "emergency_fund_months": "6+", "dependents": "0", "debt_to_income": "<15%"},
        "some", "growth", as_of_date=date.today().isoformat(),
    )
    near_date = (date.today() + timedelta(days=400)).isoformat()  # ~13 months out
    investor_goals.save_goal_version("default", "house", 50_000, near_date, 20_000)

    health_check.run()

    from db import connection as conn_mod
    row = conn_mod.fetchone(
        "SELECT * FROM alerts WHERE alert_type='goal_approaching'", db_path=tmp_db,
    )
    assert row is not None
    assert "house" in row["message"]


def test_run_does_not_crash_when_investor_profile_tables_are_not_migrated(tmp_db):
    """Fix 3: the real production DB doesn't have investor_profile_versions /
    investor_goal_versions yet (migrate_investor_profile_v2.py hasn't been run
    against it). health_check.run() must degrade gracefully, not crash --
    the pre-existing cadence-check alerts must still fire normally."""
    from jobs import health_check

    connection.execute("DROP TABLE investor_profile_versions", db_path=tmp_db)
    connection.execute("DROP TABLE investor_goal_versions", db_path=tmp_db)

    stale_date = (date.today() - timedelta(days=10)).isoformat()
    _log_job(tmp_db, "nightly", stale_date)
    _log_job(tmp_db, "weekly", date.today().isoformat())
    _log_job(tmp_db, "monthly", date.today().isoformat())

    flagged = health_check.run()  # must not raise

    assert "nightly" in flagged
    row = connection.fetchone(
        "SELECT message FROM alerts WHERE alert_type='pipeline_stale' AND message LIKE 'nightly:%'",
        db_path=tmp_db,
    )
    assert row is not None


def _seed_spy_prices(tmp_db, num_days=70, start_price=100.0):
    """Seeds a securities row for SPY plus num_days of ascending daily
    prices ending today, so investor_profile._trailing_spy_return()'s real
    (non-None) arithmetic path is exercised end-to-end."""
    connection.execute(
        """INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at)
           VALUES ('SPY', 'SPDR S&P 500 ETF', 'etf', 1, '2026-01-01', '2026-01-01')""",
        db_path=tmp_db,
    )
    for i in range(num_days):
        price_date = (date.today() - timedelta(days=num_days - 1 - i)).isoformat()
        adj_close = start_price + i  # strictly ascending -> a large, easy-to-predict trailing return
        connection.execute(
            "INSERT INTO prices (ticker, date, open, high, low, close, adj_close, volume) "
            "VALUES ('SPY', ?, ?, ?, ?, ?, ?, 1000000)",
            (price_date, adj_close, adj_close, adj_close, adj_close, adj_close),
            db_path=tmp_db,
        )


def test_run_flags_market_shock_review_suggested_against_real_spy_price_history(tmp_db):
    """Fix 7: exercises the market-shock alert end-to-end against real
    seeded SPY price history, not just the degrade-to-None path."""
    from portfolio import investor_profile
    import jobs.health_check as health_check

    _seed_spy_prices(tmp_db)

    profile = investor_profile.save_profile_version(
        "default", {"q1": "B", "q2": "C", "q3": "B", "q4": "B"},
        {"income_stability": "stable", "emergency_fund_months": "6+", "dependents": "0", "debt_to_income": "<15%"},
        "some", "growth", as_of_date=date.today().isoformat(),
    )
    # Force the *stored* market_context far away from what
    # _trailing_spy_return() computes today, so the comparison branch fires.
    connection.execute(
        "UPDATE investor_profile_versions SET market_context=0.0 WHERE id=?",
        (profile["id"],),
        db_path=tmp_db,
    )

    flagged = health_check.run()

    assert any("market_shock_review_suggested" in f for f in flagged)
    row = connection.fetchone(
        "SELECT * FROM alerts WHERE alert_type='market_shock_review_suggested'", db_path=tmp_db,
    )
    assert row is not None
    assert "default" in row["message"]


def test_run_checks_every_managed_account_independently(tmp_db):
    from datetime import date
    from portfolio import investor_profile
    import jobs.health_check as health_check

    investor_profile.save_profile_version(
        "cassia-default", {"q1": "B", "q2": "C", "q3": "B", "q4": "B"},
        {"income_stability": "stable", "emergency_fund_months": "6+", "dependents": "0", "debt_to_income": "<15%"},
        "some", "growth", as_of_date="2025-01-01",
    )
    investor_profile.save_profile_version(
        "parents-jean", {"q1": "B", "q2": "C", "q3": "B", "q4": "B"},
        {"income_stability": "stable", "emergency_fund_months": "6+", "dependents": "0", "debt_to_income": "<15%"},
        "some", "growth", as_of_date=date.today().isoformat(),
    )

    health_check.run()

    from db import connection as conn_mod
    rows = conn_mod.fetchall(
        "SELECT * FROM alerts WHERE alert_type='profile_review_due'", db_path=tmp_db,
    )
    assert len(rows) == 1
    assert "cassia-default" in rows[0]["message"]
