"""
Unit tests for portfolio/risk_questionnaire.py. Pure functions, no DB.
"""
import pytest


def test_score_tolerance_all_lowest_answers_scores_minimum_possible():
    from portfolio import risk_questionnaire as rq
    answers = {"q1": "A", "q2": "A", "q3": "A", "q4": "A"}
    result = rq.score_tolerance(answers)
    assert result["score"] == pytest.approx(20.0)  # (1+1+1+1)/20 * 100 -- 20.0 is the floor, not 0, since every question's minimum is 1pt not 0
    assert result["consistency_divergence"] is False


def test_score_tolerance_all_highest_answers_scores_near_max():
    from portfolio import risk_questionnaire as rq
    answers = {"q1": "C", "q2": "D", "q3": "C", "q4": "C"}
    result = rq.score_tolerance(answers)
    assert result["score"] == pytest.approx(100.0)  # (5+5+5+5)/20 * 100


def test_score_tolerance_uses_fallback_when_q1_is_d():
    from portfolio import risk_questionnaire as rq
    answers = {"q1": "D", "q1_fallback": "C", "q2": "A", "q3": "A", "q4": "A"}
    result = rq.score_tolerance(answers)
    # q1 contributes 5 (fallback C), q2=1, q3=1, q4=1 -> (5+1+1+1)/20*100 = 40
    assert result["score"] == pytest.approx(40.0)


def test_score_tolerance_raises_if_q1_is_d_without_fallback():
    from portfolio import risk_questionnaire as rq
    with pytest.raises(ValueError, match="q1_fallback"):
        rq.score_tolerance({"q1": "D", "q2": "A", "q3": "A", "q4": "A"})


def test_score_tolerance_flags_large_q3_q4_divergence():
    from portfolio import risk_questionnaire as rq
    # q3=A (1pt, low category) vs q4=C (5pt, high category) -> 2 categories apart -> flagged
    answers = {"q1": "A", "q2": "A", "q3": "A", "q4": "C"}
    result = rq.score_tolerance(answers)
    assert result["consistency_divergence"] is True


def test_score_tolerance_does_not_flag_adjacent_q3_q4_categories():
    from portfolio import risk_questionnaire as rq
    # q3=A (1pt) vs q4=B (3pt) -> 1 category apart -> not flagged
    answers = {"q1": "A", "q2": "A", "q3": "A", "q4": "B"}
    result = rq.score_tolerance(answers)
    assert result["consistency_divergence"] is False


def test_score_tolerance_rejects_unknown_option_letter():
    from portfolio import risk_questionnaire as rq
    with pytest.raises(ValueError, match="q2"):
        rq.score_tolerance({"q1": "A", "q2": "Z", "q3": "A", "q4": "A"})


def test_score_capacity_all_best_answers_scores_100():
    from portfolio import risk_questionnaire as rq
    answers = {
        "income_stability": "stable", "emergency_fund_months": "6+",
        "dependents": "0", "debt_to_income": "<15%",
    }
    assert rq.score_capacity(answers) == pytest.approx(100.0)


def test_score_capacity_all_worst_answers_scores_low():
    from portfolio import risk_questionnaire as rq
    answers = {
        "income_stability": "unstable", "emergency_fund_months": "<1",
        "dependents": "3+", "debt_to_income": ">50%",
    }
    # (20 + 10 + 40 + 10) / 4 = 20.0
    assert rq.score_capacity(answers) == pytest.approx(20.0)


def test_score_capacity_rejects_unknown_band():
    from portfolio import risk_questionnaire as rq
    with pytest.raises(ValueError, match="income_stability"):
        rq.score_capacity({
            "income_stability": "sometimes", "emergency_fund_months": "6+",
            "dependents": "0", "debt_to_income": "<15%",
        })


def test_combine_scores_uses_min_and_reports_bound_by_capacity():
    from portfolio import risk_questionnaire as rq
    result = rq.combine_scores(tolerance_score=80.0, capacity_score=40.0, prior_effective_score=None)
    assert result["raw_effective"] == pytest.approx(40.0)
    assert result["bound_by"] == "capacity"
    assert result["effective_risk_score"] == pytest.approx(40.0)  # no prior -> unsmoothed


def test_combine_scores_bound_by_tolerance_on_tie_or_lower_tolerance():
    from portfolio import risk_questionnaire as rq
    result = rq.combine_scores(tolerance_score=40.0, capacity_score=80.0, prior_effective_score=None)
    assert result["bound_by"] == "tolerance"


def test_combine_scores_smooths_against_prior():
    from portfolio import risk_questionnaire as rq
    result = rq.combine_scores(tolerance_score=80.0, capacity_score=80.0, prior_effective_score=20.0)
    # raw_effective=80, smoothed = 0.6*80 + 0.4*20 = 56.0
    assert result["raw_effective"] == pytest.approx(80.0)
    assert result["effective_risk_score"] == pytest.approx(56.0)
