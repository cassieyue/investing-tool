"""Unit tests for db/connection.py — uses in-memory SQLite, no file I/O."""
import sqlite3
import tempfile
from pathlib import Path

import pytest

from db import connection


@pytest.fixture
def tmp_db(tmp_path):
    """Temporary DB file with schema initialised."""
    db_path = tmp_path / "test_research.db"
    connection.init_schema(db_path=str(db_path))
    return str(db_path)


def test_get_connection_returns_row_factory(tmp_db):
    conn = connection.get_connection(db_path=tmp_db)
    conn.execute(
        "INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at) "
        "VALUES ('AAPL', 'Apple', 'equity', 1, '2026-01-01', '2026-01-01')"
    )
    conn.commit()
    row = conn.execute("SELECT * FROM securities WHERE ticker='AAPL'").fetchone()
    conn.close()
    # sqlite3.Row allows column access by name
    assert row["ticker"] == "AAPL"
    assert row["name"] == "Apple"


def test_get_connection_wal_mode(tmp_db):
    conn = connection.get_connection(db_path=tmp_db)
    mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
    conn.close()
    assert mode == "wal"


def test_get_connection_foreign_keys_on(tmp_db):
    conn = connection.get_connection(db_path=tmp_db)
    fk = conn.execute("PRAGMA foreign_keys").fetchone()[0]
    conn.close()
    assert fk == 1


def test_execute_insert_and_fetchone(tmp_db):
    connection.execute(
        "INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at) "
        "VALUES (?,?,?,?,?,?)",
        ("MSFT", "Microsoft", "equity", 1, "2026-01-01", "2026-01-01"),
        db_path=tmp_db,
    )
    row = connection.fetchone(
        "SELECT name FROM securities WHERE ticker=?", ("MSFT",), db_path=tmp_db
    )
    assert row is not None
    assert row["name"] == "Microsoft"


def test_fetchall_returns_list(tmp_db):
    for ticker in ["AAPL", "MSFT", "NVDA"]:
        connection.execute(
            "INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?)",
            (ticker, ticker, "equity", 1, "2026-01-01", "2026-01-01"),
            db_path=tmp_db,
        )
    rows = connection.fetchall("SELECT ticker FROM securities ORDER BY ticker", db_path=tmp_db)
    assert len(rows) == 3
    assert rows[0]["ticker"] == "AAPL"


def test_executemany_batch_insert(tmp_db):
    rows = [
        ("XLK", "Technology ETF", "etf", 1, "2026-01-01", "2026-01-01"),
        ("XLF", "Financials ETF", "etf", 1, "2026-01-01", "2026-01-01"),
    ]
    count = connection.executemany(
        "INSERT OR REPLACE INTO securities "
        "(ticker, name, security_type, active, created_at, updated_at) VALUES (?,?,?,?,?,?)",
        rows,
        db_path=tmp_db,
    )
    assert count == 2
    result = connection.fetchall(
        "SELECT ticker FROM securities WHERE security_type='etf' ORDER BY ticker",
        db_path=tmp_db,
    )
    assert [r["ticker"] for r in result] == ["XLF", "XLK"]


def test_fetchone_returns_none_when_missing(tmp_db):
    row = connection.fetchone(
        "SELECT * FROM securities WHERE ticker=?", ("NONEXISTENT",), db_path=tmp_db
    )
    assert row is None


def test_init_schema_is_idempotent(tmp_db):
    # Running init_schema twice should not raise (CREATE TABLE IF NOT EXISTS)
    connection.init_schema(db_path=tmp_db)
    connection.init_schema(db_path=tmp_db)
    rows = connection.fetchall("SELECT name FROM sqlite_master WHERE type='table'", db_path=tmp_db)
    table_names = {r["name"] for r in rows}
    expected = {
        "securities", "security_universe_tags", "prices", "financials",
        "estimates", "fred_data", "macro_signals", "sector_ranks",
        "security_trend", "screener_runs", "theses", "recommendations",
        "earnings_calendar", "alerts", "job_log",
    }
    assert expected.issubset(table_names)


def test_fetchall_read_only_can_select(tmp_db):
    connection.execute(
        "INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at) "
        "VALUES ('AAPL','Apple','equity',1,'2026-01-01','2026-01-01')",
        db_path=tmp_db,
    )
    rows = connection.fetchall("SELECT * FROM securities", db_path=tmp_db, read_only=True)
    assert len(rows) == 1
    assert rows[0]["ticker"] == "AAPL"


def test_fetchall_read_only_rejects_writes(tmp_db):
    with pytest.raises(sqlite3.OperationalError):
        connection.fetchall(
            "INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at) "
            "VALUES ('MSFT','Microsoft','equity',1,'2026-01-01','2026-01-01')",
            db_path=tmp_db, read_only=True,
        )


def test_fetchone_read_only_can_select(tmp_db):
    connection.execute(
        "INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at) "
        "VALUES ('GOOG','Alphabet','equity',1,'2026-01-01','2026-01-01')",
        db_path=tmp_db,
    )
    row = connection.fetchone(
        "SELECT * FROM securities WHERE ticker='GOOG'", db_path=tmp_db, read_only=True
    )
    assert row["name"] == "Alphabet"
