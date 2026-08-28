"""
Unit tests for portfolio/investor_profile.py.
No network access — pure DB read/write against a tmp SQLite file.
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


def test_save_and_get_profile_round_trips(tmp_db):
    from portfolio import investor_profile

    investor_profile.save_profile(10_000, "moderate", 10)
    result = investor_profile.get_profile()

    assert result["capital"] == pytest.approx(10_000)
    assert result["risk_tolerance"] == "moderate"
    assert result["horizon_years"] == 10
    assert result["updated_at"] is not None


def test_get_profile_returns_none_when_nothing_saved(tmp_db):
    from portfolio import investor_profile

    assert investor_profile.get_profile() is None
    assert investor_profile.get_profile("some_other_name") is None


def test_save_profile_overwrites_existing_profile_of_the_same_name(tmp_db):
    from portfolio import investor_profile

    investor_profile.save_profile(10_000, "conservative", 5)
    investor_profile.save_profile(20_000, "aggressive", 20)

    result = investor_profile.get_profile()
    assert result["capital"] == pytest.approx(20_000)
    assert result["risk_tolerance"] == "aggressive"
    assert result["horizon_years"] == 20


def test_save_profile_supports_named_profiles_independently(tmp_db):
    from portfolio import investor_profile

    investor_profile.save_profile(10_000, "conservative", 5, name="retirement")
    investor_profile.save_profile(5_000, "aggressive", 20, name="speculative")

    retirement = investor_profile.get_profile("retirement")
    speculative = investor_profile.get_profile("speculative")

    assert retirement["risk_tolerance"] == "conservative"
    assert speculative["risk_tolerance"] == "aggressive"
    assert investor_profile.get_profile("default") is None


def test_save_profile_rejects_invalid_risk_tolerance(tmp_db):
    from portfolio import investor_profile

    with pytest.raises(ValueError, match="risk_tolerance"):
        investor_profile.save_profile(10_000, "yolo", 10)

    assert investor_profile.get_profile() is None


def test_save_profile_rejects_non_positive_capital(tmp_db):
    from portfolio import investor_profile

    with pytest.raises(ValueError, match="capital"):
        investor_profile.save_profile(0, "moderate", 10)
    with pytest.raises(ValueError, match="capital"):
        investor_profile.save_profile(-500, "moderate", 10)


def test_save_profile_rejects_non_positive_horizon_years(tmp_db):
    from portfolio import investor_profile

    with pytest.raises(ValueError, match="horizon_years"):
        investor_profile.save_profile(10_000, "moderate", 0)
    with pytest.raises(ValueError, match="horizon_years"):
        investor_profile.save_profile(10_000, "moderate", -3)
