"""
Unit tests for data/fred_ingestion.py's get_risk_free_rate().
No network access — reads directly from a seeded fred_data table.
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


def test_get_risk_free_rate_converts_percentage_to_decimal(tmp_db):
    import data.fred_ingestion as mod
    connection.execute(
        "INSERT INTO fred_data (date, series_id, value) VALUES (?, ?, ?)",
        ("2026-08-20", "^IRX", 4.25),
        db_path=tmp_db,
    )

    with patch.object(config, "FRED_API_KEY", ""):
        rate = mod.get_risk_free_rate("2026-08-26")

    assert rate == pytest.approx(0.0425)


def test_get_risk_free_rate_uses_latest_value_on_or_before_as_of_date(tmp_db):
    import data.fred_ingestion as mod
    connection.execute(
        "INSERT INTO fred_data (date, series_id, value) VALUES (?, ?, ?)",
        ("2026-08-10", "^IRX", 4.00),
        db_path=tmp_db,
    )
    connection.execute(
        "INSERT INTO fred_data (date, series_id, value) VALUES (?, ?, ?)",
        ("2026-08-20", "^IRX", 4.25),
        db_path=tmp_db,
    )
    connection.execute(
        "INSERT INTO fred_data (date, series_id, value) VALUES (?, ?, ?)",
        ("2026-09-01", "^IRX", 5.00),
        db_path=tmp_db,
    )

    with patch.object(config, "FRED_API_KEY", ""):
        rate = mod.get_risk_free_rate("2026-08-26")

    assert rate == pytest.approx(0.0425)  # the 08-20 value, not 09-01 (future) or 08-10 (stale)


def test_get_risk_free_rate_returns_none_when_no_data(tmp_db):
    import data.fred_ingestion as mod

    with patch.object(config, "FRED_API_KEY", ""):
        rate = mod.get_risk_free_rate("2026-08-26")

    assert rate is None


def test_get_risk_free_rate_uses_fred_series_when_api_key_set(tmp_db):
    import data.fred_ingestion as mod
    connection.execute(
        "INSERT INTO fred_data (date, series_id, value) VALUES (?, ?, ?)",
        ("2026-08-20", "DGS2", 3.90),
        db_path=tmp_db,
    )

    with patch.object(config, "FRED_API_KEY", "dummy_key_for_test"):
        rate = mod.get_risk_free_rate("2026-08-26")

    assert rate == pytest.approx(0.0390)


def test_get_risk_free_rate_returns_none_when_latest_observation_is_stale(tmp_db):
    import data.fred_ingestion as mod
    connection.execute(
        "INSERT INTO fred_data (date, series_id, value) VALUES (?, ?, ?)",
        ("2026-07-12", "^IRX", 4.00),  # 45 days before as_of below
        db_path=tmp_db,
    )

    with patch.object(config, "FRED_API_KEY", ""):
        rate = mod.get_risk_free_rate("2026-08-26")

    assert rate is None


def test_get_risk_free_rate_still_returns_value_at_boundary_staleness(tmp_db):
    import data.fred_ingestion as mod
    connection.execute(
        "INSERT INTO fred_data (date, series_id, value) VALUES (?, ?, ?)",
        ("2026-07-28", "^IRX", 4.00),  # 29 days before as_of below — just inside the 30-day bound
        db_path=tmp_db,
    )

    with patch.object(config, "FRED_API_KEY", ""):
        rate = mod.get_risk_free_rate("2026-08-26")

    assert rate == pytest.approx(0.04)


def test_get_risk_free_rate_defaults_to_today_when_as_of_date_omitted(tmp_db):
    import data.fred_ingestion as mod
    from datetime import date
    connection.execute(
        "INSERT INTO fred_data (date, series_id, value) VALUES (?, ?, ?)",
        (date.today().isoformat(), "^IRX", 4.10),
        db_path=tmp_db,
    )

    with patch.object(config, "FRED_API_KEY", ""):
        rate = mod.get_risk_free_rate()

    assert rate == pytest.approx(0.0410)
