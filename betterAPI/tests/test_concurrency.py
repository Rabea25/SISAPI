"""
The test that proves the seat allocation.

Everything else in this suite would pass just as happily against the original
check-then-write code, because that code was correct right up until two
requests overlapped. This is the one that isn't.

`transaction=True` matters: the default `django_db` fixture wraps each test in
a transaction and rolls it back, which means threads would never see each
other's writes and the race could not happen. These tests need real commits.
"""

import threading

import pytest
from django.db import connection, connections

from ..exceptions import RegistrationError
from ..models import Enrollment, SchedulePattern
from ..services.registration import apply_registrations
from .conftest import service_items
from .factories import (
    CourseFactory,
    DepartmentFactory,
    RegistrationFactory,
    SchedulePatternFactory,
    StudentFactory,
    TermFactory,
)

pytestmark = pytest.mark.django_db(transaction=True)


def race(workers, count):
    """
    Run `count` copies of `workers` at once, released together.

    A barrier rather than a plain thread pool: staggered arrivals hide
    check-then-write races, simultaneous ones expose them. Each thread closes
    its own database connection, since Django opens one per thread.
    """
    barrier = threading.Barrier(count)
    results = []
    lock = threading.Lock()

    def run(index):
        barrier.wait()
        try:
            outcome = ("ok", workers(index))
        except RegistrationError as exc:
            outcome = ("rejected", exc.code)
        except Exception as exc:  # pragma: no cover - surfaces real bugs
            outcome = ("error", f"{type(exc).__name__}: {exc}")
        finally:
            connections.close_all()
        with lock:
            results.append(outcome)

    threads = [threading.Thread(target=run, args=(i,)) for i in range(count)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    return results


@pytest.fixture
def contended(db):
    """One section, `capacity` seats, and a crowd of eligible students."""

    def _build(capacity, students):
        department = DepartmentFactory(code="CS", name="Computer Science")
        term = TermFactory(is_current=True, registration_open=True)
        course = CourseFactory(course_code="CS0001", level=0, departments=[department])
        registration = RegistrationFactory(course=course, term=term)
        pattern = SchedulePatternFactory(registration=registration, capacity=capacity)
        cohort = [
            StudentFactory(department=department, level=1) for _ in range(students)
        ]
        return term, registration, pattern, cohort

    return _build


@pytest.mark.parametrize("capacity,students", [(1, 10), (3, 8), (5, 25)])
def test_a_section_never_oversells(contended, capacity, students):
    term, registration, pattern, cohort = contended(capacity, students)
    items = service_items(registration, [pattern])

    results = race(
        lambda i: apply_registrations(cohort[i], term, items), len(cohort)
    )

    succeeded = [r for r in results if r[0] == "ok"]
    rejected = [r for r in results if r[0] == "rejected"]
    errored = [r for r in results if r[0] == "error"]

    assert errored == [], f"unexpected failures: {errored}"
    assert len(succeeded) == capacity, "exactly `capacity` students should get in"
    assert all(code == "full" for _, code in rejected)

    enrolled = Enrollment.objects.filter(selected_patterns=pattern).count()
    pattern.refresh_from_db()

    assert enrolled == capacity, "no more students enrolled than there were seats"
    assert pattern.seats_taken == capacity
    # The counter and the enrollment rows are two independent records of the
    # same fact. If they disagree, the counter is lying and the capacity check
    # it guards is worthless.
    assert pattern.seats_taken == enrolled, "seats_taken drifted from reality"


def test_the_last_seat_goes_to_exactly_one_of_them(contended):
    term, registration, pattern, cohort = contended(capacity=1, students=20)
    items = service_items(registration, [pattern])

    results = race(lambda i: apply_registrations(cohort[i], term, items), len(cohort))

    assert sum(1 for r in results if r[0] == "ok") == 1
    assert Enrollment.objects.filter(registration=registration).count() == 1


def test_concurrent_drops_cannot_drive_the_counter_below_zero(contended):
    term, registration, pattern, cohort = contended(capacity=10, students=6)
    items = service_items(registration, [pattern])
    for student in cohort:
        apply_registrations(student, term, items)
    assert SchedulePattern.objects.get(pk=pattern.pk).seats_taken == 6

    drop = [{"registration_id": registration.id, "schedule_patterns": []}]
    # Each student drops twice, at the same time as everyone else.
    race(lambda i: apply_registrations(cohort[i % 6], term, drop), 12)

    pattern.refresh_from_db()
    assert pattern.seats_taken == 0
    assert Enrollment.objects.filter(registration=registration).count() == 0


def test_the_database_refuses_an_oversold_counter(contended):
    """
    The last line of defence. Application code can be bypassed by the next bug;
    a CHECK constraint cannot.
    """
    from django.db import IntegrityError, transaction

    _, _, pattern, _ = contended(capacity=5, students=0)

    with pytest.raises(IntegrityError, match="seats_taken_within_capacity"):
        with transaction.atomic():
            SchedulePattern.objects.filter(pk=pattern.pk).update(seats_taken=6)
