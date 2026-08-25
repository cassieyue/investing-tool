"""
News headline ingestion — fetches yf.Ticker(ticker).news and upserts into
news_headlines. Classification (sentiment/relevance) is NOT automated —
get_unclassified_headlines()/record_classification() exist to be called
interactively (e.g. by a Claude Code session on request), never from a job.
"""
import logging
from datetime import date

import yfinance as yf

from db import connection

logger = logging.getLogger(__name__)

_VALID_SENTIMENTS = ("positive", "negative", "neutral")

_INSERT_SQL = """
INSERT OR IGNORE INTO news_headlines
    (ticker, story_id, headline, summary, source, url, published_at, fetched_at)
VALUES (?, ?, ?, ?, ?, ?, ?, ?)
"""


def refresh(tickers: list[str]) -> dict:
    """
    For each ticker, fetch yf.Ticker(ticker).news and upsert any new stories.
    INSERT OR IGNORE on (ticker, story_id) means already-seen stories are
    silently skipped, not re-fetched or re-summarized — this makes refresh()
    safe to call every night with no staleness gate needed.
    Returns {inserted, skipped, failed}.
    """
    today = date.today().isoformat()
    inserted = skipped = 0
    failed = []

    for ticker in tickers:
        try:
            items = yf.Ticker(ticker).news or []
        except Exception as exc:
            logger.warning("news_ingestion failed for %s: %s", ticker, exc)
            failed.append(ticker)
            continue

        for item in items:
            content = item.get("content") or {}
            story_id = content.get("id") or item.get("id")
            title = content.get("title")
            if not story_id or not title:
                continue

            cursor = connection.execute(
                _INSERT_SQL,
                (
                    ticker,
                    story_id,
                    title,
                    content.get("summary"),
                    (content.get("provider") or {}).get("displayName"),
                    (content.get("canonicalUrl") or {}).get("url"),
                    content.get("pubDate"),
                    today,
                ),
            )
            if cursor.rowcount:
                inserted += 1
            else:
                skipped += 1

    logger.info(
        "news_ingestion.refresh: inserted=%d skipped=%d failed=%d",
        inserted, skipped, len(failed),
    )
    return {"inserted": inserted, "skipped": skipped, "failed": failed}


def get_unclassified_headlines(limit: int = 50) -> list[dict]:
    """
    Return up to `limit` rows where sentiment IS NULL, oldest published_at
    first. For interactive use: read these, classify each, then call
    record_classification() per row.
    """
    rows = connection.fetchall(
        """SELECT ticker, story_id, headline, summary, source, url, published_at
           FROM news_headlines
           WHERE sentiment IS NULL
           ORDER BY published_at ASC
           LIMIT ?""",
        (limit,),
    )
    return [dict(row) for row in rows]


def record_classification(ticker: str, story_id: str, sentiment: str, relevance: float) -> None:
    """
    Record a sentiment/relevance classification for one headline.
    sentiment must be one of 'positive'/'negative'/'neutral'.
    """
    if sentiment not in _VALID_SENTIMENTS:
        raise ValueError(
            f"Invalid sentiment {sentiment!r} — must be one of {_VALID_SENTIMENTS}"
        )
    connection.execute(
        """UPDATE news_headlines
           SET sentiment=?, relevance=?, classified_at=?
           WHERE ticker=? AND story_id=?""",
        (sentiment, relevance, date.today().isoformat(), ticker, story_id),
    )
