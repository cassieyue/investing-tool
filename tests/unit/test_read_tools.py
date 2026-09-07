"""Unit tests for mcp_server/tools/read_tools.py."""
import json
from unittest.mock import patch

import config
from db import connection
from mcp_server.tools import read_tools


def _seed_security(db_path, ticker, sector="Technology"):
    connection.execute(
        "INSERT INTO securities (ticker, name, sector, security_type, active, created_at, updated_at) "
        "VALUES (?,?,?,'equity',1,'2026-01-01','2026-01-01')",
        (ticker, ticker, sector), db_path=db_path,
    )


def test_get_macro_regime_returns_latest_row_on_or_before_date(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    connection.execute(
        "INSERT INTO macro_signals (date, regime, regime_score, factors_used) VALUES (?,?,?,?)",
        ("2026-08-31", "Risk-On", 4, 5), db_path=db_path,
    )
    connection.execute(
        "INSERT INTO macro_signals (date, regime, regime_score, factors_used) VALUES (?,?,?,?)",
        ("2026-09-07", "Neutral", 3, 5), db_path=db_path,
    )
    with patch.object(config, "DB_PATH", db_path):
        result = read_tools.get_macro_regime("2026-09-01")
    assert result["date"] == "2026-08-31"
    assert result["regime"] == "Risk-On"


def test_get_macro_regime_returns_empty_dict_when_no_data(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    with patch.object(config, "DB_PATH", db_path):
        assert read_tools.get_macro_regime("2026-09-01") == {}


def test_get_sector_rankings_returns_all_sectors_ordered_by_rank(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    connection.execute(
        "INSERT INTO sector_ranks (date, sector, rank) VALUES ('2026-09-01','Energy',3)",
        db_path=db_path,
    )
    connection.execute(
        "INSERT INTO sector_ranks (date, sector, rank) VALUES ('2026-09-01','Technology',1)",
        db_path=db_path,
    )
    with patch.object(config, "DB_PATH", db_path):
        result = read_tools.get_sector_rankings("2026-09-01")
    assert [r["sector"] for r in result] == ["Technology", "Energy"]


def test_get_screener_output_reads_materialized_shortlist(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    shortlist = [{"ticker": "NVDA", "rank": 1}]
    connection.execute(
        "INSERT INTO screener_runs (run_date, profile, shortlist_json, computed_at) VALUES (?,?,?,?)",
        ("2026-09-01", "growth_momentum", json.dumps(shortlist), "2026-09-01T12:00:00Z"),
        db_path=db_path,
    )
    with patch.object(config, "DB_PATH", db_path):
        result = read_tools.get_screener_output("2026-09-01", "growth_momentum")
    assert result["shortlist"] == shortlist
    assert result["computed_at"] == "2026-09-01T12:00:00Z"


def test_get_screener_output_returns_empty_shortlist_when_no_run_exists(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    with patch.object(config, "DB_PATH", db_path):
        result = read_tools.get_screener_output("2026-09-01", "growth_momentum")
    assert result["shortlist"] == []
    assert result["computed_at"] is None


def test_get_signals_returns_latest_security_trend_row(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    _seed_security(db_path, "NVDA")
    connection.execute(
        "INSERT INTO security_trend (date, ticker, rsi) VALUES ('2026-09-01','NVDA',65.0)",
        db_path=db_path,
    )
    with patch.object(config, "DB_PATH", db_path):
        result = read_tools.get_signals("NVDA", "2026-09-05")
    assert result["rsi"] == 65.0


def test_get_financials_returns_latest_ttm_row(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    _seed_security(db_path, "NVDA")
    connection.execute(
        "INSERT INTO financials (ticker, period, period_type, report_date, revenue_growth_ttm) "
        "VALUES ('NVDA','TTM','ttm','2026-08-01',0.62)",
        db_path=db_path,
    )
    with patch.object(config, "DB_PATH", db_path):
        result = read_tools.get_financials("NVDA")
    assert result["revenue_growth_ttm"] == 0.62


def test_get_prices_returns_most_recent_n_oldest_first(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    _seed_security(db_path, "NVDA")
    for d, close in [("2026-08-01", 100.0), ("2026-08-02", 101.0), ("2026-08-03", 102.0)]:
        connection.execute(
            "INSERT INTO prices (ticker, date, adj_close) VALUES ('NVDA',?,?)",
            (d, close), db_path=db_path,
        )
    with patch.object(config, "DB_PATH", db_path):
        result = read_tools.get_prices("NVDA", limit=2)
    assert [r["date"] for r in result] == ["2026-08-02", "2026-08-03"]


def test_get_active_recommendations_excludes_closed_positions(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    _seed_security(db_path, "NVDA")
    _seed_security(db_path, "AMD")
    connection.execute(
        "INSERT INTO recommendations (ticker, entry_date, entry_price, exit_date) "
        "VALUES ('NVDA','2026-08-01',100.0,NULL)",
        db_path=db_path,
    )
    connection.execute(
        "INSERT INTO recommendations (ticker, entry_date, entry_price, exit_date) "
        "VALUES ('AMD','2026-07-01',50.0,'2026-08-01')",
        db_path=db_path,
    )
    with patch.object(config, "DB_PATH", db_path):
        result = read_tools.get_active_recommendations()
    assert [r["ticker"] for r in result] == ["NVDA"]


def test_get_pipeline_health_returns_undelivered_alerts_and_recent_jobs(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    connection.execute(
        "INSERT INTO alerts (date, ticker, alert_type, message, delivered) "
        "VALUES ('2026-09-01','NVDA','data_gap','missing price data',0)",
        db_path=db_path,
    )
    connection.execute(
        "INSERT INTO alerts (date, ticker, alert_type, message, delivered) "
        "VALUES ('2026-08-01','AMD','data_gap','old, already delivered',1)",
        db_path=db_path,
    )
    connection.execute(
        "INSERT INTO job_log (job_name, run_date, status, rows_processed, duration_ms) "
        "VALUES ('weekly','2026-09-01','success',500,12000)",
        db_path=db_path,
    )
    with patch.object(config, "DB_PATH", db_path):
        result = read_tools.get_pipeline_health()
    assert result["undelivered_alert_count"] == 1
    assert result["undelivered_alerts_by_type"] == {"data_gap": 1}
    assert len(result["undelivered_alerts"]) == 1
    assert result["undelivered_alerts"][0]["ticker"] == "NVDA"
    assert len(result["recent_jobs"]) == 1


def test_get_pipeline_health_caps_display_list_but_reports_full_count(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    for i in range(55):
        connection.execute(
            "INSERT INTO alerts (date, ticker, alert_type, message, delivered) "
            "VALUES ('2026-09-01', ?, 'data_gap', 'missing price data', 0)",
            (f"T{i:03d}",), db_path=db_path,
        )
    with patch.object(config, "DB_PATH", db_path):
        result = read_tools.get_pipeline_health()
    assert result["undelivered_alert_count"] == 55
    assert result["undelivered_alerts_by_type"] == {"data_gap": 55}
    assert len(result["undelivered_alerts"]) == 50
