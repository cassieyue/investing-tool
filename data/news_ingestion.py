"""
News headline ingestion — fetches yf.Ticker(ticker).news and upserts into
news_headlines. Classification (sentiment/relevance) is NOT automated —
get_unclassified_headlines()/record_classification() exist to be called
interactively (e.g. by a Claude Code session on request), never from a job.
"""
import logging
import time
from datetime import date, timedelta

import yfinance as yf

from db import connection

logger = logging.getLogger(__name__)

_VALID_SENTIMENTS = ("positive", "negative", "neutral")
_VALID_EVENT_TYPES = (
    "earnings", "guidance", "ma", "regulatory", "litigation",
    "management", "analyst_rating", "product", "macro", "other",
)
_THROTTLE_SECS = 0.5

_INSERT_SQL = """
INSERT OR IGNORE INTO news_headlines
    (ticker, story_id, headline, summary, source, url, published_at, fetched_at)
VALUES (?, ?, ?, ?, ?, ?, ?, ?)
"""


def refresh(tickers: list[str], throttle_secs: float = _THROTTLE_SECS) -> dict:
    """
    For each ticker, fetch yf.Ticker(ticker).news and upsert any new stories.
    INSERT OR IGNORE on (ticker, story_id) means already-seen stories are
    silently skipped, not re-fetched or re-summarized — this makes refresh()
    safe to call every night with no staleness gate needed. The entire
    per-ticker body (fetch, item processing, DB writes) is wrapped in one
    try/except so a failure processing one ticker's items (a malformed
    item shape, a DB-level error) can't abort processing of the remaining
    tickers in the same call.
    Returns {inserted, skipped, failed}.
    """
    today = date.today().isoformat()
    inserted = skipped = 0
    failed = []

    for ticker in tickers:
        try:
            items = yf.Ticker(ticker).news or []
            for item in items:
                content = item.get("content") or {}
                story_id = content.get("id") or item.get("id")
                title = content.get("title")
                published_at = content.get("pubDate")
                if not story_id or not title or not published_at:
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
                        published_at,
                        today,
                    ),
                )
                if cursor.rowcount:
                    inserted += 1
                else:
                    skipped += 1
        except Exception as exc:
            logger.warning("news_ingestion failed for %s: %s", ticker, exc)
            failed.append(ticker)

        time.sleep(throttle_secs)

    logger.info(
        "news_ingestion.refresh: inserted=%d skipped=%d failed=%d",
        inserted, skipped, len(failed),
    )
    return {"inserted": inserted, "skipped": skipped, "failed": failed}


_DEFAULT_MAX_AGE_DAYS = 7


def get_unclassified_headlines(limit: int = 50, max_age_days: int = _DEFAULT_MAX_AGE_DAYS) -> list[dict]:
    """
    Return up to `limit` rows where sentiment IS NULL and published within
    the last max_age_days, oldest published_at first. Scoped to recent
    headlines so a classification backlog can't permanently block fresh
    news behind stale rows that are no longer worth acting on — since this
    is oldest-first, an unbounded query would let old unclassified rows
    pile up at the front forever if classification ever falls behind
    ingestion. Older rows simply age out of this queue; they aren't deleted.
    For interactive use: read these, classify each, then call
    record_classification() per row.
    """
    cutoff = (date.today() - timedelta(days=max_age_days)).isoformat()
    rows = connection.fetchall(
        """SELECT ticker, story_id, headline, summary, source, url, published_at
           FROM news_headlines
           WHERE sentiment IS NULL AND dismissed=0 AND published_at >= ?
           ORDER BY published_at ASC
           LIMIT ?""",
        (cutoff, limit),
    )
    return [dict(row) for row in rows]


def record_classification(
    ticker: str, story_id: str, sentiment: str, relevance: float,
    event_type: str, sentiment_score: float,
) -> None:
    """
    Record a full classification for one headline. sentiment must be one of
    'positive'/'negative'/'neutral'; event_type must be one of
    _VALID_EVENT_TYPES; relevance is 0.0-1.0; sentiment_score is -1.0 to 1.0
    (negative = bearish). Raises ValueError before any write if any field
    is invalid.
    """
    if sentiment not in _VALID_SENTIMENTS:
        raise ValueError(
            f"Invalid sentiment {sentiment!r} — must be one of {_VALID_SENTIMENTS}"
        )
    if event_type not in _VALID_EVENT_TYPES:
        raise ValueError(
            f"Invalid event_type {event_type!r} — must be one of {_VALID_EVENT_TYPES}"
        )
    if not (0.0 <= relevance <= 1.0):
        raise ValueError(
            f"Invalid relevance {relevance!r} — must be between 0.0 and 1.0"
        )
    if not (-1.0 <= sentiment_score <= 1.0):
        raise ValueError(
            f"Invalid sentiment_score {sentiment_score!r} — must be between -1.0 and 1.0"
        )
    connection.execute(
        """UPDATE news_headlines
           SET sentiment=?, relevance=?, event_type=?, sentiment_score=?, classified_at=?
           WHERE ticker=? AND story_id=?""",
        (sentiment, relevance, event_type, sentiment_score, date.today().isoformat(), ticker, story_id),
    )


def dismiss_headline(ticker: str, story_id: str) -> None:
    """
    Mark a headline as reviewed-and-not-relevant, without recording any
    sentiment/event_type/relevance — for headlines that are noise (e.g. a
    charity press release) rather than genuinely neutral investment news.
    """
    connection.execute(
        "UPDATE news_headlines SET dismissed=1, classified_at=? WHERE ticker=? AND story_id=?",
        (date.today().isoformat(), ticker, story_id),
    )
