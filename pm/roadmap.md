# Product Roadmap — Investment Tool
> Version: 2.0 | Created: 2026-06-22 | Last Updated: 2026-08-19 | Status: Active

---

## Vision & Strategy

The investment tool's goal has shifted from "build one systematic-screener app" to "build a solid, general-purpose security master — securities, prices, fundamentals, estimates, and fund data — that can support multiple independent applications." The foundation ships first, on its own, before any application work resumes. Once it's solid, applications are built in separate phases on top of it: a systematic stock screener + AI digest (the original v1 scope, already substantially designed), a portfolio tracker for Cassia's parents' 401k/brokerage accounts (which she helps manage), AI-driven deep-dive valuation and investment recommendations, and a general dashboard/reporting layer.

**North Star Metric (Foundation phase):** Days since last successful automated refresh, held at 0–1 continuously (currently 44+ as of 2026-08-19 — the nightly job silently stopped running on 2026-07-06 and nobody noticed until this session).

---

## Themes

| Theme | Description | Strategic Goal |
|-------|-------------|-----------------|
| Foundation | Security master: full US market universe, prices, fundamentals, estimates, fund/ETF metadata, reliable automation | Every downstream app inherits a trustworthy dataset instead of re-solving ingestion gaps individually |
| Screener & Digest | Systematic screening, signal computation, AI thesis generation, weekly digest (original v1 scope) | First application built on the foundation |
| Portfolio Tracking | 401k/brokerage holdings tracking for Cassia's parents' accounts, which she helps manage | Second application |
| AI Research & Valuation | Deep-dive company research, valuation modeling, AI-generated investment recommendations | Third application |
| Reporting Layer | Dashboard / general-purpose read layer over whatever's in the master | Fourth application |

---

## Now — Foundation Phase

> Committed work. See `pm/prd.md` for full requirements, success metrics, and prioritization.

| Initiative | Theme | Owner | Status | Target Date | Success Metric |
|-----------|-------|-------|--------|-------------|----------------|
| Full US market equity universe (`all_us_equity` tag) | Foundation | Cassia | 🟡 Not started | TBD | Active equities: 2,585 → ~8,000–11,000 |
| Fix/verify nightly & weekly automation | Foundation | Cassia | 🔴 Off Track (broken 6+ weeks, undetected) | TBD | `job_log` shows a successful run every expected cycle |
| Fundamentals coverage across full active universe | Foundation | Cassia | 🟡 Not started | TBD | Tickers w/ financials: 503 → matches active equity count |
| Broad ETF + mutual fund tracking | Foundation | Cassia | 🟡 Not started | TBD | ETFs/funds tracked: 23 → full US ETF universe + personal holdings |
| Analyst estimates pipeline | Foundation | Cassia | 🟡 Not started | TBD | `estimates` rows: 0 → populated on a defined cadence |
| Fund metadata enrichment (ratings, expense ratio, AUM) | Foundation | Cassia | 🟡 Not started | TBD | Active ETFs/funds with enrichment: 0 → all |

### Exit criteria (gate to start any application phase)
- All P0 items in `pm/prd.md` §3–4 pass acceptance criteria
- Automation runs unattended for at least 1 full week with no manual intervention, verified via `job_log`
- No open data-integrity bugs of the classes found this session (malformed tickers, ghost CVR/escrow positions, stale-tag deactivation) in any new ingestion path

---

## Next — First Application: Screener & Digest

> This phase was already substantially designed under the original v1 scope (see PRD sections referenced below, and prior work in this repo). It resumes once the Foundation phase exit criteria are met — not before.

**Goal**: End-to-end weekly digest with no manual steps — data ingests, signals compute, stocks are screened, AI theses are generated, and a formatted report lands every Monday morning.

| Component | Build order | Notes |
|-----------|-------------|-------|
| Macro regime signal (weekly) | 1 | Already implemented per `db/schema.sql: macro_signals` |
| Sector rotation signal (weekly) | 2 | Already implemented per `db/schema.sql: sector_ranks` |
| Individual security trend signals (daily) | 3 | Already implemented per `db/schema.sql: security_trend` |
| Stock screener + config profiles | 4 | Already implemented per `db/schema.sql: screener_runs` |
| AI thesis generation (Claude) | 5 | Already implemented per `db/schema.sql: theses` |
| Weekly digest (MD / HTML / PDF) | 6 | Not yet built |
| Backtesting module | 7 | Not yet built — validates signals have real predictive value |
| Live idea performance tracking | 8 | Not yet built |

### Exit criteria
- Digest runs Monday morning without manual trigger
- Digest contains: macro regime, top/bottom sectors, shortlist with signals + AI theses, pipeline health
- Zero manual triggers for 4 consecutive weeks

---

## Now — Decision Support: Position Sizing & Risk/Return

> Added 2026-08-26 — see `pm/prd.md`'s "PRD Addendum — Decision Support" for full requirements. Scoped to Cassia's own investing decisions only (parents' accounts explicitly excluded — see that item below). Runs in parallel with the Screener & Digest phase, not queued behind it — its core computation (statistical risk/return, position sizing) depends only on `prices` and `portfolio_positions`, both already live, not on `security_trend.py` or the screener.

| Initiative | Theme | Owner | Status | Target Date | Success Metric |
|-----------|-------|-------|--------|-------------|----------------|
| Statistical risk/return profile per ticker (volatility, max drawdown, beta, Sharpe/Sortino) | Decision Support | Cassia | 🟡 Not started | TBD | Tickers with a computable profile: 0 → any active ticker with ≥60 trading days of history |
| Correlation check against existing open positions | Decision Support | Cassia | 🟡 Not started | TBD | Correlation check available for Cassia's own open positions |
| Position sizing (fresh capital) + rebalance/stop-loss flagging (existing positions) | Decision Support | Cassia | 🟡 Not started | TBD | Adopt + extend `portfolio/position_sizing.py` (currently untracked); 100% of open `portfolio_positions` rows monitored |
| Interactive access via Claude Code session (pre-digest) | Decision Support | Cassia | 🟡 Not started | TBD | Usable standalone before `reports/digest.py` (Week 7) exists |

### Exit criteria
- All P0 items in `pm/prd.md`'s Decision Support addendum §3–4 pass acceptance criteria
- `portfolio/position_sizing.py` formally adopted into the tracked codebase with tests

---

## Later — Remaining Applications (undefined scope)

> These have no detailed plan yet. Each should go through its own `/discovery` → `/define` before build work starts, once its turn comes in the sequence.

| Initiative | Theme | Why It Matters | Known Blockers |
|-----------|-------|-----------------|-----------------|
| Portfolio tracker for parents' 401k/brokerage accounts | Portfolio Tracking | Cassia helps manage her parents' (Jean and Martin's) retirement accounts — needs real fund tracking, not just a generic universe | Fund list already imported (`config/mutual_funds.txt`, PRD Open Question #2 resolved); needs `mutual_fund` security_type support from Foundation phase |
| AI deep-dive valuation & recommendations | AI Research & Valuation | Move beyond thesis generation into full valuation modeling of shortlist names | Needs estimates pipeline + fund/company fundamentals depth from Foundation phase; scope (DCF? comps? both?) not yet defined |
| Dashboard / reporting layer | Reporting Layer | General-purpose visual layer over the master, not tied to one app | Needs at least one downstream app's data model stable first — building this too early risks designing against a moving target |

---

## Not Doing (and Why)

| Item | Reason |
|------|--------|
| Real-time/intraday data | Unchanged from original v1 brief — out of scope for a research tool, not a trading system |
| Trade execution / order management | Unchanged from original v1 brief |
| OTC / Pink Sheet securities | Unchanged from original v1 brief — full US market scope means listed exchanges (NASDAQ/NYSE/AMEX), not OTC |
| Multi-user access / web UI | Still out of scope — all four planned applications remain single-user (Cassia) for now |
| Fixed income, commodities, FX | Unchanged from original v1 brief |

---

## Dependencies & Risks

| Risk / Dependency | Impact | Owner | Mitigation |
|--------------------|--------|-------|------------|
| Nightly automation already silently failed for 6+ weeks once; nothing currently alerts on this | High | Cassia | Foundation phase FR-003 must include an active staleness check, not just a fix (e.g., alert if `job_log`'s latest `nightly` run is >2 days old) |
| Full-universe fundamentals/estimates may exceed FMP free-tier limits | Medium | Cassia | Resolve PRD Open Question #1 (P0 scope vs. gated) before committing to a target ticker count |
| yfinance `.info` calls (fund enrichment) are unofficial and batch-failure-prone | Medium | Cassia | Reuse the per-ticker FMP fallback pattern already fixed in `bulk_load()` this session |
| Building the dashboard or 401k tracker before their data models stabilize risks rework | Medium | Cassia | Sequencing in this roadmap keeps Reporting Layer last, after at least one other app's data shape is proven |

---

## Change Log

| Date | Change | Author |
|------|--------|--------|
| 2026-06-22 | Initial roadmap (v1, single-app scope: screener + digest) | Cassia |
| 2026-08-19 | Rewritten (v2.0) to reflect pivot: Foundation phase now precedes and gates all application work; original M1–M3 content preserved and repositioned as the "Screener & Digest" application phase; added Portfolio Tracking, AI Research & Valuation, and Reporting Layer as future application phases | Cassia (with AI assistance) |
| 2026-08-26 | Added "Decision Support: Position Sizing & Risk/Return" as a new "Now" initiative, running in parallel with Screener & Digest (not blocked by it). Scoped to Cassia's own account only — kept explicitly distinct from the pre-existing "Portfolio tracker for parents' accounts" item in Later. | Cassia (with AI assistance) |
| 2026-09-01 | Partial scope reversal: "Investor Profile v2" (`pm/prd.md` addendum) now supports running the risk-assessment/goal-recommendation engine against multiple accounts Cassia personally operates, including her parents' — since she is the sole operator of every account either way, no access-control/multi-tenancy work was needed to add this. This covers only the risk-scoring/recommendation slice of what "Portfolio tracker for parents' 401k/brokerage accounts" (line above, Later section) envisions — real holdings import/fund tracking for their accounts remains a separate, not-yet-started initiative. | Cassia (with AI assistance) |
