"""
A smoke test for `manage.py seed`.

The seed generates the fixture every benchmark in BENCHMARKS.md was measured
against, and it broke twice during the rewrite -- once on a renamed field, once
on a constraint it had started violating. Neither showed up until a load test
failed to start. A tiny run catches that in a second.

It is deliberately tiny: the point is that the command still executes against
the current models and produces a self-consistent fixture, not to reproduce the
2,000-student dataset.
"""

import pytest
from django.core.management import call_command
from django.db.models import Count, F

from ..models import (
    Course,
    Department,
    Educator,
    Enrollment,
    SchedulePattern,
    Student,
    StudentTermRecord,
    Term,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def _seeded(db):
    """
    Function-scoped on purpose. A module-scoped version would have to commit,
    and the committed rows would outlive the module -- the seed creates a
    current term, and `only_one_current_term` is a unique index, so the next
    module to build its own term would collide with it.
    """
    call_command("seed", students=8, courses=8, educators=3, verbosity=0)


def test_the_seed_command_runs(_seeded):
    assert Student.objects.count() == 8
    assert Educator.objects.count() == 3
    assert Course.objects.count() == 8
    assert Department.objects.exists()


def test_the_seed_produces_exactly_one_current_term(_seeded):
    assert Term.objects.filter(is_current=True).count() == 1
    assert Term.objects.count() == 3


def test_seeded_accounts_can_be_logged_into(_seeded, client):
    student = Student.objects.order_by("student_id").first()

    response = client.post(
        "/auth/login/",
        {"username": student.student_id, "password": "loadtest-pw"},
        content_type="application/json",
    )

    assert response.status_code == 200
    assert response.json()["role"] == "student"
    # The fixture exists to be logged into by the load test; a forced password
    # change would block every request it makes.
    assert response.json()["mustChangePassword"] is False


def test_seeded_seat_counters_match_the_enrollments_they_count(_seeded):
    """
    `seats_taken` is backfilled from the rows it summarises. If the backfill
    drifts, every later capacity measurement starts from a lie.
    """
    drifted = [
        (p.id, p.seats_taken, p.n)
        for p in SchedulePattern.objects.annotate(n=Count("enrollments"))
        if p.seats_taken != p.n
    ]
    assert drifted == []


def test_no_seeded_section_is_oversold(_seeded):
    assert not SchedulePattern.objects.filter(seats_taken__gt=F("capacity")).exists()


def test_the_contended_section_starts_empty(_seeded):
    """The load test measures a race from zero; a pre-filled section hides it."""
    contended = SchedulePattern.objects.get(
        registration__course__course_code="GP1010", pattern_type="LEC"
    )
    assert contended.seats_taken == 0
    assert contended.capacity == 50


def test_seeded_students_have_history_and_an_in_progress_term(_seeded):
    student = Student.objects.order_by("student_id").first()
    current = Term.current()

    assert StudentTermRecord.objects.filter(student=student).count() == 3
    assert Enrollment.objects.filter(
        student=student, registration__term=current, letter_grade__isnull=True
    ).exists(), "the current term should be in progress, not graded"
    assert Enrollment.objects.filter(
        student=student, letter_grade__isnull=False
    ).exists(), "past terms should be graded"
