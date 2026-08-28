"""
Unit tests for data/news_ingestion.py.
All yfinance calls are mocked and time.sleep is patched out — no network
access, no real throttle delay.
"""
from unittest.mock import MagicMock, patch

import pytest

import config
from db import connection


@pytest.fixture
def tmp_db(tmp_path):
    db_path = tmp_path / "test_research.db"
    connection.init_schema(db_path=str(db_path))
    with patch.object(config, "DB_PATH", str(db_path)):
        yield str(db_path)


def _seed_security(tmp_db, ticker):
    connection.execute(
        """INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at)
           VALUES (?, ?, 'equity', 1, '2026-01-01', '2026-01-01')""",
        (ticker, ticker),
        db_path=tmp_db,
    )


def _fake_news_item(story_id, title, summary="A summary.", source="Yahoo Finance",
                     url="https://example.com/story", pub_date="2026-08-24T12:00:00Z"):
    return {
        "id": story_id,
        "content": {
            "id": story_id,
            "title": title,
            "summary": summary,
            "pubDate": pub_date,
            "provider": {"displayName": source},
            "canonicalUrl": {"url": url},
        },
    }


def _fake_ticker(news_items: list) -> MagicMock:
    mock = MagicMock()
    mock.news = news_items
    return mock


def test_refresh_inserts_headlines_with_all_fields_mapped(tmp_db):
    import data.news_ingestion as mod
    _seed_security(tmp_db, "AAPL")
    item = _fake_news_item("story-1", "Apple unveils new Mac", summary="Details inside.",
                            source="Yahoo Finance", url="https://example.com/apple",
                            pub_date="2026-08-24T12:54:06Z")

    with patch.object(mod, "yf") as mock_yf, patch.object(mod, "time"):
        mock_yf.Ticker.return_value = _fake_ticker([item])
        result = mod.refresh(["AAPL"])

    assert result["inserted"] == 1
    assert result["skipped"] == 0
    assert result["failed"] == []
    row = connection.fetchone(
        "SELECT * FROM news_headlines WHERE ticker='AAPL' AND story_id='story-1'",
        db_path=tmp_db,
    )
    assert row["headline"] == "Apple unveils new Mac"
    assert row["summary"] == "Details inside."
    assert row["source"] == "Yahoo Finance"
    assert row["url"] == "https://example.com/apple"
    assert row["published_at"] == "2026-08-24T12:54:06Z"
    assert row["sentiment"] is None
    assert row["relevance"] is None
    assert row["classified_at"] is None


def test_refresh_is_idempotent_on_repeated_calls(tmp_db):
    """Calling refresh() twice with the same story must not duplicate or error."""
    import data.news_ingestion as mod
    _seed_security(tmp_db, "AAPL")
    item = _fake_news_item("story-1", "Apple unveils new Mac")

    with patch.object(mod, "yf") as mock_yf, patch.object(mod, "time"):
        mock_yf.Ticker.return_value = _fake_ticker([item])
        first = mod.refresh(["AAPL"])
        second = mod.refresh(["AAPL"])

    assert first["inserted"] == 1
    assert second["inserted"] == 0
    assert second["skipped"] == 1
    rows = connection.fetchall(
        "SELECT * FROM news_headlines WHERE ticker='AAPL' AND story_id='story-1'",
        db_path=tmp_db,
    )
    assert len(rows) == 1


def test_refresh_isolates_per_ticker_failure(tmp_db):
    """One ticker's yf.Ticker(...).news raising must not prevent other tickers from being processed."""
    import data.news_ingestion as mod
    _seed_security(tmp_db, "AAPL")
    _seed_security(tmp_db, "BROKEN")
    good_item = _fake_news_item("story-1", "Apple unveils new Mac")

    def _ticker_side_effect(ticker):
        if ticker == "BROKEN":
            raise Exception("network error")
        return _fake_ticker([good_item])

    with patch.object(mod, "yf") as mock_yf, patch.object(mod, "time"):
        mock_yf.Ticker.side_effect = _ticker_side_effect
        result = mod.refresh(["AAPL", "BROKEN"])

    assert result["inserted"] == 1
    assert result["failed"] == ["BROKEN"]
    row = connection.fetchone(
        "SELECT * FROM news_headlines WHERE ticker='AAPL' AND story_id='story-1'",
        db_path=tmp_db,
    )
    assert row is not None


def test_refresh_skips_item_with_no_story_id(tmp_db):
    """An item missing both content.id and a top-level id must be skipped, not crash the batch."""
    import data.news_ingestion as mod
    _seed_security(tmp_db, "AAPL")
    bad_item = {"content": {"title": "No id here", "pubDate": "2026-08-24T12:00:00Z"}}
    good_item = _fake_news_item("story-1", "Apple unveils new Mac")

    with patch.object(mod, "yf") as mock_yf, patch.object(mod, "time"):
        mock_yf.Ticker.return_value = _fake_ticker([bad_item, good_item])
        result = mod.refresh(["AAPL"])

    assert result["inserted"] == 1
    rows = connection.fetchall("SELECT * FROM news_headlines WHERE ticker='AAPL'", db_path=tmp_db)
    assert len(rows) == 1


def test_refresh_isolates_db_write_failure_not_just_fetch_failure(tmp_db):
    """
    Regression: the per-ticker try/except must cover item processing and DB
    writes, not only the network fetch. UNSEEDED is not in `securities`, so
    its INSERT trips the FOREIGN KEY constraint (SQLite's OR IGNORE resolution
    behaves as ABORT for FK errors). That must fail only that ticker — the
    later, properly-seeded ticker must still be inserted.
    """
    import data.news_ingestion as mod
    _seed_security(tmp_db, "AAPL")  # note: "UNSEEDED" deliberately NOT seeded
    bad_item = _fake_news_item("story-fk", "Story for an unknown ticker")
    good_item = _fake_news_item("story-1", "Apple unveils new Mac")

    def _ticker_side_effect(ticker):
        return _fake_ticker([bad_item] if ticker == "UNSEEDED" else [good_item])

    with patch.object(mod, "yf") as mock_yf, patch.object(mod, "time"):
        mock_yf.Ticker.side_effect = _ticker_side_effect
        result = mod.refresh(["UNSEEDED", "AAPL"])

    assert result["failed"] == ["UNSEEDED"]
    assert result["inserted"] == 1
    row = connection.fetchone(
        "SELECT * FROM news_headlines WHERE ticker='AAPL' AND story_id='story-1'",
        db_path=tmp_db,
    )
    assert row is not None
    assert connection.fetchone(
        "SELECT * FROM news_headlines WHERE ticker='UNSEEDED'", db_path=tmp_db
    ) is None


def test_refresh_skips_item_with_no_published_at(tmp_db):
    """
    published_at is NOT NULL in the schema. An item with a valid id/title but
    no pubDate must be an explicit skip, not an INSERT OR IGNORE-suppressed
    constraint violation masquerading as ordinary dedup.
    """
    import data.news_ingestion as mod
    _seed_security(tmp_db, "AAPL")
    no_date_item = _fake_news_item("story-nodate", "No pub date", pub_date=None)
    good_item = _fake_news_item("story-1", "Apple unveils new Mac")

    with patch.object(mod, "yf") as mock_yf, patch.object(mod, "time"):
        mock_yf.Ticker.return_value = _fake_ticker([no_date_item, good_item])
        result = mod.refresh(["AAPL"])

    assert result["inserted"] == 1
    assert result["skipped"] == 0
    assert result["failed"] == []
    rows = connection.fetchall(
        "SELECT * FROM news_headlines WHERE ticker='AAPL'", db_path=tmp_db
    )
    assert len(rows) == 1
    assert rows[0]["story_id"] == "story-1"


def test_refresh_throttles_between_tickers(tmp_db):
    """A sleep must happen once per ticker, on the success and failure paths alike."""
    import data.news_ingestion as mod
    _seed_security(tmp_db, "AAPL")
    _seed_security(tmp_db, "BROKEN")

    def _ticker_side_effect(ticker):
        if ticker == "BROKEN":
            raise Exception("network error")
        return _fake_ticker([_fake_news_item("story-1", "Apple unveils new Mac")])

    with patch.object(mod, "yf") as mock_yf, patch.object(mod, "time") as mock_time:
        mock_yf.Ticker.side_effect = _ticker_side_effect
        mod.refresh(["AAPL", "BROKEN"], throttle_secs=0.25)

    assert mock_time.sleep.call_count == 2
    mock_time.sleep.assert_called_with(0.25)


def _days_ago(n: int) -> str:
    from datetime import date, timedelta
    return (date.today() - timedelta(days=n)).isoformat() + "T00:00:00Z"


def test_get_unclassified_headlines_returns_oldest_first_and_respects_limit(tmp_db):
    import data.news_ingestion as mod
    _seed_security(tmp_db, "AAPL")
    connection.execute(
        """INSERT INTO news_headlines (ticker, story_id, headline, published_at, fetched_at)
           VALUES ('AAPL', 's2', 'Newer story', ?, '2026-08-24')""",
        (_days_ago(1),), db_path=tmp_db,
    )
    connection.execute(
        """INSERT INTO news_headlines (ticker, story_id, headline, published_at, fetched_at)
           VALUES ('AAPL', 's1', 'Older story', ?, '2026-08-24')""",
        (_days_ago(3),), db_path=tmp_db,
    )
    connection.execute(
        """INSERT INTO news_headlines
           (ticker, story_id, headline, published_at, fetched_at, sentiment, relevance, classified_at)
           VALUES ('AAPL', 's0', 'Already classified', ?, '2026-08-24', 'positive', 0.9, '2026-08-24')""",
        (_days_ago(4),), db_path=tmp_db,
    )

    result = mod.get_unclassified_headlines(limit=1)

    assert len(result) == 1
    assert result[0]["story_id"] == "s1"
    assert result[0]["headline"] == "Older story"


def test_get_unclassified_headlines_excludes_stories_older_than_max_age_days(tmp_db):
    """
    Oldest-first ordering means an unbounded query would let a classification
    backlog permanently block fresh news behind stale rows. A story older
    than max_age_days must not appear at all, regardless of limit.
    """
    import data.news_ingestion as mod
    _seed_security(tmp_db, "AAPL")
    connection.execute(
        """INSERT INTO news_headlines (ticker, story_id, headline, published_at, fetched_at)
           VALUES ('AAPL', 'stale', 'Eight days old', ?, '2026-08-24')""",
        (_days_ago(8),), db_path=tmp_db,
    )
    connection.execute(
        """INSERT INTO news_headlines (ticker, story_id, headline, published_at, fetched_at)
           VALUES ('AAPL', 'fresh', 'Six days old', ?, '2026-08-24')""",
        (_days_ago(6),), db_path=tmp_db,
    )

    result = mod.get_unclassified_headlines(limit=50)

    story_ids = [r["story_id"] for r in result]
    assert "fresh" in story_ids
    assert "stale" not in story_ids


def test_get_unclassified_headlines_max_age_days_is_configurable(tmp_db):
    import data.news_ingestion as mod
    _seed_security(tmp_db, "AAPL")
    connection.execute(
        """INSERT INTO news_headlines (ticker, story_id, headline, published_at, fetched_at)
           VALUES ('AAPL', 's1', 'Thirty days old', ?, '2026-08-24')""",
        (_days_ago(30),), db_path=tmp_db,
    )

    assert mod.get_unclassified_headlines(max_age_days=7) == []
    result = mod.get_unclassified_headlines(max_age_days=60)
    assert len(result) == 1
    assert result[0]["story_id"] == "s1"


def test_record_classification_writes_sentiment_relevance_event_type_score_and_timestamp(tmp_db):
    import data.news_ingestion as mod
    _seed_security(tmp_db, "AAPL")
    connection.execute(
        """INSERT INTO news_headlines (ticker, story_id, headline, published_at, fetched_at)
           VALUES ('AAPL', 's1', 'Some story', '2026-08-20T00:00:00Z', '2026-08-24')""",
        db_path=tmp_db,
    )

    mod.record_classification("AAPL", "s1", "positive", 0.85, "earnings", 0.6)

    row = connection.fetchone(
        """SELECT sentiment, relevance, event_type, sentiment_score, classified_at
           FROM news_headlines WHERE ticker='AAPL' AND story_id='s1'""",
        db_path=tmp_db,
    )
    assert row["sentiment"] == "positive"
    assert row["relevance"] == pytest.approx(0.85)
    assert row["event_type"] == "earnings"
    assert row["sentiment_score"] == pytest.approx(0.6)
    assert row["classified_at"] is not None


def test_record_classification_rejects_invalid_sentiment(tmp_db):
    import data.news_ingestion as mod
    _seed_security(tmp_db, "AAPL")
    connection.execute(
        """INSERT INTO news_headlines (ticker, story_id, headline, published_at, fetched_at)
           VALUES ('AAPL', 's1', 'Some story', '2026-08-20T00:00:00Z', '2026-08-24')""",
        db_path=tmp_db,
    )

    with pytest.raises(ValueError, match="sentiment"):
        mod.record_classification("AAPL", "s1", "bullish", 0.5, "earnings", 0.3)

    row = connection.fetchone(
        "SELECT sentiment FROM news_headlines WHERE ticker='AAPL' AND story_id='s1'",
        db_path=tmp_db,
    )
    assert row["sentiment"] is None


def test_record_classification_rejects_invalid_event_type(tmp_db):
    import data.news_ingestion as mod
    _seed_security(tmp_db, "AAPL")
    connection.execute(
        """INSERT INTO news_headlines (ticker, story_id, headline, published_at, fetched_at)
           VALUES ('AAPL', 's1', 'Some story', '2026-08-20T00:00:00Z', '2026-08-24')""",
        db_path=tmp_db,
    )

    with pytest.raises(ValueError, match="event_type"):
        mod.record_classification("AAPL", "s1", "positive", 0.5, "rumor", 0.3)

    row = connection.fetchone(
        "SELECT event_type FROM news_headlines WHERE ticker='AAPL' AND story_id='s1'",
        db_path=tmp_db,
    )
    assert row["event_type"] is None


def test_record_classification_rejects_out_of_range_sentiment_score(tmp_db):
    import data.news_ingestion as mod
    _seed_security(tmp_db, "AAPL")
    connection.execute(
        """INSERT INTO news_headlines (ticker, story_id, headline, published_at, fetched_at)
           VALUES ('AAPL', 's1', 'Some story', '2026-08-20T00:00:00Z', '2026-08-24')""",
        db_path=tmp_db,
    )

    with pytest.raises(ValueError, match="sentiment_score"):
        mod.record_classification("AAPL", "s1", "positive", 0.5, "earnings", 1.5)
    with pytest.raises(ValueError, match="sentiment_score"):
        mod.record_classification("AAPL", "s1", "positive", 0.5, "earnings", -1.5)

    row = connection.fetchone(
        "SELECT sentiment_score FROM news_headlines WHERE ticker='AAPL' AND story_id='s1'",
        db_path=tmp_db,
    )
    assert row["sentiment_score"] is None


def test_record_classification_rejects_out_of_range_relevance(tmp_db):
    import data.news_ingestion as mod
    _seed_security(tmp_db, "AAPL")
    connection.execute(
        """INSERT INTO news_headlines (ticker, story_id, headline, published_at, fetched_at)
           VALUES ('AAPL', 's1', 'Some story', '2026-08-20T00:00:00Z', '2026-08-24')""",
        db_path=tmp_db,
    )

    with pytest.raises(ValueError, match="relevance"):
        mod.record_classification("AAPL", "s1", "positive", 1.5, "earnings", 0.3)
    with pytest.raises(ValueError, match="relevance"):
        mod.record_classification("AAPL", "s1", "positive", -0.1, "earnings", 0.3)

    row = connection.fetchone(
        "SELECT sentiment, relevance, classified_at FROM news_headlines WHERE ticker='AAPL' AND story_id='s1'",
        db_path=tmp_db,
    )
    assert row["relevance"] is None
    assert row["sentiment"] is None
    assert row["classified_at"] is None


def test_dismiss_headline_sets_dismissed_and_classified_at(tmp_db):
    import data.news_ingestion as mod
    _seed_security(tmp_db, "AAPL")
    connection.execute(
        """INSERT INTO news_headlines (ticker, story_id, headline, published_at, fetched_at)
           VALUES ('AAPL', 's1', 'Charity press release', '2026-08-20T00:00:00Z', '2026-08-24')""",
        db_path=tmp_db,
    )

    mod.dismiss_headline("AAPL", "s1")

    row = connection.fetchone(
        "SELECT dismissed, sentiment, event_type, classified_at FROM news_headlines WHERE ticker='AAPL' AND story_id='s1'",
        db_path=tmp_db,
    )
    assert row["dismissed"] == 1
    assert row["sentiment"] is None
    assert row["event_type"] is None
    assert row["classified_at"] is not None


def test_get_unclassified_headlines_excludes_dismissed(tmp_db):
    import data.news_ingestion as mod
    _seed_security(tmp_db, "AAPL")
    connection.execute(
        """INSERT INTO news_headlines (ticker, story_id, headline, published_at, fetched_at)
           VALUES ('AAPL', 'kept', 'Real news', ?, '2026-08-24')""",
        (_days_ago(1),), db_path=tmp_db,
    )
    connection.execute(
        """INSERT INTO news_headlines (ticker, story_id, headline, published_at, fetched_at)
           VALUES ('AAPL', 'noise', 'Charity press release', ?, '2026-08-24')""",
        (_days_ago(2),), db_path=tmp_db,
    )

    mod.dismiss_headline("AAPL", "noise")
    result = mod.get_unclassified_headlines(limit=50)

    story_ids = [r["story_id"] for r in result]
    assert "kept" in story_ids
    assert "noise" not in story_ids


def test_refresh_handles_content_none_gracefully(tmp_db):
    """Regression: item with content=None must not crash the batch. Must continue processing."""
    import data.news_ingestion as mod
    _seed_security(tmp_db, "AAPL")
    # Item with content=None (a real case from yfinance/Yahoo API)
    bad_item = {"id": "story-none", "content": None}
    # Good item mixed in after
    good_item = _fake_news_item("story-1", "Apple unveils new Mac")

    with patch.object(mod, "yf") as mock_yf, patch.object(mod, "time"):
        mock_yf.Ticker.return_value = _fake_ticker([bad_item, good_item])
        result = mod.refresh(["AAPL"])

    # Batch must complete without raising; good item must be inserted
    assert result["inserted"] == 1
    assert result["failed"] == []
    row = connection.fetchone(
        "SELECT * FROM news_headlines WHERE ticker='AAPL' AND story_id='story-1'",
        db_path=tmp_db,
    )
    assert row is not None
    assert row["headline"] == "Apple unveils new Mac"
