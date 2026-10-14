# Portfolio Dashboard — Plan 1 of 3: Ledger, Performance, Dashboard Shell

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Import the real brokerage account's transaction history into a ledger, and serve a live local dashboard at `http://127.0.0.1:8765/` that shows account value, time-weighted return vs SPY, drawdown, Sharpe (once there's enough history), win rates and a holdings table.

**Architecture:** A `transactions` table is the source of truth, filled only by a CLI importer that parses pasted brokerage activity text. Pure modules in `tracking/` derive lots, cash and the daily value series from the ledger plus the existing `prices` table on every request. `api/dashboard.py` turns that into JSON routes, and `api/server.py` also serves a static HTML/CSS/JS page that draws its charts as hand-written SVG.

**Tech Stack:** Python 3 stdlib `http.server`, sqlite3 (`db.connection`), pandas, PyYAML, pytest; vanilla JS + SVG; no new dependencies, no CDN.

**Spec:** `docs/superpowers/specs/2026-10-14-portfolio-dashboard-design.md` (this plan covers its build-order steps 1–2: Parts 1, 2 and the summary/performance/holdings slice of Part 6, plus the sleeve config from Part 3 because holdings show each ticker's sleeve). Plan 2 covers rebalance what-if + portfolio risk; Plan 3 covers monitoring, ops and the launchd agent.

## Global Constraints

- Run tests with `/Library/Frameworks/Python.framework/Versions/3.14/bin/python3 -m pytest` (written `$PY -m pytest` below; set `PY=/Library/Frameworks/Python.framework/Versions/3.14/bin/python3`). The default `python3` (miniconda) has no pytest; it does run the server.
- Run everything from the repo root `/Users/cassiayue/Documents/projects/investing-tool`.
- No new dependencies. Charts are hand-written SVG; no CDN or third-party script.
- The HTTP server stays GET-only and loopback-only; the existing Host-header guard stays first.
- API reads use `read_only=True` connections (ADR-08). Only `tracking/ledger.py` (called by the importer CLI) writes `transactions`.
- `amount` is stored exactly as the brokerage prints it; never recomputed from quantity × price.
- Holdings are valued at `close` (`COALESCE(close, adj_close)`); SPY at `adj_close`.
- Sharpe and volatility are `null` until 60 trading days of returns exist (`days_required: 60`).
- Static responses carry `Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'`.
- Test fixtures are synthetic. The user's real activity text lives only in the session scratchpad and the gitignored DB, never in git.
- Commit after each task and push to `origin main` (user preference: always push after committing). Commit messages end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **Activity dated after the latest close** (a trade placed today, before the nightly price run): it must count in today's value at the last known close and flag the day stale, not vanish or crash. Pinned in Task 6 (`test_activity_after_last_close_is_counted_and_stale`).
2. **A paste that starts mid-history** (a `Sold` whose `Bought` isn't in the ledger or the paste): the import must refuse and write nothing. Pinned in Task 5 (`test_oversell_aborts_with_no_writes`).
3. **Extra lines copied along with the records** (the page's column header, the `Total` cash line, blank lines): they must be ignored. Pinned in Task 2 (`test_ignores_header_and_total_lines`).
4. **Fresh DB with nothing imported**: every dashboard endpoint returns `{"empty": true}` and the page shows import instructions instead of erroring. Pinned in Task 8 (`test_empty_ledger_returns_empty_everywhere`).
5. **A held ticker with no price rows at all** (its backfill failed): it is valued at its last trade price and flagged stale, and the rest of the dashboard still renders. Pinned in Task 4 (`test_ticker_without_prices_uses_cost_and_is_stale`) and Task 6 (`test_ticker_without_any_close_uses_trade_price`).

## File Structure

| File | Responsibility |
|---|---|
| `db/schema.sql` (modify) | `transactions` table |
| `tracking/txn.py` | `Txn` dataclass, `TYPES`, `FLOW_TYPES`, `LedgerError` |
| `tracking/activity_parser.py` | activity text → `list[Txn]` (pure) |
| `tracking/ledger.py` | dedupe keys, insert (atomic), load, `split_new`, `last_import_at` |
| `tracking/holdings.py` | FIFO lots, cash, holdings rows, staleness, contributions (pure) |
| `tracking/import_activity.py` | CLI: parse → validate → register new tickers → insert → report |
| `config/sleeves.yaml` + `portfolio/sleeves.py` | sleeve targets config + validation, `sleeve_of` |
| `tracking/performance.py` | price loading, daily values, TWR, benchmark, drawdown, Sharpe, win rates, ranges |
| `api/dashboard.py` | `summary()`, `performance(range)`, `holdings()` JSON bodies |
| `api/routes.py` (modify) | dispatch `/dashboard/*`, `_range` validation |
| `api/server.py` (modify) | serve `/` and allowlisted `/static/*` with CSP |
| `api/static/dashboard.html`, `dashboard.css`, `dashboard.js` | the page |
| `tests/fixtures/__init__.py`, `tests/fixtures/activity_sample.py` | synthetic activity text |
| `tests/unit/test_schema_transactions.py`, `test_activity_parser.py`, `test_ledger.py`, `test_holdings.py`, `test_import_activity.py`, `test_sleeves.py`, `test_performance.py`, `test_dashboard_api.py`; `test_api_server.py` (modify) | tests |

---

### Task 1: `transactions` table

**Files:**
- Modify: `db/schema.sql` (append at end)
- Test: `tests/unit/test_schema_transactions.py`

**Interfaces:**
- Produces: table `transactions(id, date, type, ticker, quantity, price, amount, description, dedupe_key UNIQUE, imported_at)`, created by `connection.init_schema()`.

- [ ] **Step 1: Write the failing test**

```python
"""transactions table (docs/superpowers/specs/2026-10-14-portfolio-dashboard-design.md, Part 1)."""
import sqlite3

import pytest

from db import connection


@pytest.fixture
def db(tmp_path):
    path = str(tmp_path / "t.db")
    connection.init_schema(db_path=path)
    connection.execute(
        "INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at) "
        "VALUES ('VOO','Vanguard S&P 500 ETF','etf',1,'2026-01-01','2026-01-01')", db_path=path,
    )
    return path


def _insert(db, key, type_="buy", ticker="VOO"):
    connection.execute(
        "INSERT INTO transactions (date, type, ticker, quantity, price, amount, description, dedupe_key, imported_at) "
        "VALUES ('2026-03-04', ?, ?, 1, 100, -100, 'x', ?, '2026-03-04T00:00:00+00:00')",
        (type_, ticker, key), db_path=db,
    )


def test_columns(db):
    cols = [r["name"] for r in connection.fetchall("PRAGMA table_info(transactions)", db_path=db)]
    assert cols == ["id", "date", "type", "ticker", "quantity", "price", "amount",
                    "description", "dedupe_key", "imported_at"]


def test_dedupe_key_is_unique(db):
    _insert(db, "k1")
    with pytest.raises(sqlite3.IntegrityError):
        _insert(db, "k1")


def test_type_is_checked(db):
    with pytest.raises(sqlite3.IntegrityError):
        _insert(db, "k2", type_="transfer")


def test_ticker_must_exist_in_securities(db):
    with pytest.raises(sqlite3.IntegrityError):
        _insert(db, "k3", ticker="NOPE")


def test_init_schema_is_rerunnable(db):
    _insert(db, "k4")
    connection.init_schema(db_path=db)
    assert connection.fetchone("SELECT COUNT(*) AS n FROM transactions", db_path=db)["n"] == 1
```

- [ ] **Step 2: Run test to verify it fails**

Run: `$PY -m pytest tests/unit/test_schema_transactions.py -v`
Expected: FAIL with `sqlite3.OperationalError: no such table: transactions`

- [ ] **Step 3: Append the table to `db/schema.sql`**

```sql

-- Brokerage transaction ledger — source of truth for the portfolio dashboard
-- (docs/superpowers/specs/2026-10-14-portfolio-dashboard-design.md, Part 1).
-- Holdings, cash and realized P&L are derived from it, never stored.
-- Written only by tracking/import_activity.py.
CREATE TABLE IF NOT EXISTS transactions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    date        TEXT NOT NULL,                  -- ISO YYYY-MM-DD
    type        TEXT NOT NULL CHECK (type IN ('deposit','withdrawal','buy','sell','dividend','interest','fee')),
    ticker      TEXT REFERENCES securities(ticker),  -- NULL for cash events
    quantity    REAL,                           -- positive for buys and sells
    price       REAL,
    amount      REAL NOT NULL,                  -- signed cash effect exactly as the brokerage prints it
    description TEXT,
    dedupe_key  TEXT NOT NULL UNIQUE,           -- date|type|ticker|quantity|amount|seq
    imported_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_transactions_date ON transactions(date);
```

- [ ] **Step 4: Run test to verify it passes**

Run: `$PY -m pytest tests/unit/test_schema_transactions.py tests/unit/test_connection.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add db/schema.sql tests/unit/test_schema_transactions.py
git commit -m "feat: add transactions ledger table

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
git push origin main
```

---

### Task 2: Activity text parser

**Files:**
- Create: `tracking/txn.py`, `tracking/activity_parser.py`, `tests/fixtures/__init__.py` (empty), `tests/fixtures/activity_sample.py`
- Test: `tests/unit/test_activity_parser.py`

**Interfaces:**
- Produces: `Txn(date, type, ticker, quantity, price, amount, description="")` (frozen dataclass); `TYPES`; `FLOW_TYPES = ("deposit", "withdrawal")`; `LedgerError(Exception)`; `parse_activity(text: str) -> list[Txn]` (oldest first); `ParseError(ValueError)` with `.block: list[str]`; fixture constants `SAMPLE: str`, `SAMPLE_TXNS: list[Txn]`, `record(date, kind, desc, ticker, nums) -> list[str]`.

The brokerage page copies as text like this (tabs shown as `⇥`), newest first:

```
Total⇥880.44
keyboard_arrow_right⇥10/14/2026⇥
Actions menu

more_vert
Bought⇥
EXXONMOBIL HOLDINGS CORP UNSOLICITED TRADE
XOM
2.860⇥174.900⇥-500.21
```

After dropping blank lines, the noise tokens `keyboard_arrow_right` / `Actions menu` / `more_vert`, and the `Total` line, every record is exactly five lines: date, type, description, ticker (or `--`), and `quantity⇥price⇥amount` (`--` for missing). Interest records carry a pseudo-ticker (`MSBNK`) that is dropped.

- [ ] **Step 1: Create `tracking/txn.py`**

```python
"""One ledger row, shared by the activity parser, the ledger store and the pure calculators."""
from dataclasses import dataclass

TYPES = ("deposit", "withdrawal", "buy", "sell", "dividend", "interest", "fee")
FLOW_TYPES = ("deposit", "withdrawal")  # external cash flows; everything else is return


@dataclass(frozen=True)
class Txn:
    date: str               # ISO YYYY-MM-DD
    type: str               # one of TYPES
    ticker: str | None      # None for cash events
    quantity: float | None  # positive for buy and sell
    price: float | None
    amount: float           # signed cash effect as printed by the brokerage
    description: str = ""


class LedgerError(Exception):
    """The ledger is internally inconsistent, e.g. a sell larger than the shares held."""
```

- [ ] **Step 2: Create the synthetic fixture `tests/fixtures/activity_sample.py`** (and an empty `tests/fixtures/__init__.py`)

```python
"""Synthetic brokerage activity text in the real page's copy format (no real account data)."""
from tracking.txn import Txn


def record(date: str, kind: str, desc: str, ticker: str, nums: str) -> list[str]:
    return [f"keyboard_arrow_right\t{date}\t", "Actions menu", "", "more_vert", f"{kind}\t", desc, ticker, nums]


SAMPLE = "\n".join(
    ["Total\t821.52"]
    + record("03/10/2026", "Bought", "EXXONMOBIL HOLDINGS CORP UNSOLICITED TRADE", "XOM", "1.000\t100.000\t-100.00")
    + record("03/10/2026", "Bought", "EXXONMOBIL HOLDINGS CORP UNSOLICITED TRADE", "XOM", "1.000\t100.000\t-100.00")
    + record("03/09/2026", "Sold", "VANGUARD S&P 500 ETF UNSOLICITED TRADE", "VOO", "-2.000\t110.000\t220.00")
    + record("03/06/2026", "Dividend", "VANGUARD S&P 500 ETF", "VOO", "--\t--\t1.50")
    + record("03/05/2026", "Interest Income", "MORGAN STANLEY BANK N.A. (Period 02/01-02/28)", "MSBNK", "--\t--\t0.02")
    + record("03/04/2026", "Bought", "VANGUARD S&P 500 ETF UNSOLICITED TRADE", "VOO", "12.000\t100.000\t-1,200.00")
    + record("03/02/2026", "Online Transfer", "ACH DEPOSIT REFID:31460494395;", "--", "--\t--\t2,000.00")
)

XOM_BUY = Txn("2026-03-10", "buy", "XOM", 1.0, 100.0, -100.0, "EXXONMOBIL HOLDINGS CORP UNSOLICITED TRADE")
SAMPLE_TXNS = [
    Txn("2026-03-02", "deposit", None, None, None, 2000.0, "ACH DEPOSIT"),
    Txn("2026-03-04", "buy", "VOO", 12.0, 100.0, -1200.0, "VANGUARD S&P 500 ETF UNSOLICITED TRADE"),
    Txn("2026-03-05", "interest", None, None, None, 0.02, "MORGAN STANLEY BANK N.A. (Period 02/01-02/28)"),
    Txn("2026-03-06", "dividend", "VOO", None, None, 1.5, "VANGUARD S&P 500 ETF"),
    Txn("2026-03-09", "sell", "VOO", 2.0, 110.0, 220.0, "VANGUARD S&P 500 ETF UNSOLICITED TRADE"),
    XOM_BUY,
    XOM_BUY,
]
# cash = 2000 - 1200 + 0.02 + 1.50 + 220 - 100 - 100 = 821.52
```

- [ ] **Step 3: Write the failing tests `tests/unit/test_activity_parser.py`**

```python
"""tracking/activity_parser.py — brokerage activity text → Txn list."""
import pytest

from tests.fixtures.activity_sample import SAMPLE, SAMPLE_TXNS, record
from tracking.activity_parser import ParseError, parse_activity
from tracking.txn import Txn


def test_parses_sample_oldest_first():
    assert parse_activity(SAMPLE) == SAMPLE_TXNS


def test_amounts_sum_to_cash():
    assert sum(t.amount for t in parse_activity(SAMPLE)) == pytest.approx(821.52)


def test_ignores_header_and_total_lines():
    text = "Date\tActivity\tDescription\tSymbol\tQuantity\tPrice\tAmount\n\n" + SAMPLE + "\n\nTotal\t821.52\n"
    assert parse_activity(text) == SAMPLE_TXNS


def test_empty_text():
    assert parse_activity("") == []
    assert parse_activity("Total\t0.00\n\n") == []


def test_negative_transfer_is_withdrawal():
    text = "\n".join(record("03/02/2026", "Online Transfer", "ACH WITHDRAWAL REFID:9;", "--", "--\t--\t-250.00"))
    assert parse_activity(text) == [Txn("2026-03-02", "withdrawal", None, None, None, -250.0, "ACH WITHDRAWAL")]


def test_unknown_type_aborts_with_raw_block():
    text = "\n".join(record("03/02/2026", "Reinvestment", "VANGUARD S&P 500 ETF", "VOO", "0.010\t100.000\t-1.00"))
    with pytest.raises(ParseError) as exc:
        parse_activity(text)
    assert "unknown activity type: Reinvestment" in str(exc.value)
    assert exc.value.block[1] == "Reinvestment"


def test_record_with_wrong_line_count_aborts():
    lines = record("03/04/2026", "Bought", "VANGUARD S&P 500 ETF UNSOLICITED TRADE", "VOO", "1\t100\t-100.00")
    del lines[6]  # drop the ticker line
    with pytest.raises(ParseError, match="expected 5 lines"):
        parse_activity("\n".join(lines))


def test_buy_with_positive_amount_aborts():
    text = "\n".join(record("03/04/2026", "Bought", "X UNSOLICITED TRADE", "VOO", "1.000\t100.000\t100.00"))
    with pytest.raises(ParseError, match="sign"):
        parse_activity(text)


def test_bad_number_aborts():
    text = "\n".join(record("03/04/2026", "Bought", "X UNSOLICITED TRADE", "VOO", "1.000\tabc\t-100.00"))
    with pytest.raises(ParseError, match="not a number: abc"):
        parse_activity(text)


def test_invalid_ticker_aborts():
    text = "\n".join(record("03/06/2026", "Dividend", "SOMETHING", "--", "--\t--\t1.00"))
    with pytest.raises(ParseError, match="invalid ticker"):
        parse_activity(text)
```

- [ ] **Step 4: Run tests to verify they fail**

Run: `$PY -m pytest tests/unit/test_activity_parser.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'tracking.activity_parser'`

- [ ] **Step 5: Create `tracking/activity_parser.py`**

```python
"""
Parses the brokerage activity page copied as text
(docs/superpowers/specs/2026-10-14-portfolio-dashboard-design.md, Part 1).
Pure: text in, Txn list out, oldest first. A record it can't read raises
ParseError carrying the raw block, so the importer aborts with no writes.
"""
import re
from datetime import datetime

from tracking.txn import Txn

NOISE = {"keyboard_arrow_right", "Actions menu", "more_vert"}
DATE_RE = re.compile(r"^\d{2}/\d{2}/\d{4}$")
TICKER_RE = re.compile(r"^[A-Z][A-Z0-9.\-]{0,9}$")
REFID_RE = re.compile(r"\s*REFID:\S*")
TYPE_MAP = {"Bought": "buy", "Sold": "sell", "Dividend": "dividend", "Interest Income": "interest"}
TRANSFER = "Online Transfer"


class ParseError(ValueError):
    def __init__(self, message: str, block: list[str]):
        super().__init__(f"{message}\n--- record ---\n" + "\n".join(block))
        self.block = block


def _clean_lines(text: str) -> list[str]:
    """Tab-split each line, drop UI noise tokens, blank lines and the 'Total' cash line."""
    lines = []
    for raw in text.splitlines():
        tokens = [t.strip() for t in raw.split("\t")]
        tokens = [t for t in tokens if t and t not in NOISE]
        if tokens and tokens[0] != "Total":
            lines.append("\t".join(tokens))
    return lines


def _split_records(lines: list[str]) -> list[list[str]]:
    """Each record starts at a MM/DD/YYYY line; lines before the first one (a copied header) are ignored."""
    records: list[list[str]] = []
    for line in lines:
        if DATE_RE.match(line):
            records.append([line])
        elif records:
            records[-1].append(line)
    return records


def _number(token: str, block: list[str]) -> float | None:
    if token == "--":
        return None
    try:
        return float(token.replace(",", ""))
    except ValueError:
        raise ParseError(f"not a number: {token}", block) from None


def _parse_record(block: list[str]) -> Txn:
    if len(block) != 5:
        raise ParseError(f"expected 5 lines, got {len(block)}", block)
    date_s, kind, desc, ticker, nums = block
    parts = nums.split("\t")
    if len(parts) != 3:
        raise ParseError("expected 'quantity price amount' on the last line", block)
    qty, price, amount = (_number(p, block) for p in parts)
    if amount is None:
        raise ParseError("missing amount", block)
    date = datetime.strptime(date_s, "%m/%d/%Y").date().isoformat()
    description = REFID_RE.sub("", desc).strip()

    if kind == TRANSFER:
        return Txn(date, "deposit" if amount > 0 else "withdrawal", None, None, None, amount, description)
    if kind not in TYPE_MAP:
        raise ParseError(f"unknown activity type: {kind}", block)
    txn_type = TYPE_MAP[kind]
    if txn_type == "interest":
        return Txn(date, "interest", None, None, None, amount, description)
    if not TICKER_RE.match(ticker):
        raise ParseError(f"invalid ticker: {ticker}", block)
    if txn_type == "dividend":
        return Txn(date, "dividend", ticker, None, None, amount, description)
    if qty is None or price is None or qty == 0:
        raise ParseError("trade without quantity or price", block)
    if (txn_type == "buy") != (amount < 0):
        raise ParseError(f"amount sign doesn't match a {kind} record", block)
    return Txn(date, txn_type, ticker, abs(qty), price, amount, description)


def parse_activity(text: str) -> list[Txn]:
    """All records, oldest first. The page lists newest first, so reverse, then stable-sort by date."""
    txns = [_parse_record(block) for block in _split_records(_clean_lines(text))]
    return sorted(reversed(txns), key=lambda t: t.date)
```

- [ ] **Step 6: Run tests to verify they pass**

Run: `$PY -m pytest tests/unit/test_activity_parser.py -v`
Expected: PASS (10 tests)

- [ ] **Step 7: Commit**

```bash
git add tracking/txn.py tracking/activity_parser.py tests/fixtures/__init__.py tests/fixtures/activity_sample.py tests/unit/test_activity_parser.py
git commit -m "feat: parse brokerage activity text into ledger transactions

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
git push origin main
```

---

### Task 3: Ledger store

**Files:**
- Create: `tracking/ledger.py`
- Test: `tests/unit/test_ledger.py`

**Interfaces:**
- Consumes: `Txn` (Task 2), `transactions` table (Task 1), `data.security_master._upsert_instrument(conn, ticker, name, security_type, today)`.
- Produces: `dedupe_keys(txns) -> list[str]`; `insert_transactions(txns, new_securities=(), db_path=None, now=None) -> tuple[int, int]` (inserted, duplicates); `load_transactions(db_path=None, read_only=False) -> list[Txn]` (ordered by date, id); `split_new(txns, db_path=None) -> list[Txn]`; `last_import_at(db_path=None, read_only=False) -> str | None`.

- [ ] **Step 1: Write the failing tests**

```python
"""tracking/ledger.py — dedupe keys and the all-or-nothing transactions store."""
import sqlite3

import pytest

from db import connection
from tests.fixtures.activity_sample import SAMPLE_TXNS
from tracking import ledger
from tracking.txn import Txn


@pytest.fixture
def db(tmp_path):
    path = str(tmp_path / "t.db")
    connection.init_schema(db_path=path)
    for ticker in ("VOO", "XOM"):
        connection.execute(
            "INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at) "
            "VALUES (?,?,'equity',1,'2026-01-01','2026-01-01')", (ticker, ticker), db_path=path,
        )
    return path


def _count(db):
    return connection.fetchone("SELECT COUNT(*) AS n FROM transactions", db_path=db)["n"]


def test_dedupe_keys_number_identical_rows():
    keys = ledger.dedupe_keys(SAMPLE_TXNS)
    assert keys[0] == "2026-03-02|deposit|||2000.00|0"
    assert keys[1] == "2026-03-04|buy|VOO|12.000000|-1200.00|0"
    assert keys[-2] == "2026-03-10|buy|XOM|1.000000|-100.00|0"
    assert keys[-1] == "2026-03-10|buy|XOM|1.000000|-100.00|1"
    assert len(set(keys)) == len(keys)


def test_insert_then_reinsert_adds_nothing(db):
    assert ledger.insert_transactions(SAMPLE_TXNS, db_path=db) == (7, 0)
    assert ledger.insert_transactions(SAMPLE_TXNS, db_path=db) == (0, 7)
    assert _count(db) == 7


def test_load_round_trips_in_order(db):
    ledger.insert_transactions(SAMPLE_TXNS, db_path=db)
    assert ledger.load_transactions(db_path=db) == SAMPLE_TXNS
    assert ledger.load_transactions(db_path=db, read_only=True) == SAMPLE_TXNS


def test_insert_is_all_or_nothing(db):
    bad = SAMPLE_TXNS + [Txn("2026-03-11", "buy", "NOPE", 1.0, 1.0, -1.0, "unknown ticker")]
    with pytest.raises(sqlite3.IntegrityError):
        ledger.insert_transactions(bad, db_path=db)
    assert _count(db) == 0


def test_new_securities_are_registered_first(db):
    buy = Txn("2026-03-11", "buy", "ABC", 1.0, 5.0, -5.0, "ABC CORP UNSOLICITED TRADE")
    assert ledger.insert_transactions([buy], [("ABC", "Abc Corp", "equity")], db_path=db) == (1, 0)
    row = connection.fetchone("SELECT name, security_type, active FROM securities WHERE ticker='ABC'", db_path=db)
    assert (row["name"], row["security_type"], row["active"]) == ("Abc Corp", "equity", 1)


def test_split_new_returns_only_unstored(db):
    ledger.insert_transactions(SAMPLE_TXNS[:3], db_path=db)
    assert ledger.split_new(SAMPLE_TXNS, db_path=db) == SAMPLE_TXNS[3:]


def test_last_import_at(db):
    assert ledger.last_import_at(db_path=db) is None
    ledger.insert_transactions(SAMPLE_TXNS, db_path=db, now="2026-03-10T21:00:00+00:00")
    assert ledger.last_import_at(db_path=db) == "2026-03-10T21:00:00+00:00"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `$PY -m pytest tests/unit/test_ledger.py -v`
Expected: FAIL with `ImportError: cannot import name 'ledger' from 'tracking'`

- [ ] **Step 3: Create `tracking/ledger.py`**

```python
"""
The transactions ledger store. Writes happen only here, called by the
importer CLI (tracking/import_activity.py); the API reads through
load_transactions(read_only=True).
"""
from collections import Counter
from datetime import datetime, timezone

from data import security_master
from db import connection
from tracking.txn import Txn


def _base_key(t: Txn) -> str:
    qty = "" if t.quantity is None else f"{t.quantity:.6f}"
    return f"{t.date}|{t.type}|{t.ticker or ''}|{qty}|{t.amount:.2f}"


def dedupe_keys(txns: list[Txn]) -> list[str]:
    """Base key plus a sequence number counting identical rows in list order, so two
    identical same-day lots are both kept while re-importing the same history adds nothing."""
    seen: Counter[str] = Counter()
    keys = []
    for t in txns:
        base = _base_key(t)
        keys.append(f"{base}|{seen[base]}")
        seen[base] += 1
    return keys


def insert_transactions(txns: list[Txn], new_securities=(), db_path: str = None,
                        now: str = None) -> tuple[int, int]:
    """Insert in one DB transaction: everything lands or nothing does. new_securities are
    (ticker, name, security_type) rows registered first so the ticker foreign key holds.
    Returns (inserted, duplicates skipped)."""
    stamp = now or datetime.now(timezone.utc).isoformat(timespec="seconds")
    conn = connection.get_connection(db_path)
    try:
        inserted = 0
        with conn:  # commits on success, rolls back on any exception
            for ticker, name, security_type in new_securities:
                security_master._upsert_instrument(conn, ticker, name, security_type, stamp[:10])
            for t, key in zip(txns, dedupe_keys(txns)):
                cur = conn.execute(
                    """INSERT OR IGNORE INTO transactions
                       (date, type, ticker, quantity, price, amount, description, dedupe_key, imported_at)
                       VALUES (?,?,?,?,?,?,?,?,?)""",
                    (t.date, t.type, t.ticker, t.quantity, t.price, t.amount, t.description, key, stamp),
                )
                inserted += cur.rowcount
        return inserted, len(txns) - inserted
    finally:
        conn.close()


def load_transactions(db_path: str = None, read_only: bool = False) -> list[Txn]:
    rows = connection.fetchall(
        "SELECT date, type, ticker, quantity, price, amount, description FROM transactions ORDER BY date, id",
        db_path=db_path, read_only=read_only,
    )
    return [Txn(r["date"], r["type"], r["ticker"], r["quantity"], r["price"], r["amount"], r["description"] or "")
            for r in rows]


def split_new(txns: list[Txn], db_path: str = None) -> list[Txn]:
    """The txns whose dedupe key isn't stored yet (what an import would add)."""
    stored = {r["dedupe_key"] for r in connection.fetchall("SELECT dedupe_key FROM transactions", db_path=db_path)}
    return [t for t, key in zip(txns, dedupe_keys(txns)) if key not in stored]


def last_import_at(db_path: str = None, read_only: bool = False) -> str | None:
    row = connection.fetchone("SELECT MAX(imported_at) AS at FROM transactions", db_path=db_path, read_only=read_only)
    return row["at"]
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `$PY -m pytest tests/unit/test_ledger.py -v`
Expected: PASS (7 tests)

- [ ] **Step 5: Commit**

```bash
git add tracking/ledger.py tests/unit/test_ledger.py
git commit -m "feat: add all-or-nothing transactions ledger store with dedupe keys

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
git push origin main
```

---

### Task 4: Derived holdings

**Files:**
- Create: `tracking/holdings.py`
- Test: `tests/unit/test_holdings.py`

**Interfaces:**
- Consumes: `Txn`, `LedgerError` (Task 2).
- Produces:
  - `Lot(ticker, buy_date, quantity, cost)` (mutable dataclass; `cost` = dollars paid for the remaining quantity)
  - `ClosedLot(ticker, buy_date, sell_date, quantity, cost, proceeds)` with property `realized`
  - `build_lots(txns) -> tuple[list[Lot], list[ClosedLot]]`
  - `cash_balance(txns) -> float`
  - `is_stale(price_date: str | None, as_of: str | None) -> bool`
  - `holdings_rows(open_lots, latest: dict[str, tuple[str, float]], cash: float, sleeve_of: Callable[[str], str | None]) -> tuple[str | None, list[dict]]`, returning (as_of, rows sorted by value desc). Row keys: `ticker, sleeve, shares, cost, close, price_date, value, unrealized, unrealized_pct, weight, stale`.
  - `contributions(txns, rows, closed) -> dict[str, dict]`, per ticker `{realized, unrealized, dividends, total}`.

- [ ] **Step 1: Write the failing tests**

```python
"""tracking/holdings.py — FIFO lots, cash, holdings rows, contributions."""
import pytest

from tests.fixtures.activity_sample import SAMPLE_TXNS
from tracking import holdings as h
from tracking.txn import LedgerError, Txn


def _buy(date, ticker, qty, amount):
    return Txn(date, "buy", ticker, qty, -amount / qty, amount)


def _sell(date, ticker, qty, amount):
    return Txn(date, "sell", ticker, qty, amount / qty, amount)


def test_build_lots_on_sample():
    open_lots, closed = h.build_lots(SAMPLE_TXNS)
    assert [(l.ticker, l.quantity, l.cost) for l in open_lots] == [("VOO", 10.0, 1000.0), ("XOM", 1.0, 100.0), ("XOM", 1.0, 100.0)]
    assert len(closed) == 1
    c = closed[0]
    assert (c.ticker, c.buy_date, c.sell_date, c.quantity) == ("VOO", "2026-03-04", "2026-03-09", 2.0)
    assert c.cost == pytest.approx(200.0) and c.proceeds == pytest.approx(220.0) and c.realized == pytest.approx(20.0)


def test_fifo_spans_lots():
    txns = [_buy("2026-03-01", "A", 3, -30.0), _buy("2026-03-02", "A", 3, -60.0), _sell("2026-03-03", "A", 4, 100.0)]
    open_lots, closed = h.build_lots(txns)
    assert [(c.buy_date, c.quantity, round(c.cost, 6), round(c.proceeds, 6)) for c in closed] == [
        ("2026-03-01", 3, 30.0, 75.0), ("2026-03-02", 1, 20.0, 25.0)]
    assert [(l.buy_date, l.quantity, round(l.cost, 6)) for l in open_lots] == [("2026-03-02", 2, 40.0)]


def test_oversell_raises():
    with pytest.raises(LedgerError, match="exceeds shares held"):
        h.build_lots([_buy("2026-03-01", "A", 1, -10.0), _sell("2026-03-02", "A", 2, 25.0)])


def test_sell_with_no_buys_raises():
    with pytest.raises(LedgerError, match="sell of 2 A on 2026-03-02"):
        h.build_lots([_sell("2026-03-02", "A", 2, 25.0)])


def test_cash_balance():
    assert h.cash_balance(SAMPLE_TXNS) == 821.52


def test_is_stale():
    assert h.is_stale("2026-03-09", "2026-03-10") is True
    assert h.is_stale("2026-03-10", "2026-03-10") is False
    assert h.is_stale(None, "2026-03-10") is True


def _rows():
    open_lots, _ = h.build_lots(SAMPLE_TXNS)
    sleeves = {"VOO": "core", "XOM": "stocks"}
    return h.holdings_rows(open_lots, {"VOO": ("2026-03-10", 105.0)}, 821.52, sleeves.get)


def test_holdings_rows():
    as_of, rows = _rows()
    assert as_of == "2026-03-10"
    voo, xom = rows
    assert (voo["ticker"], voo["sleeve"], voo["price_date"], voo["stale"]) == ("VOO", "core", "2026-03-10", False)
    numeric = {k: voo[k] for k in ("shares", "cost", "close", "value", "unrealized", "unrealized_pct", "weight")}
    assert numeric == pytest.approx({"shares": 10.0, "cost": 1000.0, "close": 105.0, "value": 1050.0,
                                     "unrealized": 50.0, "unrealized_pct": 0.05, "weight": 1050.0 / 2071.52})
    assert xom["shares"] == 2.0 and xom["sleeve"] == "stocks"


def test_ticker_without_prices_uses_cost_and_is_stale():
    _, rows = _rows()
    xom = rows[1]
    assert (xom["close"], xom["value"], xom["unrealized"], xom["price_date"], xom["stale"]) == (100.0, 200.0, 0.0, None, True)


def test_no_open_lots():
    assert h.holdings_rows([], {}, 50.0, lambda t: None) == (None, [])


def test_contributions_add_up_to_dollar_gain():
    open_lots, closed = h.build_lots(SAMPLE_TXNS)
    _, rows = h.holdings_rows(open_lots, {"VOO": ("2026-03-10", 105.0)}, 821.52, lambda t: None)
    contrib = h.contributions(SAMPLE_TXNS, rows, closed)
    assert contrib["VOO"] == pytest.approx({"realized": 20.0, "unrealized": 50.0, "dividends": 1.5, "total": 71.5})
    assert contrib["XOM"]["total"] == pytest.approx(0.0)
    interest = sum(t.amount for t in SAMPLE_TXNS if t.type in ("interest", "fee"))
    dollar_gain = 821.52 + sum(r["value"] for r in rows) - 2000.0
    assert sum(c["total"] for c in contrib.values()) + interest == pytest.approx(dollar_gain)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `$PY -m pytest tests/unit/test_holdings.py -v`
Expected: FAIL with `ImportError: cannot import name 'holdings' from 'tracking'`

- [ ] **Step 3: Create `tracking/holdings.py`**

```python
"""
Derived holdings: FIFO lots, cash and realized P&L, recomputed from the
transactions ledger on every request and never stored
(docs/superpowers/specs/2026-10-14-portfolio-dashboard-design.md, Part 1).
Pure: callers pass Txn lists and prices in.
"""
from collections.abc import Callable
from dataclasses import dataclass

from tracking.txn import LedgerError, Txn

QTY_EPS = 1e-6


@dataclass
class Lot:
    ticker: str
    buy_date: str
    quantity: float
    cost: float  # dollars paid for the remaining quantity


@dataclass(frozen=True)
class ClosedLot:
    ticker: str
    buy_date: str
    sell_date: str
    quantity: float
    cost: float
    proceeds: float

    @property
    def realized(self) -> float:
        return self.proceeds - self.cost


def build_lots(txns: list[Txn]) -> tuple[list[Lot], list[ClosedLot]]:
    """FIFO-match each sell against the oldest open lots of its ticker, in ledger order."""
    open_lots: list[Lot] = []
    closed: list[ClosedLot] = []
    for t in txns:
        if t.type == "buy":
            open_lots.append(Lot(t.ticker, t.date, t.quantity, -t.amount))
        elif t.type == "sell":
            remaining = t.quantity
            for lot in open_lots:
                if remaining <= QTY_EPS:
                    break
                if lot.ticker != t.ticker or lot.quantity <= QTY_EPS:
                    continue
                take = min(remaining, lot.quantity)
                cost = lot.cost * take / lot.quantity
                closed.append(ClosedLot(t.ticker, lot.buy_date, t.date, take, cost, t.amount * take / t.quantity))
                lot.quantity -= take
                lot.cost -= cost
                remaining -= take
            if remaining > QTY_EPS:
                raise LedgerError(
                    f"sell of {t.quantity:g} {t.ticker} on {t.date} exceeds shares held by {remaining:g}")
    return [lot for lot in open_lots if lot.quantity > QTY_EPS], closed


def cash_balance(txns: list[Txn]) -> float:
    return round(sum(t.amount for t in txns), 2)


def is_stale(price_date: str | None, as_of: str | None) -> bool:
    """A close older than the as-of date (the newest close among holdings) is stale."""
    return price_date is None or (as_of is not None and price_date < as_of)


def holdings_rows(open_lots: list[Lot], latest: dict[str, tuple[str, float]], cash: float,
                  sleeve_of: Callable[[str], str | None]) -> tuple[str | None, list[dict]]:
    """One row per held ticker, priced at its latest close. A ticker with no close at
    all is valued at its average cost and flagged stale. Returns (as_of, rows by value desc)."""
    agg: dict[str, dict[str, float]] = {}
    for lot in open_lots:
        a = agg.setdefault(lot.ticker, {"shares": 0.0, "cost": 0.0})
        a["shares"] += lot.quantity
        a["cost"] += lot.cost
    dates = [latest[t][0] for t in agg if t in latest]
    as_of = max(dates) if dates else None
    rows = []
    for ticker, a in agg.items():
        price_date, close = latest.get(ticker, (None, a["cost"] / a["shares"]))
        value = a["shares"] * close
        rows.append({
            "ticker": ticker, "sleeve": sleeve_of(ticker), "shares": a["shares"], "cost": a["cost"],
            "close": close, "price_date": price_date, "value": value,
            "unrealized": value - a["cost"], "unrealized_pct": value / a["cost"] - 1 if a["cost"] else None,
            "weight": 0.0, "stale": is_stale(price_date, as_of),
        })
    total = sum(r["value"] for r in rows) + cash
    for r in rows:
        r["weight"] = r["value"] / total if total else 0.0
    rows.sort(key=lambda r: -r["value"])
    return as_of, rows


def contributions(txns: list[Txn], rows: list[dict], closed: list[ClosedLot]) -> dict[str, dict]:
    """Per ticker: realized + unrealized P&L + dividends. Their totals plus interest and fees
    equal the account's dollar gain (value − net deposits)."""
    out: dict[str, dict] = {}

    def entry(ticker: str) -> dict:
        return out.setdefault(ticker, {"realized": 0.0, "unrealized": 0.0, "dividends": 0.0})

    for c in closed:
        entry(c.ticker)["realized"] += c.realized
    for r in rows:
        entry(r["ticker"])["unrealized"] += r["unrealized"]
    for t in txns:
        if t.type == "dividend":
            entry(t.ticker)["dividends"] += t.amount
    for e in out.values():
        e["total"] = e["realized"] + e["unrealized"] + e["dividends"]
    return out
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `$PY -m pytest tests/unit/test_holdings.py -v`
Expected: PASS (11 tests)

- [ ] **Step 5: Commit**

```bash
git add tracking/holdings.py tests/unit/test_holdings.py
git commit -m "feat: derive FIFO lots, cash, holdings and contributions from the ledger

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
git push origin main
```

---

### Task 5: Importer CLI

**Files:**
- Create: `tracking/import_activity.py`
- Test: `tests/unit/test_import_activity.py`

**Interfaces:**
- Consumes: `parse_activity`, `ParseError` (Task 2); `insert_transactions`, `load_transactions`, `split_new` (Task 3); `build_lots`, `cash_balance` (Task 4); `data.price_ingestion.bulk_load(tickers, years=5) -> {"loaded": int, "failed": list[str]}`.
- Produces: `main(argv=None, stdin=None, stdout=None, lookup=yfinance_lookup, backfill=backfill_prices, db_path=None) -> int`. Exit codes: 0 ok · 1 cash mismatch · 2 unreadable paste or inconsistent ledger · 3 ticker lookup failed. Run as `pbpaste | python3 -m tracking.import_activity [--dry-run] [--expect-cash N]`.

- [ ] **Step 1: Write the failing tests**

```python
"""tracking/import_activity.py — the paste-to-ledger CLI."""
import io

import pytest

from db import connection
from tests.fixtures.activity_sample import SAMPLE, record
from tracking import import_activity


@pytest.fixture
def db(tmp_path):
    path = str(tmp_path / "t.db")
    connection.init_schema(db_path=path)
    connection.execute(
        "INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at) "
        "VALUES ('VOO','Vanguard S&P 500 ETF','etf',1,'2026-01-01','2026-01-01')", db_path=path,
    )
    return path


class Calls:
    def __init__(self):
        self.backfilled = []

    def lookup(self, ticker):
        return f"{ticker} Corp", "equity"

    def backfill(self, tickers):
        self.backfilled.append(list(tickers))
        return []


def _run(db, text, *argv, calls=None, lookup=None):
    calls = calls or Calls()
    out = io.StringIO()
    code = import_activity.main(list(argv), stdin=io.StringIO(text), stdout=out,
                                lookup=lookup or calls.lookup, backfill=calls.backfill, db_path=db)
    return code, out.getvalue(), calls


def _count(db):
    return connection.fetchone("SELECT COUNT(*) AS n FROM transactions", db_path=db)["n"]


def test_dry_run_writes_nothing(db):
    code, out, _ = _run(db, SAMPLE, "--dry-run")
    assert code == 0
    assert "7 transactions parsed" in out
    assert "2026-03-04  buy" in out
    assert _count(db) == 0


def test_import_registers_new_ticker_and_reports_cash(db):
    code, out, calls = _run(db, SAMPLE)
    assert code == 0
    assert "7 new, 0 duplicates skipped" in out
    assert "Ledger cash: $821.52 · open cost: $1,200.00" in out
    assert calls.backfilled == [["XOM"]]
    assert connection.fetchone("SELECT name FROM securities WHERE ticker='XOM'", db_path=db)["name"] == "XOM Corp"


def test_reimport_adds_nothing_and_skips_backfill(db):
    _run(db, SAMPLE)
    code, out, calls = _run(db, SAMPLE)
    assert code == 0
    assert "0 new, 7 duplicates skipped" in out
    assert calls.backfilled == []
    assert _count(db) == 7


def test_expect_cash(db):
    assert _run(db, SAMPLE, "--expect-cash", "821.52")[0] == 0
    code, out, _ = _run(db, SAMPLE, "--expect-cash", "800")
    assert code == 1
    assert "does not match expected $800.00" in out


def test_oversell_aborts_with_no_writes(db):
    sold_only = "\n".join(record("03/09/2026", "Sold", "VANGUARD S&P 500 ETF UNSOLICITED TRADE", "VOO", "-2.000\t110.000\t220.00"))
    code, out, _ = _run(db, sold_only)
    assert code == 2
    assert "nothing imported" in out and "exceeds shares held" in out
    assert _count(db) == 0


def test_unreadable_paste_aborts(db):
    bad = "\n".join(record("03/02/2026", "Reinvestment", "X", "VOO", "1\t1\t-1.00"))
    code, out, _ = _run(db, bad)
    assert code == 2
    assert "unknown activity type: Reinvestment" in out
    assert _count(db) == 0


def test_lookup_failure_aborts(db):
    def fail(ticker):
        raise LookupError(f"{ticker}: unknown")
    code, out, _ = _run(db, SAMPLE, lookup=fail)
    assert code == 3
    assert "XOM: unknown" in out
    assert _count(db) == 0


def test_backfill_failure_is_a_warning(db):
    calls = Calls()
    calls.backfill = lambda tickers: list(tickers)
    code, out, _ = _run(db, SAMPLE, calls=calls)
    assert code == 0
    assert "Warning: no price history loaded for XOM" in out
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `$PY -m pytest tests/unit/test_import_activity.py -v`
Expected: FAIL with `ImportError: cannot import name 'import_activity' from 'tracking'`

- [ ] **Step 3: Create `tracking/import_activity.py`**

```python
"""
Import brokerage activity text into the transactions ledger
(docs/superpowers/specs/2026-10-14-portfolio-dashboard-design.md, Part 1).

    pbpaste | python3 -m tracking.import_activity [--dry-run] [--expect-cash 880.44]

All-or-nothing: a record it can't read, a ticker it can't look up, or a sell
larger than the shares held aborts the import with nothing written.
Exit codes: 0 ok · 1 cash mismatch · 2 unreadable paste or inconsistent ledger · 3 ticker lookup failed.
"""
import argparse
import sys

from db import connection
from tracking import holdings
from tracking.activity_parser import ParseError, parse_activity
from tracking.ledger import insert_transactions, load_transactions, split_new
from tracking.txn import LedgerError


def yfinance_lookup(ticker: str) -> tuple[str, str]:
    """(name, security_type) for a ticker the securities table doesn't know yet."""
    import yfinance as yf
    info = yf.Ticker(ticker).info or {}
    kind = {"EQUITY": "equity", "ETF": "etf"}.get(info.get("quoteType"))
    if kind is None:
        raise LookupError(f"{ticker}: unsupported or unknown quote type {info.get('quoteType')!r}")
    return info.get("longName") or info.get("shortName") or ticker, kind


def backfill_prices(tickers: list[str]) -> list[str]:
    """Load price history for newly added tickers; returns the ones that failed."""
    from data import price_ingestion
    return price_ingestion.bulk_load(tickers)["failed"]


def main(argv=None, stdin=None, stdout=None, lookup=yfinance_lookup, backfill=backfill_prices,
         db_path: str = None) -> int:
    stdin, out = stdin or sys.stdin, stdout or sys.stdout
    parser = argparse.ArgumentParser(prog="python3 -m tracking.import_activity",
                                     description="Import pasted brokerage activity into the ledger.")
    parser.add_argument("--dry-run", action="store_true", help="parse and list rows; write nothing")
    parser.add_argument("--expect-cash", type=float, help="exit 1 unless the ledger's cash equals this")
    args = parser.parse_args(argv)

    try:
        txns = parse_activity(stdin.read())
    except ParseError as e:
        print(f"Could not read the activity text — nothing imported.\n{e}", file=out)
        return 2
    print(f"{len(txns)} transactions parsed", file=out)
    if args.dry_run:
        for t in txns:
            qty = "" if t.quantity is None else f"{t.quantity:g}"
            print(f"  {t.date}  {t.type:<10} {t.ticker or '':<6} {qty:>10}  {t.amount:>12,.2f}", file=out)
        return 0

    fresh = split_new(txns, db_path)
    try:
        holdings.build_lots(sorted(load_transactions(db_path) + fresh, key=lambda t: t.date))
    except LedgerError as e:
        print(f"Ledger would be inconsistent — nothing imported: {e}", file=out)
        return 2

    known = {r["ticker"] for r in connection.fetchall("SELECT ticker FROM securities", db_path=db_path)}
    new_tickers = sorted({t.ticker for t in fresh if t.ticker} - known)
    try:
        new_securities = [(ticker, *lookup(ticker)) for ticker in new_tickers]
    except Exception as e:
        print(f"Ticker lookup failed — nothing imported: {e}", file=out)
        return 3

    inserted, duplicates = insert_transactions(txns, new_securities, db_path=db_path)
    print(f"{inserted} new, {duplicates} duplicates skipped", file=out)
    if new_tickers:
        failed = backfill(new_tickers)
        if failed:
            print(f"Warning: no price history loaded for {', '.join(failed)} — "
                  f"they are valued at trade price until the nightly job fetches prices.", file=out)

    ledger = load_transactions(db_path)
    cash = holdings.cash_balance(ledger)
    open_lots, _ = holdings.build_lots(ledger)
    print(f"Ledger cash: ${cash:,.2f} · open cost: ${sum(lot.cost for lot in open_lots):,.2f}", file=out)
    if args.expect_cash is not None and abs(cash - args.expect_cash) > 0.005:
        print(f"Cash ${cash:,.2f} does not match expected ${args.expect_cash:,.2f}", file=out)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `$PY -m pytest tests/unit/test_import_activity.py -v`
Expected: PASS (8 tests)

- [ ] **Step 5: Commit**

```bash
git add tracking/import_activity.py tests/unit/test_import_activity.py
git commit -m "feat: add paste-to-ledger import CLI with all-or-nothing validation

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
git push origin main
```

---

### Task 6: Performance calculations

**Files:**
- Create: `tracking/performance.py`
- Test: `tests/unit/test_performance.py`

**Interfaces:**
- Consumes: `Txn`, `FLOW_TYPES` (Task 2); `ClosedLot` (Task 4).
- Produces:
  - `load_prices(tickers, start, db_path=None) -> tuple[pd.DataFrame, pd.Series]` (closes: date-string index × ticker columns of `COALESCE(close, adj_close)`; SPY `adj_close` series)
  - `daily_values(txns, closes) -> pd.DataFrame` (index date strings; columns `value, flow, cash, stale`)
  - `twr_index(values) -> pd.Series`; `benchmark_index(spy, dates) -> pd.Series`; `rebased(series, start) -> pd.Series`
  - `max_drawdown(index) -> float`
  - `risk_stats(index, rf) -> {days_available, days_required, volatility, sharpe}`
  - `win_rates(closed, rows) -> {"closed": {wins, total}, "open": {wins, total}}`
  - `range_start(rng, first, last) -> str`; `RANGES = ("1M", "3M", "YTD", "ALL")`

Hand-calculated example used below: deposit $1,000 and buy 10 A @ $100 on 03-02; A closes 100 → 110 → 99; deposit another $1,000 on 03-04.
Values: 1000, 1100, 1990. TWR: r₁ = 1100/1000 − 1 = 10%; r₂ = 1990/(1100 + 1000) − 1 = −5.238%. Index: 1, 1.1, 1.1 × 1990/2100.

- [ ] **Step 1: Write the failing tests**

```python
"""tracking/performance.py — daily values, TWR vs SPY, drawdown, Sharpe gating, ranges."""
import math

import numpy as np
import pandas as pd
import pytest

from db import connection
from tracking import performance as perf
from tracking.holdings import ClosedLot
from tracking.txn import Txn

D = ["2026-03-02", "2026-03-03", "2026-03-04"]
TXNS = [
    Txn("2026-03-02", "deposit", None, None, None, 1000.0),
    Txn("2026-03-02", "buy", "A", 10.0, 100.0, -1000.0),
    Txn("2026-03-04", "deposit", None, None, None, 1000.0),
]
CLOSES = pd.DataFrame({"A": [100.0, 110.0, 99.0]}, index=D)


def test_daily_values():
    v = perf.daily_values(TXNS, CLOSES)
    assert list(v.index) == D
    assert list(v["value"]) == pytest.approx([1000.0, 1100.0, 1990.0])
    assert list(v["flow"]) == [1000.0, 0.0, 1000.0]
    assert list(v["cash"]) == [0.0, 0.0, 1000.0]
    assert list(v["stale"]) == [False, False, False]


def test_twr_chains_around_deposits():
    index = perf.twr_index(perf.daily_values(TXNS, CLOSES))
    assert list(index) == pytest.approx([1.0, 1.1, 1.1 * 1990 / 2100])


def test_dividend_is_return_not_flow():
    txns = TXNS[:2] + [Txn("2026-03-03", "dividend", "A", None, None, 5.0)] + TXNS[2:]
    v = perf.daily_values(txns, CLOSES)
    assert v["flow"].sum() == 2000.0
    assert perf.twr_index(v).iloc[1] == pytest.approx(1.105)


def test_activity_after_last_close_is_counted_and_stale():
    txns = TXNS + [Txn("2026-03-05", "buy", "A", 1.0, 99.0, -99.0)]
    v = perf.daily_values(txns, CLOSES)
    assert v.index[-1] == "2026-03-05"
    assert v["value"].iloc[-1] == pytest.approx(901.0 + 11 * 99.0)
    assert bool(v["stale"].iloc[-1]) is True


def test_ticker_without_any_close_uses_trade_price():
    txns = TXNS + [Txn("2026-03-04", "buy", "B", 2.0, 50.0, -100.0)]
    v = perf.daily_values(txns, CLOSES)
    assert v["value"].iloc[-1] == pytest.approx(900.0 + 990.0 + 100.0)
    assert bool(v["stale"].iloc[-1]) is True


def test_no_transactions():
    assert perf.daily_values([], CLOSES).empty


def test_benchmark_index_fills_forward():
    spy = pd.Series([400.0, 404.0], index=D[:2])
    assert list(perf.benchmark_index(spy, D)) == pytest.approx([1.0, 1.01, 1.01])
    assert perf.benchmark_index(pd.Series(dtype=float), D).isna().all()


def test_rebased():
    s = pd.Series([1.0, 1.1, 1.21], index=D)
    assert list(perf.rebased(s, "2026-03-03")) == pytest.approx([1.0, 1.1])


def test_max_drawdown_uses_index():
    index = perf.twr_index(perf.daily_values(TXNS, CLOSES))
    assert perf.max_drawdown(index) == pytest.approx(1990 / 2100 - 1)


def test_risk_stats_gated_below_60_days():
    index = pd.Series(np.linspace(1, 1.1, 30))
    assert perf.risk_stats(index, 0.04) == {"days_available": 29, "days_required": 60,
                                             "volatility": None, "sharpe": None}


def test_risk_stats_after_60_days():
    returns = np.array([0.01, -0.005] * 30)
    index = pd.Series(np.concatenate([[1.0], np.cumprod(1 + returns)]))
    stats = perf.risk_stats(index, 0.02)
    vol = np.std(returns, ddof=1) * math.sqrt(252)
    assert stats["days_available"] == 60
    assert stats["volatility"] == pytest.approx(vol)
    assert stats["sharpe"] == pytest.approx((returns.mean() * 252 - 0.02) / vol)


def test_win_rates():
    closed = [ClosedLot("A", "d", "d", 1, 10, 12), ClosedLot("B", "d", "d", 1, 10, 9)]
    rows = [{"unrealized": 5.0}, {"unrealized": 0.0}, {"unrealized": -1.0}]
    assert perf.win_rates(closed, rows) == {"closed": {"wins": 1, "total": 2}, "open": {"wins": 1, "total": 3}}


def test_range_start():
    assert perf.range_start("ALL", "2026-01-15", "2026-03-31") == "2026-01-15"
    assert perf.range_start("1M", "2026-01-15", "2026-03-31") == "2026-02-28"
    assert perf.range_start("3M", "2025-06-01", "2026-03-31") == "2025-12-31"
    assert perf.range_start("YTD", "2025-06-01", "2026-03-31") == "2026-01-01"
    assert perf.range_start("YTD", "2026-01-15", "2026-03-31") == "2026-01-15"


def test_load_prices_uses_close_for_holdings_and_adj_close_for_spy(tmp_path):
    db = str(tmp_path / "t.db")
    connection.init_schema(db_path=db)
    for ticker in ("A", "SPY"):
        connection.execute(
            "INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at) "
            "VALUES (?,?,'equity',1,'2026-01-01','2026-01-01')", (ticker, ticker), db_path=db,
        )
    rows = [("A", "2026-03-01", 99.0, 98.0), ("A", "2026-03-02", 100.0, 90.0), ("A", "2026-03-03", None, 91.0),
            ("SPY", "2026-03-02", 600.0, 500.0)]
    for r in rows:
        connection.execute("INSERT INTO prices (ticker, date, close, adj_close) VALUES (?,?,?,?)", r, db_path=db)
    closes, spy = perf.load_prices(["A"], "2026-03-02", db_path=db)
    assert list(closes.columns) == ["A"]
    assert closes["A"].to_dict() == {"2026-03-02": 100.0, "2026-03-03": 91.0}
    assert spy.to_dict() == {"2026-03-02": 500.0}
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `$PY -m pytest tests/unit/test_performance.py -v`
Expected: FAIL with `ImportError: cannot import name 'performance' from 'tracking'`

- [ ] **Step 3: Create `tracking/performance.py`**

```python
"""
Performance from the ledger (docs/superpowers/specs/2026-10-14-portfolio-dashboard-design.md,
Part 2): daily account value, time-weighted return vs SPY, drawdown, Sharpe
(only after 60 trading days) and win rates.
Holdings are valued at `close`: dividends already arrive as ledger cash, so
adj_close would count them twice. SPY uses adj_close (total return).
Pure except load_prices(), which reads the prices table.
"""
import math

import pandas as pd

from db import connection
from tracking.holdings import ClosedLot
from tracking.txn import FLOW_TYPES, Txn

BENCHMARK = "SPY"
SHARPE_MIN_DAYS = 60
TRADING_DAYS_PER_YEAR = 252
RANGES = ("1M", "3M", "YTD", "ALL")


def load_prices(tickers: list[str], start: str, db_path: str = None) -> tuple[pd.DataFrame, pd.Series]:
    """(closes, spy) from `start` on: closes has one column per ticker
    (COALESCE(close, adj_close)), NaN where a day is missing; spy is SPY adj_close."""
    names = sorted(set(tickers) | {BENCHMARK})
    marks = ",".join("?" * len(names))
    rows = connection.fetchall(
        f"""SELECT ticker, date, COALESCE(close, adj_close) AS close, adj_close FROM prices
            WHERE ticker IN ({marks}) AND date >= ? ORDER BY date""",
        (*names, start), db_path=db_path, read_only=True,
    )
    df = pd.DataFrame([dict(r) for r in rows], columns=["ticker", "date", "close", "adj_close"])
    if len(df):
        closes = df.pivot(index="date", columns="ticker", values="close")
    else:
        closes = pd.DataFrame(index=pd.Index([], dtype=object))
    closes = closes.reindex(columns=sorted(set(tickers)))
    spy_rows = df[df["ticker"] == BENCHMARK]
    spy = pd.Series(spy_rows["adj_close"].to_numpy(dtype=float), index=spy_rows["date"].to_list(), dtype=float)
    return closes, spy


def daily_values(txns: list[Txn], closes: pd.DataFrame) -> pd.DataFrame:
    """One row per date from the first transaction: value, flow (deposits − withdrawals
    applied that day), cash and stale. Dates = price dates ∪ transaction dates, so
    activity after the latest close still counts at the last known close (flagged
    stale). A held ticker with no close yet is valued at its last trade price."""
    if not txns:
        return pd.DataFrame(columns=["value", "flow", "cash", "stale"])
    start = txns[0].date
    dates = sorted({d for d in closes.index if d >= start} | {t.date for t in txns})
    raw = closes.reindex(dates)
    filled = raw.ffill()
    shares: dict[str, float] = {}
    last_trade: dict[str, float] = {}
    cash, i, out = 0.0, 0, []
    for d in dates:
        flow = 0.0
        while i < len(txns) and txns[i].date <= d:
            t = txns[i]
            cash += t.amount
            if t.type in FLOW_TYPES:
                flow += t.amount
            elif t.type in ("buy", "sell"):
                sign = 1 if t.type == "buy" else -1
                shares[t.ticker] = shares.get(t.ticker, 0.0) + sign * t.quantity
                last_trade[t.ticker] = t.price
            i += 1
        value, stale = cash, False
        for ticker, qty in shares.items():
            if abs(qty) < 1e-6:
                continue
            price = filled.at[d, ticker] if ticker in filled.columns else float("nan")
            if pd.isna(price):
                price, stale = last_trade[ticker], True
            elif pd.isna(raw.at[d, ticker]):
                stale = True
            value += qty * price
        out.append({"date": d, "value": value, "flow": flow, "cash": cash, "stale": stale})
    return pd.DataFrame(out).set_index("date")


def twr_index(values: pd.DataFrame) -> pd.Series:
    """Π(1 + r_t) with r_t = V_t / (V_{t−1} + F_t) − 1: flows arrive at the start of the day."""
    prev, level, out = 0.0, 1.0, []
    for value, flow in zip(values["value"], values["flow"]):
        base = prev + flow
        if base > 0:
            level *= value / base
        out.append(level)
        prev = value
    return pd.Series(out, index=values.index, dtype=float)


def benchmark_index(spy: pd.Series, dates: list[str]) -> pd.Series:
    """SPY total-return index on the portfolio's dates, carried forward over gaps, starting at 1."""
    if spy.empty:
        return pd.Series(float("nan"), index=dates)
    s = spy.reindex(sorted(set(spy.index) | set(dates))).ffill().bfill().reindex(dates)
    return s / s.iloc[0]


def rebased(series: pd.Series, start: str) -> pd.Series:
    window = series[series.index >= start]
    return window / window.iloc[0]


def max_drawdown(index: pd.Series) -> float:
    """Largest peak-to-trough drop of the TWR index (≤ 0). Dollar value would hide drops behind deposits."""
    return float((index / index.cummax() - 1).min())


def risk_stats(index: pd.Series, rf: float) -> dict:
    """Annualised volatility and Sharpe from daily index returns; None until SHARPE_MIN_DAYS returns exist."""
    returns = index.pct_change().dropna()
    stats = {"days_available": len(returns), "days_required": SHARPE_MIN_DAYS, "volatility": None, "sharpe": None}
    if len(returns) >= SHARPE_MIN_DAYS:
        vol = float(returns.std(ddof=1) * math.sqrt(TRADING_DAYS_PER_YEAR))
        stats["volatility"] = vol
        stats["sharpe"] = (float(returns.mean()) * TRADING_DAYS_PER_YEAR - rf) / vol if vol else None
    return stats


def win_rates(closed: list[ClosedLot], rows: list[dict]) -> dict:
    """Counts, not just ratios: 2/2 means something different from 71/100."""
    return {
        "closed": {"wins": sum(c.realized > 0 for c in closed), "total": len(closed)},
        "open": {"wins": sum(r["unrealized"] > 0 for r in rows), "total": len(rows)},
    }


def range_start(rng: str, first: str, last: str) -> str:
    if rng == "ALL":
        return first
    end = pd.Timestamp(last)
    if rng == "YTD":
        start = pd.Timestamp(year=end.year, month=1, day=1)
    else:
        start = end - pd.DateOffset(months=1 if rng == "1M" else 3)
    return max(first, start.date().isoformat())
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `$PY -m pytest tests/unit/test_performance.py -v`
Expected: PASS (14 tests)

- [ ] **Step 5: Commit**

```bash
git add tracking/performance.py tests/unit/test_performance.py
git commit -m "feat: compute daily value, time-weighted return vs SPY, drawdown and gated Sharpe

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
git push origin main
```

---

### Task 7: Sleeve config

**Files:**
- Create: `config/sleeves.yaml`, `portfolio/sleeves.py`
- Test: `tests/unit/test_sleeves.py`

**Interfaces:**
- Produces: `SLEEVES_PATH` (module-level `Path`, read at call time so tests can patch it); `load_sleeves(path=None) -> dict` with keys `targets: {core, stocks, cash}`, `core_tickers: set[str]`, `max_position`, `drift_band`, `min_trade`, `max_drawdown_alert`; `SleeveConfigError(ValueError)` naming the bad field; `sleeve_of(ticker, cfg) -> "core" | "stocks"`. Plan 2's rebalance engine also uses this.

- [ ] **Step 1: Write the failing tests**

```python
"""portfolio/sleeves.py — config/sleeves.yaml loading and validation."""
import re

import pytest

from portfolio import sleeves

VALID = """
core:   {target: 0.50, tickers: [VOO, vug]}
stocks: {target: 0.40, max_position: 0.10}
cash:   {target: 0.10}
drift_band: 0.05
min_trade: 25
max_drawdown_alert: 0.15
"""


def _load(tmp_path, text):
    path = tmp_path / "sleeves.yaml"
    path.write_text(text)
    return sleeves.load_sleeves(path)


def test_valid(tmp_path):
    cfg = _load(tmp_path, VALID)
    assert cfg == {
        "targets": {"core": 0.5, "stocks": 0.4, "cash": 0.1},
        "core_tickers": {"VOO", "VUG"},
        "max_position": 0.1, "drift_band": 0.05, "min_trade": 25.0, "max_drawdown_alert": 0.15,
    }


def test_defaults(tmp_path):
    cfg = _load(tmp_path, "core: {target: 0.6}\nstocks: {target: 0.3}\ncash: {target: 0.1}\n")
    assert cfg["core_tickers"] == set()
    assert (cfg["max_position"], cfg["drift_band"], cfg["min_trade"], cfg["max_drawdown_alert"]) == (0.10, 0.05, 25.0, 0.15)


def test_repo_config_is_valid():
    assert sleeves.load_sleeves()["targets"] == {"core": 0.5, "stocks": 0.4, "cash": 0.1}


@pytest.mark.parametrize("text, message", [
    ("core: {target: 0.5}\nstocks: {target: 0.4}\ncash: {target: 0.2}\n", "sum to 1.100"),
    ("core: {target: 0.5}\nstocks: {target: 0.5}\n", "cash.target is required"),
    ("core: {target: high}\nstocks: {target: 0.5}\ncash: {target: 0.5}\n", "core.target must be a number"),
    ("core: {target: 1.5}\nstocks: {target: -0.5}\ncash: {target: 0}\n", "core.target must be between 0 and 1"),
    ("core: {target: 0.5}\nstocks: {target: 0.4, max_position: 0}\ncash: {target: 0.1}\n", "stocks.max_position must be in (0, 1]"),
    ("core: {target: 0.5, tickers: VOO}\nstocks: {target: 0.4}\ncash: {target: 0.1}\n", "core.tickers must be a list"),
    ("core: {target: 0.5}\nstocks: {target: 0.4}\ncash: {target: 0.1}\nmin_trade: -5\n", "min_trade must be a non-negative number"),
    ("- just\n- a list\n", "must be a mapping"),
    ("core: {target: [\n", "not valid YAML"),
])
def test_invalid(tmp_path, text, message):
    with pytest.raises(sleeves.SleeveConfigError, match=re.escape(message)):
        _load(tmp_path, text)


def test_missing_file(tmp_path):
    with pytest.raises(sleeves.SleeveConfigError, match="not found"):
        sleeves.load_sleeves(tmp_path / "nope.yaml")


def test_sleeve_of(tmp_path):
    cfg = _load(tmp_path, VALID)
    assert sleeves.sleeve_of("VUG", cfg) == "core"
    assert sleeves.sleeve_of("XOM", cfg) == "stocks"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `$PY -m pytest tests/unit/test_sleeves.py -v`
Expected: FAIL with `ImportError: cannot import name 'sleeves' from 'portfolio'`

- [ ] **Step 3: Create `config/sleeves.yaml`**

```yaml
# Rebalance targets for the portfolio dashboard
# (docs/superpowers/specs/2026-10-14-portfolio-dashboard-design.md, Part 3).
# Edit freely; targets must sum to 1.0. Any ticker not listed under core is in stocks.
core:   {target: 0.50, tickers: [VOO, VUG, VTV, VEA, SMH]}
stocks: {target: 0.40, max_position: 0.10}
cash:   {target: 0.10}
drift_band: 0.05          # absolute: act only when a sleeve is >5 points off target
min_trade: 25             # dollars
max_drawdown_alert: 0.15
```

- [ ] **Step 4: Create `portfolio/sleeves.py`**

```python
"""
Sleeve targets from config/sleeves.yaml
(docs/superpowers/specs/2026-10-14-portfolio-dashboard-design.md, Part 3).
Validation errors name the offending field so the dashboard can show them.
"""
from pathlib import Path

import yaml

import config

SLEEVES_PATH = config.BASE_DIR / "config" / "sleeves.yaml"
SLEEVE_NAMES = ("core", "stocks", "cash")


class SleeveConfigError(ValueError):
    pass


def _fraction(value, field: str, positive: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SleeveConfigError(f"{field} must be a number")
    if positive and not 0 < value <= 1:
        raise SleeveConfigError(f"{field} must be in (0, 1]")
    if not positive and not 0 <= value <= 1:
        raise SleeveConfigError(f"{field} must be between 0 and 1")
    return float(value)


def load_sleeves(path: Path = None) -> dict:
    p = Path(path or SLEEVES_PATH)
    try:
        raw = yaml.safe_load(p.read_text())
    except FileNotFoundError:
        raise SleeveConfigError(f"{p.name} not found") from None
    except yaml.YAMLError as e:
        raise SleeveConfigError(f"{p.name} is not valid YAML: {e}") from None
    if not isinstance(raw, dict):
        raise SleeveConfigError(f"{p.name} must be a mapping")

    targets = {}
    for name in SLEEVE_NAMES:
        sleeve = raw.get(name)
        if not isinstance(sleeve, dict) or "target" not in sleeve:
            raise SleeveConfigError(f"{name}.target is required")
        targets[name] = _fraction(sleeve["target"], f"{name}.target")
    total = sum(targets.values())
    if abs(total - 1) > 0.001:
        raise SleeveConfigError(f"core/stocks/cash targets sum to {total:.3f}, must be 1.0")

    tickers = raw["core"].get("tickers", [])
    if not isinstance(tickers, list) or not all(isinstance(t, str) for t in tickers):
        raise SleeveConfigError("core.tickers must be a list of tickers")
    min_trade = raw.get("min_trade", 25)
    if isinstance(min_trade, bool) or not isinstance(min_trade, (int, float)) or min_trade < 0:
        raise SleeveConfigError("min_trade must be a non-negative number")
    return {
        "targets": targets,
        "core_tickers": {t.upper() for t in tickers},
        "max_position": _fraction(raw["stocks"].get("max_position", 0.10), "stocks.max_position", positive=True),
        "drift_band": _fraction(raw.get("drift_band", 0.05), "drift_band"),
        "min_trade": float(min_trade),
        "max_drawdown_alert": _fraction(raw.get("max_drawdown_alert", 0.15), "max_drawdown_alert", positive=True),
    }


def sleeve_of(ticker: str, cfg: dict) -> str:
    return "core" if ticker in cfg["core_tickers"] else "stocks"
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `$PY -m pytest tests/unit/test_sleeves.py -v`
Expected: PASS (14 tests)

- [ ] **Step 6: Commit**

```bash
git add config/sleeves.yaml portfolio/sleeves.py tests/unit/test_sleeves.py
git commit -m "feat: add sleeve targets config with validation

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
git push origin main
```

---

### Task 8: Dashboard JSON routes

**Files:**
- Create: `api/dashboard.py`
- Modify: `api/routes.py` (module docstring, imports, `_dispatch`, new `_range`)
- Test: `tests/unit/test_dashboard_api.py`

**Interfaces:**
- Consumes: Tasks 3, 4, 6, 7; `portfolio.risk_metrics._risk_free_rate(as_of) -> float`.
- Produces: `GET /dashboard/summary`, `/dashboard/performance?range=1M|3M|YTD|ALL` (case-insensitive, default `ALL`; anything else → 400), `/dashboard/holdings`. With no transactions each returns `{"empty": true}`.
  - summary keys: `empty, as_of, prices_as_of, value, cash, net_deposits, dollar_gain, twr, spy_twr, excess, max_drawdown, days_available, days_required, volatility, sharpe, win_rates, benchmark_stale, stale_tickers, reconciliation{cash, open_cost, last_import}`
  - performance keys: `empty, range, series[{date, portfolio, spy, stale}], twr, spy_twr, excess, max_drawdown`
  - holdings keys: `empty, as_of, cash, cash_weight, rows[holding row + realized, dividends, contribution, contribution_pct], closed_positions[{ticker, realized, unrealized, dividends, total, contribution_pct}], config_error`

Seed data used below (the Task 2 sample ledger): VOO closes 100, 101 … 106 over 03-02…03-10 (adj_close one lower, to prove `close` is used); XOM 100 flat; SPY adj_close 500 … 506. Day by day, with no deposits after day one:
03-10 value = cash 821.52 + 10 × 106 + 2 × 100 = **2,081.52**, so TWR = 2081.52 / 2000 − 1 = **4.076%** and SPY = 506/500 − 1 = **1.2%**.

- [ ] **Step 1: Write the failing tests**

```python
"""api/dashboard.py via api/routes.py — the dashboard's JSON routes."""
import json
from unittest.mock import patch

import pytest

import config
from api import dashboard, routes
from db import connection
from portfolio import sleeves
from tests.fixtures.activity_sample import SAMPLE_TXNS
from tracking import ledger
from tracking.txn import Txn

DATES = ["2026-03-02", "2026-03-03", "2026-03-04", "2026-03-05", "2026-03-06", "2026-03-09", "2026-03-10"]
SLEEVES_YAML = "core: {target: 0.5, tickers: [VOO]}\nstocks: {target: 0.4, max_position: 0.1}\ncash: {target: 0.1}\n"


@pytest.fixture
def db(tmp_path):
    path = str(tmp_path / "t.db")
    connection.init_schema(db_path=path)
    sleeves_file = tmp_path / "sleeves.yaml"
    sleeves_file.write_text(SLEEVES_YAML)
    with patch.object(config, "DB_PATH", path), patch.object(sleeves, "SLEEVES_PATH", sleeves_file):
        yield path


def _seed(db, spy_through_last_day=True):
    for ticker, kind in (("VOO", "etf"), ("XOM", "equity"), ("SPY", "etf")):
        connection.execute(
            "INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at) "
            "VALUES (?,?,?,1,'2026-01-01','2026-01-01')", (ticker, ticker, kind), db_path=db,
        )
    for i, d in enumerate(DATES):
        connection.execute("INSERT INTO prices (ticker, date, close, adj_close) VALUES ('VOO',?,?,?)",
                           (d, 100.0 + i, 99.0 + i), db_path=db)
        connection.execute("INSERT INTO prices (ticker, date, close, adj_close) VALUES ('XOM',?,100.0,100.0)",
                           (d,), db_path=db)
        if spy_through_last_day or d != DATES[-1]:
            connection.execute("INSERT INTO prices (ticker, date, close, adj_close) VALUES ('SPY',?,600.0,?)",
                               (d, 500.0 + i), db_path=db)
    ledger.insert_transactions(SAMPLE_TXNS, db_path=db)


@pytest.fixture
def seeded(db):
    _seed(db)
    return db


def _get(path, query=""):
    return routes.handle("GET", path, query)


def test_empty_ledger_returns_empty_everywhere(db):
    for path in ("/dashboard/summary", "/dashboard/performance", "/dashboard/holdings"):
        assert _get(path) == (200, {"empty": True})


def test_summary(seeded):
    status, s = _get("/dashboard/summary")
    assert status == 200
    assert json.loads(json.dumps(s)) == s  # plain JSON types only
    assert (s["as_of"], s["prices_as_of"]) == ("2026-03-10", "2026-03-10")
    assert (s["value"], s["cash"], s["net_deposits"], s["dollar_gain"]) == (2081.52, 821.52, 2000.0, 81.52)
    assert isinstance(s["value"], float)
    assert s["twr"] == pytest.approx(2081.52 / 2000 - 1)
    assert s["spy_twr"] == pytest.approx(0.012)
    assert s["excess"] == pytest.approx(s["twr"] - 0.012)
    assert s["max_drawdown"] == pytest.approx(0.0)
    assert (s["days_available"], s["days_required"], s["sharpe"], s["volatility"]) == (6, 60, None, None)
    assert s["win_rates"] == {"closed": {"wins": 1, "total": 1}, "open": {"wins": 1, "total": 2}}
    assert (s["benchmark_stale"], s["stale_tickers"]) == (False, [])
    assert s["reconciliation"]["cash"] == 821.52
    assert s["reconciliation"]["open_cost"] == 1200.0
    assert s["reconciliation"]["last_import"] is not None


def test_summary_flags_stale_benchmark(db):
    _seed(db, spy_through_last_day=False)
    s = dashboard.summary()
    assert s["benchmark_stale"] is True
    assert s["spy_twr"] == pytest.approx(505 / 500 - 1)


def test_performance_all(seeded):
    status, p = _get("/dashboard/performance", "range=all")
    assert status == 200
    assert p["range"] == "ALL"
    assert len(p["series"]) == 7
    assert p["series"][0] == {"date": "2026-03-02", "portfolio": 1.0, "spy": 1.0, "stale": False}
    assert p["series"][-1]["portfolio"] == pytest.approx(2081.52 / 2000, abs=1e-6)
    assert p["twr"] == pytest.approx(2081.52 / 2000 - 1)


def test_performance_defaults_to_all(seeded):
    assert _get("/dashboard/performance")[1]["range"] == "ALL"


def test_bad_range_is_400(seeded):
    assert _get("/dashboard/performance", "range=5Y") == (400, {"error": "range must be one of 1M, 3M, YTD, ALL"})


def test_holdings(seeded):
    status, h = _get("/dashboard/holdings")
    assert status == 200
    assert json.loads(json.dumps(h)) == h
    assert [r["ticker"] for r in h["rows"]] == ["VOO", "XOM"]
    voo = h["rows"][0]
    assert (voo["sleeve"], voo["shares"], voo["value"]) == ("core", 10.0, 1060.0)
    assert voo["contribution"] == pytest.approx(20.0 + 60.0 + 1.5)
    assert voo["contribution_pct"] == pytest.approx(81.5 / 2000)
    assert h["rows"][1]["sleeve"] == "stocks"
    assert (h["cash"], h["closed_positions"], h["config_error"]) == (821.52, [], None)
    assert h["cash_weight"] == pytest.approx(821.52 / 2081.52)


def test_fully_closed_position_is_listed(seeded):
    ledger.insert_transactions([Txn("2026-03-10", "sell", "XOM", 2.0, 100.0, 200.0, "x")], db_path=seeded)
    h = dashboard.holdings()
    assert [r["ticker"] for r in h["rows"]] == ["VOO"]
    assert [c["ticker"] for c in h["closed_positions"]] == ["XOM"]
    assert h["closed_positions"][0]["total"] == pytest.approx(0.0)


def test_bad_sleeves_config_still_renders(seeded):
    sleeves.SLEEVES_PATH.write_text("core: {target: 0.9}\nstocks: {target: 0.4}\ncash: {target: 0.1}\n")
    h = dashboard.holdings()
    assert "sum to 1.400" in h["config_error"]
    assert {r["sleeve"] for r in h["rows"]} == {None}
    assert dashboard.summary()["value"] == 2081.52
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `$PY -m pytest tests/unit/test_dashboard_api.py -v`
Expected: FAIL with `ImportError: cannot import name 'dashboard' from 'api'`

- [ ] **Step 3: Create `api/dashboard.py`**

```python
"""
Dashboard JSON bodies for api/routes.py
(docs/superpowers/specs/2026-10-14-portfolio-dashboard-design.md, Part 6).
Everything is recomputed from the ledger and prices on each request; nothing
is cached or stored. Reads are read-only (ADR-08).
"""
from typing import Any

import pandas as pd

from portfolio import risk_metrics
from portfolio.sleeves import SleeveConfigError, load_sleeves, sleeve_of
from tracking import holdings as hold
from tracking import performance as perf
from tracking.ledger import last_import_at, load_transactions

EMPTY = {"empty": True}


def _float(v) -> float | None:
    return None if v is None or pd.isna(v) else float(v)


def _context() -> dict[str, Any] | None:
    txns = load_transactions(read_only=True)
    if not txns:
        return None
    try:
        cfg, cfg_error = load_sleeves(), None
    except SleeveConfigError as e:
        cfg, cfg_error = None, str(e)
    open_lots, closed = hold.build_lots(txns)
    traded = sorted({t.ticker for t in txns if t.ticker})
    closes, spy = perf.load_prices(traded, txns[0].date)
    latest = {}
    for ticker in traded:
        last = closes[ticker].last_valid_index()
        if last is not None:
            latest[ticker] = (last, float(closes.at[last, ticker]))
    cash = hold.cash_balance(txns)
    sleeve = (lambda t: sleeve_of(t, cfg)) if cfg else (lambda t: None)
    prices_as_of, rows = hold.holdings_rows(open_lots, latest, cash, sleeve)
    values = perf.daily_values(txns, closes)
    return {
        "txns": txns, "open_lots": open_lots, "closed": closed, "rows": rows, "cash": cash,
        "prices_as_of": prices_as_of, "spy": spy, "values": values, "index": perf.twr_index(values),
        "bench": perf.benchmark_index(spy, list(values.index)), "cfg_error": cfg_error,
    }


def _returns(index: pd.Series, bench: pd.Series) -> dict[str, Any]:
    twr = float(index.iloc[-1] - 1)
    spy_twr = _float(bench.iloc[-1] - 1)
    return {"twr": twr, "spy_twr": spy_twr, "excess": None if spy_twr is None else twr - spy_twr,
            "max_drawdown": perf.max_drawdown(index)}


def summary() -> dict[str, Any]:
    ctx = _context()
    if ctx is None:
        return EMPTY
    values = ctx["values"]
    value = float(values["value"].iloc[-1])
    net_deposits = float(values["flow"].sum())
    as_of = values.index[-1]
    spy_date = ctx["spy"].last_valid_index() if not ctx["spy"].empty else None
    return {
        "empty": False,
        "as_of": as_of,
        "prices_as_of": ctx["prices_as_of"],
        "value": round(value, 2),
        "cash": ctx["cash"],
        "net_deposits": round(net_deposits, 2),
        "dollar_gain": round(value - net_deposits, 2),
        **_returns(ctx["index"], ctx["bench"]),
        **perf.risk_stats(ctx["index"], risk_metrics._risk_free_rate(as_of)),
        "win_rates": perf.win_rates(ctx["closed"], ctx["rows"]),
        "benchmark_stale": hold.is_stale(spy_date, ctx["prices_as_of"] or as_of),
        "stale_tickers": [r["ticker"] for r in ctx["rows"] if r["stale"]],
        "reconciliation": {
            "cash": ctx["cash"],
            "open_cost": round(sum(lot.cost for lot in ctx["open_lots"]), 2),
            "last_import": last_import_at(read_only=True),
        },
    }


def performance(rng: str) -> dict[str, Any]:
    ctx = _context()
    if ctx is None:
        return EMPTY
    index, values = ctx["index"], ctx["values"]
    start = perf.range_start(rng, index.index[0], index.index[-1])
    p, b = perf.rebased(index, start), perf.rebased(ctx["bench"], start)
    series = [
        {"date": d, "portfolio": round(float(p[d]), 6), "spy": None if pd.isna(b[d]) else round(float(b[d]), 6),
         "stale": bool(values.at[d, "stale"])}
        for d in p.index
    ]
    return {"empty": False, "range": rng, "series": series, **_returns(p, b)}


def holdings() -> dict[str, Any]:
    ctx = _context()
    if ctx is None:
        return EMPTY
    net = float(ctx["values"]["flow"].sum())
    contrib = hold.contributions(ctx["txns"], ctx["rows"], ctx["closed"])

    def share(x: float) -> float | None:
        return x / net if net else None

    rows = [{**r, "realized": contrib[r["ticker"]]["realized"], "dividends": contrib[r["ticker"]]["dividends"],
             "contribution": contrib[r["ticker"]]["total"], "contribution_pct": share(contrib[r["ticker"]]["total"])}
            for r in ctx["rows"]]
    held = {r["ticker"] for r in rows}
    closed = [{"ticker": t, **c, "contribution_pct": share(c["total"])}
              for t, c in sorted(contrib.items()) if t not in held]
    total = sum(r["value"] for r in rows) + ctx["cash"]
    return {
        "empty": False, "as_of": ctx["prices_as_of"], "cash": ctx["cash"],
        "cash_weight": ctx["cash"] / total if total else 0.0,
        "rows": rows, "closed_positions": closed, "config_error": ctx["cfg_error"],
    }
```

- [ ] **Step 4: Wire the routes in `api/routes.py`**

Replace the module docstring's first line `Read-only JSON routes for the iOS app (docs/superpowers/specs/2026-10-10-ios-app-design.md).` with:

```python
Read-only JSON routes for the iOS app (docs/superpowers/specs/2026-10-10-ios-app-design.md)
and the portfolio dashboard (docs/superpowers/specs/2026-10-14-portfolio-dashboard-design.md).
```

Add to the imports (after `from db import connection`):

```python
from api import dashboard
from tracking.performance import RANGES
```

In `_dispatch`, before `raise ApiError(404, f"not found: {path}")`, add:

```python
    if parts == ["dashboard", "summary"]:
        return dashboard.summary()
    if parts == ["dashboard", "performance"]:
        return dashboard.performance(_range(_param(params, "range")))
    if parts == ["dashboard", "holdings"]:
        return dashboard.holdings()
```

After `_days`, add:

```python
def _range(raw: str | None) -> str:
    rng = (raw or "ALL").upper()
    if rng not in RANGES:
        raise ApiError(400, "range must be one of 1M, 3M, YTD, ALL")
    return rng
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `$PY -m pytest tests/unit/test_dashboard_api.py tests/unit/test_api_routes.py -v`
Expected: PASS (all dashboard tests, all existing route tests)

- [ ] **Step 6: Commit**

```bash
git add api/dashboard.py api/routes.py tests/unit/test_dashboard_api.py
git commit -m "feat: add dashboard summary, performance and holdings JSON routes

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
git push origin main
```

---

### Task 9: Serve the page (server static route, HTML, CSS)

**Files:**
- Modify: `api/server.py` (replace the whole file with the version below)
- Create: `api/static/dashboard.html`, `api/static/dashboard.css`
- Test: `tests/unit/test_api_server.py` (append)

**Interfaces:**
- Consumes: `routes.handle`.
- Produces: `GET /` → `dashboard.html`; `GET /static/dashboard.css` and `/static/dashboard.js` (the JS lands in Task 11), with CSP + `nosniff` + `no-cache`; any other `/static/*` → JSON 404. `server.CSP`, `server.STATIC_FILES`. Element ids the JS (Task 11) relies on: `asof, empty, hero-value, hero-gain, tiles, summary-error, legend, chart, tooltip, range-stats, perf-table, perf-error, holdings, holdings-note, holdings-error, recon`; range buttons are `button[data-range]` inside `.ranges`.

- [ ] **Step 1: Append the failing tests to `tests/unit/test_api_server.py`**

```python


def test_root_serves_dashboard_html_with_csp(base_url):
    with urllib.request.urlopen(base_url + "/") as resp:
        assert resp.status == 200
        assert resp.headers["Content-Type"] == "text/html; charset=utf-8"
        assert resp.headers["Content-Security-Policy"] == server.CSP
        assert resp.headers["X-Content-Type-Options"] == "nosniff"
        assert b"<title>Portfolio Dashboard</title>" in resp.read()


def test_static_css_is_served(base_url):
    with urllib.request.urlopen(base_url + "/static/dashboard.css") as resp:
        assert resp.headers["Content-Type"] == "text/css; charset=utf-8"
        assert resp.headers["Content-Security-Policy"] == server.CSP


@pytest.mark.parametrize("path", ["/static/secret.txt", "/static/../db/research.db",
                                  "/static/dashboard.html", "/static/"])
def test_unlisted_static_paths_are_404(base_url, path):
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(base_url + path)
    assert exc.value.code == 404
    assert exc.value.headers["Content-Type"] == "application/json"


def test_post_to_root_is_405(base_url):
    req = urllib.request.Request(base_url + "/", data=b"", method="POST")
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(req)
    assert exc.value.code == 405


def test_foreign_host_cannot_load_page(base_url):
    port = base_url.rsplit(":", 1)[1]
    req = urllib.request.Request(base_url + "/", headers={"Host": f"evil.example:{port}"})
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(req)
    assert exc.value.code == 403
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `$PY -m pytest tests/unit/test_api_server.py -v`
Expected: the new tests FAIL (`/` returns 404 JSON; `server.CSP` missing); existing tests PASS

- [ ] **Step 3: Replace `api/server.py`**

```python
"""
Local HTTP server for the iOS app and the portfolio dashboard. Loopback only,
GET only; all JSON logic is in api/routes.py.

    python3 -m api.server          # serves http://127.0.0.1:8765
    INVESTING_API_PORT=9000 python3 -m api.server
"""
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from api import routes

HOST = "127.0.0.1"
DEFAULT_PORT = 8765
STATIC_DIR = Path(__file__).parent / "static"
STATIC_FILES = {
    "dashboard.html": "text/html; charset=utf-8",
    "dashboard.css": "text/css; charset=utf-8",
    "dashboard.js": "text/javascript; charset=utf-8",
}
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
       "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


def static_name(path: str) -> str | None:
    """The allowlisted file a URL path maps to: '/' is the page, '/static/<name>' its assets."""
    if path == "/":
        return "dashboard.html"
    name = path.removeprefix("/static/")
    if name != path and name in STATIC_FILES and name != "dashboard.html":
        return name
    return None


class Handler(BaseHTTPRequestHandler):
    def _host_allowed(self) -> bool:
        host = self.headers.get("Host")
        port = self.server.server_address[1]
        return host in {
            f"localhost:{port}", f"127.0.0.1:{port}", "localhost", "127.0.0.1",
        }

    def _send(self, status: int, data: bytes, content_type: str, headers: tuple = ()) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _send_json(self, status: int, body) -> None:
        self._send(status, json.dumps(body, default=str).encode(), "application/json")

    def _respond(self) -> None:
        if not self._host_allowed():
            self._send_json(403, {"error": f"forbidden host: {self.headers.get('Host')}"})
            return
        url = urlsplit(self.path)
        name = static_name(url.path)
        if name and self.command == "GET":
            self._send(200, (STATIC_DIR / name).read_bytes(), STATIC_FILES[name], (
                ("Content-Security-Policy", CSP),
                ("X-Content-Type-Options", "nosniff"),
                ("Cache-Control", "no-cache"),
            ))
            return
        status, body = routes.handle(self.command, url.path, url.query)
        self._send_json(status, body)

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = _respond


def make_server(port: int) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((HOST, port), Handler)


def main() -> None:
    port = int(os.getenv("INVESTING_API_PORT", DEFAULT_PORT))
    httpd = make_server(port)
    print(f"investing-tool API on http://{HOST}:{port} (read-only). Ctrl-C to stop.")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
```

- [ ] **Step 4: Create `api/static/dashboard.html`**

```html
<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Portfolio Dashboard</title>
  <link rel="stylesheet" href="/static/dashboard.css">
  <script src="/static/dashboard.js" defer></script>
</head>
<body>
  <main class="page">
    <header class="page-head">
      <h1>Portfolio</h1>
      <p class="muted" id="asof">Loading…</p>
    </header>

    <p class="banner" id="empty" hidden>
      No transactions imported yet. Copy your brokerage activity page, then run
      <code>pbpaste | python3 -m tracking.import_activity</code> from the investing-tool folder.
    </p>

    <section class="hero" aria-label="Summary">
      <div class="hero-main">
        <span class="label">Account value</span>
        <span class="figure" id="hero-value">—</span>
        <span class="sub" id="hero-gain"></span>
      </div>
      <div class="tiles" id="tiles"></div>
      <p class="error" id="summary-error" hidden></p>
    </section>

    <section class="card" aria-labelledby="perf-title">
      <div class="card-head">
        <h2 id="perf-title">Return vs SPY</h2>
        <div class="ranges" role="group" aria-label="Time range">
          <button type="button" data-range="1M" aria-pressed="false">1M</button>
          <button type="button" data-range="3M" aria-pressed="false">3M</button>
          <button type="button" data-range="YTD" aria-pressed="false">YTD</button>
          <button type="button" data-range="ALL" aria-pressed="true">All</button>
        </div>
      </div>
      <div class="legend" id="legend"></div>
      <div class="chart-wrap">
        <div class="chart" id="chart"></div>
        <div class="tooltip" id="tooltip" hidden></div>
      </div>
      <p class="muted" id="range-stats"></p>
      <details>
        <summary>Table view</summary>
        <div class="table-scroll">
          <table id="perf-table">
            <thead><tr><th scope="col">Date</th><th scope="col" class="num">Portfolio</th><th scope="col" class="num">SPY</th></tr></thead>
            <tbody></tbody>
          </table>
        </div>
      </details>
      <p class="error" id="perf-error" hidden></p>
    </section>

    <section class="card" aria-labelledby="holdings-title">
      <h2 id="holdings-title">Holdings</h2>
      <div class="table-scroll">
        <table id="holdings">
          <thead>
            <tr>
              <th scope="col">Ticker</th><th scope="col">Sleeve</th><th scope="col" class="num">Shares</th>
              <th scope="col" class="num">Price</th><th scope="col" class="num">Value</th>
              <th scope="col" class="num">Weight</th><th scope="col" class="num">Unrealized</th>
              <th scope="col" class="num">Contribution</th>
            </tr>
          </thead>
          <tbody></tbody>
        </table>
      </div>
      <p class="muted" id="holdings-note"></p>
      <p class="error" id="holdings-error" hidden></p>
    </section>

    <footer class="card recon muted" id="recon"></footer>
  </main>
</body>
</html>
```

- [ ] **Step 5: Create `api/static/dashboard.css`**

Colors follow the dataviz reference palette: series 1 blue / series 2 orange, validated with `validate_palette.js` in both modes (adjacent CVD ΔE 24.7 light; normal-vision ΔE ≥ 31.8 both modes; all ≥ 3:1).

```css
:root {
  color-scheme: light;
  --surface-0: #f4f3f0;
  --surface-1: #fcfcfb;
  --border: #e4e2dc;
  --grid: #ebe9e4;
  --text-primary: #0b0b0b;
  --text-secondary: #52514e;
  --text-muted: #6f6e69;
  --series-1: #2a78d6;
  --series-2: #eb6834;
  --good-text: #006300;
  --bad-text: #c42f2f;
  --warning-text: #8a5a00;
}
@media (prefers-color-scheme: dark) {
  :root:not([data-theme="light"]) {
    color-scheme: dark;
    --surface-0: #121211;
    --surface-1: #1a1a19;
    --border: #2e2e2b;
    --grid: #2a2a27;
    --text-primary: #ffffff;
    --text-secondary: #c3c2b7;
    --text-muted: #9a998f;
    --series-1: #3987e5;
    --series-2: #d95926;
    --good-text: #0ca30c;
    --bad-text: #e66767;
    --warning-text: #fab219;
  }
}
:root[data-theme="dark"] {
  color-scheme: dark;
  --surface-0: #121211;
  --surface-1: #1a1a19;
  --border: #2e2e2b;
  --grid: #2a2a27;
  --text-primary: #ffffff;
  --text-secondary: #c3c2b7;
  --text-muted: #9a998f;
  --series-1: #3987e5;
  --series-2: #d95926;
  --good-text: #0ca30c;
  --bad-text: #e66767;
  --warning-text: #fab219;
}

* { box-sizing: border-box; }
body {
  margin: 0;
  background: var(--surface-0);
  color: var(--text-primary);
  font: 15px/1.45 system-ui, -apple-system, "Segoe UI", sans-serif;
}
.page { max-width: 1080px; margin: 0 auto; padding: 24px 16px 48px; display: grid; gap: 16px; }
h1 { font-size: 22px; margin: 0; }
h2 { font-size: 16px; margin: 0; }
.muted { color: var(--text-muted); margin: 0; }
.page-head { display: flex; flex-wrap: wrap; align-items: baseline; justify-content: space-between; gap: 8px; }
.banner, .card, .hero {
  background: var(--surface-1);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 16px;
}
.banner { margin: 0; }
.error { color: var(--bad-text); margin: 8px 0 0; }

.hero { display: grid; gap: 16px; }
.hero-main { display: grid; gap: 2px; }
.label { color: var(--text-secondary); font-size: 13px; }
.figure { font-size: 48px; font-weight: 600; line-height: 1.1; }
.sub { color: var(--text-secondary); }
.tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 12px; }
.tile { display: grid; gap: 2px; padding: 12px; border: 1px solid var(--border); border-radius: 10px; }
.tile .value { font-size: 22px; font-weight: 600; }
.note { color: var(--text-secondary); font-size: 13px; }
.up { color: var(--good-text); }
.down { color: var(--bad-text); }

.card-head { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 8px; }
.ranges { display: flex; gap: 4px; }
.ranges button {
  font: inherit; font-size: 13px; padding: 4px 10px; border-radius: 6px; cursor: pointer;
  border: 1px solid var(--border); background: transparent; color: var(--text-secondary);
}
.ranges button[aria-pressed="true"] { background: var(--text-primary); color: var(--surface-1); border-color: var(--text-primary); }
.legend { display: flex; gap: 16px; font-size: 13px; color: var(--text-secondary); margin-bottom: 4px; }
.key { display: inline-block; width: 16px; height: 0; border-top: 2px solid; vertical-align: middle; margin-right: 6px; }
.key-portfolio { border-color: var(--series-1); }
.key-spy { border-color: var(--series-2); }

.chart-wrap { position: relative; }
.chart { width: 100%; min-height: 260px; transition: opacity 0.15s; }
.chart.loading { opacity: 0.5; }
.chart svg { display: block; width: 100%; height: auto; outline: none; }
.chart svg:focus-visible { outline: 2px solid var(--series-1); outline-offset: 2px; border-radius: 4px; }
.grid { stroke: var(--grid); stroke-width: 1; }
.zero { stroke: var(--text-muted); stroke-width: 1; }
.tick, .end-label { fill: var(--text-muted); font-size: 11px; font-variant-numeric: tabular-nums; }
.end-label { fill: var(--text-secondary); }
.line { fill: none; stroke-width: 2; stroke-linejoin: round; stroke-linecap: round; }
.line.portfolio { stroke: var(--series-1); }
.line.spy { stroke: var(--series-2); }
.crosshair { stroke: var(--text-muted); stroke-width: 1; }
.dot { stroke: var(--surface-1); stroke-width: 2; }
.dot.portfolio { fill: var(--series-1); }
.dot.spy { fill: var(--series-2); }
.hit { fill: transparent; cursor: crosshair; }
.tooltip {
  position: absolute; pointer-events: none; min-width: 150px; padding: 8px 10px;
  background: var(--surface-1); border: 1px solid var(--border); border-radius: 8px;
  box-shadow: 0 4px 16px rgb(0 0 0 / 0.12); font-size: 13px;
}
.tip-date { color: var(--text-muted); margin-bottom: 4px; }
.tip-row { display: flex; align-items: center; gap: 6px; }
.tip-row strong { font-variant-numeric: tabular-nums; }
.tip-row span:last-child { color: var(--text-secondary); }

details { margin-top: 8px; }
summary { cursor: pointer; color: var(--text-secondary); font-size: 13px; }
.table-scroll { overflow-x: auto; }
table { width: 100%; border-collapse: collapse; font-size: 14px; }
th, td { padding: 8px 10px; border-bottom: 1px solid var(--border); text-align: left; white-space: nowrap; }
thead th { color: var(--text-secondary); font-weight: 500; font-size: 13px; }
.num { text-align: right; font-variant-numeric: tabular-nums; }
.badge { color: var(--warning-text); font-size: 12px; }
tr.cash-row th, tr.cash-row td { color: var(--text-secondary); }
.recon { font-size: 13px; }
```

- [ ] **Step 6: Run tests to verify they pass**

Run: `$PY -m pytest tests/unit/test_api_server.py -v`
Expected: PASS (all old and new server tests)

- [ ] **Step 7: Commit**

```bash
git add api/server.py api/static/dashboard.html api/static/dashboard.css tests/unit/test_api_server.py
git commit -m "feat: serve dashboard page and allowlisted static assets with strict CSP

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
git push origin main
```

---

### Task 10: Import the real account (acceptance)

**Files:**
- Modify (data only, gitignored): `db/research.db`
- Input (not in git): the user's activity paste, saved at `/private/tmp/claude-501/-Users-cassiayue-Documents-projects/c607232e-3d02-48f1-929f-7e547f32204b/scratchpad/activity_2026-10-14.txt`

**Interfaces:**
- Consumes: Tasks 1–8.
- Produces: the real ledger (24 rows) that Task 11's browser check displays.

The schema change is additive (`CREATE TABLE IF NOT EXISTS`); to undo, run `DROP TABLE transactions`. No 1.5 GB DB copy is needed.

- [ ] **Step 1: Add the table to the real DB**

Run: `$PY -c "from db import connection; connection.init_schema(); print(connection.fetchone('SELECT COUNT(*) AS n FROM transactions')['n'])"`
Expected: `0`

- [ ] **Step 2: Dry run**

Run: `$PY -m tracking.import_activity --dry-run < /private/tmp/claude-501/-Users-cassiayue-Documents-projects/c607232e-3d02-48f1-929f-7e547f32204b/scratchpad/activity_2026-10-14.txt`
Expected: `24 transactions parsed`; the first listed row is the 2026-08-28 deposit of 5,000.00 and the last is the 2026-10-14 XOM buy of 2.86 shares for -500.21

- [ ] **Step 3: Import with the cash check**

Run: `$PY -m tracking.import_activity --expect-cash 880.44 < /private/tmp/claude-501/-Users-cassiayue-Documents-projects/c607232e-3d02-48f1-929f-7e547f32204b/scratchpad/activity_2026-10-14.txt; echo "exit $?"`
Expected: `24 new, 0 duplicates skipped`, `Ledger cash: $880.44 · open cost: $9,215.73`, `exit 0`. No ticker lookups or backfills (all 12 tickers are already in `securities`).

- [ ] **Step 4: Re-import is a no-op**

Run the Step 3 command again.
Expected: `0 new, 24 duplicates skipped`, same cash line, `exit 0`.

- [ ] **Step 5: Check derived shares against the brokerage screenshot**

Run: `$PY -c "from api import dashboard; h = dashboard.holdings(); print({r['ticker']: round(r['shares'], 3) for r in h['rows']}); s = dashboard.summary(); print(s['value'], s['dollar_gain'], s['stale_tickers'], s['benchmark_stale'], s['win_rates'])"`
Expected shares: `AAOI 8, IONQ 9.756, KEEL 24, MP 8.13, MRVL 3.488, SMH 2, VEA 13.667, VOO 1.396, VST 4.343, VTV 3, VUG 10, XOM 5.911`. `stale_tickers` includes `AAOI` and `benchmark_stale` is `True` (both stop at 10-09). `win_rates.closed` = `{'wins': 2, 'total': 2}`. Value is near the brokerage's $9,629.79 but not equal: the brokerage used 10-14 intraday quotes and the DB has 10-13 closes.

- [ ] **Step 6: Record it**

Nothing to commit (the DB is gitignored). Note the results in the session log.

---

### Task 11: Dashboard script + browser check

**Files:**
- Create: `api/static/dashboard.js`
- Create (not committed): `.claude/launch.json`

**Interfaces:**
- Consumes: the JSON shapes from Task 8 and the element ids from Task 9.

- [ ] **Step 1: Create `api/static/dashboard.js`**

```js
"use strict";
// Portfolio dashboard (docs/superpowers/specs/2026-10-14-portfolio-dashboard-design.md).
// Reads the GET-only JSON routes and draws everything with DOM + SVG. API text
// goes in via textContent only, never innerHTML.

const $ = (id) => document.getElementById(id);
const SVG_NS = "http://www.w3.org/2000/svg";
const usd = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });

const sign = (v) => (v > 0 ? "+" : v < 0 ? "−" : "");
const fmtMoney = (v) => (v == null ? "—" : usd.format(v));
const fmtSignedMoney = (v) => (v == null ? "—" : sign(v) + usd.format(Math.abs(v)));
const fmtPct = (v, digits = 2) => (v == null ? "—" : sign(v) + (Math.abs(v) * 100).toFixed(digits) + "%");
const fmtShare = (v) => (v == null ? "—" : (v * 100).toFixed(1) + "%");
const fmtNum = (v, digits) => (v == null ? "—" : v.toLocaleString("en-US", { maximumFractionDigits: digits }));
const direction = (v) => (v > 0 ? "up" : v < 0 ? "down" : "");

function el(tag, attrs = {}, text) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  if (text != null) node.textContent = text;
  return node;
}

function svg(tag, attrs = {}, text) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  if (text != null) node.textContent = text;
  return node;
}

async function getJSON(path) {
  const resp = await fetch(path, { headers: { Accept: "application/json" } });
  const body = await resp.json();
  if (!resp.ok) throw new Error(body.error || `HTTP ${resp.status}`);
  return body;
}

function showError(id, err) {
  const node = $(id);
  node.textContent = `Couldn't load this panel: ${err.message}`;
  node.hidden = false;
}

function signedText(node, v, text) {
  const dir = direction(v);
  if (dir) node.classList.add(dir);
  if (dir) node.append(el("span", { "aria-hidden": "true" }, dir === "up" ? "▲ " : "▼ "));
  node.append(document.createTextNode(text));
  return node;
}

function tile(label, value, note, noteValue) {
  const t = el("div", { class: "tile" });
  t.append(el("span", { class: "label" }, label), el("span", { class: "value" }, value));
  if (note) {
    const n = el("span", { class: "note" });
    if (noteValue == null) n.textContent = note;
    else signedText(n, noteValue, note);
    t.append(n);
  }
  return t;
}

// ── Summary ──────────────────────────────────────────────────────────────────

function renderSummary(s) {
  if (s.empty) {
    $("empty").hidden = false;
    $("asof").textContent = "";
    return;
  }
  const warnings = [];
  if (s.stale_tickers.length) warnings.push(`stale prices: ${s.stale_tickers.join(", ")}`);
  if (s.benchmark_stale) warnings.push("SPY price stale");
  $("asof").textContent = `Prices as of ${s.prices_as_of ?? s.as_of}` + (warnings.length ? ` · ⚠ ${warnings.join(" · ")}` : "");

  $("hero-value").textContent = fmtMoney(s.value);
  const gain = $("hero-gain");
  gain.replaceChildren();
  signedText(gain, s.dollar_gain, `${fmtSignedMoney(s.dollar_gain)} on ${fmtMoney(s.net_deposits)} deposited`);

  const wr = s.win_rates;
  $("tiles").replaceChildren(
    tile("Return (time-weighted)", fmtPct(s.twr),
      s.excess == null ? "SPY unavailable" : `${fmtPct(s.excess)} vs SPY (${fmtPct(s.spy_twr)})`,
      s.excess == null ? null : s.excess),
    tile("Max drawdown", fmtPct(s.max_drawdown), "peak to trough, time-weighted"),
    s.sharpe == null
      ? tile("Sharpe ratio", `${s.days_available}/${s.days_required} days`, "shown once there are 60 trading days")
      : tile("Sharpe ratio", s.sharpe.toFixed(2), `volatility ${fmtShare(s.volatility)}`),
    tile("Win rate", `${wr.closed.wins}/${wr.closed.total} closed`, `${wr.open.wins}/${wr.open.total} open positions in profit`),
  );

  const r = s.reconciliation;
  $("recon").textContent = `Ledger check: cash ${fmtMoney(r.cash)} · open cost ${fmtMoney(r.open_cost)} · ` +
    `last import ${r.last_import ?? "never"}. These should match your brokerage.`;
}

// ── Performance chart ────────────────────────────────────────────────────────

let perfData = null;

function renderLegend() {
  const legend = $("legend");
  legend.replaceChildren();
  for (const [key, name] of [["portfolio", "Portfolio"], ["spy", "SPY (total return)"]]) {
    const item = el("span");
    item.append(el("span", { class: `key key-${key}`, "aria-hidden": "true" }), document.createTextNode(name));
    legend.append(item);
  }
}

function tipRow(key, name, v) {
  const row = el("div", { class: "tip-row" });
  row.append(el("span", { class: `key key-${key}`, "aria-hidden": "true" }), el("strong", {}, fmtPct(v)), el("span", {}, name));
  return row;
}

function renderChart(p) {
  perfData = p;
  const box = $("chart");
  const tip = $("tooltip");
  box.replaceChildren();
  tip.hidden = true;
  const pts = p.series;
  if (!pts.length) return;

  const W = Math.max(box.clientWidth, 320);
  const H = 260;
  const m = { l: 52, r: 104, t: 12, b: 28 };
  const vals = pts.flatMap((d) => [d.portfolio - 1, d.spy == null ? null : d.spy - 1]).filter((v) => v != null);
  let lo = Math.min(0, ...vals);
  let hi = Math.max(0, ...vals);
  const pad = (hi - lo) * 0.1 || 0.01;
  lo -= pad;
  hi += pad;
  const x = (i) => m.l + (pts.length < 2 ? 0 : (i / (pts.length - 1)) * (W - m.l - m.r));
  const y = (v) => m.t + (1 - (v - lo) / (hi - lo)) * (H - m.t - m.b);

  const root = svg("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", tabindex: "0",
    "aria-label": `Time-weighted return vs SPY, range ${p.range}. Use left and right arrow keys to read values.` });

  for (let k = 0; k <= 4; k++) {
    const v = lo + ((hi - lo) * k) / 4;
    root.append(svg("line", { class: "grid", x1: m.l, x2: W - m.r, y1: y(v), y2: y(v) }));
    root.append(svg("text", { class: "tick", x: m.l - 8, y: y(v) + 4, "text-anchor": "end" }, fmtPct(v, 1)));
  }
  root.append(svg("line", { class: "zero", x1: m.l, x2: W - m.r, y1: y(0), y2: y(0) }));
  root.append(svg("text", { class: "tick", x: x(0), y: H - 8, "text-anchor": "start" }, pts[0].date));
  if (pts.length > 1) root.append(svg("text", { class: "tick", x: x(pts.length - 1), y: H - 8, "text-anchor": "end" }, pts[pts.length - 1].date));

  const path = (key) => {
    let d = "";
    pts.forEach((pt, i) => {
      if (pt[key] == null) return;
      d += `${d ? "L" : "M"}${x(i).toFixed(1)},${y(pt[key] - 1).toFixed(1)}`;
    });
    return d;
  };
  root.append(svg("path", { class: "line spy", d: path("spy") }), svg("path", { class: "line portfolio", d: path("portfolio") }));

  // Direct end labels unless they would collide; the legend and tooltip carry identity either way.
  const last = pts.length - 1;
  const ends = [["portfolio", "Portfolio"], ["spy", "SPY"]]
    .filter(([key]) => pts[last][key] != null)
    .map(([key, name]) => ({ name, v: pts[last][key] - 1, yy: y(pts[last][key] - 1) }));
  if (ends.length < 2 || Math.abs(ends[0].yy - ends[1].yy) >= 16) {
    for (const e of ends) root.append(svg("text", { class: "end-label", x: x(last) + 8, y: e.yy + 4 }, `${e.name} ${fmtPct(e.v, 1)}`));
  }

  const hair = svg("line", { class: "crosshair", y1: m.t, y2: H - m.b, visibility: "hidden" });
  const dotSpy = svg("circle", { class: "dot spy", r: 4, visibility: "hidden" });
  const dotPort = svg("circle", { class: "dot portfolio", r: 4, visibility: "hidden" });
  const hit = svg("rect", { class: "hit", x: m.l, y: m.t, width: Math.max(W - m.l - m.r, 1), height: H - m.t - m.b });
  root.append(hair, dotSpy, dotPort, hit);

  let hover = null;
  const show = (i) => {
    hover = i;
    const d = pts[i];
    for (const [k, v] of [["x1", x(i)], ["x2", x(i)], ["visibility", "visible"]]) hair.setAttribute(k, v);
    dotPort.setAttribute("cx", x(i));
    dotPort.setAttribute("cy", y(d.portfolio - 1));
    dotPort.setAttribute("visibility", "visible");
    dotSpy.setAttribute("visibility", d.spy == null ? "hidden" : "visible");
    if (d.spy != null) {
      dotSpy.setAttribute("cx", x(i));
      dotSpy.setAttribute("cy", y(d.spy - 1));
    }
    tip.replaceChildren(
      el("div", { class: "tip-date" }, d.date + (d.stale ? " · stale price" : "")),
      tipRow("portfolio", "Portfolio", d.portfolio - 1),
      tipRow("spy", "SPY", d.spy == null ? null : d.spy - 1),
    );
    tip.hidden = false;
    const scale = box.clientWidth / W;
    const left = x(i) * scale + 12;
    tip.style.left = `${Math.min(left, box.clientWidth - tip.offsetWidth - 4)}px`;
    tip.style.top = `${m.t}px`;
  };
  const hide = () => {
    hover = null;
    for (const node of [hair, dotPort, dotSpy]) node.setAttribute("visibility", "hidden");
    tip.hidden = true;
  };
  const clamp = (i) => Math.max(0, Math.min(pts.length - 1, i));
  hit.addEventListener("pointermove", (ev) => {
    const rect = root.getBoundingClientRect();
    const px = ((ev.clientX - rect.left) / rect.width) * W;
    show(clamp(Math.round(((px - m.l) / Math.max(W - m.l - m.r, 1)) * (pts.length - 1))));
  });
  hit.addEventListener("pointerleave", hide);
  root.addEventListener("keydown", (ev) => {
    if (ev.key !== "ArrowLeft" && ev.key !== "ArrowRight") return;
    ev.preventDefault();
    show(clamp(hover == null ? last : hover + (ev.key === "ArrowRight" ? 1 : -1)));
  });
  root.addEventListener("blur", hide);
  box.append(root);
}

function renderPerfText(p) {
  $("range-stats").textContent = `${p.range}: portfolio ${fmtPct(p.twr)} · SPY ${fmtPct(p.spy_twr)} · ` +
    `max drawdown ${fmtPct(p.max_drawdown)}`;
  const body = $("perf-table").querySelector("tbody");
  body.replaceChildren(...p.series.map((d) => {
    const tr = el("tr");
    tr.append(el("td", {}, d.date + (d.stale ? " ⚠" : "")), el("td", { class: "num" }, fmtPct(d.portfolio - 1)),
      el("td", { class: "num" }, d.spy == null ? "—" : fmtPct(d.spy - 1)));
    return tr;
  }));
}

async function loadPerformance(range) {
  const box = $("chart");
  box.classList.add("loading");
  try {
    const p = await getJSON(`/dashboard/performance?range=${encodeURIComponent(range)}`);
    if (!p.empty) {
      renderChart(p);
      renderPerfText(p);
    }
    $("perf-error").hidden = true;
  } catch (err) {
    showError("perf-error", err);
  } finally {
    box.classList.remove("loading");
  }
}

// ── Holdings ─────────────────────────────────────────────────────────────────

function renderHoldings(h) {
  if (h.empty) return;
  const body = $("holdings").querySelector("tbody");
  body.replaceChildren();
  for (const r of h.rows) {
    const tr = el("tr");
    const price = el("td", { class: "num" }, fmtMoney(r.close));
    if (r.stale) price.append(el("span", { class: "badge", title: `last close ${r.price_date ?? "none"}` }, " ⚠ stale"));
    const unrealized = signedText(el("td", { class: "num" }), r.unrealized,
      `${fmtSignedMoney(r.unrealized)} (${fmtPct(r.unrealized_pct, 1)})`);
    const contribution = el("td", { class: "num" }, `${fmtSignedMoney(r.contribution)} (${fmtPct(r.contribution_pct, 2)})`);
    tr.append(el("th", { scope: "row" }, r.ticker), el("td", {}, r.sleeve ?? "—"), el("td", { class: "num" }, fmtNum(r.shares, 3)),
      price, el("td", { class: "num" }, fmtMoney(r.value)), el("td", { class: "num" }, fmtShare(r.weight)), unrealized, contribution);
    body.append(tr);
  }
  const cash = el("tr", { class: "cash-row" });
  cash.append(el("th", { scope: "row" }, "Cash"), el("td", {}, "cash"), el("td"), el("td"),
    el("td", { class: "num" }, fmtMoney(h.cash)), el("td", { class: "num" }, fmtShare(h.cash_weight)), el("td"), el("td"));
  body.append(cash);

  const notes = [];
  if (h.closed_positions.length) {
    notes.push("Fully sold: " + h.closed_positions.map((c) => `${c.ticker} ${fmtSignedMoney(c.total)}`).join(", ") + ".");
  }
  notes.push("Contribution = realized + unrealized P&L + dividends, as a share of net deposits.");
  $("holdings-note").textContent = notes.join(" ");
  if (h.config_error) showError("holdings-error", new Error(`config/sleeves.yaml: ${h.config_error}`));
}

// ── Boot ─────────────────────────────────────────────────────────────────────

document.addEventListener("DOMContentLoaded", () => {
  let range = "ALL";
  try {
    range = localStorage.getItem("dashboard-range") || "ALL";
  } catch { /* storage unavailable: use the default */ }
  const buttons = document.querySelectorAll(".ranges button[data-range]");
  const press = (r) => buttons.forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.range === r)));
  press(range);
  buttons.forEach((b) => b.addEventListener("click", () => {
    range = b.dataset.range;
    press(range);
    try { localStorage.setItem("dashboard-range", range); } catch { /* ignore */ }
    loadPerformance(range);
  }));

  let resizeTimer = null;
  window.addEventListener("resize", () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => perfData && renderChart(perfData), 150);
  });

  renderLegend();
  getJSON("/dashboard/summary").then(renderSummary).catch((err) => showError("summary-error", err));
  loadPerformance(range);
  getJSON("/dashboard/holdings").then(renderHoldings).catch((err) => showError("holdings-error", err));
});
```

- [ ] **Step 2: Create `.claude/launch.json`** (local preview config; do not commit)

```json
{
  "version": "0.0.1",
  "configurations": [
    {
      "name": "dashboard",
      "runtimeExecutable": "python3",
      "runtimeArgs": ["-m", "api.server"],
      "port": 8765
    }
  ]
}
```

- [ ] **Step 3: Run the full test suite**

Run: `$PY -m pytest -q tests`
Expected: everything passes except the two pre-existing `test_risk_metrics.py` Sharpe/Sortino failures (Plan 2 fixes those).

- [ ] **Step 4: Browser check**

Start the `dashboard` preview (`preview_start` with name `dashboard`) and open `http://127.0.0.1:8765/`. Verify:
- Hero shows the account value, the dollar gain on $10,000 deposited, TWR vs SPY, max drawdown, Sharpe as `n/60 days`, and win rate `2/2 closed`.
- The "as of" line warns about stale prices for AAOI and SPY.
- The chart draws two lines with a legend; hovering shows the crosshair tooltip with both values; arrow keys move it after focusing the chart; the range buttons re-draw it and remember the choice on reload.
- The holdings table lists 12 rows plus Cash, with AAOI badged stale, and sleeves `core` for VOO/VUG/VTV/VEA/SMH and `stocks` for the rest.
- No console errors (`read_console_messages` with `onlyErrors`), and in particular no CSP violations.
- Dark mode (`resize_window` `colorScheme: "dark"`) and the mobile preset (375 px: no horizontal page scroll; tables scroll inside their cards). Reset with preset `desktop` afterwards.

- [ ] **Step 5: Commit**

```bash
git add api/static/dashboard.js
git commit -m "feat: draw dashboard hero, return chart and holdings table

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
git push origin main
```
