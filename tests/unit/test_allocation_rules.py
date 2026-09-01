"""
Unit tests for portfolio/allocation_rules.py (continuous curve, ADR-38).
Pure function, no DB, no mocking needed.
"""
import pytest


def test_recommend_split_base_curve_at_score_zero_and_hundred():
    from portfolio import allocation_rules
    # base = 0.10 + (score/100)*0.85, at horizon=7 (adjustment 0.0)
    assert allocation_rules.recommend_split(0.0, 7) == pytest.approx(0.10)
    assert allocation_rules.recommend_split(100.0, 7) == pytest.approx(0.95)


def test_recommend_split_worked_example_matches_spec():
    from portfolio import allocation_rules
    # pm/prd.md's worked example: score=60, horizon=3 -> 0.51
    assert allocation_rules.recommend_split(60.0, 3) == pytest.approx(0.51, abs=0.001)


def test_recommend_split_rounds_score_to_nearest_five_deadband():
    from portfolio import allocation_rules
    # 59 and 61 both round to 60 (round(59/5)*5=60, round(61/5)*5=60) -> identical output.
    # NOTE: 61 and 63 do NOT both round to 60 (63/5=12.6 rounds to 13*5=65) -- don't use that pair.
    a = allocation_rules.recommend_split(59.0, 7)
    b = allocation_rules.recommend_split(61.0, 7)
    assert a == pytest.approx(b)


def test_recommend_split_horizon_adjustment_anchors_at_or_above_three_years():
    from portfolio import allocation_rules
    # score=50 -> base = 0.10 + 0.50*0.85 = 0.525. Only horizons >= 3 are
    # checked here, since horizons < 3 trigger the near-term hard ceiling
    # (tested separately below) which would otherwise mask the raw anchor math.
    score = 50.0
    assert allocation_rules.recommend_split(score, 3) == pytest.approx(0.525 - 0.10, abs=0.001)
    assert allocation_rules.recommend_split(score, 7) == pytest.approx(0.525 + 0.0, abs=0.001)
    assert allocation_rules.recommend_split(score, 15) == pytest.approx(0.525 + 0.10, abs=0.001)
    assert allocation_rules.recommend_split(score, 30) == pytest.approx(0.525 + 0.10, abs=0.001)  # capped beyond 15


def test_recommend_split_interpolates_between_anchors():
    from portfolio import allocation_rules
    score = 50.0  # base = 0.525
    # halfway between 3y (-0.10) and 7y (0.0) is 5y -> -0.05
    assert allocation_rules.recommend_split(score, 5) == pytest.approx(0.525 - 0.05, abs=0.005)


def test_recommend_split_near_term_hard_ceiling_overrides_high_score():
    from portfolio import allocation_rules
    # score=100, horizon=2 (<3y): base+adj would be 0.95-0.20=0.75, but the
    # near-term ceiling caps it at 0.30 regardless of score
    assert allocation_rules.recommend_split(100.0, 2) == pytest.approx(0.30)


def test_recommend_split_near_term_ceiling_does_not_apply_at_exactly_three_years():
    from portfolio import allocation_rules
    # at exactly 3 years the ceiling should NOT apply (only strictly < 3)
    score = 100.0  # base=0.95, horizon_adj(3)=-0.10 -> 0.85, well above 0.30
    assert allocation_rules.recommend_split(score, 3) == pytest.approx(0.85)


def test_recommend_split_clamps_to_valid_range():
    from portfolio import allocation_rules
    assert allocation_rules.recommend_split(0.0, 0) <= 0.95
    assert allocation_rules.recommend_split(0.0, 0) >= 0.05


def test_recommend_split_rejects_out_of_range_score():
    from portfolio import allocation_rules
    with pytest.raises(ValueError, match="effective_risk_score"):
        allocation_rules.recommend_split(101.0, 10)
    with pytest.raises(ValueError, match="effective_risk_score"):
        allocation_rules.recommend_split(-1.0, 10)


def test_recommend_split_negative_horizon_treated_as_zero():
    from portfolio import allocation_rules
    # a goal whose target_date has already passed -> treat as horizon 0
    assert allocation_rules.recommend_split(50.0, -2) == allocation_rules.recommend_split(50.0, 0)
