"""
Thesis cache layer. No automated generation — ADR-05 superseded
tech-spec.md §12's async-Anthropic-API design. Theses are only ever
written when a human/Claude Code session calls MCP's store_thesis
(mcp_server/tools/write_tools.py); this module is the cache that call
goes through. THESIS_SYSTEM_PROMPT is retained only so a future Claude
Code skill can read it when composing a thesis — nothing here calls it.
"""
from db import connection

THESIS_SYSTEM_PROMPT = """You are a systematic equity research analyst. Given structured quantitative signals
for a stock, write exactly 3 sentences covering:
1. The technical trend and momentum rationale
2. The fundamental support for the idea
3. The key risk to the thesis

Be specific. Reference the actual signal values. Do not hedge excessively.
Output only the 3 sentences — no headers, no bullet points."""


def check_cache(ticker: str, signal_hash: str) -> str | None:
    row = connection.fetchone(
        "SELECT thesis_text FROM theses WHERE ticker = ? AND signal_hash = ?",
        (ticker, signal_hash),
    )
    return row["thesis_text"] if row else None


def store(ticker: str, date: str, signal_hash: str, thesis_text: str) -> None:
    connection.execute(
        """INSERT OR REPLACE INTO theses (ticker, date, signal_hash, thesis_text)
           VALUES (?, ?, ?, ?)""",
        (ticker, date, signal_hash, thesis_text),
    )
