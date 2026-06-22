# Technical Specification — Investment Tool
> Version: 1.0 | Created: 2026-06-22 | Status: Active
> Arch design: `dev/arch-design.md` | PRD: `pm/prd.md` v1.1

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

### Function: `compute_batch(tickers: list[str], as_of_date: str) -> int`
```
For each ticker:
  1. Load last 210 trading days of adj_close from prices
     (210 ensures 200MA has enough data; MACD needs ~35 for warmup)

  2. MA structure (pandas-ta):
     df['ma50']  = ta.sma(df['adj_close'], length=50)
     df['ma200'] = ta.sma(df['adj_close'], length=200)
     above_50ma  = bool(latest_close > df['ma50'].iloc[-1])
     above_200ma = bool(latest_close > df['ma200'].iloc[-1])
     ma_alignment = bool(df['ma50'].iloc[-1] > df['ma200'].iloc[-1])

  3. RSI (pandas-ta):
     df['rsi'] = ta.rsi(df['adj_close'], length=14)
     rsi = round(df['rsi'].iloc[-1], 2)

  4. MACD (pandas-ta):
     macd_df = ta.macd(df['adj_close'], fast=12, slow=26, signal=9)
     macd_line   = macd_df['MACD_12_26_9'].iloc[-1]
     signal_line = macd_df['MACDs_12_26_9'].iloc[-1]
     macd_signal = 'bullish' if macd_line > signal_line else 'bearish'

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
Returns: count of rows written
```

### Edge cases
- ETF tickers (`security_type = 'etf'`): skip MACD and RS vs sector; still compute MA + RSI for macro use
- Tickers with < 60 days of data (new listings): skip and log `alert_type='data_gap'`
- NaN from rolling calculations at start of series: use `.dropna()` before taking `.iloc[-1]`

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

2. Build candidate universe:
   SELECT s.ticker, s.sector, s.market_cap_band, st.*, f.*, sr.rank as sector_rank
   FROM securities s
   JOIN security_universe_tags t ON s.ticker = t.ticker AND t.tag = :universe
   JOIN security_trend st ON st.ticker = s.ticker AND st.date = :as_of_date
   JOIN financials f ON f.ticker = s.ticker AND f.period_type = 'ttm'
   LEFT JOIN sector_ranks sr ON sr.sector = s.sector AND sr.date = :as_of_date
   WHERE s.active = 1 AND s.security_type = 'equity'

3. Apply filters: for each row, evaluate every filter in profile.filters
   Track pass/fail + actual value per filter → feed to explainer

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
pandas>=2.0
pandas-ta>=0.3.14b     # RSI, MACD, SMA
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
