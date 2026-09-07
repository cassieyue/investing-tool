import sqlite3
from pathlib import Path

import config


def get_connection(db_path: str = None, read_only: bool = False) -> sqlite3.Connection:
    """
    Returns a connection to research.db.
    Sets row_factory so columns are accessible by name.
    Enables WAL mode and foreign key enforcement on every connection.
    WAL mode allows concurrent reads while the pipeline is writing —
    required for MCP server to read while nightly job writes security_trend.
    """
    path = str(db_path or config.DB_PATH)
    if read_only:
        uri = f"file:{path}?mode=ro"
        conn = sqlite3.connect(uri, uri=True)
    else:
        conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def execute(sql: str, params: tuple = (), db_path: str = None) -> sqlite3.Cursor:
    """Single statement — use for INSERT, UPDATE, DELETE."""
    conn = get_connection(db_path)
    try:
        cursor = conn.execute(sql, params)
        conn.commit()
        return cursor
    finally:
        conn.close()


def fetchall(sql: str, params: tuple = (), db_path: str = None, read_only: bool = False) -> list:
    """SELECT returning all rows as sqlite3.Row objects (column access by name).
    read_only=True opens a read-only connection (ADR-08) — used by MCP read
    tool handlers so they can run concurrently with the pipeline's writes
    under WAL mode without holding a write lock."""
    conn = get_connection(db_path, read_only=read_only)
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def fetchone(sql: str, params: tuple = (), db_path: str = None, read_only: bool = False):
    """SELECT returning first row or None. See fetchall's read_only note."""
    conn = get_connection(db_path, read_only=read_only)
    try:
        return conn.execute(sql, params).fetchone()
    finally:
        conn.close()


def executemany(sql: str, rows: list, db_path: str = None) -> int:
    """
    Batch insert — wraps all rows in a single transaction for performance.
    Returns number of rows affected. Used for bulk upserts.
    """
    conn = get_connection(db_path)
    try:
        cursor = conn.executemany(sql, rows)
        conn.commit()
        return cursor.rowcount
    finally:
        conn.close()


def init_schema(db_path: str = None) -> None:
    """Run schema.sql against a fresh (or existing) database, then apply
    any column migrations schema.sql's CREATE TABLE IF NOT EXISTS can't
    retroactively add to an already-existing table."""
    schema_path = Path(__file__).parent / "schema.sql"
    sql = schema_path.read_text()
    conn = get_connection(db_path)
    try:
        conn.executescript(sql)
        conn.commit()
        _migrate_columns(conn)
        conn.commit()
    finally:
        conn.close()


# table -> [(column, DDL type), ...] columns that may be missing on a database
# created before that column was added to schema.sql. SQLite has no
# `ALTER TABLE ... ADD COLUMN IF NOT EXISTS`, so existing columns must be
# checked via PRAGMA table_info before adding — safe to re-run indefinitely.
_COLUMN_MIGRATIONS = {
    "securities": [
        ("market_cap", "REAL"),
        ("fund_category", "TEXT"),
        ("fund_family", "TEXT"),
        ("ms_rating", "INTEGER"),
        ("expense_ratio", "REAL"),
        ("aum", "REAL"),
        ("dividend_rate", "REAL"),
        ("inception_date", "TEXT"),
        ("description", "TEXT"),
        ("fund_category_date", "TEXT"),
        ("fundamentals_attempted_at", "TEXT"),
        ("estimates_attempted_at", "TEXT"),
        ("country", "TEXT"),
        ("currency", "TEXT"),
        ("beta", "REAL"),
        ("shares_outstanding", "REAL"),
        ("listed_date", "TEXT"),
        ("corporate_actions_attempted_at", "TEXT"),
    ],
    "news_headlines": [
        ("event_type", "TEXT"),
        ("sentiment_score", "REAL"),
        ("dismissed", "INTEGER NOT NULL DEFAULT 0"),
    ],
}


def _migrate_columns(conn: sqlite3.Connection) -> None:
    for table, columns in _COLUMN_MIGRATIONS.items():
        existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        for column, ddl_type in columns:
            if column not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl_type}")
