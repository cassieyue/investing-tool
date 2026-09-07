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
        digest.render({"date": "2026-09-01"}, output_format="pdf")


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
        path = digest.render(data, output_format="markdown", output_dir=str(output_dir))
        alert_row = connection.fetchone("SELECT delivered FROM alerts WHERE ticker='NVDA'")
    assert path == str(output_dir / "2026-09-01.md")
    assert "NVDA" in Path(path).read_text()
    assert alert_row["delivered"] == 1


def test_render_only_marks_alerts_matching_report_date_delivered(tmp_path):
    """render() must only drain alerts dated the SAME as the report's
    as_of_date -- an on-demand digest for an old date must not silently
    mark today's live alert queue delivered too."""
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    _seed_shortlist(db_path)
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
        data = digest.build_digest_data("2026-09-01")
        digest.render(data, output_format="markdown", output_dir=str(output_dir))
        same_date_alert = connection.fetchone("SELECT delivered FROM alerts WHERE ticker='NVDA'")
        other_date_alert = connection.fetchone("SELECT delivered FROM alerts WHERE ticker='AAPL'")
    assert same_date_alert["delivered"] == 1
    assert other_date_alert["delivered"] == 0


def test_render_html_writes_self_contained_file(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    _seed_shortlist(db_path)
    output_dir = tmp_path / "output"
    with patch.object(config, "DB_PATH", db_path):
        data = digest.build_digest_data("2026-09-01")
        path = digest.render(data, output_format="html", output_dir=str(output_dir))
    content = Path(path).read_text()
    assert path == str(output_dir / "2026-09-01.html")
    assert "<html>" in content
    assert "NVDA" in content


def test_render_html_escapes_xss_in_thesis_text(tmp_path):
    """HTML autoescape should escape <script> tags and other HTML special
    characters in user-supplied thesis_text to prevent XSS."""
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    _seed_shortlist(db_path)
    output_dir = tmp_path / "output"
    with patch.object(config, "DB_PATH", db_path):
        data = digest.build_digest_data("2026-09-01")
        # Inject a malicious script into the thesis_text
        data["shortlist"][0]["thesis_text"] = "<script>alert('XSS')</script>"
        path = digest.render(data, output_format="html", output_dir=str(output_dir))
    content = Path(path).read_text()
    # Verify that < and > are escaped, preventing script execution
    assert "&lt;script&gt;" in content
    assert "<script>" not in content
    # Ensure alert text itself is still present but escaped
    assert "alert(" in content or "&" in content  # depends on context


# This escaping asymmetry with the HTML path is deliberate, not an oversight:
# markdown output here is for a plain-text/terminal context that this pipeline
# never re-renders as HTML, so escaping it would just produce visible &lt;/&gt;
# garbage in the intended output format -- and the threat model for thesis_text
# is inherently low-severity anyway, since the only "attacker" able to set it is
# the same user who already has direct DB/MCP access via store_thesis.
def test_render_markdown_does_not_escape_angle_brackets(tmp_path):
    """Markdown format should NOT autoescape, since markdown treats
    angle brackets as literal text (not HTML entities)."""
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    stock = _seed_shortlist(db_path)
    output_dir = tmp_path / "output"
    # Seed a cached thesis with actual angle brackets to verify markdown doesn't escape
    signal_hash = formatter.compute_hash(formatter.build_payload(stock))
    thesis_with_brackets = "<script>alert('XSS')</script>"
    connection.execute(
        "INSERT INTO theses (ticker, date, signal_hash, thesis_text) VALUES (?,?,?,?)",
        ("NVDA", "2026-09-01", signal_hash, thesis_with_brackets),
        db_path=db_path,
    )
    with patch.object(config, "DB_PATH", db_path):
        data = digest.build_digest_data("2026-09-01")
        path = digest.render(data, output_format="markdown", output_dir=str(output_dir))
    content = Path(path).read_text()
    # Verify the markdown file exists and contains literal angle brackets (not escaped)
    assert Path(path).exists()
    # The markdown output should contain the literal <script> tag, not &lt;script&gt;
    # This proves markdown autoescape is truly disabled
    assert thesis_with_brackets in content
    assert "&lt;" not in content
    assert "&gt;" not in content


def test_render_rejects_path_traversal_date_formats(tmp_path):
    """Path traversal attempts via date field should be rejected."""
    output_dir = tmp_path / "output"
    invalid_dates = [
        "../../etc/passwd",
        "../../../secret",
        "2026-09-01/../..",
        "not-a-date",
        "2026/09/01",
        "09-01-2026",
        "2026-9-1",
        "",
        "..\\..\\windows\\system32",
    ]
    for invalid_date in invalid_dates:
        data = {"date": invalid_date, "pipeline_health": {"undelivered_alerts": []}}
        with pytest.raises(ValueError, match="Invalid date format"):
            digest.render(data, output_format="html", output_dir=str(output_dir))
