"""
Frozen, verbatim risk-tolerance and risk-capacity questionnaire, plus their
scoring functions. Per ADR-37 (dev/arch-design.md), the exact wording below
must be presented as-is in every session — never paraphrased — so a score
from one version and the next are measuring the same instrument.

Tolerance is psychological (4 scored items); capacity is financial
(4 deterministic-band items). Both score 0-100. Combined via min() —
"the more conservative wins" — per ADR-35, then smoothed against the
profile's prior version to dampen documented market-condition-driven
noise in self-reported risk tolerance.
"""

TOLERANCE_QUESTIONS = {
    "q1": {
        "prompt": (
            "Think back to a real market downturn you experienced as an investor "
            "— for example the COVID crash in March 2020 or the 2022 decline. "
            "What did you actually do with your investments at the time?"
        ),
        "options": {
            "A": ("Sold some or all to limit further loss", 1),
            "B": ("Held steady, changed nothing", 3),
            "C": ("Invested more while prices were down", 5),
            "D": ("I wasn't investing yet", None),  # routes to q1_fallback
        },
    },
    "q1_fallback": {
        "prompt": (
            "If you had to choose: (A) a smaller, steady return you can count on, "
            "or (B) willing to risk down years for a chance at meaningfully higher "
            "long-run returns?"
        ),
        "options": {
            "A": ("Smaller, steady, count-on-it", 1),
            "B": ("In between, some of both", 3),
            "C": ("Willing to risk down years for higher long-run returns", 5),
        },
    },
    "q2": {
        "prompt": "Imagine $20,000 to invest for 10 years. Which best/worst-case range would you choose?",
        "options": {
            "A": ("+$1,000 best / $0 worst", 1),
            "B": ("+$4,000 best / -$1,000 worst", 2),
            "C": ("+$13,000 best / -$4,000 worst", 4),
            "D": ("+$24,000 best / -$12,000 worst", 5),
        },
    },
    "q3": {
        "prompt": (
            "How comfortable are you seeing your portfolio lose value for a year "
            "or more, if you believe it will likely recover?"
        ),
        "options": {
            "A": ("Very uncomfortable, I'd move to safety", 1),
            "B": ("Somewhat uncomfortable, but I'd stay the course", 3),
            "C": ("Comfortable, I understand this is part of long-term investing", 5),
        },
    },
    "q4": {
        "prompt": (
            "If your portfolio were down 15% a year from now, but you had many "
            "years until you needed the money, how would you feel about "
            "continuing to hold it?"
        ),
        "options": {
            "A": ("Very anxious, likely want out", 1),
            "B": ("A bit uneasy, but likely stay in", 3),
            "C": ("Fine with it", 5),
        },
    },
}

# Informational only — asked, but never scored into tolerance (ADR-37: folding
# self-reported experience into a risk score rewards overconfidence, not
# genuinely higher tolerance).
EXPERIENCE_LEVELS = ("novice", "some", "experienced")
INVESTMENT_OBJECTIVES = ("growth", "income", "preservation")

CAPACITY_BANDS = {
    "income_stability": {"stable": 100, "variable": 60, "unstable": 20},
    "emergency_fund_months": {"6+": 100, "3-6": 70, "1-3": 40, "<1": 10},
    "dependents": {"0": 100, "1-2": 70, "3+": 40},
    "debt_to_income": {"<15%": 100, "15-35%": 70, "35-50%": 40, ">50%": 10},
}

_SCORED_TOLERANCE_QUESTIONS = ("q1", "q2", "q3", "q4")
_MAX_POINTS_PER_QUESTION = 5
_CATEGORY_INDEX = {1: 0, 2: 0, 3: 1, 4: 1, 5: 2}  # collapse point values to 3 divergence categories


def score_tolerance(answers: dict) -> dict:
    """
    answers: {"q1": "A", "q2": "D", "q3": "C", "q4": "C", ...}. If q1 is "D"
    (wasn't investing yet), "q1_fallback" must also be provided.
    Returns {"score": 0-100 float, "consistency_divergence": bool} — True if
    q3 and q4 (the same underlying construct, reworded) differ by more than
    one category; the caller decides what to do with that flag, this
    function only detects it.
    """
    points = {}
    for q in _SCORED_TOLERANCE_QUESTIONS:
        if q not in answers:
            raise ValueError(f"Missing answer for {q!r}")
        letter = answers[q]
        options = TOLERANCE_QUESTIONS[q]["options"]
        if letter not in options:
            raise ValueError(f"Unknown option {letter!r} for {q!r}")
        pts = options[letter][1]
        if pts is None:  # q1 == "D" -> use fallback
            if "q1_fallback" not in answers:
                raise ValueError("q1 was 'D' but no 'q1_fallback' answer was given")
            fb_letter = answers["q1_fallback"]
            fb_options = TOLERANCE_QUESTIONS["q1_fallback"]["options"]
            if fb_letter not in fb_options:
                raise ValueError(f"Unknown option {fb_letter!r} for 'q1_fallback'")
            pts = fb_options[fb_letter][1]
        points[q] = pts

    total = sum(points.values())
    max_total = _MAX_POINTS_PER_QUESTION * len(_SCORED_TOLERANCE_QUESTIONS)
    score = (total / max_total) * 100

    q3_cat = _CATEGORY_INDEX[points["q3"]]
    q4_cat = _CATEGORY_INDEX[points["q4"]]
    divergence = abs(q3_cat - q4_cat) >= 2

    return {"score": score, "consistency_divergence": divergence}


def score_capacity(answers: dict) -> float:
    """answers: {"income_stability": "stable", "emergency_fund_months": "6+",
    "dependents": "0", "debt_to_income": "<15%"}. Returns 0-100 average of
    the four deterministic band values."""
    values = []
    for factor, bands in CAPACITY_BANDS.items():
        if factor not in answers:
            raise ValueError(f"Missing answer for {factor!r}")
        band = answers[factor]
        if band not in bands:
            raise ValueError(f"Unknown band {band!r} for {factor!r}")
        values.append(bands[band])
    return sum(values) / len(values)


def combine_scores(tolerance_score: float, capacity_score: float, prior_effective_score: float | None) -> dict:
    """min(tolerance, capacity) -> raw_effective, smoothed 60/40 against
    prior_effective_score if one exists (ADR-35). Returns
    {"raw_effective": float, "effective_risk_score": float, "bound_by": str}."""
    raw_effective = min(tolerance_score, capacity_score)
    bound_by = "tolerance" if tolerance_score <= capacity_score else "capacity"
    if prior_effective_score is None:
        effective = raw_effective
    else:
        effective = 0.6 * raw_effective + 0.4 * prior_effective_score
    return {"raw_effective": raw_effective, "effective_risk_score": effective, "bound_by": bound_by}
