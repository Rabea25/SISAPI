"""
The grade scale: boundary values, and the one pass/fail predicate.

These are the cheapest tests in the suite and they cover the rule that was
written out by hand at each call site and disagreed with itself -- /student/info/
omitted D- from the passing set while /student/grades/ included it, so the same
transcript reported two different credit totals depending on which endpoint you
asked.
"""

import pytest

from ..models import (
    GRADE_POINTS,
    PASSING_GRADES,
    grade_points,
    is_passing,
    letter_for_percentage,
)


@pytest.mark.parametrize(
    "percentage,expected",
    [
        (100, "A+"), (95, "A+"),
        (94.99, "A"), (90, "A"),
        (89, "A-"), (85, "A-"),
        (84, "B+"), (80, "B+"),
        (79, "B"), (75, "B"),
        (74, "B-"), (70, "B-"),
        (69, "C+"), (65, "C+"),
        (64, "C"), (60, "C"),
        (59, "C-"), (55, "C-"),
        (54, "D+"), (50, "D+"),
        (49, "D"), (45, "D"),
        (44, "D-"), (40, "D-"),
        # 40 is the pass mark. One point below it is an F, and that is the
        # boundary worth pinning: an off-by-one here fails a student who passed.
        (39.99, "F"), (0, "F"),
    ],
)
def test_letter_for_percentage_boundaries(percentage, expected):
    assert letter_for_percentage(percentage) == expected


def test_d_minus_passes_and_f_does_not():
    assert is_passing("D-") is True
    assert is_passing("F") is False


@pytest.mark.parametrize("letter", sorted(GRADE_POINTS))
def test_every_grade_is_either_passing_or_f(letter):
    assert is_passing(letter) == (letter != "F")


def test_is_passing_handles_ungraded():
    """None and empty string mean 'not marked', which is not a pass."""
    assert is_passing(None) is False
    assert is_passing("") is False
    assert is_passing("Z") is False


def test_a_plus_is_capped_at_four():
    """
    Deliberate policy, not an oversight: a capped 4.0 scale recognises A+
    without letting a GPA exceed the maximum. An uncapped scale would award 4.3.
    """
    assert grade_points("A+") == 4.0
    assert grade_points("A") == 4.0
    assert max(GRADE_POINTS.values()) == 4.0


def test_grade_points_rejects_unknown_letters():
    assert grade_points("Q") is None
    assert grade_points(None) is None


def test_passing_set_is_every_grade_but_f():
    assert PASSING_GRADES == frozenset(GRADE_POINTS) - {"F"}
