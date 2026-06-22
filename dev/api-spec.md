# API Specification — Investment Tool
> Version: 1.1 | Created: 2026-06-22 | Updated: 2026-06-22 | Status: Active
> Tech spec: `dev/tech-spec.md`

All external API calls live in `data/` modules. No other module calls an external API directly.

---

## 1. yfinance

Library, not an HTTP API. No API key required.

### Bulk price download

```python
import yfinance as yf

df = yf.download(
    tickers=" ".join(tickers),   # space-separated string of tickers
    period="5y",                 # or start/end date strings
    interval="1d",
    auto_adjust=False,           # keep raw OHLC + separate Adj Close column
    progress=False,
    threads=True,
)
# df is MultiIndex: (Price, Ticker) for multiple tickers
# Columns: Open, High, Low, Close, Adj Close, Volume
```

### Single ticker incremental

```python
df = yf.download(
    tickers=ticker,
    start=start_date,            # YYYY-MM-DD string
    end=end_date,                # inclusive end
    interval="1d",
    auto_adjust=False,
    progress=False,
)
```

### Column mapping → prices table

| yfinance column | DB column  |
|----------------|-----------|
| Open           | open       |
| High           | high       |
| Low            | low        |
| Close          | close      |
| Adj Close      | adj_close  |
| Volume         | volume     |
| index (Date)   | date (ISO) |

### Known edge cases

| Situation | Handling |
|-----------|---------|
| Ticker not found | Returns empty DataFrame → trigger FMP fallback |
| VIX (`^VIX`) | No volume column — set volume = NULL |
| Multi-ticker with one bad ticker | yfinance silently omits it — detect by comparing result tickers to input |
| Date index is timezone-aware | Call `.tz_localize(None)` or `.tz_convert(None)` before storing |
| Adjusted close = 0.0 | Data error — skip row, log alert |

---

## 2. Financial Modeling Prep (FMP)

Base URL: `https://financialmodelingprep.com/api`
Auth: query param `?apikey={FMP_API_KEY}`
Format: JSON

### 2.1 S&P 500 constituents

```
GET /v3/sp500_constituent?apikey={key}

Response: [
  {
    "symbol": "AAPL",
    "name": "Apple Inc.",
    "sector": "Technology",
    "subSector": "Technology Hardware, Storage & Peripherals",
    "headQuarter": "Cupertino, CA",
    "dateFirstAdded": "1982-11-30",
    "cik": "0000320193",
    "founded": "1976-04-01"
  },
  ...
]

Fields used: symbol → ticker, name, sector
exchange: not in response — default to "NASDAQ" or "NYSE" based on ticker lookup if needed
```

### 2.2 Income statement

```
GET /v3/income-statement/{ticker}?limit=8&apikey={key}

Response: [
  {
    "date": "2024-09-28",             → report_date
    "period": "FY" | "Q1"…"Q4",      → derive period string: YYYY-QN
    "revenue": 391035000000,
    "grossProfit": 170782000000,
    "ebitda": 134661000000,
    "netIncome": 93736000000,
    "eps": 6.08,
    "epsdiluted": 6.08,
  },
  ...
]

Fields mapped:
  revenue       → financials.revenue
  grossProfit   → financials.gross_profit
  ebitda        → financials.ebitda
  netIncome     → financials.net_income
  eps           → financials.eps_basic
  epsdiluted    → financials.eps_diluted
```

### 2.3 Balance sheet

```
GET /v3/balance-sheet-statement/{ticker}?limit=8&apikey={key}

Response: [
  {
    "date": "2024-09-28",
    "totalDebt": 97341000000,
    "cashAndCashEquivalents": 29943000000,
  },
  ...
]

Fields mapped:
  totalDebt               → financials.total_debt
  cashAndCashEquivalents  → financials.cash
```

### 2.4 Cash flow statement

```
GET /v3/cash-flow-statement/{ticker}?limit=8&apikey={key}

Response: [
  {
    "date": "2024-09-28",
    "freeCashFlow": 108807000000,
  },
  ...
]

Fields mapped:
  freeCashFlow → financials.fcf
```

### 2.5 Company profile (shares outstanding)

```
GET /v3/profile/{ticker}?apikey={key}

Response: [
  {
    "symbol": "AAPL",
    "price": 189.84,
    "sharesOutstanding": 15204137000,
    "mktCap": 2887000000000,
    "exchangeShortName": "NASDAQ",
  }
]

Fields used:
  sharesOutstanding → for EV computation in financial_ingestion.py
  exchangeShortName → securities.exchange
```

### 2.6 Earnings calendar

```
GET /v3/historical/earning_calendar/{ticker}?apikey={key}

Response: [
  {
    "date": "2025-01-30",
    "symbol": "AAPL",
    "eps": null,
    "epsEstimated": 2.35,
    "time": "amc",               # amc = after market close, bmo = before market open
    "revenue": null,
    "revenueEstimated": 124300000000
  },
  ...
]

Logic: filter for date >= today, take minimum date → next_earnings_date
```

### 2.7 Historical prices (fallback)

```
GET /v3/historical-price-full/{ticker}?from={start}&to={end}&apikey={key}

Response: {
  "symbol": "AAPL",
  "historical": [
    {
      "date": "2024-01-15",
      "open": 182.16,
      "high": 183.09,
      "low": 181.01,
      "close": 182.01,
      "adjClose": 181.98,
      "volume": 50000000
    },
    ...
  ]
}

Fields mapped:
  adjClose → adj_close (note: camelCase in FMP response)
  All other fields match DB column names (lowercase)
```

### FMP error handling

| HTTP status | Meaning | Action |
|-------------|---------|--------|
| 200 with `[]` | Ticker not found or no data | Skip, log alert |
| 200 with `{"Error Message": "..."}` | Invalid key or endpoint | Log alert, raise config error |
| 429 | Rate limit exceeded | Backoff × 3 (2s, 4s, 8s) then skip |
| 5xx | FMP server error | Retry once after 5s; skip on second failure |

### FMP rate limits (free tier)

- 250 requests / day
- No per-minute cap documented, but practical limit ~5 req/sec
- For S&P 500: income + balance + cashflow = 3 calls per ticker = 1,500 calls
- **Free tier is insufficient for full S&P 500 financial refresh in one run**
- Mitigation: refresh only tickers where last `report_date` is > 90 days old, or upgrade to FMP Starter (~$20/mo, 300 req/min)

---

## 3. FRED (Federal Reserve Economic Data)

Base URL: `https://api.stlouisfed.org/fred`
Auth: query param `&api_key={FRED_API_KEY}`
Format: JSON (specify `&file_type=json`)

### 3.1 Series observations

```
GET /series/observations
    ?series_id={series_id}
    &observation_start={YYYY-MM-DD}
    &observation_end={YYYY-MM-DD}
    &file_type=json
    &api_key={key}

series_id values used:
  DGS10  — 10-Year Treasury Constant Maturity Rate (daily, % per annum)
  DGS2   — 2-Year Treasury Constant Maturity Rate (daily, % per annum)

Response: {
  "observations": [
    {"date": "2024-01-02", "value": "3.97"},
    {"date": "2024-01-03", "value": "."},   ← "." = missing (weekend/holiday)
    ...
  ]
}

Parsing:
  value == "." → store NULL in fred_data
  otherwise    → float(value)
```

### FRED rate limits

- 120 requests / minute (generous)
- 2 series × 1 request per series per run = effectively unlimited
- No API key registration required for low-volume use, but key removes strict anonymous limits

### FRED error handling

| Scenario | Action |
|----------|--------|
| API unavailable (timeout) | Log alert (api_error); macro regime uses 4-factor score |
| Series ID not found (400) | Log alert; treat as unavailable |
| All recent values are "." | Forward-fill from last known value for regime computation |

---

## 4. MCP Server Tool Contracts

Not an HTTP API. The MCP server communicates over stdio using the Model Context Protocol. Registered in `.mcp.json` at project root so Claude Code discovers it automatically.

Transport: `stdio`
Server entry point: `python mcp_server/server.py`

### 4.1 Read tools

All read tools return JSON. All include a `computed_at` or `as_of_date` field for data freshness visibility.

#### `get_macro_regime(date?: str) → dict`

```json
{
  "date": "2026-06-22",
  "regime": "Risk-On",
  "regime_score": 4,
  "factors": {
    "spx_vs_200ma": 1,
    "breadth_pct": 64.2,
    "vix": 16.8,
    "yield_curve": 0.43,
    "hy_spread": 2.9
  },
  "factors_used": 5,
  "computed_at": "2026-06-22T07:03:12Z"
}
```

#### `get_sector_rankings(date?: str) → list[dict]`

```json
[
  {
    "sector": "Technology",
    "rank": 1,
    "composite_score": 1.18,
    "rank_change": 0,
    "rs_4w": 1.09,
    "rs_13w": 1.22,
    "rs_26w": 1.14,
    "as_of_date": "2026-06-22"
  },
  ...
]
```

#### `get_screener_output(date?: str, profile?: str) → dict`

Reads from `screener_runs` — does NOT re-run the screener live.

```json
{
  "run_date": "2026-06-22",
  "profile": "growth_momentum",
  "computed_at": "2026-06-22T07:08:44Z",
  "shortlist": [
    {
      "ticker": "NVDA",
      "rank": 1,
      "sector": "Technology",
      "sector_rank": 1,
      "above_50ma": true,
      "above_200ma": true,
      "rsi": 58.3,
      "macd_signal": "bullish",
      "rs_vs_sector": 1.24,
      "ev_ebitda_ttm": 32.1,
      "revenue_growth_ttm": 0.94,
      "composite_score": 0.91,
      "signal_hash": "a3f8...",
      "cached_thesis": "NVDA is in a strong technical uptrend..."  // null if no thesis generated yet
    }
  ]
}
```

`signal_hash` is included in each shortlist row so Claude Code can check the thesis cache without a separate `get_signals` call.

#### `get_signals(ticker: str, date?: str) → dict`

```json
{
  "ticker": "NVDA",
  "date": "2026-06-22",
  "above_50ma": true,
  "above_200ma": true,
  "ma_alignment": true,
  "rsi": 58.3,
  "macd_signal": "bullish",
  "rs_vs_sector": 1.24,
  "sector": "Technology",
  "sector_rank": 1,
  "sector_composite_score": 1.18,
  "signal_hash": "a3f8..."
}
```

#### `get_financials(ticker: str, periods?: int) → dict`

`periods` defaults to 8 (last 8 quarters). Returns TTM row plus quarterly history.

```json
{
  "ticker": "NVDA",
  "ttm": {
    "revenue": 96000000000,
    "ebitda": 62000000000,
    "net_income": 55000000000,
    "fcf": 53000000000,
    "total_debt": 9000000000,
    "cash": 7500000000,
    "ev_ebitda_ttm": 32.1,
    "revenue_growth_ttm": 0.94,
    "report_date": "2026-01-28"
  },
  "quarterly": [...]
}
```

#### `get_prices(ticker: str, start: str, end: str, limit?: int) → list[dict]`

`limit` defaults to 252 (1yr). Returns OHLCV + adj_close. Most analysis needs ≤ 252 rows.

```json
[
  {"date": "2026-06-22", "open": 129.40, "high": 131.20, "low": 128.80, "close": 130.50, "adj_close": 130.50, "volume": 220000000},
  ...
]
```

#### `get_active_recommendations() → list[dict]`

```json
[
  {
    "ticker": "NVDA",
    "entry_date": "2026-04-07",
    "entry_price": 82.50,
    "return_pct": 0.582,
    "spy_return_pct": 0.091,
    "weeks_held": 11
  },
  ...
]
```

#### `get_pipeline_health() → dict`

```json
{
  "last_weekly_run": {
    "run_date": "2026-06-22",
    "status": "success",
    "duration_ms": 142000
  },
  "last_nightly_run": {
    "run_date": "2026-06-21",
    "status": "success"
  },
  "undelivered_alerts": [
    {
      "date": "2026-06-22",
      "ticker": "META",
      "alert_type": "data_gap",
      "message": "Missing 3 consecutive trading days"
    }
  ],
  "screener_freshness": {
    "computed_at": "2026-06-22T07:08:44Z",
    "days_old": 0
  }
}
```

---

### 4.2 Write / action tools

#### `store_thesis(ticker: str, thesis_text: str, as_of_date?: str) → dict`

Signal hash computed **server-side** from live `security_trend` + `sector_ranks` + `financials` rows. Never accepted as a caller parameter.

```json
// Request (from Claude Code)
{
  "ticker": "NVDA",
  "thesis_text": "NVDA is in a strong technical uptrend...",
  "as_of_date": "2026-06-22"   // optional; defaults to latest available
}

// Response
{
  "status": "stored",           // or "cached" if hash already matched
  "ticker": "NVDA",
  "signal_hash": "a3f8...",
  "date": "2026-06-22",
  "thesis_text": "NVDA is in a strong technical uptrend..."
}
```

Validation performed by handler before writing:
- `ticker` must exist in `securities` table
- Signal payload must be computable (security_trend row exists for most recent date)

#### `run_screener_now(profile?: str) → dict`

Triggers a live screener run and updates `screener_runs`. Returns same shape as `get_screener_output`. Use explicitly when the user wants a fresh run outside the weekly pipeline schedule.

---

### 4.3 MCP registration (`.mcp.json`)

```json
{
  "mcpServers": {
    "investing-tool": {
      "command": "python",
      "args": ["mcp_server/server.py"],
      "env": {}
    }
  }
}
```

### 4.4 Context window overhead

~10 tools × ~350 tokens per tool schema ≈ 3,500 tokens of context consumed by tool definitions per Claude Code session. Well within model limits.

---

## 5. Internal API — Screener JSON contract

Not an HTTP API. The screener outputs a Python list of dicts passed between modules in `jobs/weekly.py`. Documented here as the internal data contract all downstream modules depend on.

### Shortlist row schema

```python
{
  # Identity
  "ticker": str,                    # e.g. "NVDA"
  "sector": str,                    # e.g. "Technology"
  "security_type": str,             # always "equity" in screener output

  # Sector signal
  "sector_rank": int,               # 1–11 (1 = strongest)
  "sector_composite_score": float,
  "sector_rank_change": int,        # positive = improving

  # Trend signals
  "above_50ma": bool,
  "above_200ma": bool,
  "ma_alignment": bool,             # True if 50MA > 200MA
  "rsi": float,                     # 0–100
  "macd_signal": str,               # "bullish" | "bearish"
  "rs_vs_sector": float,            # ratio; >1.0 = outperforming

  # Fundamentals
  "ev_ebitda_ttm": float | None,
  "revenue_growth_ttm": float | None,  # e.g. 0.23 = 23%
  "market_cap_band": str,           # micro/small/mid/large/mega

  # Screener metadata
  "composite_score": float,         # screener ranking score
  "rank": int,                      # position in shortlist (1 = top)

  # Added by thesis.py
  "thesis_text": str,               # populated after AI step; "" before

  # Added by earnings_calendar.py
  "earnings_flag": str | None,      # "Reports YYYY-MM-DD — event risk present" or None
}
```
