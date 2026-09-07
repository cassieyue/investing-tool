"""Unit tests for mcp_server/tools/write_tools.py."""
from unittest.mock import patch

import pytest

import config
from db import connection
from mcp_server.tools import write_tools


def _seed_signal_row(db_path, ticker="NVDA", sector="Technology", rsi=62.0, sector_rank=2):
    connection.execute(
        "INSERT INTO securities (ticker, name, sector, security_type, active, created_at, updated_at) "
        "VALUES (?,?,?,'equity',1,'2026-01-01','2026-01-01')",
        (ticker, ticker, sector), db_path=db_path,
    )
    connection.execute(
        "INSERT INTO security_trend (date, ticker, above_50ma, above_200ma, ma_alignment, rsi, macd_signal, rs_vs_sector) "
        "VALUES ('2026-09-01', ?, 1, 1, 1, ?, 'bullish', 1.05)",
        (ticker, rsi), db_path=db_path,
    )
    connection.execute(
        "INSERT INTO financials (ticker, period, period_type, report_date, ev_ebitda_ttm, revenue_growth_ttm) "
        "VALUES (?,'TTM','ttm','2026-08-01',45.2,0.62)",
        (ticker,), db_path=db_path,
    )
    connection.execute(
        "INSERT INTO sector_ranks (date, sector, rank) VALUES ('2026-09-01', ?, ?)",
        (sector, sector_rank), db_path=db_path,
    )


def test_store_thesis_writes_new_thesis_and_returns_cached_false(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    _seed_signal_row(db_path)
    with patch.object(config, "DB_PATH", db_path):
        result = write_tools.store_thesis("NVDA", "Strong momentum.", "2026-09-01")
    assert result["cached"] is False
    assert result["thesis_text"] == "Strong momentum."
    assert len(result["signal_hash"]) == 64  # sha256 hex digest length


def test_store_thesis_returns_cached_thesis_on_second_call_with_unchanged_signals(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    _seed_signal_row(db_path)
    with patch.object(config, "DB_PATH", db_path):
        first = write_tools.store_thesis("NVDA", "Strong momentum.", "2026-09-01")
        second = write_tools.store_thesis("NVDA", "A different thesis text.", "2026-09-01")
    assert second["cached"] is True
    assert second["thesis_text"] == "Strong momentum."
    assert second["signal_hash"] == first["signal_hash"]


def test_store_thesis_raises_when_ticker_has_no_signal_data(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    connection.execute(
        "INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at) "
        "VALUES ('ORPHAN','Orphan Co','equity',1,'2026-01-01','2026-01-01')",
        db_path=db_path,
    )
    with patch.object(config, "DB_PATH", db_path):
        with pytest.raises(ValueError):
            write_tools.store_thesis("ORPHAN", "Thesis text.", "2026-09-01")


def test_run_screener_now_calls_screener_and_returns_materialized_output(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    fake_shortlist = [{"ticker": "NVDA", "rank": 1}]
    with patch.object(config, "DB_PATH", db_path), \
         patch("mcp_server.tools.write_tools.screener.run", return_value=fake_shortlist) as mock_run:
        # screener.run() itself writes screener_runs (screener.py's
        # _write_screener_run) — simulate that side effect here since
        # screener.run is mocked out in this test.
        connection.execute(
            "INSERT INTO screener_runs (run_date, profile, shortlist_json, computed_at) "
            "VALUES ('2026-09-01','growth_momentum', ?, '2026-09-01T12:00:00Z')",
            ('[{"ticker": "NVDA", "rank": 1}]',), db_path=db_path,
        )
        result = write_tools.run_screener_now("growth_momentum", "2026-09-01")
    mock_run.assert_called_once_with("growth_momentum", "2026-09-01")
    assert result["shortlist"] == fake_shortlist
