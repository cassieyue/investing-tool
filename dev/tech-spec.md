# Technical Specification — Investment Tool
> Version: 1.4 | Created: 2026-06-22 | Updated: 2026-08-25 | Status: Active
> Arch design: `dev/arch-design.md` v1.5 | PRD: `pm/prd.md` (Phase 1: Security Master Foundation)
> §1–21 cover the original screener pipeline (unchanged). §22 is the 2026-08-19 Phase 1 addendum. §23 is the 2026-08-20 full-universe coverage addendum. §24 is the 2026-08-25 news/sentiment addendum. §25 is the 2026-08-25 structural-gaps addendum (Phase 0.7).

---

## 0. Conventions

- All dates stored as ISO 8601 strings: `YYYY-MM-DD`
- All DB writes use upsert (`INSERT OR REPLACE` / `ON CONFLICT DO UPDATE`) — re-runs are always safe
- All functions that touch external APIs return `None` on failure and log to `alerts`
- Boolean DB columns stored as `INTEGER` (1 / 0); Python code uses `bool()`
- Signal computation always operates on a specific `as_of_date` — no implicit "today"

---

## 1. `db/connection.py`

### Purpose
Thin wrapper over `sqlite3` providing a connection, cursor utilities, and upsert helpers. All other modules import from here — no module calls `sqlite3` directly.

### Interface

```python
def get_connection(db_path: str = None) -> sqlite3.Connection:
    """
    Returns a connection to research.db.
    db_path defaults to config.DB_PATH.
    Sets row_factory = sqlite3.Row so columns are accessible by name.
    Enables WAL mode and foreign key enforcement on every connection.
    """

def execute(sql: str, params: tuple = ()) -> sqlite3.Cursor:
    """Single statement — use for INSERT, UPDATE, DELETE."""

def fetchall(sql: str, params: tuple = ()) -> list[sqlite3.Row]:
    """SELECT returning all rows."""

def fetchone(sql: str, params: tuple = ()) -> sqlite3.Row | None:
    """SELECT returning first row or None."""

def executemany(sql: str, rows: list[tuple]) -> int:
    """Batch insert — returns row count. Used for bulk upserts."""
```

### Notes
- WAL mode (`PRAGMA journal_mode=WAL`) allows concurrent reads during writes
- `PRAGMA foreign_keys = ON` enforces referential integrity at runtime (SQLite default is off)
- Callers should not manage transactions directly; `executemany` wraps in a single transaction

---

## 2. `data/security_master.py`

### Purpose
Manages the S&P 500 security universe. Populates `securities` and `security_universe_tags` on first run; refreshes monthly.

### Function: `load_sp500() -> list[dict]`
```
Source: Wikipedia S&P 500 constituents table via pandas read_html, or FMP /v3/sp500_constituent
Returns: list of {ticker, name, exchange, sector, industry}
Edge case: tickers with dots (e.g. BRK.B) → normalize to BRK-B (yfinance convention)
```

### Function: `refresh(universe: str = "sp500") -> dict`
```
1. Fetch current constituents from source
2. For each ticker:
   a. UPSERT into securities (name, exchange, sector, industry, security_type='equity', active=1)
   b. UPSERT into security_universe_tags (ticker, tag=universe, added_date=today)
3. Detect removals: tickers in DB with tag=universe but absent from current fetch
   → set securities.active = 0 (never delete)
   → log removal to job_log
4. Load sector ETFs and macro instruments from config.SECTOR_ETFS + config.MACRO_INSTRUMENTS
   → UPSERT into securities with security_type='etf'
   → UPSERT into security_universe_tags with tag='etf'
Returns: {added: int, removed: int, unchanged: int}
```

### Function: `get_active_tickers(universe: str = "sp500", security_type: str = None) -> list[str]`
```
SQL:
  SELECT s.ticker FROM securities s
  JOIN security_universe_tags t ON s.ticker = t.ticker
  WHERE t.tag = :universe AND s.active = 1
  [AND s.security_type = :security_type if provided]
Returns list of ticker strings.
```

---

## 3. `data/price_ingestion.py`

### Purpose
Fetches and stores daily OHLCV + adjusted close. yfinance primary, FMP fallback per ticker.

### Function: `bulk_load(tickers: list[str], years: int = 5) -> dict`
```
1. Chunk tickers into batches of 100 (yfinance handles multi-ticker download)
2. For each batch:
   yf.download(tickers=batch, period=f"{years}y", auto_adjust=False, threads=True)
3. Reshape output: one row per (ticker, date)
4. Upsert all rows into prices
5. For any ticker with zero rows returned → attempt FMP fallback (fetch_fmp_prices)
Returns: {loaded: int, failed: list[str]}
```

### Function: `incremental_update(tickers: list[str], as_of_date: str) -> dict`
```
1. For each ticker:
   a. Find last stored date: SELECT MAX(date) FROM prices WHERE ticker = ?
   b. If last_date == as_of_date → skip (already current)
   c. Fetch from (last_date + 1 trading day) to as_of_date via yfinance
   d. Upsert rows; on failure → FMP fallback
2. After all tickers: run gap_detection(as_of_date)
Returns: {updated: int, skipped: int, failed: list[str]}
```

### Function: `fetch_fmp_prices(ticker: str, start: str, end: str) -> pd.DataFrame | None`
```
GET https://financialmodelingprep.com/api/v3/historical-price-full/{ticker}
    ?from={start}&to={end}&apikey={FMP_API_KEY}
Parse response['historical'] into DataFrame with columns: date, open, high, low, close, adjClose, volume
Rename adjClose → adj_close
Return None on any HTTP error or empty response; log to alerts
```

### Function: `gap_detection(as_of_date: str) -> list[str]`
```
Find tickers where the last stored price date is more than 2 trading days before as_of_date.
Logic:
  trading_days = get_trading_days(as_of_date - 10 calendar days, as_of_date)
  For each ticker: last_date = MAX(date) from prices
  If trading_days.index(last_date) < len(trading_days) - 2 → flag
Write alert: {alert_type='data_gap', ticker=ticker, message=f"Missing data since {last_date}"}
Returns list of flagged tickers.
```

### Helper: `get_trading_days(start: str, end: str) -> list[str]`
```
Use pandas_market_calendars (NYSE) or filter pd.bdate_range for US trading days.
Returns sorted list of YYYY-MM-DD strings.
```

---

## 4. `data/financial_ingestion.py`

### Purpose
Fetches quarterly fundamentals and TTM figures from FMP. Computes valuation ratios.

### Function: `refresh(tickers: list[str]) -> dict`
```
For each ticker:
  1. GET /v3/income-statement/{ticker}?limit=8&apikey=...
  2. GET /v3/balance-sheet-statement/{ticker}?limit=8&apikey=...
  3. GET /v3/cash-flow-statement/{ticker}?limit=8&apikey=...
  4. For each period: upsert into financials (period_type='quarterly')
  5. Compute TTM: sum last 4 quarters for flow items (revenue, ebitda, net_income, fcf)
     use latest quarter snapshot for balance sheet items (debt, cash)
  6. Upsert TTM row (period='TTM', period_type='ttm')
  7. Compute and store valuation ratios (see below)
Returns: {updated: int, failed: list[str]}
```

### Valuation ratio computation
```
Requires current market price → fetch from prices table (latest adj_close)

shares_outstanding: from FMP /v3/profile/{ticker} → response[0]['sharesOutstanding']
market_cap = price * shares_outstanding
enterprise_value = market_cap + total_debt - cash

pe_ttm      = price / eps_diluted_ttm       (None if eps <= 0)
ev_ebitda   = enterprise_value / ebitda_ttm (None if ebitda <= 0)
ev_revenue  = enterprise_value / revenue_ttm
p_fcf       = market_cap / fcf_ttm          (None if fcf <= 0)

Upsert computed ratios into financials row for period='TTM'
```

### Revenue growth (TTM YoY)
```
revenue_growth_ttm = (revenue_ttm_current / revenue_ttm_prior_year) - 1
prior_year TTM: most recent TTM where report_date <= (today - 365 days)
Store as additional column in financials or compute on-the-fly in screener
```

---

## 5. `data/fred_ingestion.py`

### Purpose
Fetches 10-year (DGS10) and 2-year (DGS2) Treasury yields from FRED. Used by macro regime module.

### Function: `bulk_load(years: int = 5) -> dict`
```
For series_id in ['DGS10', 'DGS2']:
  GET https://api.stlouisfed.org/fred/series/observations
      ?series_id={series_id}&observation_start={start_date}
      &file_type=json&api_key={FRED_API_KEY}
  Parse observations: [{date, value}] — value is '.' for missing days → store as NULL
  Upsert all rows into fred_data
Returns: {DGS10: int, DGS2: int}  — row counts per series
```

### Function: `fetch_latest() -> dict`
```
For each series:
  last_date = SELECT MAX(date) FROM fred_data WHERE series_id = ?
  Fetch from (last_date + 1 day) to today
  Upsert new rows
Returns: {DGS10: int, DGS2: int}  — new rows added
```

### Function: `get_yield_curve(as_of_date: str) -> float | None`
```
Fetch most recent non-null DGS10 and DGS2 on or before as_of_date:
  SELECT value FROM fred_data
  WHERE series_id = 'DGS10' AND date <= :date AND value IS NOT NULL
  ORDER BY date DESC LIMIT 1

yield_curve = dgs10 - dgs2
Returns None if either series is unavailable → caller uses 4-factor regime score
```

---

## 6. `signals/macro_regime.py`

### Purpose
Computes a 5-factor regime score (0–5) and classifies market environment as Risk-On / Neutral / Risk-Off.

### Function: `compute(as_of_date: str) -> dict`
```
Factor computation:

1. SPX vs 200MA
   prices_df = fetch prices for SPY, last 210 trading days
   ma_200 = prices_df['adj_close'].rolling(200).mean().iloc[-1]
   f1 = 1 if current_price > ma_200 else 0

2. Breadth: % S&P 500 stocks above 50MA
   For all S&P 500 equity tickers:
     load security_trend row for as_of_date
     breadth_pct = count(above_50ma=1) / total * 100
   f2 = 1 if breadth_pct >= 60 else 0

3. VIX level
   vix = latest adj_close for '^VIX' on or before as_of_date
   f3 = 1 if vix < 20 else 0

4. Yield curve (10Y - 2Y)
   yield_curve = fred_ingestion.get_yield_curve(as_of_date)
   f4 = 1 if yield_curve is not None and yield_curve > 0 else 0
   if yield_curve is None → f4 = None (factor skipped)

5. HY credit spread (HYG proxy)
   hyg_price = latest adj_close for HYG
   hyg_ma_50 = rolling 50-day mean of HYG
   f5 = 1 if hyg_price > hyg_ma_50 else 0
   (HYG above its MA → credit conditions stable → risk-on signal)

score = sum of non-None factors
factors_used = count of non-None factors (4 or 5)

regime:
  if factors_used == 5: risk_on >= 4 → Risk-On | == 3 → Neutral | <= 2 → Risk-Off
  if factors_used == 4: risk_on >= 3 → Risk-On | == 2 → Neutral | <= 1 → Risk-Off

Upsert into macro_signals
Returns: {regime_score, regime, factors_used, ...all factor values}
```

---

## 7. `signals/sector_rotation.py`

### Purpose
Ranks 11 GICS sectors by weighted relative strength vs. SPY. Stores weekly rankings with momentum direction.

### Function: `compute(as_of_date: str) -> list[dict]`
```
For each sector in config.SECTOR_ETFS:
  etf_ticker = config.SECTOR_ETFS[sector]
  
  1. Load price history for etf_ticker and SPY, last 135 trading days
  
  2. Compute RS ratios:
     rs_ratio(n) = (etf_price_today / etf_price_n_days_ago) /
                   (spy_price_today / spy_price_n_days_ago)
     rs_4w  = rs_ratio(20)
     rs_13w = rs_ratio(65)
     rs_26w = rs_ratio(130)

  3. Composite score:
     score = 0.5 * rs_4w + 0.3 * rs_13w + 0.2 * rs_26w

Rank sectors 1–11 by composite_score descending (1 = strongest)

Prior week rank: SELECT rank FROM sector_ranks
  WHERE sector = ? ORDER BY date DESC LIMIT 1
rank_change = prior_rank - current_rank
  (positive = improved rank, e.g. was 5 now 3 → change = +2)

Upsert all 11 rows into sector_ranks
Returns: list of {sector, rs_4w, rs_13w, rs_26w, composite_score, rank, rank_change}
```

---

## 8. `signals/security_trend.py`

### Purpose
Computes daily per-stock trend signals: MA structure, RSI, MACD, relative strength vs. sector ETF.

### Function: `compute_batch(tickers: list[str], as_of_date: str) -> dict`
```
For each ticker:
  1. Load last 210 trading days of adj_close from prices
     (210 ensures 200MA has enough data; MACD needs ~35 for warmup)

  2. MA structure (plain pandas — see §16/ADR-32 in arch-design.md):
     df['ma50']  = df['adj_close'].rolling(window=50).mean()
     df['ma200'] = df['adj_close'].rolling(window=200).mean()
     above_50ma  = bool(latest_close > df['ma50'].iloc[-1])
     above_200ma = bool(latest_close > df['ma200'].iloc[-1])
     ma_alignment = bool(df['ma50'].iloc[-1] > df['ma200'].iloc[-1])

  3. RSI (plain pandas, Wilder's smoothing):
     delta = df['adj_close'].diff()
     gain = delta.where(delta > 0, 0.0)
     loss = -delta.where(delta < 0, 0.0)
     avg_gain = gain.ewm(alpha=1/14, min_periods=14, adjust=False).mean()
     avg_loss = loss.ewm(alpha=1/14, min_periods=14, adjust=False).mean()
     rs = avg_gain / avg_loss
     df['rsi'] = 100 - (100 / (1 + rs))
     rsi = round(df['rsi'].iloc[-1], 2)

  4. MACD (plain pandas, dual EMA — adjust=False, not pandas' default adjust=True):
     ema_fast = df['adj_close'].ewm(span=12, adjust=False).mean()
     ema_slow = df['adj_close'].ewm(span=26, adjust=False).mean()
     macd_line   = ema_fast - ema_slow
     signal_line = macd_line.ewm(span=9, adjust=False).mean()
     macd_signal = 'bullish' if macd_line.iloc[-1] > signal_line.iloc[-1] else 'bearish'

  5. RS vs sector ETF:
     sector = securities.sector for this ticker
     sector_etf = config.SECTOR_ETFS[sector]
     Load last 65 trading days of adj_close for ticker and sector_etf
     rs_vs_sector = (ticker_return_65d) / (etf_return_65d)
       where return = (price_today / price_65d_ago) - 1 ... actually:
       rs_vs_sector = (ticker_price_today / ticker_price_65d_ago) /
                      (etf_price_today / etf_price_65d_ago)
     rs_vs_sector > 1.0 → stock outperforming sector over 13 weeks

  Upsert row into security_trend

  Skip ticker if < 60 trading days of price history available; log to alerts
Returns: {"computed": int, "skipped": int, "failed": list[str]}
```

### Edge cases
- ETF tickers (`security_type = 'etf'`): skip MACD and RS vs sector; still compute MA + RSI for macro use
- Tickers with < 60 days of data (new listings): skip and log `alert_type='data_gap'`
- NaN from rolling calculations before the window has filled (e.g. above_200ma with 60-199 days of history): checked via `pd.isna()` on the latest value directly and stored as `None` (SQL NULL) rather than `.dropna()`'d — deliberate, since dropna+iloc[-1] would either raise on an empty result or silently return a stale non-latest value.

---

## 9. `screener/screener.py`

### Purpose
Applies configurable filter set to the security universe and returns a ranked shortlist.

### Screener profile YAML format

```yaml
# screener/profiles/growth_momentum.yaml
name: growth_momentum
description: Stocks in uptrend, leading sector, strong fundamentals

filters:
  above_50ma: true
  above_200ma: true
  rsi_min: 40
  rsi_max: 70
  rs_vs_sector_min: 1.0       # outperforming sector ETF
  sector_rank_max: 5           # in top 5 ranked sectors
  market_cap_min_B: 2          # $2B minimum
  revenue_growth_ttm_min: 0.05 # 5% TTM revenue growth

ranking:
  weights:
    sector_rank_score: 0.30    # inverse rank (11 - rank) / 10
    rs_vs_sector: 0.25
    rsi_score: 0.20            # normalized: (rsi - 40) / 30
    ma_alignment: 0.15         # 1 if true, 0 if false
    revenue_growth: 0.10

output:
  top_n: 10

invalidation:
  rsi_above: 75
  sector_rank_below: 7
  price_below_200ma: true
```

### Function: `run(profile_name: str, as_of_date: str, universe: str = "sp500") -> list[dict]`
```
1. Load profile from screener/profiles/{profile_name}.yaml

2. Build candidate universe (explicit column list, not `st.*`/`f.*` — avoids
   ambiguous duplicate-named columns across the joined tables; joins on the
   latest available date <= as_of_date, not an exact match — see
   arch-design.md §17/ADR-34 for why an exact match silently returns zero
   candidates every time jobs/weekly.py actually runs):
   SELECT s.ticker, s.sector, s.market_cap, s.market_cap_band,
          st.above_50ma, st.above_200ma, st.ma_alignment, st.rsi,
          st.macd_signal, st.rs_vs_sector,
          f.revenue_growth_ttm, f.ev_ebitda_ttm,
          sr.rank AS sector_rank
   FROM securities s
   JOIN security_universe_tags t ON s.ticker = t.ticker AND t.tag = :universe
   JOIN security_trend st ON st.ticker = s.ticker
        AND st.date = (SELECT MAX(date) FROM security_trend WHERE date <= :as_of_date)
   JOIN financials f ON f.ticker = s.ticker AND f.period_type = 'ttm'
   LEFT JOIN sector_ranks sr ON sr.sector = s.sector
        AND sr.date = (SELECT MAX(date) FROM sector_ranks WHERE date <= :as_of_date)
   WHERE s.active = 1 AND s.security_type = 'equity'

3. Apply filters: for each candidate row, call screener.explainer.explain(ticker, row, profile)
   — the single source of filter-evaluation logic (screener.py never
   re-implements evaluate_filter() itself). passed_all decides shortlist
   membership; the per-filter breakdown for failing rows feeds the
   exclusion log.

4. Rank passing rows by composite score:
   score = sum(weight * normalised_value for each ranking factor)

5. Return top_n rows as list[dict] with fields:
   ticker, sector, sector_rank, above_50ma, above_200ma, ma_alignment,
   rsi, macd_signal, rs_vs_sector, revenue_growth_ttm, ev_ebitda_ttm,
   composite_score, rank

Also write excluded tickers + reasons to:
  reports/output/exclusions/{as_of_date}-{profile_name}.json
```

### Function: `get_invalidation_conditions(profile_name: str) -> dict`
```
Load profile YAML and return profile['invalidation'] dict.
Used by thesis_integrity.py.
```

---

## 10. `screener/explainer.py`

### Purpose
Produces a per-ticker, per-filter pass/fail breakdown for the exclusion log and digest.

### Function: `explain(ticker: str, row: dict, profile: dict) -> dict`
```
For each filter in profile['filters']:
  actual_value = row[corresponding_field]
  passed = evaluate_filter(filter_name, filter_value, actual_value)
  result[filter_name] = {
    'passed': passed,
    'actual': actual_value,
    'threshold': filter_value,
    'label': f"{field}: {actual_value} — {'PASS' if passed else 'FAIL'} (threshold: {filter_value})"
  }
Returns: {ticker, passed_all: bool, filters: {filter_name: result}}
```

---

## 11. `ai/formatter.py`

### Purpose
Converts a screener result row into the structured JSON payload sent to Claude.

### Function: `build_payload(row: dict) -> dict`
```
Returns:
{
  "ticker": row['ticker'],
  "sector": row['sector'],
  "sector_rank": row['sector_rank'],          # 1–11
  "above_50ma": bool(row['above_50ma']),
  "above_200ma": bool(row['above_200ma']),
  "ma_alignment": bool(row['ma_alignment']),
  "rsi": round(row['rsi'], 1),
  "macd_signal": row['macd_signal'],           # bullish / bearish
  "rs_vs_sector": round(row['rs_vs_sector'], 3),
  "ev_ebitda_ttm": row['ev_ebitda_ttm'],       # None if unavailable
  "revenue_growth_ttm": row['revenue_growth_ttm'],
}
```

### Function: `compute_hash(payload: dict) -> str`
```
import hashlib, json
canonical = json.dumps(payload, sort_keys=True)
return hashlib.sha256(canonical.encode()).hexdigest()
```

---

## 12. `ai/thesis.py`

### Purpose
Generates 3-sentence investment theses via the Anthropic API. Caches by signal hash; runs async in parallel.

### System prompt (constant)
```
You are a systematic equity research analyst. Given structured quantitative signals
for a stock, write exactly 3 sentences covering:
1. The technical trend and momentum rationale
2. The fundamental support for the idea
3. The key risk to the thesis

Be specific. Reference the actual signal values. Do not hedge excessively.
Output only the 3 sentences — no headers, no bullet points.
```

### Function: `async generate_one(ticker: str, payload: dict, signal_hash: str, date: str) -> str`
```
1. Check cache: SELECT thesis_text FROM theses WHERE ticker=? AND signal_hash=?
   If found → return cached thesis

2. Build user message:
   f"Generate an investment thesis for {ticker}.\n\nSignals:\n{json.dumps(payload, indent=2)}"

3. Call Anthropic API (async):
   client = anthropic.AsyncAnthropic()
   message = await client.messages.create(
     model="claude-sonnet-4-6",
     max_tokens=300,
     system=SYSTEM_PROMPT,
     messages=[{"role": "user", "content": user_message}]
   )
   thesis_text = message.content[0].text.strip()

4. Upsert into theses: {ticker, date, signal_hash, thesis_text}
5. Return thesis_text

On any exception → return "[Thesis unavailable — API error]"
  log to alerts (api_error)
```

### Function: `async generate_batch(shortlist: list[dict], date: str) -> list[dict]`
```
tasks = [generate_one(row['ticker'], build_payload(row), compute_hash(...), date)
         for row in shortlist]
theses = await asyncio.gather(*tasks, return_exceptions=True)
For each result: if Exception → replace with placeholder string
Return shortlist with thesis_text added to each row
```

### Wrapper for synchronous callers
```python
def generate_batch_sync(shortlist, date):
    return asyncio.run(generate_batch(shortlist, date))
```

---

## 13. `tracking/performance.py`

### Purpose
Records screener entries, computes weekly returns, detects exits.

### Function: `update(shortlist_tickers: list[str], as_of_date: str) -> dict`
```
1. Record new entries:
   For each ticker in shortlist_tickers:
     existing = SELECT * FROM recommendations WHERE ticker=? AND exit_date IS NULL
     If no open row → INSERT {ticker, entry_date=as_of_date,
                              entry_price=adj_close on as_of_date}

2. Update returns for all open positions:
   open_recs = SELECT * FROM recommendations WHERE exit_date IS NULL
   For each open rec:
     current_price = adj_close for ticker on as_of_date
     spy_entry     = adj_close for SPY on rec.entry_date
     spy_current   = adj_close for SPY on as_of_date
     return_pct      = (current_price / entry_price) - 1
     spy_return_pct  = (spy_current / spy_entry) - 1
     UPDATE recommendations SET return_pct=?, spy_return_pct=?

3. Detect exits:
   For open positions NOT in shortlist_tickers:
     absent_weeks[ticker] += 1  (tracked via a helper query on prior 2 digests)
     If absent_weeks[ticker] >= 2:
       UPDATE recommendations SET exit_date=as_of_date, exit_price=adj_close

Returns: {new_entries: int, updated: int, exits: int}
```

### Exit detection helper
```
To count consecutive absent weeks:
  Check last 2 weekly digest dates (from job_log where job_name='weekly' AND status='success')
  For each date, check if ticker appeared in recommendations with entry on or before that date
  and no exit. If absent from shortlist both weeks → exit.
```

---

## 14. `tracking/thesis_integrity.py`

### Purpose
Checks active shortlist names against invalidation conditions from the screener profile.

### Function: `check(shortlist: list[dict], profile_name: str, as_of_date: str) -> list[dict]`
```
conditions = screener.get_invalidation_conditions(profile_name)
alerts_triggered = []

For each ticker in shortlist:
  triggered = []

  if 'rsi_above' in conditions:
    if row['rsi'] > conditions['rsi_above']:
      triggered.append({condition: 'rsi_above', threshold: ..., actual: row['rsi']})

  if 'sector_rank_below' in conditions:
    if row['sector_rank'] > conditions['sector_rank_below']:
      triggered.append({...})

  if 'price_below_200ma' in conditions and conditions['price_below_200ma']:
    if not row['above_200ma']:
      triggered.append({...})

  For each triggered condition:
    INSERT INTO alerts {date=as_of_date, ticker, alert_type='thesis_integrity',
      message=f"{ticker}: {condition} triggered — actual={actual}, threshold={threshold}"}

Returns: list of {ticker, conditions_triggered: list}
```

---

## 15. `tracking/earnings_calendar.py`

### Purpose
Fetches next earnings dates for shortlist tickers; flags event risk in the digest.

### Function: `refresh(tickers: list[str], as_of_date: str) -> dict`
```
For each ticker:
  GET https://financialmodelingprep.com/api/v3/historical/earning_calendar/{ticker}
      ?apikey={FMP_API_KEY}
  Find earliest future date >= as_of_date in response
  UPSERT into earnings_calendar {ticker, next_earnings_date, source='fmp', updated_date=today}
Returns: {updated: int, failed: list[str]}
```

### Function: `get_event_risk(tickers: list[str], as_of_date: str, window_days: int = 7) -> dict`
```
SELECT ticker, next_earnings_date FROM earnings_calendar
WHERE ticker IN (...) AND next_earnings_date IS NOT NULL
  AND next_earnings_date BETWEEN :as_of_date AND :as_of_date + 7 days

Returns: {ticker: next_earnings_date} for tickers reporting within window
```

---

## 16. `reports/digest.py`

### Purpose
Assembles all pipeline outputs into a structured data object and renders it to MD / HTML / PDF using Jinja2 templates.

### Function: `build_digest_data(as_of_date: str, shortlist: list[dict]) -> dict`
```
Returns a dict passed directly to Jinja2 templates:
{
  "date": as_of_date,
  "macro": {regime, regime_score, factors_used, vix, yield_curve, breadth_pct},
  "sectors": {
    "top3": [sorted sector_ranks rows, rank 1–3],
    "bottom3": [sorted sector_ranks rows, rank 9–11],
    "all": [all 11 rows]
  },
  "shortlist": [  ← each row from screener + thesis + earnings flag
    {ticker, sector, sector_rank, above_50ma, above_200ma, rsi, macd_signal,
     rs_vs_sector, ev_ebitda_ttm, revenue_growth_ttm, thesis_text,
     earnings_flag: None or "Reports YYYY-MM-DD — event risk present"}
  ],
  "past_ideas": [  ← recommendations entered ~4 weeks ago
    {ticker, entry_date, return_pct, spy_return_pct, outperformed: bool}
  ],
  "thesis_alerts": [  ← from alerts table, thesis_integrity type
    {ticker, condition, actual, threshold}
  ],
  "pipeline_health": {
    "jobs": [job_log rows for current week],
    "data_gaps": [alert rows, alert_type='data_gap', undelivered],
    "api_errors": [alert rows, alert_type='api_error', undelivered]
  }
}
```

### Function: `render(digest_data: dict, format: str, output_dir: str) -> str`
```
format in ['markdown', 'html', 'pdf']

markdown:
  template = Jinja2 env.get_template('digest.md.j2')
  output = template.render(**digest_data)
  write to {output_dir}/{date}.md
  return file path

html:
  template = Jinja2 env.get_template('digest.html.j2')
  output = template.render(**digest_data)
  write to {output_dir}/{date}.html
  return file path

pdf:
  render html first → {date}.html
  import weasyprint
  weasyprint.HTML(filename=html_path).write_pdf(pdf_path)
  return pdf file path

After writing: mark all digest_data['pipeline_health'] alerts as delivered=1
```

### Template structure — `digest.md.j2`
```
# Weekly Research Digest — {{ date }}

## Macro Regime
**{{ macro.regime }}** ({{ macro.regime_score }}/{{ macro.factors_used }} factors)
...factor values...

## Sector Rotation
**Top 3:** {% for s in sectors.top3 %}...{% endfor %}
**Bottom 3:** {% for s in sectors.bottom3 %}...{% endfor %}

## Shortlist ({{ shortlist|length }} names)
{% for stock in shortlist %}
### {{ stock.ticker }} — {{ stock.sector }} (Sector rank: {{ stock.sector_rank }})
| Signal | Value |
...signal snapshot table...
{{ stock.thesis_text }}
{% if stock.earnings_flag %}⚠️ {{ stock.earnings_flag }}{% endif %}
{% endfor %}

## Past Ideas (~4 weeks ago)
...

## Thesis Alerts
...

## Pipeline Health
...
```

---

## 17. `jobs/nightly.py`

### Purpose
Runs after market close (6:30 PM ET) on trading days. Updates prices and daily signals.

### Execution sequence
```python
def run(as_of_date: str = None):
    as_of_date = as_of_date or today_str()
    start = time.time()
    log_job_start('nightly', as_of_date)

    tickers = security_master.get_active_tickers('sp500')
    etf_tickers = security_master.get_active_tickers(security_type='etf')
    all_tickers = tickers + etf_tickers

    # 1. Price update
    result = price_ingestion.incremental_update(all_tickers, as_of_date)

    # 2. Daily signals (equities only)
    rows = security_trend.compute_batch(tickers, as_of_date)

    # 3. Financial refresh (weekly cadence — runs only on Mondays in nightly job,
    #    or every run if last refresh > 7 days ago)
    if should_refresh_financials(as_of_date):
        financial_ingestion.refresh(tickers)

    log_job_end('nightly', as_of_date, rows_processed=result['updated'] + rows,
                duration_ms=elapsed(start))
```

---

## 18. `jobs/weekly.py`

### Purpose
Runs Monday 7 AM ET. Executes the full research pipeline and produces the digest.

### Execution sequence
```python
def run(as_of_date: str = None):
    as_of_date = as_of_date or today_str()
    log_job_start('weekly', as_of_date)

    # Read output format from config
    fmt = config.get('digest_format', 'markdown')

    # 1. FRED yield curve data
    fred_ingestion.fetch_latest()

    # 2. Weekly signals
    macro   = macro_regime.compute(as_of_date)
    sectors = sector_rotation.compute(as_of_date)

    # 3. Screener
    shortlist = screener.run('growth_momentum', as_of_date)

    # 4. AI theses (async)
    shortlist = thesis.generate_batch_sync(shortlist, as_of_date)

    # 5. Tracking
    performance.update([r['ticker'] for r in shortlist], as_of_date)
    thesis_integrity.check(shortlist, 'growth_momentum', as_of_date)
    earnings_calendar.refresh([r['ticker'] for r in shortlist], as_of_date)

    # 6. Digest
    data = digest.build_digest_data(as_of_date, shortlist)
    path = digest.render(data, fmt, 'reports/output')

    print(f"Digest written: {path}")
    log_job_end('weekly', as_of_date, ...)
```

---

## 19. `setup.py`

### Purpose
One-time setup: creates DB, loads schema, populates security master, bulk-loads 5yr price history and 8 quarters of financials.

### Execution sequence
```
python setup.py [--universe sp500] [--years 5]

1. Create db/ directory if absent
2. Run db/schema.sql via connection.py
3. security_master.refresh(universe)
4. price_ingestion.bulk_load(all_tickers, years)
5. fred_ingestion.bulk_load(years)
6. financial_ingestion.refresh(equity_tickers)
7. Print completion summary: tickers loaded, price rows, financial rows, any gaps
```

---

## 20. Dependencies

```
# requirements.txt
anthropic>=0.28        # Claude API — async client
yfinance>=0.2.40       # Price data primary source
pandas>=2.0            # RSI/MACD/SMA implemented directly (rolling/ewm) — see §8, arch-design.md ADR-32.
                       # pandas-ta cannot install on Python 3.14 (transitive numba constraint <3.14); dropped, no replacement lib added.
requests>=2.31         # FMP + FRED HTTP calls
pyyaml>=6.0            # Screener profile configs
jinja2>=3.1            # Digest templating
weasyprint>=60.0       # HTML → PDF (requires system libpango, libcairo)
python-dotenv>=1.0     # Load .env for API keys in local dev
pytest>=8.0            # Testing
pytest-asyncio>=0.23   # Async test support
```

---

## 21. Environment Variables

```bash
# .env (never committed)
FMP_API_KEY=...
FRED_API_KEY=...
ANTHROPIC_API_KEY=...
POLYGON_API_KEY=...    # reserved; not used in v1
```

Loaded in `config.py` via `python-dotenv`. All modules read keys from `config.*_API_KEY` — never from `os.getenv` directly.

---

## 22. Phase 1 Addendum — Security Master Foundation

Scoped to `pm/prd.md` FR-001–FR-007. New/modified modules only; §1–21 above are unchanged and remain accurate for the existing screener pipeline.

### 22.1 `data/security_master.py` — additions (FR-001, FR-004)

#### Function: `load_all_us_equity() -> list[dict]`
Fetches `nasdaqlisted.txt` and `otherlisted.txt` from NASDAQ Trader (pipe-delimited, footer row stripped), filters `Test Issue == 'N'`, excludes tickers matching `.*[WRUZ]$` (warrants/rights/units/test issues — same regex as `mjac-yue/investment-tool`'s `_EXCLUDED_SUFFIX_RE`), and maps the `ETF` column (`Y`/`N`) to `security_type`. Returns the same `{ticker, name, exchange, sector, industry}` shape as the existing loaders so it can be registered in `_UNIVERSE_LOADERS["all_us_equity"]` without touching `refresh()`'s orchestration logic.

**Edge cases:**
- Ticker normalization: NASDAQ Trader's dual-class/share-class formatting must be independently verified against `_DUAL_CLASS_TICKER_FIX` — do not assume the iShares-sourced mapping built this session covers it (per ADR-09, `dev/arch-design.md` §11.5)
- Two files must be deduplicated on ticker (`drop_duplicates("ticker", keep="first")`, same as `mjac`'s pattern) since a ticker can theoretically appear in both

#### Function: `load_all_us_etfs() -> list[dict]`
Same source, filtered to `ETF == 'Y'` rows only. Separate function (not folded into `load_all_us_equity()`) so it can be tagged `"etf"` independently and enriched by `etf_info_ingestion.py` (§22.2) without conflating with the existing 23 curated sector/macro/benchmark ETFs, which keep their existing `"etf"`/`"macro"`/`"index"` tags from `_upsert_instrument()`.

**Interaction with existing deactivation logic:** both new loaders plug into the existing `refresh(universe=...)` function unchanged — the stale-tag-immediate-delete fix from this session (`db/security_universe_tags` row deleted the moment a ticker leaves a universe, before the "other universe" check) already generalizes to a 4th+ universe. No changes needed to `refresh()` itself. Re-run `tests/unit/test_security_master.py` after adding the new loaders to confirm.

### 22.2 `data/etf_info_ingestion.py` — NEW module (FR-005)

#### Purpose
Enriches active `etf`/`mutual_fund` securities with Morningstar-style metadata. Direct port of `mjac-yue/investment-tool`'s `ingestion/etf_info.py` pattern, adapted to this repo's `db/connection.py` interface.

#### Function: `refresh_etf_info(stale_days: int = 30, throttle_secs: float = 0.5) -> dict`
```python
def refresh_etf_info(stale_days=30, throttle_secs=0.5) -> dict:
    # 1. SELECT ticker FROM securities WHERE active=1 AND security_type IN ('etf','mutual_fund')
    #    AND (fund_category_date IS NULL OR fund_category_date < date('now', f'-{stale_days} days'))
    # 2. For each ticker: yf.Ticker(ticker).info, extract category/fund_family/aum/
    #    ms_rating/expense_ratio/dividend_rate/inception_date/description
    # 3. UPDATE securities SET ... , fund_category_date=today WHERE ticker=?
    #    (mark visited even on fetch failure, so it isn't retried every run — same
    #    stale-gate pattern as financial_ingestion.py's _STALE_DAYS)
    # 4. time.sleep(throttle_secs) between tickers
    # Returns {enriched, skipped_fresh, failed}
```
**Requires schema migration** — see §22.5.

**Edge case:** a ticker with no `totalAssets`/`netAssets` AND no `morningStarOverallRating` returns nothing meaningful from yfinance; treat as a soft failure (mark `fund_category_date` visited, don't add to `failed`) rather than retry it every run — same distinction `mjac`'s `_fetch_fund_info()` makes.

### 22.3 `data/estimates_ingestion.py` — NEW module (FR-006)

#### Purpose
Populates the existing, currently-empty `estimates` table (`db/schema.sql:94-101`) — no ingestion code references it today.

#### Function: `refresh(tickers: list[str]) -> dict`
```python
def refresh(tickers) -> dict:
    # Decided 2026-08-19: Yahoo Finance (yfinance) only — no FMP dependency anywhere
    # in this pipeline. For each ticker, fetch yf.Ticker(ticker).info fields:
    #   targetMeanPrice, forwardEps, revenueEstimate, numberOfAnalystOpinions,
    #   recommendationKey (as a proxy for consensus sentiment)
    # UPSERT into estimates (ticker, period_type, eps_est, revenue_est, updated_date)
    # Returns {updated, skipped, failed}
```
**Resolved (was PRD Open Question #1):** no `FMP_API_KEY` dependency — Yahoo Finance is the sole data source for this module. Tradeoff: yfinance's `.info` estimate fields are thinner than a dedicated analyst-estimates endpoint (no per-analyst breakdown, no estimate-revision history), but this removes the API-tier gating risk entirely. Scope to the `sp500` tag first regardless, matching `financial_ingestion.py`'s existing staleness-gated, budget-capped pattern (`max_tickers` param) — full-universe coverage is now gated by yfinance's own unofficial rate-limit behavior (same risk already seen with the `CRDO`→`DGII` batch failure this session), not by FMP cost.

### 22.4 `jobs/monthly.py` — NEW (referenced in `dev/arch-design.md` §2/§6 but never built)

```python
def run():
    log_job_start('monthly', today)
    for universe in ('sp500', 'russell1000', 'russell3000', 'all_us_equity'):
        security_master.refresh(universe=universe)
    etf_info_ingestion.refresh_etf_info()
    estimates_ingestion.refresh(security_master.get_active_tickers(universe='sp500'))
    log_job_end('monthly', today, ...)
```
Sequential, not parallel — matches the existing `weekly.py`/`nightly.py` execution-sequence style (§17, §18). Each step already has its own internal error handling (`try/except` per ticker); a failure in one universe's refresh should not prevent the others from running — wrap each `refresh()` call individually, log to `job_log` with `status='partial'` if any step fails, matching `jobs/nightly.py`'s existing `job_status` accumulation pattern.

### 22.5 `jobs/health_check.py` — NEW (FR-003 staleness alerting)

```python
def run():
    expected = {'nightly': 2, 'weekly': 8, 'monthly': 35}  # max days stale, in days
    for job_name, max_stale_days in expected.items():
        last_run = connection.fetchone(
            "SELECT MAX(run_date) AS d FROM job_log WHERE job_name=? AND status IN ('success','partial')",
            (job_name,),
        )
        if last_run['d'] is None or _days_since(last_run['d']) > max_stale_days:
            _log_alert('pipeline_stale', None, f"{job_name}: last successful run {last_run['d']}, exceeds {max_stale_days}d threshold")
```
Reuses the existing `alerts` table (`db/schema.sql`) — no new table. This is the piece whose absence let the 44-day nightly-job outage go undetected until this session (see `dev/arch-design.md` §11.1).

### 22.6 Schema changes required

```sql
-- ALTER TABLE, applied directly to db/schema.sql per this project's existing convention
-- (no db/migrations/ files exist yet — schema.sql is hand-edited and re-run idempotently)
ALTER TABLE securities ADD COLUMN market_cap REAL;              -- numeric, distinct from existing market_cap_band
ALTER TABLE securities ADD COLUMN fund_category TEXT;
ALTER TABLE securities ADD COLUMN fund_family TEXT;
ALTER TABLE securities ADD COLUMN ms_rating INTEGER;             -- 1-5
ALTER TABLE securities ADD COLUMN expense_ratio REAL;
ALTER TABLE securities ADD COLUMN aum REAL;
ALTER TABLE securities ADD COLUMN dividend_rate REAL;
ALTER TABLE securities ADD COLUMN inception_date TEXT;
ALTER TABLE securities ADD COLUMN description TEXT;
ALTER TABLE securities ADD COLUMN fund_category_date TEXT;       -- stale-gate for etf_info_ingestion.py
```
`security_type` already supports `'mutual_fund'` as a free-text value (column has no CHECK constraint) — FR-007's user-maintained fund list needs no schema change, only a new loader function analogous to `mjac`'s `load_mutual_funds()`.

### 22.7 Dependencies (additions to §20)

No new third-party packages required — `requests` and `pandas` (already in §20) cover NASDAQ Trader's pipe-delimited files; `yfinance` (already in §20) covers both fund enrichment and the estimates fallback path.

---

## 23. Phase 0.5 Addendum (2026-08-20) — Full-Universe Coverage Expansion

Scoped to the data-gap review confirming the security master should cover identity, fundamentals/estimates, and price history for all ~11,345 securities, not just `sp500 ∪ russell1000`. See `dev/arch-design.md` §12 for the ADRs behind these changes. §1–22 above are unchanged.

### 23.1 `data/security_master.py` — `refresh()` fix

Change the two UPDATE statements (existing-ticker path, `refresh()` ~line 214-222) from unconditional overwrite to coalescing:

```sql
UPDATE securities
   SET name=?, exchange=?,
       sector   = COALESCE(NULLIF(?, ''), sector),
       industry = COALESCE(NULLIF(?, ''), industry),
       security_type=?, active=1, updated_at=?
 WHERE ticker=?
```

`NULLIF(?, '')` turns an incoming blank into `NULL`; `COALESCE` then falls back to the existing column value. A ticker's sector/industry can only be *set* or *left alone* by any given universe's refresh — never blanked. Applies to both the `existing` branch and should be verified as a no-op change for the `INSERT` branch (new tickers have no prior value to preserve, so `''` is fine there).

**One-time repair task**, not part of the code change itself: after deploying, re-run `security_master.refresh(universe='sp500')`, `refresh(universe='russell1000')`, `refresh(universe='russell3000')` in that order to restore sector/industry for tickers wiped by the pre-fix bug.

**Test:** add a regression case to `tests/unit/test_security_master.py` that mocks `all_us_equity`'s loader returning `sector=""` for a ticker that already has `sector="Technology"` in the DB, calls `refresh(universe='all_us_equity')`, and asserts `sector` is still `"Technology"` afterward — this directly replays the bug found 2026-08-20.

### 23.2 `data/financial_ingestion.py` — persist `market_cap`/`market_cap_band`

`_update_valuation_ratios()` (~line 166-186) already computes `market_cap = price * shares` from the same `info` dict fetched in `_refresh_one()`. Add a write to `securities`:

```python
def _band_for(market_cap: float | None) -> str | None:
    if market_cap is None:
        return None
    if market_cap < 300e6:   return "micro"
    if market_cap < 2e9:     return "small"
    if market_cap < 10e9:    return "mid"
    if market_cap < 200e9:   return "large"
    return "mega"

# in _update_valuation_ratios(), after computing market_cap:
connection.execute(
    "UPDATE securities SET market_cap=?, market_cap_band=? WHERE ticker=?",
    (market_cap, _band_for(market_cap), ticker),
)
```

No new yfinance call — rides along with the existing per-ticker fetch. Scope: only called when `market_cap` is successfully computed (i.e., `sharesOutstanding` was present in `info`); on the existing early-return-if-no-shares path, leave `market_cap`/`market_cap_band` untouched rather than nulling them out (avoids re-blanking a previously good value on a transient `info` miss — same coalescing principle as §23.1).

**Test:** unit test for `_band_for()`'s threshold boundaries (micro/small/mid/large/mega), and a test asserting `securities.market_cap` is updated after `_refresh_one()` runs against a mocked `info` payload with `sharesOutstanding` set.

### 23.3 `jobs/nightly.py` — fundamentals/estimates rotation (moved from `monthly.py`)

```python
# New step in nightly.py's execution sequence:
equity_tickers = security_master.get_active_tickers(universe="all_us_equity")
# Oldest-first ordering: NULLs (never fetched) first, then ascending last-refresh date
ordered = connection.fetchall("""
    SELECT s.ticker
    FROM securities s
    LEFT JOIN (SELECT ticker, MAX(report_date) AS last_report FROM financials GROUP BY ticker) f
      ON f.ticker = s.ticker
    WHERE s.active = 1 AND s.security_type = 'equity'
    ORDER BY f.last_report IS NOT NULL, f.last_report ASC
""")
fin_result = financial_ingestion.refresh([r["ticker"] for r in ordered], max_tickers=350)
# Same ordering pattern against estimates.updated_date for estimates_ingestion.refresh()
```

`max_tickers=350` is a starting budget, not a derived constant — tune against observed yfinance throughput during rollout (same "tune against throughput, not API cost" approach used for the original sp500/russell1000 budget per `dev/dev-plan.md` 0.5). At 350/night, 5 nights/week, full coverage of ~6,297 equities takes ~3.6 weeks.

**Test:** unit test that the ordering query returns never-fetched tickers before stale-but-previously-fetched ones, and that `max_tickers` is respected against the widened list.

### 23.4 `jobs/monthly.py` — scope reduction

Remove the `financial_ingestion.refresh()` and `estimates_ingestion.refresh()` calls (previously unbounded, scoped to `sp500 ∪ russell1000`) — moved to `jobs/nightly.py` per §23.3. `monthly.py` retains security-master universe refresh (all 6 universes) and `etf_info_ingestion.refresh_etf_info()`, both already full-scope and unaffected by this addendum.

### 23.5 Price backfill — one-time job + widened `incremental_update()`

New one-off script (not scheduled, run manually once):

```python
# backfill_prices.py (or equivalent one-off invocation, not a jobs/*.py cron target)
def run():
    covered = connection.fetchall("SELECT DISTINCT ticker FROM prices")
    covered_set = {r["ticker"] for r in covered}
    all_tickers = security_master.get_active_tickers(universe="all_us_equity") \
        + security_master.get_active_tickers(universe="all_us_etf") \
        + security_master.get_active_tickers(universe="mutual_fund")
    gap = [t for t in all_tickers if t not in covered_set]
    result = price_ingestion.bulk_load(gap, years=5)  # existing 100-ticker-per-call batching
```

`jobs/nightly.py`'s existing `incremental_update()` call (line 46) widens its ticker list from `sp500 + etf(curated) + macro + index` to the full active universe once backfill completes — no change to `incremental_update()`'s internals, since it already batches at 100/call.

**Test:** unit test confirming the gap-detection query (`covered_set` exclusion) correctly identifies untouched tickers; no new test needed for `bulk_load()`/`incremental_update()` internals since they're unchanged.

### 23.6 Schema changes required

None — `market_cap`/`market_cap_band` columns already exist (added in §22.6 but never populated until §23.2).

---

## 24. Phase 0.6 Addendum (2026-08-25) — News Headline Ingestion & Sentiment

Scoped per `dev/arch-design.md` §13 (ADR-17 through ADR-19). §1–23 above are unchanged.

### 24.1 Schema: `news_headlines`

```sql
CREATE TABLE IF NOT EXISTS news_headlines (
    ticker          TEXT NOT NULL REFERENCES securities(ticker),
    story_id        TEXT NOT NULL,        -- yfinance's content.id — stable across tickers sharing a story
    headline        TEXT NOT NULL,        -- content.title
    summary         TEXT,                 -- content.summary
    source          TEXT,                 -- content.provider.displayName
    url             TEXT,                 -- content.canonicalUrl.url
    published_at    TEXT NOT NULL,        -- content.pubDate, ISO 8601
    fetched_at      TEXT NOT NULL,
    sentiment       TEXT,                 -- positive / negative / neutral — NULL until classified
    relevance       REAL,                 -- 0.0-1.0 — NULL until classified
    classified_at   TEXT,                 -- NULL until classified
    PRIMARY KEY (ticker, story_id)
);

CREATE INDEX IF NOT EXISTS idx_news_headlines_unclassified
    ON news_headlines(ticker) WHERE sentiment IS NULL;
```

`PRIMARY KEY (ticker, story_id)`, not `story_id` alone — a story can be returned for more than one ticker (e.g. a story mentioning both a company and its supplier), and relevance is inherently per-ticker. The partial index on unclassified rows keeps the interactive classification workflow's lookup query fast without needing to scan already-classified history.

### 24.2 `data/news_ingestion.py` — NEW module

```python
"""
News headline ingestion — fetches yf.Ticker(ticker).news and upserts into
news_headlines. Classification (sentiment/relevance) happens separately,
interactively through Claude Code — see get_unclassified_headlines() /
record_classification() below. No automated caller classifies; this module
only ever writes sentiment=NULL rows from refresh().
"""

def refresh(tickers: list[str]) -> dict:
    """
    For each ticker, fetch yf.Ticker(ticker).news and upsert any new stories
    (INSERT OR IGNORE on (ticker, story_id) — already-seen stories are
    silently skipped, not re-fetched or re-summarized).
    Returns {inserted, skipped, failed}.
    """
    # for ticker in tickers:
    #     try:
    #         items = yf.Ticker(ticker).news or []
    #     except Exception as exc:
    #         failed.append(ticker); continue
    #     for item in items:
    #         content = item.get("content", {})
    #         story_id = content.get("id") or item.get("id")
    #         if not story_id:
    #             continue
    #         INSERT OR IGNORE INTO news_headlines
    #             (ticker, story_id, headline, summary, source, url, published_at, fetched_at)
    #         VALUES (?, ?, content["title"], content.get("summary"),
    #                 content.get("provider", {}).get("displayName"),
    #                 content.get("canonicalUrl", {}).get("url"),
    #                 content["pubDate"], today)


def get_unclassified_headlines(limit: int = 50) -> list[dict]:
    """
    Return up to `limit` rows where sentiment IS NULL, oldest published_at
    first. Used by the interactive classification workflow — read these,
    classify each, call record_classification() per row.
    """


def record_classification(ticker: str, story_id: str, sentiment: str, relevance: float) -> None:
    """
    UPDATE news_headlines SET sentiment=?, relevance=?, classified_at=?
    WHERE ticker=? AND story_id=?. sentiment must be one of
    'positive'/'negative'/'neutral' — validate and raise ValueError otherwise.
    """
```

No `_STALE_DAYS`-style gate needed — `INSERT OR IGNORE` on the `(ticker, story_id)` primary key already makes `refresh()` idempotent-safe to call every night without re-processing stories already seen.

### 24.3 `jobs/nightly.py` — new step

Add a new step after the fundamentals/estimates rotation (§23.3), before security trend signals:

```python
        # N. News headline ingestion — sp500 only for now (ADR-19),
        #    classification happens separately, interactively
        try:
            from data import news_ingestion
            news_result = news_ingestion.refresh(equity_tickers)  # equity_tickers = sp500, already fetched in step 1
            logger.info("News: inserted=%d skipped=%d failed=%d",
                        news_result["inserted"], news_result["skipped"], len(news_result["failed"]))
        except Exception as exc:
            job_status = "partial"
            logger.exception("news_ingestion.refresh failed: %s", exc)
```

Reuses the `equity_tickers` variable (`sp500` tag) already fetched at the top of `run()` for the security-trend step — no new `get_active_tickers()` call needed.

### 24.4 Classification workflow (not code — a documented interactive procedure)

No skill file or slash command is being built for this. When Cassia asks Claude Code to classify pending news, the procedure is: call `news_ingestion.get_unclassified_headlines()`, read each headline/summary, judge sentiment (positive/negative/neutral), relevance (0.0–1.0, how directly the story concerns the ticker vs. a passing mention), event_type, and sentiment_score, then call `record_classification(ticker, story_id, sentiment, relevance, event_type, sentiment_score)` per row (see §25.6 for the full field definitions and valid values). If a headline turns out to be noise rather than genuinely neutral (e.g. a passing mention, a charity press release), call `dismiss_headline(ticker, story_id)` instead of classifying it. This is a manual workflow performed by whoever (Claude Code) is asked to run it — not automated, not scheduled, not part of `jobs/nightly.py`.

### 24.5 Dependencies

None new — `yfinance` is already a dependency (used for prices, financials, estimates, fund info).

---

## 25. Phase 0.7 Addendum (2026-08-25) — Structural Gaps: Security Profile, Corporate Actions, News Classification Depth

Scoped per `dev/arch-design.md` §14 (ADR-20 through ADR-23). §1–24 above are unchanged.

### 25.1 Schema: `securities` additions

```sql
ALTER TABLE securities ADD COLUMN country TEXT;
ALTER TABLE securities ADD COLUMN currency TEXT;
ALTER TABLE securities ADD COLUMN beta REAL;
ALTER TABLE securities ADD COLUMN shares_outstanding REAL;
ALTER TABLE securities ADD COLUMN listed_date TEXT;              -- first-trade date, from .info firstTradeDateMilliseconds
ALTER TABLE securities ADD COLUMN corporate_actions_attempted_at TEXT;  -- stale-gate for corporate_actions_ingestion.py
```

Added via `db/connection.py`'s existing `_COLUMN_MIGRATIONS` mechanism (idempotent `ALTER TABLE`, same pattern already used for `fundamentals_attempted_at`/`estimates_attempted_at`), not a new table. `dividend_rate` already exists on `securities` (Phase 1 fund enrichment) — no schema change needed there, only a second writer (§25.2).

### 25.2 Schema: `corporate_actions` — NEW table

```sql
CREATE TABLE IF NOT EXISTS corporate_actions (
    ticker       TEXT NOT NULL REFERENCES securities(ticker),
    action_date  TEXT NOT NULL,        -- ISO date the split/dividend took effect
    action_type  TEXT NOT NULL,        -- split / dividend
    value        REAL NOT NULL,        -- split ratio (e.g. 4.0 for a 4:1 split) or dividend $/share
    fetched_at   TEXT NOT NULL,
    PRIMARY KEY (ticker, action_date, action_type)
);
```

`(ticker, action_date, action_type)` as the primary key: a ticker can have both a split and a dividend on the same date (rare but possible), and `INSERT OR IGNORE` on this key makes `refresh()` idempotent-safe to re-run.

### 25.3 Schema: `news_headlines` additions

```sql
ALTER TABLE news_headlines ADD COLUMN event_type TEXT;         -- earnings/guidance/ma/regulatory/litigation/
                                                                  -- management/analyst_rating/product/macro/other
ALTER TABLE news_headlines ADD COLUMN sentiment_score REAL;     -- continuous companion to the sentiment label
ALTER TABLE news_headlines ADD COLUMN dismissed INTEGER NOT NULL DEFAULT 0;
```

### 25.4 `data/financial_ingestion.py` — `_update_info_derived_fields()` extension

Add to the existing function (after the `description` block, before the `next_earnings_date` block — order doesn't matter, each block is independent):

```python
    country = info.get("country")
    currency = info.get("currency")
    if country or currency:
        connection.execute(
            """UPDATE securities
               SET country=COALESCE(?, country), currency=COALESCE(?, currency)
               WHERE ticker=?""",
            (country, currency, ticker),
        )

    beta = _safe_float(info.get("beta"))
    if beta is not None:
        connection.execute("UPDATE securities SET beta=? WHERE ticker=?", (beta, ticker))

    shares_outstanding = _safe_float(info.get("sharesOutstanding"))
    if shares_outstanding:
        connection.execute(
            "UPDATE securities SET shares_outstanding=? WHERE ticker=?",
            (shares_outstanding, ticker),
        )

    dividend_rate = _safe_float(info.get("dividendRate"))
    if dividend_rate is not None:
        connection.execute(
            "UPDATE securities SET dividend_rate=? WHERE ticker=?",
            (dividend_rate, ticker),
        )

    first_trade_ms = info.get("firstTradeDateMilliseconds")
    if first_trade_ms:
        listed_date = _parse_earnings_date(first_trade_ms / 1000)
        if listed_date:
            connection.execute(
                "UPDATE securities SET listed_date=? WHERE ticker=?",
                (listed_date, ticker),
            )
```

`_parse_earnings_date()` is reused as-is (it's a generic Unix-timestamp-to-`YYYY-MM-DD` converter despite the name) — `firstTradeDateMilliseconds` is in milliseconds, so it's divided by 1000 before the call; `earningsTimestampStart` is already in seconds. `country`/`currency` use `COALESCE(?, column)` (null-safe, not the `NULLIF`-on-empty-string variant used for `sector`/`industry`) since `.info` returns these as `None`, not `""`, when absent. `beta` is written even when `0.0` (a valid beta), hence the explicit `is not None` check rather than truthiness.

### 25.5 `data/corporate_actions_ingestion.py` — NEW module

```python
"""
Corporate actions ingestion — fetches yf.Ticker(ticker).actions (splits +
dividends) and upserts into corporate_actions. Buybacks are out of scope —
no free data source exists for buyback announcements (see ADR-22).
Staleness gate: skip tickers *attempted* within _STALE_DAYS, tracked on
securities.corporate_actions_attempted_at — same pattern as
financial_ingestion.py's fundamentals_attempted_at.
"""
import logging
from datetime import date, timedelta

import yfinance as yf

from db import connection

logger = logging.getLogger(__name__)

_STALE_DAYS = 90

_INSERT_SQL = """
INSERT OR IGNORE INTO corporate_actions
    (ticker, action_date, action_type, value, fetched_at)
VALUES (?, ?, ?, ?, ?)
"""


def refresh(tickers: list[str], max_tickers: int = None) -> dict:
    """
    For each ticker, fetch yf.Ticker(ticker).actions (a DataFrame with
    'Dividends' and 'Stock Splits' columns, indexed by date) and upsert any
    non-zero rows. Mirrors financial_ingestion.refresh()'s oldest-first,
    attempt-stamped rotation exactly.
    Returns {updated, skipped, failed, budget_hit}.
    """
    updated = skipped = 0
    failed = []
    budget_hit = False
    stale_cutoff = (date.today() - timedelta(days=_STALE_DAYS)).isoformat()
    today = date.today().isoformat()

    for ticker in tickers:
        row = connection.fetchone(
            "SELECT corporate_actions_attempted_at FROM securities WHERE ticker=?",
            (ticker,),
        )
        last_attempt = row["corporate_actions_attempted_at"] if row else None
        if last_attempt and last_attempt > stale_cutoff:
            skipped += 1
            continue

        if max_tickers is not None and updated + len(failed) >= max_tickers:
            budget_hit = True
            break

        try:
            actions = yf.Ticker(ticker).actions
            for action_date, row_data in actions.iterrows():
                iso_date = action_date.strftime("%Y-%m-%d")
                split_ratio = row_data.get("Stock Splits", 0.0)
                dividend = row_data.get("Dividends", 0.0)
                if split_ratio:
                    connection.execute(
                        _INSERT_SQL, (ticker, iso_date, "split", float(split_ratio), today)
                    )
                if dividend:
                    connection.execute(
                        _INSERT_SQL, (ticker, iso_date, "dividend", float(dividend), today)
                    )
            updated += 1
        except Exception as exc:
            logger.warning("corporate_actions_ingestion failed for %s: %s", ticker, exc)
            failed.append(ticker)
        finally:
            connection.execute(
                "UPDATE securities SET corporate_actions_attempted_at=? WHERE ticker=?",
                (today, ticker),
            )

    logger.info(
        "corporate_actions_ingestion.refresh: updated=%d skipped=%d failed=%d budget_hit=%s",
        updated, skipped, len(failed), budget_hit,
    )
    return {"updated": updated, "skipped": skipped, "failed": failed, "budget_hit": budget_hit}
```

The entire per-ticker body (fetch + row loop + inserts) is inside one `try/except`, matching the per-ticker/per-item full-body isolation pattern established in `price_ingestion.py` and `news_ingestion.py` — one malformed row can't abort the rest of the ticker's actions or the batch.

### 25.6 `data/news_ingestion.py` — extensions

```python
_VALID_EVENT_TYPES = (
    "earnings", "guidance", "ma", "regulatory", "litigation",
    "management", "analyst_rating", "product", "macro", "other",
)


def record_classification(
    ticker: str, story_id: str, sentiment: str, relevance: float,
    event_type: str, sentiment_score: float,
) -> None:
    """
    Record a full classification for one headline. sentiment must be one of
    'positive'/'negative'/'neutral'; event_type must be one of
    _VALID_EVENT_TYPES; relevance and sentiment_score are both 0.0-1.0
    for relevance, -1.0 to 1.0 for sentiment_score (negative = bearish).
    Raises ValueError before any write if sentiment or event_type is invalid.
    """
    if sentiment not in _VALID_SENTIMENTS:
        raise ValueError(f"Invalid sentiment {sentiment!r} — must be one of {_VALID_SENTIMENTS}")
    if event_type not in _VALID_EVENT_TYPES:
        raise ValueError(f"Invalid event_type {event_type!r} — must be one of {_VALID_EVENT_TYPES}")
    if not (0.0 <= relevance <= 1.0):
        raise ValueError(f"Invalid relevance {relevance!r} — must be between 0.0 and 1.0")
    if not (-1.0 <= sentiment_score <= 1.0):
        raise ValueError(f"Invalid sentiment_score {sentiment_score!r} — must be between -1.0 and 1.0")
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
```

`get_unclassified_headlines()`'s `WHERE` clause gains `AND dismissed=0` alongside the existing `sentiment IS NULL AND published_at >= ?` — a dismissed headline must not resurface in the review queue.

### 25.7 `jobs/nightly.py` — new step

`equity_tickers`/`etf_tickers` (the `sp500`/`etf` universe-tag lists used elsewhere in `run()`) are the wrong input here — they're unordered and `equity_tickers` is sp500-only. Corporate actions needs the same oldest-`attempted_at`-first rotation over the *full* equity+ETF universe that `_financials_ordered_tickers()` provides for fundamentals, so it gets its own ordering helper, added alongside `_financials_ordered_tickers()`/`_estimates_ordered_tickers()`:

```python
def _corporate_actions_ordered_tickers() -> list[str]:
    """Same ordering as _financials_ordered_tickers(), keyed off
    corporate_actions_attempted_at, covering equity + etf security types
    (funds can split/pay dividends too, unlike mutual funds' NAV-based pricing)."""
    rows = connection.fetchall(
        """SELECT ticker
           FROM securities
           WHERE active = 1 AND security_type IN ('equity', 'etf')
           ORDER BY (corporate_actions_attempted_at IS NOT NULL),
                    corporate_actions_attempted_at ASC, ticker ASC"""
    )
    return [r["ticker"] for r in rows]
```

Then, add a new step after the fundamentals/estimates rotation (§23.3), following the same try/except + budget pattern:

```python
        # Corporate actions (splits/dividends) — equity + ETF tickers,
        # oldest-corporate_actions_attempted_at-first, same budget as fundamentals
        try:
            from data import corporate_actions_ingestion
            ca_tickers = _corporate_actions_ordered_tickers()
            ca_result = corporate_actions_ingestion.refresh(ca_tickers, max_tickers=_FUNDAMENTALS_BUDGET)
            logger.info("Corporate actions: updated=%d skipped=%d failed=%d",
                        ca_result["updated"], ca_result["skipped"], len(ca_result["failed"]))
        except Exception as exc:
            job_status = "partial"
            logger.exception("corporate_actions_ingestion.refresh failed: %s", exc)
```

Reuses `_FUNDAMENTALS_BUDGET` — no new budget constant needed.

### 25.8 Dependencies

None new — `yfinance` is already a dependency.

## 26. Decision Support Addendum (2026-08-26) — Portfolio Recommendation via Modern Portfolio Theory

Scoped per `dev/arch-design.md` §15 (ADR-24 through ADR-31). §1–25 above are unchanged. No schema changes in this addendum. Expanded from the original §26 (single-stock risk/sizing) into a full questionnaire-driven recommendation — `portfolio/risk_metrics.py` below now uses the real risk-free rate, and four new modules (`fred_ingestion.get_risk_free_rate()`, `jobs/nightly.py`'s new step, `optimizer.py`, `allocation_rules.py`, `recommend.py`) are added.

### 26.1 `portfolio/position_sizing.py` — adopt as-is

Already exists (untracked) with `build_allocation()`, `check_positions()`, `close_position()`, and a passing 11-test suite in `tests/unit/test_position_sizing.py`. Verified live 2026-08-26 against the current `db/schema.sql`'s `portfolio_positions` table — no code changes required. Adoption is a `git add` + commit, not a build task.

### 26.2 `data/fred_ingestion.py` — `get_risk_free_rate()` extension

Add to the existing module (after `get_yield_curve()`):

```python
def get_risk_free_rate(as_of_date: str = None) -> float | None:
    """
    Annualized short-term risk-free rate (decimal, e.g. 0.0425 = 4.25%) as
    of as_of_date (today if not given), for use in Sharpe/Sortino ratios and
    mean-variance optimization. Sourced from the same short-maturity series
    get_yield_curve() already uses for its "short" leg — ^IRX (13-week
    T-bill) via yfinance, or FRED's DGS2 if FRED_API_KEY is set. Returns
    None if no data is available on or before as_of_date.
    """
    as_of = as_of_date or date.today().isoformat()
    series_short = _FRED_2YR if config.FRED_API_KEY else _YF_3MO
    pct = _latest_value(series_short, as_of)
    return round(pct / 100, 4) if pct is not None else None
```

Reuses `_latest_value()` (already defined in this file) unchanged. `fred_data` stores yields as percentages (e.g. `4.25`), per the existing `_fetch_yfinance()` comment — this function is the one place that conversion to decimal happens for risk-free-rate consumers.

### 26.3 `jobs/nightly.py` — new step: yield curve / risk-free rate refresh

`fred_ingestion` is currently called only once, from `setup.py`'s one-time bulk load — never from a recurring job (confirmed via `grep -rn fred_ingestion jobs/ setup.py`, 2026-08-26). `fred_data` has been stale ever since. Add a new step, independent of the ticker-budget rotation (place anywhere convenient — after the price update step is a reasonable spot):

```python
        # Yield curve / risk-free rate refresh — cheap, independent of the
        # ticker rotation; feeds signals/macro_regime.py's factors and
        # portfolio/risk_metrics.py + portfolio/optimizer.py's risk-free rate
        try:
            from data import fred_ingestion
            fred_result = fred_ingestion.fetch_latest()
            logger.info("Yield curve: %s", fred_result)
        except Exception as exc:
            job_status = "partial"
            logger.exception("fred_ingestion.fetch_latest failed: %s", exc)
```

Update the import line to include `fred_ingestion` alongside the existing `data` imports.

### 26.4 `portfolio/risk_metrics.py` — NEW module

```python
"""
Statistical risk/return metrics — volatility, max drawdown, beta vs SPY,
Sharpe, Sortino, and pairwise price correlation — computed entirely from
prices already in the database, using the actual current risk-free rate
(data/fred_ingestion.py). No new API calls, no fundamental data.
Read-only: never writes to any table.
Minimum history: MIN_TRADING_DAYS. Below that, returns None rather than a
number computed on too little data (see ADR-27).
price_series()/MIN_TRADING_DAYS/TRADING_DAYS_PER_YEAR are public — shared
with portfolio/optimizer.py, which needs the same price-fetching logic.
"""
import logging
from datetime import date

import numpy as np
import pandas as pd

from data import fred_ingestion
from db import connection

logger = logging.getLogger(__name__)

MIN_TRADING_DAYS = 60
TRADING_DAYS_PER_YEAR = 252
_BENCHMARK_TICKER = "SPY"


def price_series(ticker: str, as_of_date: str = None, lookback_days: int = TRADING_DAYS_PER_YEAR) -> pd.Series:
    """
    adj_close, oldest-first, up to lookback_days rows on/before as_of_date
    (today if not given). Index is the date string.
    """
    cutoff = as_of_date or date.today().isoformat()
    rows = connection.fetchall(
        """SELECT date, adj_close FROM prices
           WHERE ticker=? AND date<=?
           ORDER BY date DESC LIMIT ?""",
        (ticker, cutoff, lookback_days),
    )
    if not rows:
        return pd.Series(dtype=float)
    rows = list(reversed(rows))  # oldest first
    return pd.Series([r["adj_close"] for r in rows], index=[r["date"] for r in rows])


def _max_drawdown(prices: pd.Series) -> float:
    """Largest peak-to-trough decline over the series, as a negative fraction (e.g. -0.35 = -35%)."""
    running_max = prices.cummax()
    drawdown = (prices - running_max) / running_max
    return float(drawdown.min())


def _beta_vs_benchmark(ticker: str, as_of_date: str = None, lookback_days: int = TRADING_DAYS_PER_YEAR) -> float | None:
    """beta = cov(ticker_returns, benchmark_returns) / var(benchmark_returns), aligned by date."""
    if ticker == _BENCHMARK_TICKER:
        return 1.0
    ticker_prices = price_series(ticker, as_of_date, lookback_days)
    bench_prices = price_series(_BENCHMARK_TICKER, as_of_date, lookback_days)
    aligned = pd.DataFrame({"t": ticker_prices, "b": bench_prices}).dropna()
    if len(aligned) < MIN_TRADING_DAYS:
        return None
    t_returns = aligned["t"].pct_change().dropna()
    b_returns = aligned["b"].pct_change().dropna()
    variance = b_returns.var()
    if not variance:
        return None
    return round(float(t_returns.cov(b_returns) / variance), 4)


def _risk_free_rate(as_of_date: str = None) -> float:
    """Real rate if available (ADR-30); else 0.0 with a logged warning — never raises."""
    rate = fred_ingestion.get_risk_free_rate(as_of_date)
    if rate is None:
        logger.warning("No risk-free rate available as of %s — falling back to 0.0", as_of_date or date.today().isoformat())
        return 0.0
    return rate


def compute_risk_profile(ticker: str, as_of_date: str = None, lookback_days: int = TRADING_DAYS_PER_YEAR) -> dict | None:
    """
    Returns None if fewer than MIN_TRADING_DAYS rows of price history exist
    as of as_of_date. Otherwise:
    {volatility, max_drawdown, beta, sharpe, sortino, risk_free_rate_used, trading_days_used}.
    beta/sharpe/sortino individually fall back to None (not the whole
    result) if their own inputs are insufficient (e.g. SPY itself has a gap,
    or there's no downside-return data to compute a downside deviation).
    """
    prices = price_series(ticker, as_of_date, lookback_days)
    if len(prices) < MIN_TRADING_DAYS:
        return None

    returns = prices.pct_change().dropna()
    volatility = float(returns.std() * np.sqrt(TRADING_DAYS_PER_YEAR))
    mean_annual_return = float(returns.mean() * TRADING_DAYS_PER_YEAR)
    rf = _risk_free_rate(as_of_date)

    beta = _beta_vs_benchmark(ticker, as_of_date, lookback_days)
    sharpe = round((mean_annual_return - rf) / volatility, 4) if volatility else None

    downside = returns[returns < 0]
    downside_dev = float(downside.std() * np.sqrt(TRADING_DAYS_PER_YEAR)) if len(downside) >= 2 else None
    sortino = round((mean_annual_return - rf) / downside_dev, 4) if downside_dev else None

    return {
        "volatility": round(volatility, 4),
        "max_drawdown": round(_max_drawdown(prices), 4),
        "beta": beta,
        "sharpe": sharpe,
        "sortino": sortino,
        "risk_free_rate_used": round(rf, 4),
        "trading_days_used": len(prices),
    }


def compute_correlation(ticker: str, other_tickers: list[str], as_of_date: str = None,
                         lookback_days: int = TRADING_DAYS_PER_YEAR) -> dict:
    """
    Pearson correlation of daily returns between ticker and each of
    other_tickers, over the same trailing window. Returns {other_ticker: float|None}.
    None per ticker if the aligned series has <MIN_TRADING_DAYS rows or
    either side has zero variance (a flat/non-trading price).
    """
    ticker_prices = price_series(ticker, as_of_date, lookback_days)
    result = {}
    for other in other_tickers:
        other_prices = price_series(other, as_of_date, lookback_days)
        aligned = pd.DataFrame({"a": ticker_prices, "b": other_prices}).dropna()
        if len(aligned) < MIN_TRADING_DAYS:
            result[other] = None
            continue
        a_returns = aligned["a"].pct_change().dropna()
        b_returns = aligned["b"].pct_change().dropna()
        corr = a_returns.corr(b_returns)
        result[other] = round(float(corr), 4) if pd.notna(corr) else None
    return result


def check_concentration(ticker: str, allocation_name: str, as_of_date: str = None,
                         lookback_days: int = TRADING_DAYS_PER_YEAR) -> dict:
    """
    Convenience wrapper: correlation of ticker against every OPEN position in
    allocation_name. Returns {} if the allocation has no open positions
    (or only holds ticker itself).
    """
    rows = connection.fetchall(
        "SELECT ticker FROM portfolio_positions WHERE allocation_name=? AND status='open'",
        (allocation_name,),
    )
    held_tickers = [r["ticker"] for r in rows if r["ticker"] != ticker]
    if not held_tickers:
        return {}
    return compute_correlation(ticker, held_tickers, as_of_date, lookback_days)
```

`check_concentration()` is the direct implementation of PRD US-005's acceptance criteria. `price_series()` mirrors `position_sizing.py`'s `_latest_price()` helper's "at or before as_of_date" semantics, and is public (no leading underscore) specifically so `portfolio/optimizer.py` (§26.6) can import it rather than duplicating it.

### 26.5 `portfolio/allocation_rules.py` — NEW module

```python
"""
Rules-based mapping from an investor's risk tolerance and time horizon to
the fraction of capital allocated to the optimal risky portfolio vs. the
risk-free asset (cash / T-bills, not purchased by this tool) — the
investor-specific half of the two-fund separation theorem (ADR-28). The
risky portfolio itself (same for every investor) is computed by
portfolio/optimizer.py, not here.
"""

_VALID_RISK_TOLERANCES = ("conservative", "moderate", "aggressive")

# risk_tolerance -> base risky fraction; adjusted by horizon below
_BASE_RISKY_FRACTION = {
    "conservative": 0.30,
    "moderate": 0.60,
    "aggressive": 0.90,
}


def _horizon_adjustment(horizon_years: int) -> float:
    """Longer horizon tolerates more risky-asset exposure; a short horizon
    pulls toward safety regardless of stated risk tolerance."""
    if horizon_years >= 15:
        return 0.10
    if horizon_years >= 7:
        return 0.0
    if horizon_years >= 3:
        return -0.10
    return -0.20


def recommend_split(risk_tolerance: str, horizon_years: int) -> float:
    """
    Returns the fraction (0.0-1.0) of capital to allocate to the optimal
    risky portfolio; the remainder goes to the risk-free asset. Clamped to
    [0.05, 0.95] so no investor profile results in an all-or-nothing split.
    Raises ValueError for an invalid risk_tolerance.
    """
    if risk_tolerance not in _VALID_RISK_TOLERANCES:
        raise ValueError(f"Invalid risk_tolerance {risk_tolerance!r} — must be one of {_VALID_RISK_TOLERANCES}")
    base = _BASE_RISKY_FRACTION[risk_tolerance]
    adjusted = base + _horizon_adjustment(horizon_years)
    return round(min(max(adjusted, 0.05), 0.95), 2)
```

Deliberately a plain in-code lookup table, not a config file — small enough (3 tolerances × 4 horizon bands) that a YAML file would be premature abstraction for v1. Every input/output pair is deterministic and directly testable.

### 26.6 `portfolio/optimizer.py` — NEW module

```python
"""
Optimal risky portfolio (max-Sharpe / tangency portfolio) via mean-variance
optimization — the theory-grounded half of the two-fund separation theorem
(ADR-28). The risky portfolio's composition is the same for every investor;
only portfolio/allocation_rules.py's risky/risk-free split varies by risk
tolerance/horizon.
Long-only, weights sum to 1. No default per-position cap — max_weight
defaults to 1.0, so the optimizer's output stands unconstrained ("let the
math decide" — ADR-29). A cap can still be applied by passing a smaller
max_weight explicitly.
"""
import logging
from datetime import date

import numpy as np
import pandas as pd
from scipy.optimize import minimize

from data import fred_ingestion
from portfolio.risk_metrics import price_series, MIN_TRADING_DAYS, TRADING_DAYS_PER_YEAR

logger = logging.getLogger(__name__)


def _negative_sharpe(weights, mean_returns, cov_matrix, risk_free_rate) -> float:
    port_return = float(np.dot(weights, mean_returns))
    port_vol = float(np.sqrt(weights @ cov_matrix @ weights))
    return -(port_return - risk_free_rate) / port_vol if port_vol else 0.0


def compute_optimal_risky_portfolio(
    candidate_tickers: list[str], as_of_date: str = None,
    lookback_days: int = TRADING_DAYS_PER_YEAR, max_weight: float = 1.0,
) -> dict | None:
    """
    Returns {weights: {ticker: fraction}, expected_return, volatility, sharpe,
    risk_free_rate_used} for the max-Sharpe portfolio over candidate_tickers,
    or None if fewer than 2 candidates individually have >= MIN_TRADING_DAYS
    of price history, their aligned common window is too short, or the
    optimizer fails to converge (including the infeasible case where
    max_weight * valid_candidate_count < 1.0 — only reachable if a caller
    passes a smaller max_weight explicitly, since the 1.0 default is never
    infeasible).
    """
    as_of = as_of_date or date.today().isoformat()

    # Filter by individual history FIRST — aligning before filtering would
    # let one empty-history ticker's all-NaN column wipe out every row via
    # dropna(), even for candidates with perfectly good history.
    price_frames = {}
    for t in candidate_tickers:
        s = price_series(t, as_of, lookback_days)
        if len(s) >= MIN_TRADING_DAYS:
            price_frames[t] = s
    if len(price_frames) < 2:
        logger.info("compute_optimal_risky_portfolio: fewer than 2 candidates with sufficient history")
        return None

    aligned = pd.DataFrame(price_frames).dropna()
    valid_tickers = list(aligned.columns)
    if len(aligned) < MIN_TRADING_DAYS or len(valid_tickers) < 2:
        logger.info(
            "compute_optimal_risky_portfolio: insufficient aligned history (%d days, %d candidates)",
            len(aligned), len(valid_tickers),
        )
        return None

    returns = aligned[valid_tickers].pct_change().dropna()
    mean_returns = returns.mean() * TRADING_DAYS_PER_YEAR
    cov_matrix = returns.cov() * TRADING_DAYS_PER_YEAR

    rate = fred_ingestion.get_risk_free_rate(as_of)
    if rate is None:
        logger.warning("No risk-free rate available as of %s — falling back to 0.0", as_of)
        rate = 0.0

    n = len(valid_tickers)
    initial_guess = np.repeat(1.0 / n, n)
    bounds = [(0.0, max_weight) for _ in range(n)]
    constraints = [{"type": "eq", "fun": lambda w: np.sum(w) - 1.0}]

    result = minimize(
        _negative_sharpe, initial_guess,
        args=(mean_returns.values, cov_matrix.values, rate),
        method="SLSQP", bounds=bounds, constraints=constraints,
    )
    if not result.success:
        logger.warning("Optimizer did not converge for %s: %s", valid_tickers, result.message)
        return None

    weights = {t: round(float(w), 4) for t, w in zip(valid_tickers, result.x) if w > 0.0001}
    port_return = float(np.dot(result.x, mean_returns.values))
    port_vol = float(np.sqrt(result.x @ cov_matrix.values @ result.x))
    sharpe = round((port_return - rate) / port_vol, 4) if port_vol else None

    return {
        "weights": weights,
        "expected_return": round(port_return, 4),
        "volatility": round(port_vol, 4),
        "sharpe": sharpe,
        "risk_free_rate_used": round(rate, 4),
    }
```

Note the two-stage filtering (individual history check, then alignment) — filtering only after alignment would let a single candidate with zero price history (an all-`NaN` column) cause `dropna()` to drop every row of the combined frame, silently disqualifying every *other* candidate too. `max_weight` infeasibility (only reachable when a caller passes a cap smaller than `1 / valid_candidate_count`, since the 1.0 default is never infeasible) is not special-cased — `scipy.optimize` simply fails to converge, which the existing `if not result.success` branch already handles by returning `None`.

### 26.7 `portfolio/recommend.py` — NEW orchestrator module

```python
"""
Top-level entry point for a full portfolio recommendation: given capital,
risk tolerance, and time horizon, computes the risky/risk-free split
(allocation_rules.py) and the optimal risky portfolio (optimizer.py), then
turns the resulting weights into per-security dollar amounts.
Read-only / compute-only — to actually commit this recommendation as open
positions, pass the returned weights and risky_capital to
position_sizing.build_allocation() explicitly, a separate, deliberate step
(ADR-26). This module never writes to portfolio_positions.
"""
from datetime import date

import config
from portfolio import allocation_rules, optimizer

_DEFAULT_CANDIDATES = list(config.SECTOR_ETFS.values())  # 11 sector ETFs (ADR-29)


def recommend_portfolio(
    capital: float,
    risk_tolerance: str,
    horizon_years: int,
    candidate_tickers: list[str] = None,
    as_of_date: str = None,
    max_weight: float = 1.0,
) -> dict:
    """
    Returns:
    {
        risky_fraction, risk_free_fraction,
        risky_capital, risk_free_capital,
        risky_portfolio: {weights, expected_return, volatility, sharpe, risk_free_rate_used} | None,
        positions: [{ticker, weight, dollar_amount}, ...],
    }
    risky_portfolio is None if the optimizer couldn't find a valid solution
    (see optimizer.compute_optimal_risky_portfolio) — in that case positions
    is [] and the full capital amount is reported as risk_free_capital.
    """
    as_of = as_of_date or date.today().isoformat()
    candidates = candidate_tickers or _DEFAULT_CANDIDATES

    risky_fraction = allocation_rules.recommend_split(risk_tolerance, horizon_years)
    risky_capital = round(capital * risky_fraction, 2)
    risk_free_capital = round(capital - risky_capital, 2)

    risky_portfolio = optimizer.compute_optimal_risky_portfolio(
        candidates, as_of_date=as_of, max_weight=max_weight,
    )

    positions = []
    if risky_portfolio:
        for ticker, weight in risky_portfolio["weights"].items():
            positions.append({
                "ticker": ticker,
                "weight": weight,
                "dollar_amount": round(risky_capital * weight, 2),
            })
    else:
        risky_capital = 0.0
        risk_free_capital = capital

    return {
        "risky_fraction": risky_fraction,
        "risk_free_fraction": round(1 - risky_fraction, 2),
        "risky_capital": risky_capital,
        "risk_free_capital": risk_free_capital,
        "risky_portfolio": risky_portfolio,
        "positions": positions,
    }
```

To commit a recommendation: `position_sizing.build_allocation(allocation_name, {p["ticker"]: p["weight"] for p in result["positions"]}, result["risky_capital"], as_of_date)` — `build_allocation()`'s weight-sums-to-~1.0 validation passes automatically since the optimizer's weights already sum to ~1.0 by construction.

### 26.8 Error handling & edge cases

| Scenario | Detection | Response |
|----------|-----------|----------|
| Ticker has no price rows at all, or fewer than 60 in the lookback window | `price_series()` empty/short | `compute_risk_profile()` returns `None`; `compute_correlation()` returns `None` for that ticker; `optimizer` excludes the candidate before alignment |
| Benchmark (SPY) itself has a gap in the aligned window | `_beta_vs_benchmark()`'s own `MIN_TRADING_DAYS` check | `beta` is `None` within an otherwise-populated `compute_risk_profile()` result |
| A ticker's price is flat for the whole window (zero variance) | `variance`/`downside_dev` is 0 or `pd.notna(corr)` is False | `beta`/`sortino`/that correlation entry is `None`, not a divide-by-zero exception |
| No risk-free rate available (`fred_data` empty/never refreshed) | `fred_ingestion.get_risk_free_rate()` returns `None` | `risk_metrics.py`/`optimizer.py` fall back to `0.0` with a logged warning — never raise |
| Fewer than 2 optimizer candidates have sufficient individual price history | `len(price_frames) < 2` before alignment | `compute_optimal_risky_portfolio()` returns `None`; `recommend_portfolio()` falls back to 100% risk-free |
| `max_weight × valid_candidate_count < 1.0` (infeasible cap — only reachable if a caller explicitly passes a `max_weight` smaller than the 1.0 default) | `scipy.optimize` fails to converge | `result.success` is `False` → `None`, same fallback as above — not a crash |
| `allocation_name` passed to `check_concentration()` has no open positions | Empty query result | Returns `{}` |

### 26.9 Testing strategy

New file `tests/unit/test_risk_metrics.py`, following the `tmp_db` + direct price-seeding pattern already used in `tests/unit/test_position_sizing.py`:
- `compute_risk_profile()` on a synthetic price series with a known, hand-calculated volatility/max-drawdown — assert against the hand-calculated values, not a library
- `compute_risk_profile()` returns `None` for a ticker with fewer than 60 price rows
- Beta: a synthetic ticker series that's an exact 2x-leveraged copy of SPY's returns → beta ≈ 2.0
- Sharpe/Sortino: verify the formula (including a non-zero risk-free rate, seeded via a fake `fred_data` row) against a hand-calculated small series
- `compute_correlation()`/`check_concentration()`: as previously specified — perfectly/inversely correlated synthetic pairs, empty allocation → `{}`

New file `tests/unit/test_allocation_rules.py`:
- `recommend_split()` for each of the 3 risk tolerances × representative horizons, asserting the exact expected fraction from the lookup table
- Invalid `risk_tolerance` raises `ValueError`
- Clamping: an extreme combination (e.g. conservative + <3yr) doesn't go below 0.05

New file `tests/unit/test_optimizer.py`:
- Two candidates with a known analytical solution (e.g. two uncorrelated assets with known returns/volatilities — the max-Sharpe weights are solvable by hand for 2 assets) — assert the optimizer converges to the hand-calculated weights within a small tolerance
- Fewer than 2 candidates with sufficient history → `None`
- A candidate with zero price history mixed in with 2+ good candidates → the good candidates are still optimized over correctly (regression test for the two-stage-filtering fix in §26.6)
- Infeasible caller-supplied `max_weight` (e.g. 2 candidates with `max_weight=0.3`, below the always-feasible 1.0 default) → `None`, not an exception
- Default `max_weight=1.0` on a candidate set with a clear best-Sharpe single asset → the optimizer is allowed to concentrate into it (e.g. weight ≈ 1.0 for that asset, ≈0 for the rest) — assert this is *not* artificially capped, since ADR-29 intentionally leaves concentration unconstrained by default

New file `tests/unit/test_recommend.py`:
- `recommend_portfolio()` composes `allocation_rules` + `optimizer` correctly — mock both, assert `risky_capital`/`risk_free_capital`/`positions` math
- Optimizer returns `None` → `positions == []`, `risk_free_capital == capital`

Extend `tests/unit/test_fred_ingestion.py` (new file, since none exists yet — `fred_ingestion.py` currently has no test coverage at all):
- `get_risk_free_rate()` converts a seeded percentage value to the correct decimal
- Returns `None` when no series data exists on or before `as_of_date`

No integration test beyond a manual smoke test against live data (`recommend_portfolio(10000, "moderate", 10)`, `compute_risk_profile("AAPL")`) — `prices`/`portfolio_positions`/`fred_data` are all already covered by existing ingestion tests.

### 26.10 Dependencies

None new — `numpy`/`scipy` (including `scipy.optimize`) already installed as pandas/existing dependencies (verified 2026-08-26); no TA/quant/convex-optimization library added (ADR-25, ADR-29).
