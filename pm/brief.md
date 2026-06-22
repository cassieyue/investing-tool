# Product Brief — Investment Tool
> Created: 2026-06-20 | Status: Done

---

## What
An automated investment research system that ingests market and financial data, computes trend and momentum signals, screens stocks against fundamental and technical criteria, and produces a weekly digest with AI-generated investment theses. The system is structured as a Python pipeline with a SQL database backend, a modular signal computation layer, and a Claude API integration for natural-language output.

## Why
Independent investors doing systematic research face a fundamental tooling gap — the manual process of scanning sectors, filtering stocks, and writing theses is slow, inconsistent, and hard to repeat. Institutional firms solve this with expensive data infrastructure and analyst teams. This system brings the same workflow within reach of a solo operator, starting simple and designed to evolve toward institutional-quality patterns over time.

## Who
- **Primary user**: Solo independent investor/learner — building intuition for systematic research while developing a reusable, extensible codebase
- **Secondary user (future)**: Small investment team or RIA using the system as a shared research platform

## Success Criteria
1. Weekly digest runs reliably without manual intervention — sector rotation rankings, stock shortlist, macro regime signal
2. Screener signals are backtested and shown to have had statistically meaningful predictive value historically
3. AI-generated theses are coherent, grounded in the underlying signal data, and useful as a first-draft starting point
4. System handles S&P 500 universe cleanly — no data gaps, no stale prices, no broken pipelines
5. Codebase is structured so institutional patterns (benchmark-relative tracking, factor exposure, risk budgeting) can be layered on without rewrites

## Scope Boundaries

**✅ In scope (v1)**
- Security master designed for full US market (~10,000 instruments); v1 populates S&P 500 only
- Daily price ingestion (OHLCV + adjusted close)
- Quarterly financial data ingestion
- Macro regime signal (weekly)
- Sector rotation scoring (weekly)
- Individual security trend signals (daily)
- Stock screener with configurable filters
- Claude API integration for thesis generation
- Weekly digest output (markdown / email)
- Backtesting module for signal validation

**❌ Out of scope for v1**
- Real-time or intraday data
- Trade execution or order management
- OTC / Pink Sheet securities
- Portfolio risk systems (Barra, Axioma)
- Multi-user access or web UI (Streamlit or otherwise) — digest/report output only
- Alternative data (satellite, credit card, web traffic)
- Fixed income, commodities, or FX

## First Three Build Steps
1. Security master + DB schema (SQLite, Postgres-compatible SQL)
2. Price data ingestion — bulk historical load + nightly incremental update
3. Financial data ingestion via Financial Modeling Prep API
