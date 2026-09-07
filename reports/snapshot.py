"""
Assembles the automated Monday snapshot (no AI theses — arch-design.md
§4 step 8) and renders it via Jinja2. Reuses
mcp_server/tools/read_tools.py's query functions directly (plain Python
imports — read_tools.py has no dependency on the `mcp` package, only
mcp_server/server.py does) instead of re-implementing the same SQL.
"""
from pathlib import Path

from jinja2 import Environment, FileSystemLoader

import config
from db import connection
from mcp_server.tools import read_tools
from reports._shared import validate_date

_TEMPLATES_DIR = Path(__file__).parent / "templates"
_OUTPUT_DIR = config.BASE_DIR / "reports" / "output"


def get_past_ideas(as_of_date: str) -> list[dict]:
    """Recommendations entered 21-35 days before as_of_date (~4 weeks)."""
    rows = connection.fetchall(
        """SELECT * FROM recommendations
           WHERE entry_date <= date(?, '-21 days')
             AND entry_date >= date(?, '-35 days')
           ORDER BY entry_date DESC""",
        (as_of_date, as_of_date), read_only=True,
    )
    return [dict(r) for r in rows]


def build_snapshot_data(as_of_date: str) -> dict:
    screener_output = read_tools.get_screener_output(as_of_date)
    return {
        "date": as_of_date,
        "macro": read_tools.get_macro_regime(as_of_date),
        "sectors": read_tools.get_sector_rankings(as_of_date),
        "shortlist": screener_output["shortlist"],
        "screener_computed_at": screener_output["computed_at"],
        "past_ideas": get_past_ideas(as_of_date),
        "pipeline_health": read_tools.get_pipeline_health(),
    }


def render(snapshot_data: dict, output_dir: str = None) -> str:
    # Validate date to prevent path traversal attacks
    validate_date(snapshot_data["date"])

    output_dir = Path(output_dir or _OUTPUT_DIR)
    output_dir.mkdir(parents=True, exist_ok=True)
    env = Environment(loader=FileSystemLoader(str(_TEMPLATES_DIR)))
    template = env.get_template("snapshot.md.j2")
    rendered = template.render(**snapshot_data)
    path = output_dir / f"{snapshot_data['date']}-snapshot.md"
    path.write_text(rendered)
    _mark_alerts_delivered(snapshot_data["date"])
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
