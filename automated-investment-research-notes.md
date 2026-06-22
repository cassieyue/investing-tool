# Session Notes — Automated Investment Research System

**Date**: 2026-06-19

---

## Goal
Build an automated system for market trend analysis, stock selection, tracking, and recommendations.

---

## Core Process (Manual → Automate)
1. **Market trend analysis** — macro regime, sector rotation, individual security trend
2. **Stock selection** — screen → shortlist → conviction (fundamental + catalyst)
3. **Valuation & entry** — relative + absolute, 2:1 risk/reward minimum
4. **Portfolio tracking** — thesis integrity, not just price
5. **Recommendation output** — bull/base/bear, price target, key risks

---

## System Architecture

```
Data pipeline (Python) → Signal computation (Python) → Structured output → AI layer (Claude API) → Report/Recommendation
```

AI sits at the end interpreting structured signals — it does not replace the math.

---

## Foundation: Security Master + Data Ingestion

**Security master** — reference table of all securities:
- Fields: `ticker | name | exchange | sector | industry | market_cap_band | active`
- Refresh monthly; mark inactive on delistings, never delete

**Price data** — daily OHLCV + adjusted close; 5yr bulk load then incremental nightly

**Financial data** — quarterly fundamentals; Financial Modeling Prep (~$20/mo) recommended

**DB schema**:
```
securities | prices | financials | estimates | watchlist | alerts
```

**Recommended stack**: yfinance (free) or Polygon.io ($30/mo) · SQLite → Postgres · cron or GitHub Actions

---

## Market Trend Analysis (3 Levels)

**Level 1 — Macro Regime** (weekly): SPX vs 200MA, breadth, VIX, yield curve, credit spreads → score 0–5 → risk-on / neutral / risk-off

**Level 2 — Sector Rotation** (weekly): Relative strength of 11 GICS sectors vs SPY across 4w/13w/26w windows → rank and track momentum direction

**Level 3 — Individual Security Trend** (daily): MA structure, RSI, MACD, RS vs sector ETF → flag stocks in uptrend + leading sector + positive RS

**DB tables**: `macro_signals | sector_ranks | security_trend`

**Build order**: sector rotation → macro regime → individual security trend

---

## Python vs. AI — Division of Labor

| Python scripts | Claude API |
|---|---|
| MA, RSI, MACD calculations | Earnings call summarization |
| Sector RS ranking | News/sentiment classification |
| Screener filters | Thesis generation from signals |
| Event detection (crossovers) | Recommendation narrative |
| Data storage and scheduling | Anomaly explanation |

---

## US Equity Universe

| Universe | Count |
|---|---|
| S&P 500 | 500 |
| Russell 1000 | 1,000 |
| Russell 3000 | 3,000 |
| All exchange-listed equities | ~6,500 |
| US-listed ETFs | ~3,400 |

**Recommendation**: Start with Russell 1000. Add small-caps later.

**ETFs**: Exclude from stock screening. Use as reference instruments only (sector ETFs for RS, SPY/TLT/HYG for macro). Add `security_type` field to security master to filter cleanly.

---

## Next Steps (Suggested Build Order)
1. Security master + DB schema
2. Price data ingestion (bulk + incremental)
3. Financial data ingestion (FMP)
4. Sector rotation scoring module
5. Macro regime module
6. Individual security trend module
7. Screener on top of signals
8. Claude API integration for thesis generation
9. Weekly digest / alerting output
