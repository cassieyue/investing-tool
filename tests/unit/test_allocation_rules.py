"""
Unit tests for portfolio/allocation_rules.py.
Pure function, no DB, no mocking needed.
"""
import pytest


def test_recommend_split_conservative_by_horizon():
    from portfolio import allocation_rules
    assert allocation_rules.recommend_split("conservative", 20) == pytest.approx(0.40)  # 0.30 + 0.10
    assert allocation_rules.recommend_split("conservative", 10) == pytest.approx(0.30)  # 0.30 + 0.0
    assert allocation_rules.recommend_split("conservative", 5) == pytest.approx(0.20)   # 0.30 - 0.10
    assert allocation_rules.recommend_split("conservative", 1) == pytest.approx(0.10)   # 0.30 - 0.20


def test_recommend_split_moderate_by_horizon():
    from portfolio import allocation_rules
    assert allocation_rules.recommend_split("moderate", 20) == pytest.approx(0.70)  # 0.60 + 0.10
    assert allocation_rules.recommend_split("moderate", 10) == pytest.approx(0.60)  # 0.60 + 0.0
    assert allocation_rules.recommend_split("moderate", 5) == pytest.approx(0.50)   # 0.60 - 0.10
    assert allocation_rules.recommend_split("moderate", 1) == pytest.approx(0.40)   # 0.60 - 0.20


def test_recommend_split_aggressive_by_horizon():
    from portfolio import allocation_rules
    assert allocation_rules.recommend_split("aggressive", 20) == pytest.approx(0.95)  # 0.90 + 0.10, clamped to 0.95
    assert allocation_rules.recommend_split("aggressive", 10) == pytest.approx(0.90)  # 0.90 + 0.0
    assert allocation_rules.recommend_split("aggressive", 5) == pytest.approx(0.80)   # 0.90 - 0.10
    assert allocation_rules.recommend_split("aggressive", 1) == pytest.approx(0.70)   # 0.90 - 0.20


def test_recommend_split_horizon_boundaries():
    from portfolio import allocation_rules
    # exact boundary values: 15, 7, 3 are inclusive lower bounds for their tier
    assert allocation_rules.recommend_split("moderate", 15) == pytest.approx(0.70)
    assert allocation_rules.recommend_split("moderate", 14) == pytest.approx(0.60)  # just below 15 -> next tier down
    assert allocation_rules.recommend_split("moderate", 7) == pytest.approx(0.60)
    assert allocation_rules.recommend_split("moderate", 6) == pytest.approx(0.50)
    assert allocation_rules.recommend_split("moderate", 3) == pytest.approx(0.50)
    assert allocation_rules.recommend_split("moderate", 2) == pytest.approx(0.40)


def test_recommend_split_rejects_invalid_risk_tolerance():
    from portfolio import allocation_rules
    with pytest.raises(ValueError, match="risk_tolerance"):
        allocation_rules.recommend_split("yolo", 10)


def test_recommend_split_clamps_to_valid_range():
    from portfolio import allocation_rules
    # conservative + very short horizon: 0.30 - 0.20 = 0.10, still within [0.05, 0.95] -- no clamp needed here
    assert allocation_rules.recommend_split("conservative", 0) == pytest.approx(0.10)
    # aggressive + long horizon: 0.90 + 0.10 = 1.00 -> clamped to 0.95
    assert allocation_rules.recommend_split("aggressive", 30) == pytest.approx(0.95)
