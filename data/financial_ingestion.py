"""
Financial data ingestion — quarterly fundamentals + TTM figures + valuation ratios.
Source: FMP /v3/income-statement, balance-sheet-statement, cash-flow-statement, profile.
Rate limit on FMP free tier: 250 req/day. Refresh only tickers with stale data.
"""
import logging
from datetime import date, timedelta

import requests

import config
from db import connection

logger = logging.getLogger(__name__)

_FMP_BASE = "https://financialmodelingprep.com/api"
# Only refresh a ticker if its last filing is older than this many days.
# Keeps daily free-tier usage well under 250 requests for S&P 500.
_STALE_DAYS = 90


def refresh(tickers: list[str]) -> dict:
    """
    For each ticker, fetch the last 8 quarters of financials from FMP,
    compute TTM figures, and store valuation ratios.
    Skips tickers whose last report_date is within _STALE_DAYS.
    Returns {updated: int, skipped: int, failed: list[str]}.
    """
    updated = skipped = 0
    failed = []
    stale_cutoff = (date.today() - timedelta(days=_STALE_DAYS)).isoformat()

    for ticker in tickers:
        # Skip if data is fresh enough
        row = connection.fetchone(
            """SELECT MAX(report_date) AS last_report
               FROM financials WHERE ticker=? AND period_type='quarterly'""",
            (ticker,),
        )
        last_report = row["last_report"] if row and row["last_report"] else None
        if last_report and last_report > stale_cutoff:
            skipped += 1
            continue

        try:
            _refresh_one(ticker)
            updated += 1
        except Exception as exc:
            logger.warning("financial_ingestion failed for %s: %s", ticker, exc)
            _log_alert("api_error", ticker, f"Financial refresh failed: {exc}")
            failed.append(ticker)

    logger.info(
        "financial_ingestion.refresh: updated=%d skipped=%d failed=%d",
        updated, skipped, len(failed),
    )
    return {"updated": updated, "skipped": skipped, "failed": failed}


# ─────────────────────────────────────────────────────────────────────────────
# Per-ticker refresh
# ─────────────────────────────────────────────────────────────────────────────

def _refresh_one(ticker: str) -> None:
    income = _fmp_get(f"/v3/income-statement/{ticker}", limit=8)
    balance = _fmp_get(f"/v3/balance-sheet-statement/{ticker}", limit=8)
    cashflow = _fmp_get(f"/v3/cash-flow-statement/{ticker}", limit=8)

    if not income:
        raise ValueError(f"No income data from FMP for {ticker}")

    # Merge the three statement lists by date
    balance_by_date = {r["date"]: r for r in (balance or [])}
    cashflow_by_date = {r["date"]: r for r in (cashflow or [])}

    quarters = []
    for inc in income:
        report_date = inc.get("date", "")
        bal = balance_by_date.get(report_date, {})
        cf = cashflow_by_date.get(report_date, {})
        period = _derive_period(inc)
        q = {
            "ticker": ticker,
            "period": period,
            "period_type": "quarterly",
            "report_date": report_date,
            "revenue": _sf(inc.get("revenue")),
            "gross_profit": _sf(inc.get("grossProfit")),
            "ebitda": _sf(inc.get("ebitda")),
            "net_income": _sf(inc.get("netIncome")),
            "eps_basic": _sf(inc.get("eps")),
            "eps_diluted": _sf(inc.get("epsdiluted")),
            "fcf": _sf(cf.get("freeCashFlow")),
            "total_debt": _sf(bal.get("totalDebt")),
            "cash": _sf(bal.get("cashAndCashEquivalents")),
        }
        quarters.append(q)

    if not quarters:
        return

    # Upsert all quarterly rows
    connection.executemany(
        """INSERT OR REPLACE INTO financials
           (ticker, period, period_type, report_date,
            revenue, gross_profit, ebitda, net_income, eps_basic, eps_diluted,
            fcf, total_debt, cash)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        [
            (q["ticker"], q["period"], q["period_type"], q["report_date"],
             q["revenue"], q["gross_profit"], q["ebitda"], q["net_income"],
             q["eps_basic"], q["eps_diluted"], q["fcf"], q["total_debt"], q["cash"])
            for q in quarters
        ],
    )

    # Compute TTM from last 4 quarters
    last4 = quarters[:4]
    ttm = _compute_ttm(ticker, last4)
    if ttm:
        _upsert_ttm(ticker, ttm)

    # Compute valuation ratios using current price
    _update_valuation_ratios(ticker)


def _compute_ttm(ticker: str, last4: list[dict]) -> dict | None:
    if len(last4) < 4:
        return None
    revenue = _sum_nullable([q["revenue"] for q in last4])
    ebitda = _sum_nullable([q["ebitda"] for q in last4])
    net_income = _sum_nullable([q["net_income"] for q in last4])
    fcf = _sum_nullable([q["fcf"] for q in last4])
    eps_diluted = _sum_nullable([q["eps_diluted"] for q in last4])
    # Balance sheet: snapshot from most recent quarter
    total_debt = last4[0]["total_debt"]
    cash = last4[0]["cash"]
    report_date = last4[0]["report_date"]

    # Revenue growth YoY: compare to TTM from ~1yr ago
    revenue_growth = _compute_revenue_growth(ticker, revenue, report_date)

    return {
        "revenue": revenue,
        "ebitda": ebitda,
        "net_income": net_income,
        "fcf": fcf,
        "eps_diluted": eps_diluted,
        "total_debt": total_debt,
        "cash": cash,
        "report_date": report_date,
        "revenue_growth_ttm": revenue_growth,
    }


def _upsert_ttm(ticker: str, ttm: dict) -> None:
    connection.execute(
        """INSERT OR REPLACE INTO financials
           (ticker, period, period_type, report_date,
            revenue, ebitda, net_income, eps_diluted, fcf,
            total_debt, cash, revenue_growth_ttm)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
        (ticker, "TTM", "ttm", ttm["report_date"],
         ttm["revenue"], ttm["ebitda"], ttm["net_income"],
         ttm["eps_diluted"], ttm["fcf"],
         ttm["total_debt"], ttm["cash"], ttm["revenue_growth_ttm"]),
    )


def _update_valuation_ratios(ticker: str) -> None:
    """Compute and store PE, EV/EBITDA, EV/Revenue, P/FCF from current price."""
    # Current price
    price_row = connection.fetchone(
        "SELECT adj_close FROM prices WHERE ticker=? ORDER BY date DESC LIMIT 1",
        (ticker,),
    )
    if not price_row:
        return
    price = price_row["adj_close"]

    # TTM fundamentals
    ttm_row = connection.fetchone(
        "SELECT * FROM financials WHERE ticker=? AND period_type='ttm'",
        (ticker,),
    )
    if not ttm_row:
        return

    # Shares outstanding from FMP profile
    shares = _get_shares_outstanding(ticker)
    if not shares:
        return

    market_cap = price * shares
    total_debt = ttm_row["total_debt"] or 0
    cash = ttm_row["cash"] or 0
    enterprise_value = market_cap + total_debt - cash

    revenue = ttm_row["revenue"]
    ebitda = ttm_row["ebitda"]
    eps_diluted = ttm_row["eps_diluted"]
    fcf = ttm_row["fcf"]

    pe_ttm = (price / eps_diluted) if (eps_diluted and eps_diluted > 0) else None
    ev_ebitda = (enterprise_value / ebitda) if (ebitda and ebitda > 0) else None
    ev_revenue = (enterprise_value / revenue) if (revenue and revenue > 0) else None
    p_fcf = (market_cap / fcf) if (fcf and fcf > 0) else None

    connection.execute(
        """UPDATE financials
           SET pe_ttm=?, ev_ebitda_ttm=?, ev_revenue_ttm=?, p_fcf_ttm=?
           WHERE ticker=? AND period_type='ttm'""",
        (pe_ttm, ev_ebitda, ev_revenue, p_fcf, ticker),
    )


def _compute_revenue_growth(ticker: str, revenue_ttm: float | None, report_date: str) -> float | None:
    if not revenue_ttm:
        return None
    cutoff = (
        _date_from_str(report_date) - timedelta(days=365)
    ).isoformat()
    row = connection.fetchone(
        """SELECT revenue FROM financials
           WHERE ticker=? AND period_type='ttm' AND report_date<=?
           ORDER BY report_date DESC LIMIT 1""",
        (ticker, cutoff),
    )
    if not row or not row["revenue"] or row["revenue"] <= 0:
        return None
    return round((revenue_ttm / row["revenue"]) - 1, 4)


def _get_shares_outstanding(ticker: str) -> float | None:
    if not config.FMP_API_KEY:
        return None
    try:
        data = _fmp_get(f"/v3/profile/{ticker}")
        if data and isinstance(data, list) and data[0].get("sharesOutstanding"):
            return float(data[0]["sharesOutstanding"])
    except Exception as exc:
        logger.debug("shares outstanding fetch failed for %s: %s", ticker, exc)
    return None


# ─────────────────────────────────────────────────────────────────────────────
# FMP HTTP helper
# ─────────────────────────────────────────────────────────────────────────────

def _fmp_get(path: str, **params) -> list | dict | None:
    if not config.FMP_API_KEY:
        return None
    try:
        resp = requests.get(
            f"{_FMP_BASE}{path}",
            params={"apikey": config.FMP_API_KEY, **params},
            timeout=30,
        )
        resp.raise_for_status()
        data = resp.json()
        # FMP signals invalid key via an error dict
        if isinstance(data, dict) and "Error Message" in data:
            logger.error("FMP error: %s", data["Error Message"])
            return None
        return data
    except requests.HTTPError as exc:
        if exc.response is not None and exc.response.status_code == 429:
            logger.warning("FMP rate limit hit for %s", path)
        return None
    except Exception as exc:
        logger.warning("FMP request failed: %s %s", path, exc)
        return None


# ─────────────────────────────────────────────────────────────────────────────
# Small utilities
# ─────────────────────────────────────────────────────────────────────────────

def _sf(val) -> float | None:
    """Safe float conversion — returns None on falsy / non-numeric."""
    if val is None:
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _sum_nullable(values: list) -> float | None:
    non_null = [v for v in values if v is not None]
    if not non_null:
        return None
    return sum(non_null)


def _derive_period(inc: dict) -> str:
    """Derive a YYYY-QN string from FMP income statement row."""
    report_date = inc.get("date", "")
    period = inc.get("period", "")
    try:
        year = report_date[:4]
        # FMP period field: "Q1", "Q2", "Q3", "Q4", or "FY"
        if period and period.startswith("Q"):
            return f"{year}-{period}"
        # Derive from month if FMP gives "FY"
        month = int(report_date[5:7])
        qtr = (month - 1) // 3 + 1
        return f"{year}-Q{qtr}"
    except (ValueError, IndexError):
        return report_date


def _date_from_str(date_str: str):
    from datetime import datetime
    return datetime.fromisoformat(date_str).date()


def _log_alert(alert_type: str, ticker: str | None, message: str) -> None:
    try:
        connection.execute(
            "INSERT INTO alerts (date, ticker, alert_type, message, delivered) VALUES (?,?,?,?,0)",
            (date.today().isoformat(), ticker, alert_type, message),
        )
    except Exception:
        pass
