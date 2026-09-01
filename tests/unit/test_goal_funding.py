"""
Unit tests for portfolio/goal_funding.py (required-risk reconciliation, ADR-39).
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
        # Insert test profile version
        connection.execute(
            """INSERT INTO investor_profile_versions
               (name, tolerance_score, capacity_score, effective_risk_score, bound_by,
                experience_level, answers_json, market_context, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            ("default", 50.0, 60.0, 60.0, "tolerance", "intermediate", "{}", 0.05, "2026-09-01"),
            db_path=str(db_path),
        )
        # Insert test goal version
        connection.execute(
            """INSERT INTO investor_goal_versions
               (profile_name, goal_name, target_amount, target_date, capital_allocated, status, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            ("default", "retirement", 20_000.0, "2036-09-01", 10_000.0, "active", "2026-09-01"),
            db_path=str(db_path),
        )
        yield str(db_path)


_PROFILE_VERSION = {"id": 1, "name": "default", "effective_risk_score": 60.0}
_GOAL_VERSION = {
    "id": 1, "profile_name": "default", "goal_name": "retirement",
    "target_amount": 20_000.0, "target_date": "2036-09-01", "capital_allocated": 10_000.0,
}


def test_check_goal_funding_computes_implied_required_return(tmp_db):
    from portfolio import goal_funding
    # doubling 10,000 -> 20,000 over 10 years: (2)^(1/10) - 1 ~= 0.0718
    result = goal_funding.check_goal_funding(
        _PROFILE_VERSION, _GOAL_VERSION, supported_return=0.10, as_of_date="2026-09-01",
    )
    assert result["implied_required_return"] == pytest.approx(0.0718, abs=0.001)


def test_check_goal_funding_not_underfunded_when_supported_return_exceeds_required(tmp_db):
    from portfolio import goal_funding
    result = goal_funding.check_goal_funding(
        _PROFILE_VERSION, _GOAL_VERSION, supported_return=0.10, as_of_date="2026-09-01",
    )
    assert result["is_underfunded"] is False
    assert result["warning"] is None


def test_check_goal_funding_flags_underfunded_when_required_exceeds_supported(tmp_db):
    from portfolio import goal_funding
    result = goal_funding.check_goal_funding(
        _PROFILE_VERSION, _GOAL_VERSION, supported_return=0.03, as_of_date="2026-09-01",
    )
    assert result["is_underfunded"] is True
    assert result["warning"] is not None
    assert "retirement" in result["warning"]


def test_check_goal_funding_persists_a_row_referencing_exact_versions(tmp_db):
    from portfolio import goal_funding
    goal_funding.check_goal_funding(
        _PROFILE_VERSION, _GOAL_VERSION, supported_return=0.10, as_of_date="2026-09-01",
    )

    row = connection.fetchone(
        "SELECT * FROM goal_funding_checks WHERE profile_name='default' AND goal_name='retirement'",
        db_path=tmp_db,
    )
    assert row["profile_version_id"] == 1
    assert row["goal_version_id"] == 1
    assert row["as_of_date"] == "2026-09-01"
    assert row["is_underfunded"] == 0


def test_check_goal_funding_handles_zero_capital_allocated_as_fully_underfunded(tmp_db):
    from portfolio import goal_funding
    goal_no_capital = {**_GOAL_VERSION, "capital_allocated": 0.0}
    result = goal_funding.check_goal_funding(
        _PROFILE_VERSION, goal_no_capital, supported_return=0.10, as_of_date="2026-09-01",
    )
    assert result["is_underfunded"] is True
    assert result["implied_required_return"] is None
    assert "no capital allocated" in result["warning"].lower()


def test_check_goal_funding_raises_on_profile_goal_account_mismatch(tmp_db):
    """Both FKs can be independently valid while still referring to two
    different accounts -- guard against ever persisting a mixed-account
    audit row (Fix 4)."""
    from portfolio import goal_funding
    mismatched_goal = {**_GOAL_VERSION, "profile_name": "someone-else"}
    with pytest.raises(ValueError, match="does not match"):
        goal_funding.check_goal_funding(
            _PROFILE_VERSION, mismatched_goal, supported_return=0.10, as_of_date="2026-09-01",
        )


def test_check_goal_funding_handles_none_supported_return(tmp_db):
    """optimizer.compute_optimal_risky_portfolio() can return None (no
    valid solution) -- supported_return of None must not crash, and must
    be treated as underfunded (0% supported growth)."""
    from portfolio import goal_funding
    result = goal_funding.check_goal_funding(
        _PROFILE_VERSION, _GOAL_VERSION, supported_return=None, as_of_date="2026-09-01",
    )
    assert result["is_underfunded"] is True
