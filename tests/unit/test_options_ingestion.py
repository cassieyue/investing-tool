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
