"""Unit tests for reports/digest.py."""
import json
from pathlib import Path
from unittest.mock import patch

import pytest

import config
from ai import formatter
from db import connection
from reports import digest


def _seed_shortlist(db_path, ticker="NVDA"):
    connection.execute(
        "INSERT INTO securities (ticker, name, sector, security_type, active, created_at, updated_at) "
        "VALUES (?,?,?,'equity',1,'2026-01-01','2026-01-01')",
        (ticker, ticker, "Technology"), db_path=db_path,
    )
    stock = {
        "ticker": ticker, "sector": "Technology", "sector_rank": 2,
        "above_50ma": True, "above_200ma": True, "ma_alignment": True,
        "rsi": 62.3, "macd_signal": "bullish", "rs_vs_sector": 1.05,
        "ev_ebitda_ttm": 45.2, "revenue_growth_ttm": 0.62, "composite_score": 0.8,
        "rank": 1,
    }
    connection.execute(
        "INSERT INTO screener_runs (run_date, profile, shortlist_json, computed_at) VALUES (?,?,?,?)",
        ("2026-09-01", "growth_momentum", json.dumps([stock]), "2026-09-01T12:00:00Z"),
        db_path=db_path,
    )
    return stock


def test_build_digest_data_shows_placeholder_when_no_thesis_cached(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    _seed_shortlist(db_path)
    with patch.object(config, "DB_PATH", db_path):
        data = digest.build_digest_data("2026-09-01")
    assert data["shortlist"][0]["thesis_text"] == digest._NO_THESIS_YET


def test_build_digest_data_shows_cached_thesis_when_hash_matches(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    stock = _seed_shortlist(db_path)
    signal_hash = formatter.compute_hash(formatter.build_payload(stock))
    connection.execute(
        "INSERT INTO theses (ticker, date, signal_hash, thesis_text) VALUES (?,?,?,?)",
        ("NVDA", "2026-09-01", signal_hash, "Momentum is strong and broad-based."),
        db_path=db_path,
    )
    with patch.object(config, "DB_PATH", db_path):
        data = digest.build_digest_data("2026-09-01")
    assert data["shortlist"][0]["thesis_text"] == "Momentum is strong and broad-based."


def test_build_digest_data_thesis_alerts_and_earnings_flag_are_empty_for_now(tmp_path):
    """tracking/thesis_integrity.py and tracking/earnings_calendar.py don't
    exist yet (Week 9-10) -- these keys must exist and be empty, not
    missing or crashing."""
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    _seed_shortlist(db_path)
    with patch.object(config, "DB_PATH", db_path):
        data = digest.build_digest_data("2026-09-01")
    assert data["thesis_alerts"] == []
    assert data["shortlist"][0]["earnings_flag"] is None


def test_render_rejects_pdf_format():
    with pytest.raises(ValueError, match="pdf"):
        digest.render({"date": "2026-09-01"}, format="pdf")


def test_render_markdown_writes_file_and_marks_alerts_delivered(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    _seed_shortlist(db_path)
    connection.execute(
        "INSERT INTO alerts (date, ticker, alert_type, message, delivered) "
        "VALUES ('2026-09-01','NVDA','data_gap','missing price data',0)",
        db_path=db_path,
    )
    output_dir = tmp_path / "output"
    with patch.object(config, "DB_PATH", db_path):
        data = digest.build_digest_data("2026-09-01")
        path = digest.render(data, format="markdown", output_dir=str(output_dir))
        alert_row = connection.fetchone("SELECT delivered FROM alerts WHERE ticker='NVDA'")
    assert path == str(output_dir / "2026-09-01.md")
    assert "NVDA" in Path(path).read_text()
    assert alert_row["delivered"] == 1


def test_render_html_writes_self_contained_file(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    _seed_shortlist(db_path)
    output_dir = tmp_path / "output"
    with patch.object(config, "DB_PATH", db_path):
        data = digest.build_digest_data("2026-09-01")
        path = digest.render(data, format="html", output_dir=str(output_dir))
    content = Path(path).read_text()
    assert path == str(output_dir / "2026-09-01.html")
    assert "<html>" in content
    assert "NVDA" in content
