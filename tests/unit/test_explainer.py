"""
Unit tests for screener/explainer.py — the single source of per-filter
pass/fail logic that screener/screener.py delegates to.
"""
import pytest

from screener import explainer


def test_evaluate_filter_bool_true_passes():
    assert explainer.evaluate_filter("above_50ma", True, True) is True


def test_evaluate_filter_bool_false_fails():
    assert explainer.evaluate_filter("above_50ma", True, False) is False


def test_evaluate_filter_bool_none_fails():
    assert explainer.evaluate_filter("above_50ma", True, None) is False


def test_evaluate_filter_min_below_threshold_fails():
    assert explainer.evaluate_filter("rsi_min", 40, 35) is False


def test_evaluate_filter_min_at_threshold_passes():
    assert explainer.evaluate_filter("rsi_min", 40, 40) is True


def test_evaluate_filter_min_above_threshold_passes():
    assert explainer.evaluate_filter("rsi_min", 40, 55) is True


def test_evaluate_filter_min_none_fails():
    assert explainer.evaluate_filter("rsi_min", 40, None) is False


def test_evaluate_filter_max_above_threshold_fails():
    assert explainer.evaluate_filter("rsi_max", 70, 75) is False


def test_evaluate_filter_max_at_threshold_passes():
    assert explainer.evaluate_filter("rsi_max", 70, 70) is True


def test_evaluate_filter_max_below_threshold_passes():
    assert explainer.evaluate_filter("rsi_max", 70, 60) is True


def test_evaluate_filter_market_cap_below_threshold_fails():
    # threshold is in billions; actual is raw dollars
    assert explainer.evaluate_filter("market_cap_min_B", 2, 1_500_000_000) is False


def test_evaluate_filter_market_cap_at_threshold_passes():
    assert explainer.evaluate_filter("market_cap_min_B", 2, 2_000_000_000) is True


def test_evaluate_filter_market_cap_above_threshold_passes():
    assert explainer.evaluate_filter("market_cap_min_B", 2, 5_000_000_000) is True


def test_evaluate_filter_market_cap_none_fails():
    assert explainer.evaluate_filter("market_cap_min_B", 2, None) is False


def test_evaluate_filter_unrecognized_name_raises():
    with pytest.raises(ValueError):
        explainer.evaluate_filter("not_a_real_filter", 1, 1)


_PROFILE = {
    "filters": {
        "above_50ma": True,
        "rsi_min": 40,
        "rsi_max": 70,
        "market_cap_min_B": 2,
    }
}


def test_explain_passed_all_true_when_every_filter_passes():
    row = {"above_50ma": True, "rsi": 55, "market_cap": 5_000_000_000}
    result = explainer.explain("AAA", row, _PROFILE)
    assert result["ticker"] == "AAA"
    assert result["passed_all"] is True
    assert result["filters"]["above_50ma"]["passed"] is True
    assert result["filters"]["rsi_min"]["passed"] is True
    assert result["filters"]["rsi_max"]["passed"] is True
    assert result["filters"]["market_cap_min_B"]["passed"] is True


def test_explain_passed_all_false_when_one_filter_fails():
    row = {"above_50ma": True, "rsi": 35, "market_cap": 5_000_000_000}
    result = explainer.explain("BBB", row, _PROFILE)
    assert result["passed_all"] is False
    assert result["filters"]["rsi_min"]["passed"] is False
    assert result["filters"]["rsi_min"]["actual"] == 35
    assert result["filters"]["rsi_min"]["threshold"] == 40


def test_explain_label_format():
    row = {"above_50ma": True, "rsi": 35, "market_cap": 5_000_000_000}
    result = explainer.explain("BBB", row, _PROFILE)
    label = result["filters"]["rsi_min"]["label"]
    assert "rsi" in label
    assert "35" in label
    assert "FAIL" in label
    assert "40" in label


def test_explain_missing_field_treated_as_fail():
    row = {"above_50ma": True, "rsi": 55}  # market_cap missing entirely
    result = explainer.explain("CCC", row, _PROFILE)
    assert result["passed_all"] is False
    assert result["filters"]["market_cap_min_B"]["passed"] is False


def test_explain_unknown_filter_name_raises():
    profile = {"filters": {"not_a_real_filter": 5}}
    with pytest.raises(ValueError):
        explainer.explain("DDD", {}, profile)
