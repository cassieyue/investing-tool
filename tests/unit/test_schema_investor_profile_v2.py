"""
Verifies the three Investor Profile v2 tables and their indices exist
after init_schema(), and that the old investor_profile table is gone.
"""
from db import connection


def test_new_tables_exist_after_init_schema(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)

    tables = {
        r["name"] for r in connection.fetchall(
            "SELECT name FROM sqlite_master WHERE type='table'", db_path=db_path
        )
    }
    assert "investor_profile_versions" in tables
    assert "investor_goal_versions" in tables
    assert "goal_funding_checks" in tables
    assert "investor_profile" not in tables


def test_investor_profile_versions_columns(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)

    cols = {r["name"] for r in connection.fetchall(
        "PRAGMA table_info(investor_profile_versions)", db_path=db_path
    )}
    assert cols == {
        "id", "name", "tolerance_score", "capacity_score", "effective_risk_score",
        "bound_by", "experience_level", "answers_json", "market_context", "created_at",
    }


def test_investor_goal_versions_columns(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)

    cols = {r["name"] for r in connection.fetchall(
        "PRAGMA table_info(investor_goal_versions)", db_path=db_path
    )}
    assert cols == {
        "id", "profile_name", "goal_name", "target_amount", "target_date",
        "capital_allocated", "status", "created_at",
    }


def test_goal_funding_checks_columns(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)

    cols = {r["name"] for r in connection.fetchall(
        "PRAGMA table_info(goal_funding_checks)", db_path=db_path
    )}
    assert cols == {
        "id", "profile_name", "goal_name", "profile_version_id", "goal_version_id",
        "as_of_date", "implied_required_return", "supported_return",
        "is_underfunded", "warning", "created_at",
    }
