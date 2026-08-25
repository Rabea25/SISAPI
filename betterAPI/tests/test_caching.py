"""
Caching, and the part that actually matters: invalidation.

A cache that never goes stale is easy. These tests are about the boundary --
what is cached, what deliberately is not, and every edit that has to retire a
cached catalogue.
"""

import pytest
from django.core.cache import cache
from django.db import connection
from django.test.utils import CaptureQueriesContext

from ..caching import CATALOGUE_VERSION_KEY, CURRENT_TERM_KEY, catalogue_version
from ..models import SchedulePattern, Term
from ..services.registration import (
    apply_registrations,
    available_offerings,
    course_catalogue,
)
from .conftest import service_items
from .factories import DepartmentFactory, StudentFactory, TermFactory

pytestmark = pytest.mark.django_db


def queries_for(fn):
    with CaptureQueriesContext(connection) as ctx:
        fn()
    return len(ctx.captured_queries)


def options(report):
    return {
        option.course_code: option
        for options in report.registrations_by_level.values()
        for option in options
    }


# ---------------------------------------------------------------------------
# The current term
# ---------------------------------------------------------------------------


def test_the_current_term_is_cached(term):
    cache.clear()
    assert queries_for(Term.current) == 1
    assert queries_for(Term.current) == 0
    assert Term.current() == term


def test_the_absence_of_a_current_term_is_cached_too(db):
    """
    A real answer, not a miss. Leaving it uncached makes the expensive path the
    common one on a system that has not been set up yet.
    """
    cache.clear()
    assert Term.current() is None
    assert queries_for(Term.current) == 0
    assert Term.current() is None


def test_making_a_term_current_invalidates_the_cache(db):
    old = TermFactory(year_start=2023, season="fall", is_current=True)
    assert Term.current() == old

    old.is_current = False
    old.save()
    new = TermFactory(year_start=2024, season="fall", is_current=True)

    assert Term.current() == new


def test_editing_a_term_invalidates_the_cache(term):
    assert Term.current().registration_open is True

    term.registration_open = False
    term.save()

    assert Term.current().registration_open is False


def test_deleting_the_current_term_invalidates_the_cache(db):
    doomed = TermFactory(is_current=True)
    assert Term.current() == doomed

    doomed.delete()

    assert Term.current() is None


# ---------------------------------------------------------------------------
# The catalogue
# ---------------------------------------------------------------------------


def test_the_catalogue_is_built_once_per_cohort(term, make_offering, department):
    """
    Identical for every student in a department, and it used to be rebuilt for
    each one.
    """
    make_offering(term, code="CS0001")
    first = StudentFactory(department=department, level=2)
    second = StudentFactory(department=department, level=2)
    cache.clear()

    cold = queries_for(lambda: available_offerings(first, term))
    warm = queries_for(lambda: available_offerings(second, term))

    assert warm < cold
    assert options(available_offerings(first, term)).keys() == options(
        available_offerings(second, term)
    ).keys()


def test_students_in_different_departments_get_different_catalogues(
    term, make_offering
):
    physics = DepartmentFactory(code="PHY", name="Physics")
    chemistry = DepartmentFactory(code="CHM", name="Chemistry")
    make_offering(term, code="PH0001", departments=[physics])
    make_offering(term, code="CH0001", departments=[chemistry])

    physicist = StudentFactory(department=physics, level=2)
    chemist = StudentFactory(department=chemistry, level=2)

    assert set(options(available_offerings(physicist, term))) == {"PH0001"}
    assert set(options(available_offerings(chemist, term))) == {"CH0001"}


# ---------------------------------------------------------------------------
# What must never be cached
# ---------------------------------------------------------------------------


def test_seat_counts_are_live(term, make_offering, department):
    """
    The one thing that must never come from cache. A stale seat count is a
    student told to take a section that filled up thirty seconds ago.
    """
    registration, patterns = make_offering(term, code="CS0001", capacity=10)
    watcher = StudentFactory(department=department, level=2)
    assert options(available_offerings(watcher, term))["CS0001"].seats_remaining == 10

    # Somebody else takes a seat. Nothing invalidates the catalogue here, on
    # purpose -- the catalogue has not changed, only the count, and the count
    # is read live on every request.
    buyer = StudentFactory(department=department, level=2)
    apply_registrations(buyer, term, service_items(registration, patterns))

    assert options(available_offerings(watcher, term))["CS0001"].seats_remaining == 9


def test_registering_does_not_churn_the_catalogue(term, make_offering, department):
    registration, patterns = make_offering(term, capacity=10)
    student = StudentFactory(department=department, level=2)
    available_offerings(student, term)
    before = catalogue_version()

    apply_registrations(student, term, service_items(registration, patterns))

    assert catalogue_version() == before, "a seat claim is not a catalogue change"


# ---------------------------------------------------------------------------
# Invalidation
# ---------------------------------------------------------------------------


def test_a_new_offering_appears_immediately(term, make_offering, student):
    make_offering(term, code="CS0001")
    assert set(options(available_offerings(student, term))) == {"CS0001"}

    make_offering(term, code="CS0002")

    assert set(options(available_offerings(student, term))) == {"CS0001", "CS0002"}


def test_withdrawing_an_offering_takes_it_off_the_list(term, make_offering, student):
    registration, _ = make_offering(term, code="CS0001")
    assert set(options(available_offerings(student, term))) == {"CS0001"}

    registration.is_active = False
    registration.save()

    assert options(available_offerings(student, term)) == {}


def test_a_capacity_change_is_picked_up(term, make_offering, student):
    registration, patterns = make_offering(term, capacity=10)
    code = list(options(available_offerings(student, term)))[0]
    assert options(available_offerings(student, term))[code].seats_remaining == 10

    SchedulePattern.objects.filter(pk=patterns[0].pk).update(capacity=40)
    # .update() does not fire post_save -- the signal cannot see it, which is
    # exactly why the write path uses the same call. Refetch and save to
    # represent an administrator editing the section.
    pattern = SchedulePattern.objects.get(pk=patterns[0].pk)
    pattern.save()

    assert options(available_offerings(student, term))[code].seats_remaining == 40


def test_adding_a_meeting_time_is_picked_up(term, make_offering, student):
    from .factories import TimeSlotFactory

    registration, patterns = make_offering(term, code="CS0001")
    assert len(options(available_offerings(student, term))["CS0001"].schedule_patterns[0].time_slots) == 1

    TimeSlotFactory(pattern=patterns[0], day=3, start_period=7, end_period=8)

    assert len(options(available_offerings(student, term))["CS0001"].schedule_patterns[0].time_slots) == 2


def test_changing_which_departments_can_take_a_course_is_picked_up(
    term, make_offering, student, department
):
    """
    `departments` is a many-to-many, so editing it fires m2m_changed rather
    than post_save. A cache listening only for post_save keeps serving the old
    membership.
    """
    other = DepartmentFactory(code="PHY", name="Physics")
    registration, _ = make_offering(term, code="CS0001", departments=[other])
    assert options(available_offerings(student, term)) == {}

    registration.course.departments.add(department)

    assert set(options(available_offerings(student, term))) == {"CS0001"}


def test_adding_a_prerequisite_is_picked_up(term, make_offering, student):
    """Also a many-to-many, and one that decides eligibility."""
    gate, _ = make_offering(term, code="CS0001")
    target, _ = make_offering(term, code="CS0002")
    assert set(options(available_offerings(student, term))) == {"CS0001", "CS0002"}

    target.course.prerequisites.add(gate.course)

    assert set(options(available_offerings(student, term))) == {"CS0001"}


def test_a_version_counter_that_has_expired_still_invalidates(term, make_offering, student):
    """
    Invalidation bumps an integer that is part of every key. If that integer
    has been evicted, resetting it has to land on a generation nobody holds
    entries under rather than reusing one that does.
    """
    make_offering(term, code="CS0001")
    available_offerings(student, term)

    cache.delete(CATALOGUE_VERSION_KEY)
    make_offering(term, code="CS0002")

    assert set(options(available_offerings(student, term))) == {"CS0001", "CS0002"}


def test_the_catalogue_never_holds_a_seat_count(term, make_offering, department):
    """A structural guarantee, not a behavioural one: the type has no such field."""
    make_offering(term, capacity=10)
    entries = course_catalogue(term, [department.code])

    assert entries
    for entry in entries:
        for pattern in entry.patterns:
            assert not hasattr(pattern, "seats_taken")
            assert not hasattr(pattern, "seats_remaining")


def test_a_cold_cache_and_a_warm_one_give_the_same_answer(term, make_offering, student):
    make_offering(term, code="CS0001", types=("LEC", "LAB"), capacity=7)
    make_offering(term, code="CS0002")

    cache.clear()
    cold = available_offerings(student, term)
    warm = available_offerings(student, term)

    assert cold == warm
