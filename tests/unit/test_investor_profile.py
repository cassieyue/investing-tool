"""
Unit tests for portfolio/investor_profile.py (Investor Profile v2 —
versioned, dual-scored). Replaces the old single-row save_profile()/
get_profile() interface entirely.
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


_TOLERANCE_ANSWERS = {"q1": "B", "q2": "C", "q3": "B", "q4": "B"}
_CAPACITY_ANSWERS = {
    "income_stability": "stable", "emergency_fund_months": "6+",
    "dependents": "1-2", "debt_to_income": "15-35%",
}


def test_save_profile_version_persists_and_returns_scores(tmp_db):
    from portfolio import investor_profile

    result = investor_profile.save_profile_version(
        "default", _TOLERANCE_ANSWERS, _CAPACITY_ANSWERS,
        experience_level="some", investment_objective="growth",
        as_of_date="2026-09-01",
    )

    assert result["name"] == "default"
    assert result["tolerance_score"] == pytest.approx(65.0)  # (3+4+3+3)/20*100
    assert result["capacity_score"] == pytest.approx(85.0)   # (100+100+70+70)/4
    assert result["bound_by"] == "tolerance"
    assert result["effective_risk_score"] == pytest.approx(65.0)  # min(65,85)=65, no prior version -> unsmoothed
    assert result["experience_level"] == "some"
    assert "id" in result


def test_get_latest_profile_version_returns_none_when_nothing_saved(tmp_db):
    from portfolio import investor_profile
    assert investor_profile.get_latest_profile_version() is None
    assert investor_profile.get_latest_profile_version("some_other_name") is None


def test_get_latest_profile_version_returns_the_most_recent(tmp_db):
    from portfolio import investor_profile

    investor_profile.save_profile_version(
        "default", _TOLERANCE_ANSWERS, _CAPACITY_ANSWERS, "some", "growth", as_of_date="2026-01-01",
    )
    second = investor_profile.save_profile_version(
        "default", {"q1": "A", "q2": "A", "q3": "A", "q4": "A"}, _CAPACITY_ANSWERS,
        "some", "growth", as_of_date="2026-06-01",
    )

    latest = investor_profile.get_latest_profile_version()
    assert latest["id"] == second["id"]


def test_save_profile_version_smooths_against_prior(tmp_db):
    from portfolio import investor_profile

    # first version: tolerance 100, capacity 100 -> raw_effective 100, no prior -> 100
    investor_profile.save_profile_version(
        "default", {"q1": "C", "q2": "D", "q3": "C", "q4": "C"},
        {"income_stability": "stable", "emergency_fund_months": "6+", "dependents": "0", "debt_to_income": "<15%"},
        "experienced", "growth", as_of_date="2026-01-01",
    )
    # second version: tolerance (1+1+1+1)/20*100=20.0, capacity (20+10+40+10)/4=20.0
    # -> raw_effective = min(20,20) = 20.0, smoothed = 0.6*20 + 0.4*100 = 52.0
    second = investor_profile.save_profile_version(
        "default", {"q1": "A", "q2": "A", "q3": "A", "q4": "A"},
        {"income_stability": "unstable", "emergency_fund_months": "<1", "dependents": "3+", "debt_to_income": ">50%"},
        "novice", "preservation", as_of_date="2026-06-01",
    )

    assert second["raw_effective"] == pytest.approx(20.0)
    assert second["effective_risk_score"] == pytest.approx(52.0)


def test_save_profile_version_is_insert_only_not_overwrite(tmp_db):
    from portfolio import investor_profile

    investor_profile.save_profile_version(
        "default", _TOLERANCE_ANSWERS, _CAPACITY_ANSWERS, "some", "growth", as_of_date="2026-01-01",
    )
    investor_profile.save_profile_version(
        "default", _TOLERANCE_ANSWERS, _CAPACITY_ANSWERS, "some", "growth", as_of_date="2026-06-01",
    )

    history = investor_profile.get_profile_history()
    assert len(history) == 2


def test_save_profile_version_supports_multiple_accounts_independently(tmp_db):
    from portfolio import investor_profile

    investor_profile.save_profile_version(
        "cassia-default", _TOLERANCE_ANSWERS, _CAPACITY_ANSWERS, "some", "growth", as_of_date="2026-09-01",
    )
    investor_profile.save_profile_version(
        "parents-jean", {"q1": "A", "q2": "A", "q3": "A", "q4": "A"}, _CAPACITY_ANSWERS,
        "novice", "preservation", as_of_date="2026-09-01",
    )

    cassia = investor_profile.get_latest_profile_version("cassia-default")
    jean = investor_profile.get_latest_profile_version("parents-jean")
    assert cassia["tolerance_score"] == pytest.approx(65.0)   # (3+4+3+3)/20*100
    assert jean["tolerance_score"] == pytest.approx(20.0)     # (1+1+1+1)/20*100


def test_save_profile_version_raises_on_malformed_as_of_date(tmp_db):
    """Matches investor_goals.save_goal_version()'s existing target_date
    validation (Fix 6) -- a malformed as_of_date must never be persisted,
    since it later crashes jobs/health_check.py's date.fromisoformat() call."""
    from portfolio import investor_profile

    with pytest.raises(ValueError, match="as_of_date"):
        investor_profile.save_profile_version(
            "default", _TOLERANCE_ANSWERS, _CAPACITY_ANSWERS, "some", "growth",
            as_of_date="not-a-date",
        )


def test_list_profile_names_returns_all_distinct_accounts(tmp_db):
    from portfolio import investor_profile

    investor_profile.save_profile_version(
        "cassia-default", _TOLERANCE_ANSWERS, _CAPACITY_ANSWERS, "some", "growth", as_of_date="2026-09-01",
    )
    investor_profile.save_profile_version(
        "parents-jean", _TOLERANCE_ANSWERS, _CAPACITY_ANSWERS, "some", "growth", as_of_date="2026-09-01",
    )
    investor_profile.save_profile_version(
        "parents-jean", _TOLERANCE_ANSWERS, _CAPACITY_ANSWERS, "some", "growth", as_of_date="2026-09-02",
    )

    names = investor_profile.list_profile_names()
    assert sorted(names) == ["cassia-default", "parents-jean"]
