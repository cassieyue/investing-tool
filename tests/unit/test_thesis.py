"""Unit tests for ai/thesis.py — no Anthropic API calls (ADR-05): this
module is a pure cache layer over the theses table."""
from unittest.mock import patch

import config
from db import connection
from ai import thesis


def _seed_security(db_path, ticker="NVDA"):
    connection.execute(
        "INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at) "
        "VALUES (?,?,'equity',1,'2026-01-01','2026-01-01')",
        (ticker, ticker), db_path=db_path,
    )


def test_check_cache_returns_none_when_absent(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    with patch.object(config, "DB_PATH", db_path):
        assert thesis.check_cache("NVDA", "abc123") is None


def test_store_then_check_cache_returns_stored_text(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    _seed_security(db_path)
    with patch.object(config, "DB_PATH", db_path):
        thesis.store("NVDA", "2026-09-01", "abc123", "Momentum is strong.")
        assert thesis.check_cache("NVDA", "abc123") == "Momentum is strong."


def test_store_is_idempotent_for_same_ticker_and_hash(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    _seed_security(db_path)
    with patch.object(config, "DB_PATH", db_path):
        thesis.store("NVDA", "2026-09-01", "abc123", "First text.")
        thesis.store("NVDA", "2026-09-02", "abc123", "Second text.")
        rows = connection.fetchall(
            "SELECT * FROM theses WHERE ticker='NVDA' AND signal_hash='abc123'"
        )
    assert len(rows) == 1
    assert rows[0]["thesis_text"] == "Second text."


def test_check_cache_distinguishes_by_hash_not_just_ticker(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    _seed_security(db_path)
    with patch.object(config, "DB_PATH", db_path):
        thesis.store("NVDA", "2026-09-01", "hash_a", "Thesis A.")
        assert thesis.check_cache("NVDA", "hash_b") is None
        assert thesis.check_cache("NVDA", "hash_a") == "Thesis A."


def test_thesis_system_prompt_is_a_nonempty_string():
    assert isinstance(thesis.THESIS_SYSTEM_PROMPT, str)
    assert len(thesis.THESIS_SYSTEM_PROMPT) > 0
