"""Unit tests for reports/snapshot.py."""
from pathlib import Path
from unittest.mock import patch

import config
from db import connection
from reports import snapshot


def test_build_snapshot_data_assembles_all_sections(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    connection.execute(
        "INSERT INTO macro_signals (date, regime, regime_score, factors_used) VALUES ('2026-09-01','Risk-On',4,5)",
        db_path=db_path,
    )
    connection.execute(
        "INSERT INTO alerts (date, ticker, alert_type, message, delivered) "
        "VALUES ('2026-09-01','NVDA','data_gap','missing price data',0)",
        db_path=db_path,
    )
    with patch.object(config, "DB_PATH", db_path):
        data = snapshot.build_snapshot_data("2026-09-01")
    assert data["macro"]["regime"] == "Risk-On"
    assert data["shortlist"] == []
    assert len(data["pipeline_health"]["undelivered_alerts"]) == 1


def test_get_past_ideas_finds_recommendations_entered_around_four_weeks_ago(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    connection.execute(
        "INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at) "
        "VALUES ('NVDA','NVIDIA','equity',1,'2026-01-01','2026-01-01')",
        db_path=db_path,
    )
    connection.execute(
        "INSERT INTO recommendations (ticker, entry_date, entry_price) VALUES ('NVDA','2026-08-04',120.0)",
        db_path=db_path,
    )
    with patch.object(config, "DB_PATH", db_path):
        ideas = snapshot.get_past_ideas("2026-09-01")
    assert len(ideas) == 1
    assert ideas[0]["ticker"] == "NVDA"


def test_get_past_ideas_excludes_recent_and_stale_entries(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    connection.execute(
        "INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at) "
        "VALUES ('AAPL','Apple','equity',1,'2026-01-01','2026-01-01')",
        db_path=db_path,
    )
    connection.execute(
        "INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at) "
        "VALUES ('MSFT','Microsoft','equity',1,'2026-01-01','2026-01-01')",
        db_path=db_path,
    )
    # entered 3 days ago -- too recent to be a "~4 weeks ago" past idea
    connection.execute(
        "INSERT INTO recommendations (ticker, entry_date, entry_price) VALUES ('AAPL','2026-08-29',200.0)",
        db_path=db_path,
    )
    # entered 40 days ago -- too stale (exceeds 35-day boundary) to be a "~4 weeks ago" past idea
    connection.execute(
        "INSERT INTO recommendations (ticker, entry_date, entry_price) VALUES ('MSFT','2026-07-22',420.0)",
        db_path=db_path,
    )
    with patch.object(config, "DB_PATH", db_path):
        ideas = snapshot.get_past_ideas("2026-09-01")
    assert ideas == []


def test_render_writes_markdown_file_and_marks_alerts_delivered(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    connection.execute(
        "INSERT INTO alerts (date, ticker, alert_type, message, delivered) "
        "VALUES ('2026-09-01','NVDA','data_gap','missing price data',0)",
        db_path=db_path,
    )
    output_dir = tmp_path / "output"
    with patch.object(config, "DB_PATH", db_path):
        data = snapshot.build_snapshot_data("2026-09-01")
        path = snapshot.render(data, output_dir=str(output_dir))
        alert_row = connection.fetchone("SELECT delivered FROM alerts WHERE ticker='NVDA'")
    assert path == str(output_dir / "2026-09-01-snapshot.md")
    assert Path(path).exists()
    assert "2026-09-01" in Path(path).read_text()
    assert alert_row["delivered"] == 1


def test_render_only_marks_alerts_matching_report_date_delivered(tmp_path):
    """render() must only drain alerts dated the SAME as the report's
    as_of_date -- an on-demand report for an old date must not silently
    mark today's live alert queue delivered too."""
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    connection.execute(
        "INSERT INTO alerts (date, ticker, alert_type, message, delivered) "
        "VALUES ('2026-09-01','NVDA','data_gap','missing price data',0)",
        db_path=db_path,
    )
    connection.execute(
        "INSERT INTO alerts (date, ticker, alert_type, message, delivered) "
        "VALUES ('2026-09-02','AAPL','data_gap','missing price data',0)",
        db_path=db_path,
    )
    output_dir = tmp_path / "output"
    with patch.object(config, "DB_PATH", db_path):
        data = snapshot.build_snapshot_data("2026-09-01")
        snapshot.render(data, output_dir=str(output_dir))
        same_date_alert = connection.fetchone("SELECT delivered FROM alerts WHERE ticker='NVDA'")
        other_date_alert = connection.fetchone("SELECT delivered FROM alerts WHERE ticker='AAPL'")
    assert same_date_alert["delivered"] == 1
    assert other_date_alert["delivered"] == 0


def test_render_rejects_path_traversal_date_formats(tmp_path):
    """Verify render() raises ValueError for invalid date formats (including path traversal attempts)."""
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    output_dir = tmp_path / "output"

    invalid_dates = [
        "../../etc/passwd",
        "2026-09-01/../../etc/passwd",
        "../../../../../../../etc/passwd",
        "not-a-date",
        "2026/09/01",
        "09-01-2026",
        "2026-9-1",
        "2026-09-1",
        "2026-09-01-extra",
    ]

    with patch.object(config, "DB_PATH", db_path):
        for invalid_date in invalid_dates:
            data = snapshot.build_snapshot_data("2026-09-01")
            data["date"] = invalid_date
            try:
                snapshot.render(data, output_dir=str(output_dir))
                assert False, f"Expected ValueError for date {invalid_date!r}"
            except ValueError as e:
                assert "Invalid date format" in str(e)
