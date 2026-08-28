"""
Financial data ingestion — quarterly fundamentals + TTM figures + valuation
ratios, plus sector/industry/market_cap/description/earnings_calendar
populated from the same yfinance .info payload, independent of whether
quarterly financials succeed (see _update_info_derived_fields).
Source: yfinance (free, no API key required).
Staleness gate: skip tickers *attempted* within _STALE_DAYS (quarterly cadence),
tracked on securities.fundamentals_attempted_at.
"""
import logging
from datetime import date, timedelta

import pandas as pd
import yfinance as yf

import config
from db import connection

logger = logging.getLogger(__name__)

_STALE_DAYS = 90


def refresh(tickers: list[str], max_tickers: int = None) -> dict:
    """
    For each ticker, fetch quarterly financials from yfinance, compute TTM
    figures, and store valuation ratios.
    Skips tickers attempted within _STALE_DAYS (regardless of whether that
    attempt succeeded) — fundamentals_attempted_at is stamped on every
    attempt, so a permanently-failing ticker doesn't stall the rotation by
    staying at the front of the "never attempted" queue forever.
    max_tickers: stop after processing this many tickers (optional throttle).
    Returns {updated, skipped, failed, budget_hit}.
    """
    updated = skipped = 0
    failed = []
    budget_hit = False
    stale_cutoff = (date.today() - timedelta(days=_STALE_DAYS)).isoformat()
    today = date.today().isoformat()

    for ticker in tickers:
        row = connection.fetchone(
            "SELECT fundamentals_attempted_at FROM securities WHERE ticker=?",
            (ticker,),
        )
        last_attempt = row["fundamentals_attempted_at"] if row else None
        if last_attempt and last_attempt > stale_cutoff:
            skipped += 1
            continue

        if max_tickers is not None and updated + len(failed) >= max_tickers:
            budget_hit = True
            logger.info("financial_ingestion: max_tickers limit reached (%d)", max_tickers)
            break

        try:
            _refresh_one(ticker)
            updated += 1
        except Exception as exc:
            logger.warning("financial_ingestion failed for %s: %s", ticker, exc)
            _log_alert("data_error", ticker, f"Financial refresh failed: {exc}")
            failed.append(ticker)
        finally:
            connection.execute(
                "UPDATE securities SET fundamentals_attempted_at=? WHERE ticker=?",
                (today, ticker),
            )

    logger.info(
        "financial_ingestion.refresh: updated=%d skipped=%d failed=%d budget_hit=%s",
        updated, skipped, len(failed), budget_hit,
    )
    return {"updated": updated, "skipped": skipped, "failed": failed, "budget_hit": budget_hit}


# ─────────────────────────────────────────────────────────────────────────────
# Per-ticker refresh
# ─────────────────────────────────────────────────────────────────────────────

def _refresh_one(ticker: str) -> None:
    t = yf.Ticker(ticker)

    income = _get_df(t, "quarterly_income_stmt", "quarterly_financials")
    balance = _get_df(t, "quarterly_balance_sheet")
    cashflow = _get_df(t, "quarterly_cashflow")
    info = {}
    try:
        info = t.info or {}
    except Exception:
        pass

    # Independent of whether quarterly income data exists at all — a ticker
    # with zero income statements (delisted, thinly covered) can still have
    # a perfectly good sector/market_cap/description in .info.
    _update_info_derived_fields(ticker, info)

    if income.empty:
        raise ValueError(f"No income data from yfinance for {ticker}")

    quarters = []
    for col in income.columns:
        report_date = pd.Timestamp(col).strftime("%Y-%m-%d")
        period = _derive_period(report_date)
        q = {
            "ticker": ticker,
            "period": period,
            "period_type": "quarterly",
            "report_date": report_date,
            "revenue": _val(income, "Total Revenue", col),
            "gross_profit": _val(income, "Gross Profit", col),
            "ebitda": _val(income, "EBITDA", col),
            "net_income": _val(income, "Net Income", col),
            "eps_basic": _val(income, "Basic EPS", col),
            "eps_diluted": _val(income, "Diluted EPS", col),
            "fcf": _val(cashflow, "Free Cash Flow", col),
            "total_debt": _val(balance, "Total Debt", col),
            "cash": (
                _val(balance, "Cash And Cash Equivalents", col)
                or _val(balance, "Cash Cash Equivalents And Short Term Investments", col)
            ),
        }
        quarters.append(q)

    if not quarters:
        return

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

    last4 = quarters[:4]
    ttm = _compute_ttm(ticker, last4)
    if ttm:
        _upsert_ttm(ticker, ttm)

    _update_valuation_ratios(ticker, info)


def _compute_ttm(ticker: str, last4: list[dict]) -> dict | None:
    if len(last4) < 4:
        return None
    revenue = _sum_nullable([q["revenue"] for q in last4])
    ebitda = _sum_nullable([q["ebitda"] for q in last4])
    net_income = _sum_nullable([q["net_income"] for q in last4])
    fcf = _sum_nullable([q["fcf"] for q in last4])
    eps_diluted = _sum_nullable([q["eps_diluted"] for q in last4])
    total_debt = last4[0]["total_debt"]
    cash = last4[0]["cash"]
    report_date = last4[0]["report_date"]
    revenue_growth = _compute_revenue_growth(ticker, revenue, report_date)
    return {
        "revenue": revenue, "ebitda": ebitda, "net_income": net_income,
        "fcf": fcf, "eps_diluted": eps_diluted,
        "total_debt": total_debt, "cash": cash,
        "report_date": report_date, "revenue_growth_ttm": revenue_growth,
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


def _update_valuation_ratios(ticker: str, info: dict) -> None:
    price_row = connection.fetchone(
        "SELECT adj_close FROM prices WHERE ticker=? ORDER BY date DESC LIMIT 1",
        (ticker,),
    )
    if not price_row:
        return
    price = price_row["adj_close"]

    ttm_row = connection.fetchone(
        "SELECT * FROM financials WHERE ticker=? AND period_type='ttm'",
        (ticker,),
    )
    if not ttm_row:
        return

    shares = _safe_float(info.get("sharesOutstanding"))
    if not shares:
        return

    # market_cap/market_cap_band on `securities` are populated by
    # _update_info_derived_fields() from info["marketCap"] directly (Yahoo's
    # own figure, available without a price row or TTM data) — this local
    # market_cap is only for the EV-based ratios below, which do need TTM.
    market_cap = price * shares
    total_debt = ttm_row["total_debt"] or 0
    cash = ttm_row["cash"] or 0
    ev = market_cap + total_debt - cash

    revenue = ttm_row["revenue"]
    ebitda = ttm_row["ebitda"]
    eps_diluted = ttm_row["eps_diluted"]
    fcf = ttm_row["fcf"]

    pe_ttm = (price / eps_diluted) if (eps_diluted and eps_diluted > 0) else None
    ev_ebitda = (ev / ebitda) if (ebitda and ebitda > 0) else None
    ev_revenue = (ev / revenue) if (revenue and revenue > 0) else None
    p_fcf = (market_cap / fcf) if (fcf and fcf > 0) else None

    connection.execute(
        """UPDATE financials
           SET pe_ttm=?, ev_ebitda_ttm=?, ev_revenue_ttm=?, p_fcf_ttm=?
           WHERE ticker=? AND period_type='ttm'""",
        (pe_ttm, ev_ebitda, ev_revenue, p_fcf, ticker),
    )


def _update_info_derived_fields(ticker: str, info: dict) -> None:
    """
    Populate sector/industry/market_cap/market_cap_band/description/
    country/currency/beta/shares_outstanding/dividend_rate/listed_date on
    securities, and next_earnings_date on earnings_calendar, from the same
    yfinance .info payload already fetched in _refresh_one() — independent
    of whether quarterly financials/TTM computation succeeds, since none of
    these fields need TTM data. Only writes a field when info actually has
    it; never nulls out a previously-good value on a transient info miss.
    """
    sector = info.get("sector") or ""
    industry = info.get("industry") or ""
    if sector or industry:
        connection.execute(
            """UPDATE securities
               SET sector=COALESCE(NULLIF(?, ''), sector),
                   industry=COALESCE(NULLIF(?, ''), industry)
               WHERE ticker=?""",
            (sector, industry, ticker),
        )

    market_cap = _safe_float(info.get("marketCap"))
    if market_cap:
        connection.execute(
            "UPDATE securities SET market_cap=?, market_cap_band=? WHERE ticker=?",
            (market_cap, _band_for(market_cap), ticker),
        )

    description = info.get("longBusinessSummary")
    if description:
        connection.execute(
            "UPDATE securities SET description=? WHERE ticker=?",
            (description[:500], ticker),
        )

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

    first_trade_ms = _safe_float(info.get("firstTradeDateMilliseconds"))
    if first_trade_ms:
        listed_date = _parse_earnings_date(first_trade_ms / 1000)
        if listed_date:
            connection.execute(
                "UPDATE securities SET listed_date=? WHERE ticker=?",
                (listed_date, ticker),
            )

    # earningsTimestamp is unreliable (often the *last* reported date, not
    # the next one — verified live against yfinance 2026-08-25).
    # earningsTimestampStart consistently points at the upcoming report.
    next_earnings_date = _parse_earnings_date(info.get("earningsTimestampStart"))
    if next_earnings_date:
        connection.execute(
            """INSERT INTO earnings_calendar (ticker, next_earnings_date, source, updated_date)
               VALUES (?, ?, 'yfinance', ?)
               ON CONFLICT(ticker) DO UPDATE SET
                   next_earnings_date = excluded.next_earnings_date,
                   source = excluded.source,
                   updated_date = excluded.updated_date""",
            (ticker, next_earnings_date, date.today().isoformat()),
        )


def _parse_earnings_date(ts) -> str | None:
    """Convert a Unix timestamp (as returned by yfinance) to YYYY-MM-DD."""
    if ts is None:
        return None
    try:
        from datetime import datetime, timezone
        return datetime.fromtimestamp(int(ts), tz=timezone.utc).strftime("%Y-%m-%d")
    except Exception:
        return None


def _band_for(market_cap: float | None) -> str | None:
    """Bucket a numeric market cap into micro/small/mid/large/mega."""
    if market_cap is None:
        return None
    if market_cap < 300e6:
        return "micro"
    if market_cap < 2e9:
        return "small"
    if market_cap < 10e9:
        return "mid"
    if market_cap < 200e9:
        return "large"
    return "mega"


def _compute_revenue_growth(ticker: str, revenue_ttm: float | None, report_date: str) -> float | None:
    if not revenue_ttm:
        return None
    cutoff = (date.fromisoformat(report_date) - timedelta(days=365)).isoformat()
    row = connection.fetchone(
        """SELECT revenue FROM financials
           WHERE ticker=? AND period_type='ttm' AND report_date<=?
           ORDER BY report_date DESC LIMIT 1""",
        (ticker, cutoff),
    )
    if not row or not row["revenue"] or row["revenue"] <= 0:
        return None
    return round((revenue_ttm / row["revenue"]) - 1, 4)


# ─────────────────────────────────────────────────────────────────────────────
# yfinance helpers
# ─────────────────────────────────────────────────────────────────────────────

def _get_df(ticker_obj, *attr_names) -> pd.DataFrame:
    """Return the first non-empty DataFrame found among the given attribute names."""
    for name in attr_names:
        df = getattr(ticker_obj, name, None)
        if df is not None and isinstance(df, pd.DataFrame) and not df.empty:
            return df
    return pd.DataFrame()


def _val(df: pd.DataFrame, row: str, col) -> float | None:
    """Safely extract a scalar from a yfinance-style (metrics × dates) DataFrame."""
    try:
        v = df.loc[row, col]
        return None if pd.isna(v) else float(v)
    except (KeyError, TypeError):
        return None


def _derive_period(report_date: str) -> str:
    month = int(report_date[5:7])
    year = report_date[:4]
    return f"{year}-Q{(month - 1) // 3 + 1}"


# ─────────────────────────────────────────────────────────────────────────────
# Small utilities
# ─────────────────────────────────────────────────────────────────────────────

def _safe_float(val) -> float | None:
    if val is None:
        return None
    try:
        f = float(val)
        return f if not pd.isna(f) else None
    except (TypeError, ValueError):
        return None


def _sum_nullable(values: list) -> float | None:
    non_null = [v for v in values if v is not None]
    return sum(non_null) if non_null else None


def _log_alert(alert_type: str, ticker: str | None, message: str) -> None:
    try:
        connection.execute(
            "INSERT INTO alerts (date, ticker, alert_type, message, delivered) VALUES (?,?,?,?,0)",
            (date.today().isoformat(), ticker, alert_type, message),
        )
    except Exception:
        pass
