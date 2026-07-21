"""
Unit tests for data/options_ingestion.py.
All yfinance calls are mocked — no network access.
"""
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

from db import connection
import config


@pytest.fixture
def tmp_db(tmp_path):
    db_path = tmp_path / "test_research.db"
    connection.init_schema(db_path=str(db_path))
    with patch.object(config, "DB_PATH", str(db_path)):
        yield str(db_path)


# ── schema ──────────────────────────────────────────────────────────────────

def test_options_chains_table_has_expected_columns(tmp_db):
    rows = connection.fetchall("PRAGMA table_info(options_chains)", db_path=tmp_db)
    columns = {r["name"] for r in rows}
    expected = {
        "ticker", "expiration", "option_type", "strike", "last_price", "bid",
        "ask", "volume", "open_interest", "implied_volatility", "in_the_money",
        "snapshot_date",
    }
    assert expected.issubset(columns)


# ── _kept_expirations ──────────────────────────────────────────────────────────

def test_kept_expirations_filters_by_day_window():
    from datetime import date
    from data.options_ingestion import _kept_expirations
    available = ["2026-07-22", "2026-07-31", "2026-08-07", "2026-08-25", "2026-11-20"]
    kept = _kept_expirations(available, date(2026, 7, 21), 30)
    assert kept == ["2026-07-22", "2026-07-31", "2026-08-07"]


def test_kept_expirations_excludes_past_dates():
    from datetime import date
    from data.options_ingestion import _kept_expirations
    available = ["2026-07-10", "2026-07-25"]
    kept = _kept_expirations(available, date(2026, 7, 21), 30)
    assert kept == ["2026-07-25"]


def test_kept_expirations_empty_when_none_within_window():
    from datetime import date
    from data.options_ingestion import _kept_expirations
    available = ["2026-12-01"]
    kept = _kept_expirations(available, date(2026, 7, 21), 30)
    assert kept == []


def test_kept_expirations_includes_expiration_on_as_of_date():
    from datetime import date
    from data.options_ingestion import _kept_expirations
    available = ["2026-07-21"]
    kept = _kept_expirations(available, date(2026, 7, 21), 30)
    assert kept == ["2026-07-21"]
