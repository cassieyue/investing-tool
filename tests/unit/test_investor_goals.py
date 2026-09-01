"""
Unit tests for portfolio/investor_goals.py.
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


def test_save_goal_version_persists_and_returns_row(tmp_db):
    from portfolio import investor_goals

    result = investor_goals.save_goal_version(
        "default", "retirement", target_amount=500_000, target_date="2050-01-01",
        capital_allocated=10_000,
    )

    assert result["profile_name"] == "default"
    assert result["goal_name"] == "retirement"
    assert result["target_amount"] == pytest.approx(500_000)
    assert result["status"] == "active"
    assert "id" in result


def test_save_goal_version_rejects_non_positive_target_amount(tmp_db):
    from portfolio import investor_goals
    with pytest.raises(ValueError, match="target_amount"):
        investor_goals.save_goal_version("default", "retirement", 0, "2050-01-01", 10_000)


def test_save_goal_version_rejects_negative_capital_allocated(tmp_db):
    from portfolio import investor_goals
    with pytest.raises(ValueError, match="capital_allocated"):
        investor_goals.save_goal_version("default", "retirement", 500_000, "2050-01-01", -1)


def test_save_goal_version_rejects_malformed_target_date(tmp_db):
    from portfolio import investor_goals
    with pytest.raises(ValueError, match="target_date"):
        investor_goals.save_goal_version("default", "retirement", 500_000, "not-a-date", 10_000)


def test_save_goal_version_is_insert_only(tmp_db):
    from portfolio import investor_goals

    investor_goals.save_goal_version("default", "retirement", 500_000, "2050-01-01", 10_000)
    investor_goals.save_goal_version("default", "retirement", 550_000, "2050-01-01", 12_000)

    rows = connection.fetchall(
        "SELECT * FROM investor_goal_versions WHERE profile_name='default' AND goal_name='retirement'",
        db_path=tmp_db,
    )
    assert len(rows) == 2


def test_get_latest_goal_returns_most_recent_version(tmp_db):
    from portfolio import investor_goals

    investor_goals.save_goal_version("default", "retirement", 500_000, "2050-01-01", 10_000)
    investor_goals.save_goal_version("default", "retirement", 550_000, "2050-01-01", 12_000)

    latest = investor_goals.get_latest_goal("default", "retirement")
    assert latest["target_amount"] == pytest.approx(550_000)
    assert latest["capital_allocated"] == pytest.approx(12_000)


def test_get_latest_goal_returns_none_when_no_goal_saved(tmp_db):
    from portfolio import investor_goals
    assert investor_goals.get_latest_goal("default", "nonexistent") is None


def test_get_active_goals_excludes_achieved_and_abandoned(tmp_db):
    from portfolio import investor_goals

    investor_goals.save_goal_version("default", "retirement", 500_000, "2050-01-01", 10_000)
    investor_goals.save_goal_version("default", "house", 50_000, "2028-01-01", 20_000)
    investor_goals.save_goal_version("default", "house", 50_000, "2028-01-01", 20_000, status="achieved")

    active = investor_goals.get_active_goals("default")
    names = {g["goal_name"] for g in active}
    assert names == {"retirement"}


def test_get_active_goals_scoped_to_one_account(tmp_db):
    from portfolio import investor_goals

    investor_goals.save_goal_version("cassia-default", "retirement", 500_000, "2050-01-01", 10_000)
    investor_goals.save_goal_version("parents-jean", "retirement", 300_000, "2035-01-01", 50_000)

    cassia_goals = investor_goals.get_active_goals("cassia-default")
    assert len(cassia_goals) == 1
    assert cassia_goals[0]["capital_allocated"] == pytest.approx(10_000)


def test_horizon_years_derives_from_target_date():
    from portfolio import investor_goals
    assert investor_goals.horizon_years("2036-09-01", as_of_date="2026-09-01") == pytest.approx(10.0, abs=0.01)


def test_horizon_years_handles_partial_years():
    from portfolio import investor_goals
    assert investor_goals.horizon_years("2029-03-01", as_of_date="2026-09-01") == pytest.approx(2.5, abs=0.05)
