"""
Assembles the full on-demand digest (MD/HTML) — same underlying data as
snapshot.py, plus cached AI theses looked up by current signal hash
(ADR-05: digest never generates a thesis itself, only displays what's
already cached via MCP's store_thesis). thesis_alerts and per-ticker
earnings_flag are always empty for now -- tracking/thesis_integrity.py
and tracking/earnings_calendar.py don't exist yet (dev-plan.md Week
9-10); build_digest_data degrades gracefully rather than failing, so
this module needs no changes once those modules land -- they'll
populate the same keys this already returns.
"""
from pathlib import Path

from jinja2 import Environment, FileSystemLoader

import config
from ai import formatter, thesis
from db import connection
from mcp_server.tools import read_tools
from reports import snapshot
from reports._shared import validate_date

_TEMPLATES_DIR = Path(__file__).parent / "templates"
_OUTPUT_DIR = config.BASE_DIR / "reports" / "output"

_NO_THESIS_YET = "[No thesis yet — ask Claude Code to generate one for this ticker.]"


def _thesis_for(stock: dict) -> str:
    payload = formatter.build_payload(stock)
    signal_hash = formatter.compute_hash(payload)
    cached = thesis.check_cache(stock["ticker"], signal_hash)
    return cached if cached is not None else _NO_THESIS_YET


def build_digest_data(as_of_date: str) -> dict:
    screener_output = read_tools.get_screener_output(as_of_date)
    shortlist = []
    for stock in screener_output["shortlist"]:
        enriched = dict(stock)
        enriched["thesis_text"] = _thesis_for(stock)
        enriched["earnings_flag"] = None  # tracking/earnings_calendar.py: Week 9-10
        shortlist.append(enriched)

    return {
        "date": as_of_date,
        "macro": read_tools.get_macro_regime(as_of_date),
        "sectors": read_tools.get_sector_rankings(as_of_date),
        "shortlist": shortlist,
        "screener_computed_at": screener_output["computed_at"],
        "past_ideas": snapshot.get_past_ideas(as_of_date),
        "thesis_alerts": [],  # tracking/thesis_integrity.py: Week 9-10
        "pipeline_health": read_tools.get_pipeline_health(),
    }


def render(digest_data: dict, output_format: str, output_dir: str = None) -> str:
    if output_format not in ("markdown", "html"):
        raise ValueError(
            f"Unsupported format {output_format!r} — 'pdf' is deferred (weasyprint "
            "not installed; needs libpango/libcairo system libs, see ADR-04)"
        )
    # Validate date to prevent path traversal attacks
    validate_date(digest_data["date"])

    output_dir = Path(output_dir or _OUTPUT_DIR)
    output_dir.mkdir(parents=True, exist_ok=True)
    # Enable autoescape for HTML format only to prevent XSS via user-supplied thesis_text
    autoescape = (output_format == "html")
    env = Environment(
        loader=FileSystemLoader(str(_TEMPLATES_DIR)),
        autoescape=autoescape,
    )
    template_name = "digest.md.j2" if output_format == "markdown" else "digest.html.j2"
    ext = "md" if output_format == "markdown" else "html"
    template = env.get_template(template_name)
    rendered = template.render(**digest_data)
    path = output_dir / f"{digest_data['date']}.{ext}"
    path.write_text(rendered)
    _mark_alerts_delivered(digest_data["date"])
    return str(path)


def _mark_alerts_delivered(report_date: str) -> None:
    """Marks delivered only the alerts whose OWN date matches report_date --
    not "whatever happened to be undelivered when this report was built."
    This prevents an on-demand digest for an old date from silently
    draining today's live alert queue (a cross-report race the previous
    implementation had), and decouples marking from get_pipeline_health's
    capped display list -- so this correctly drains however many alerts
    match report_date, not just the first 50 shown."""
    rows = connection.fetchall(
        "SELECT id FROM alerts WHERE delivered = 0 AND date = ?",
        (report_date,), read_only=True,
    )
    if rows:
        connection.executemany(
            "UPDATE alerts SET delivered = 1 WHERE id = ?",
            [(r["id"],) for r in rows],
        )
