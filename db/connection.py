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


def fetchall(sql: str, params: tuple = (), db_path: str = None) -> list:
    """SELECT returning all rows as sqlite3.Row objects (column access by name)."""
    conn = get_connection(db_path)
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def fetchone(sql: str, params: tuple = (), db_path: str = None):
    """SELECT returning first row or None."""
    conn = get_connection(db_path)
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
    """Run schema.sql against a fresh (or existing) database."""
    schema_path = Path(__file__).parent / "schema.sql"
    sql = schema_path.read_text()
    conn = get_connection(db_path)
    try:
        conn.executescript(sql)
        conn.commit()
    finally:
        conn.close()
