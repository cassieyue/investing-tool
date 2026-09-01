"""
Unit tests for migrate_investor_profile_v2.py. Seeds an old-style
investor_profile row directly (bypassing schema.sql, since Task 1 already
removed that table's declaration -- this test creates it manually to
simulate a pre-migration live database), runs the migration, and checks
the new rows + that the old table is dropped.
"""
from unittest.mock import patch

import pytest

import config
from db import connection


@pytest.fixture
def tmp_db_with_old_profile(tmp_path):
    db_path = tmp_path / "test_research.db"
    connection.init_schema(db_path=str(db_path))
    # Simulate a pre-migration database: manually recreate the old table
    # schema.sql no longer declares (Task 1), then seed it with the one
    # real production row.
    conn = connection.get_connection(str(db_path))
    conn.execute(
        """CREATE TABLE investor_profile (
               name TEXT PRIMARY KEY, capital REAL NOT NULL,
               risk_tolerance TEXT NOT NULL, horizon_years INTEGER NOT NULL,
               updated_at TEXT NOT NULL
           )"""
    )
    conn.execute(
        "INSERT INTO investor_profile VALUES ('default', 10000.0, 'moderate', 3, '2026-08-28')"
    )
    conn.commit()
    conn.close()
    with patch.object(config, "DB_PATH", str(db_path)):
        yield str(db_path)


def test_migration_creates_a_profile_version_for_each_old_row(tmp_db_with_old_profile):
    import migrate_investor_profile_v2 as migrate
    from portfolio import investor_profile

    migrate.run()

    version = investor_profile.get_latest_profile_version("default")
    assert version is not None
    assert 0 <= version["effective_risk_score"] <= 100


def test_migration_creates_a_default_goal_from_capital_and_horizon(tmp_db_with_old_profile):
    import migrate_investor_profile_v2 as migrate
    from portfolio import investor_goals

    migrate.run()

    goal = investor_goals.get_latest_goal("default", "general")
    assert goal is not None
    assert goal["capital_allocated"] == pytest.approx(10_000.0)
    # target_date should be ~3 years out (the old horizon_years) from migration day
    horizon = investor_goals.horizon_years(goal["target_date"])
    assert horizon == pytest.approx(3.0, abs=0.05)
    # target_amount should assume a modest 7%/yr growth target over that horizon
    assert goal["target_amount"] == pytest.approx(10_000.0 * (1.07 ** 3), rel=0.01)


def test_migration_drops_the_old_investor_profile_table(tmp_db_with_old_profile):
    import migrate_investor_profile_v2 as migrate

    migrate.run()

    tables = {r["name"] for r in connection.fetchall(
        "SELECT name FROM sqlite_master WHERE type='table'", db_path=tmp_db_with_old_profile
    )}
    assert "investor_profile" not in tables


def test_migration_is_a_noop_when_old_table_does_not_exist(tmp_path):
    """A fresh database that never had the old table (e.g. a brand-new
    setup.py run after this change ships) must not error."""
    import migrate_investor_profile_v2 as migrate

    db_path = tmp_path / "fresh.db"
    connection.init_schema(db_path=str(db_path))
    with patch.object(config, "DB_PATH", str(db_path)):
        migrate.run()  # must not raise
