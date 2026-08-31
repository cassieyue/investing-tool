"""
Per-filter pass/fail evaluation and human-readable breakdown for a
screener candidate row. This is the single source of filter logic —
screener/screener.py calls explain() for every candidate row rather than
re-implementing evaluate_filter() itself, so the shortlist decision and
the exclusion log are always consistent with each other.

Filter name -> row field mapping: boolean filters (above_50ma,
above_200ma, ma_alignment) require the same-named field to be True;
<field>_min/<field>_max filters compare against the mapped field;
market_cap_min_B compares row['market_cap'] (raw dollars) against
threshold * 1e9. A None/missing actual value always fails its filter.
"""

_BOOL_FILTERS = {"above_50ma", "above_200ma", "ma_alignment"}

_FIELD_FOR_FILTER = {
    "above_50ma": "above_50ma",
    "above_200ma": "above_200ma",
    "ma_alignment": "ma_alignment",
    "rsi_min": "rsi",
    "rsi_max": "rsi",
    "rs_vs_sector_min": "rs_vs_sector",
    "sector_rank_max": "sector_rank",
    "market_cap_min_B": "market_cap",
    "revenue_growth_ttm_min": "revenue_growth_ttm",
}


def evaluate_filter(filter_name: str, filter_value, actual_value) -> bool:
    """True if actual_value satisfies filter_name's threshold/condition."""
    if filter_name in _BOOL_FILTERS:
        return actual_value is True
    if actual_value is None:
        return False
    if filter_name == "market_cap_min_B":
        return actual_value >= filter_value * 1_000_000_000
    if filter_name.endswith("_min"):
        return actual_value >= filter_value
    if filter_name.endswith("_max"):
        return actual_value <= filter_value
    raise ValueError(f"Unrecognized filter name: {filter_name!r}")


def explain(ticker: str, row: dict, profile: dict) -> dict:
    """
    Evaluate every filter in profile['filters'] against row.
    Returns {"ticker": ticker, "passed_all": bool, "filters": {filter_name: {...}}}.
    """
    filters_result = {}
    passed_all = True
    for filter_name, filter_value in profile["filters"].items():
        if filter_name not in _FIELD_FOR_FILTER:
            raise ValueError(f"Unknown filter name {filter_name!r} in profile")
        field = _FIELD_FOR_FILTER[filter_name]
        actual_value = row.get(field)
        passed = evaluate_filter(filter_name, filter_value, actual_value)
        if not passed:
            passed_all = False
        filters_result[filter_name] = {
            "passed": passed,
            "actual": actual_value,
            "threshold": filter_value,
            "label": f"{field}: {actual_value} — {'PASS' if passed else 'FAIL'} (threshold: {filter_value})",
        }
    return {"ticker": ticker, "passed_all": passed_all, "filters": filters_result}
