"""
Query counts, pinned.

An endpoint whose query count grows with the number of rows it returns has an
N+1, and no amount of caching or hardware fixes that -- it only moves the cost.
These tests measure each endpoint twice against different amounts of data and
assert the count did not move.

Anything still marked `xfail(strict=True)` has not been fixed yet. The marker
is not a way of ignoring a failure: a strict xfail that *passes* is reported as
a failure, so a fix cannot land without someone coming back here and deleting
the marker, and the N+1 cannot come back later without turning the suite red.
Three of these started life as strict xfails and are now plain assertions.
"""

import pytest
from django.core.cache import cache
from django.db import connection
from django.test.utils import CaptureQueriesContext

from ..pagination import DefaultPagination
from .factories import (
    EducatorFactory,
    EnrollmentFactory,
    SchedulePatternFactory,
    StudentFactory,
    TimeSlotFactory,
)

pytestmark = pytest.mark.django_db


def count_queries(client, url):
    """
    Queries for one cold request.

    The cache is cleared first so both measurements in a test start from the
    same place. Without it these tests measure the cache instead of the thing
    they are about: the second call is a query cheaper simply because
    `Term.current()` is warm, and a genuine N+1 could hide behind that
    difference. Warm-cache behaviour has its own tests, in test_caching.py.
    """
    cache.clear()
    with CaptureQueriesContext(connection) as ctx:
        response = client.get(url)
    assert response.status_code == 200, response.content[:200]
    return len(ctx.captured_queries)


def enrol(student, registration, patterns, **kwargs):
    return EnrollmentFactory(
        student=student, registration=registration,
        selected_patterns=patterns, **kwargs,
    )


# ---------------------------------------------------------------------------
# Student endpoints: already flat, and must stay that way
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "/student/info/",
        "/student/grades/",
        "/student/current-semester/",
        "/student/timetable/",
    ],
)
def test_student_endpoints_do_not_scale_with_the_number_of_courses(
    api, student_user, student, term, make_offering, url
):
    client = api(student_user)
    registration, patterns = make_offering(term, code="CS0001", day=0)
    enrol(student, registration, patterns)
    before = count_queries(client, url)

    for index in range(4):
        more, more_patterns = make_offering(term, code=f"CS001{index}", day=index + 1)
        enrol(student, more, more_patterns)

    assert count_queries(client, url) == before


# ---------------------------------------------------------------------------
# Endpoints that used to have an N+1
# ---------------------------------------------------------------------------


def test_the_roster_does_not_scale_with_the_number_of_students(
    api, educator_user, educator, term, make_offering
):
    client = api(educator_user)
    registration, patterns = make_offering(term, educator=educator)
    url = f"/educator/course/{registration.id}/"

    enrol(StudentFactory(), registration, patterns)
    before = count_queries(client, url)

    for _ in range(5):
        enrol(StudentFactory(), registration, patterns)

    assert count_queries(client, url) == before


def test_the_course_list_does_not_scale_with_the_number_of_offerings(
    api, educator_user, educator, term, make_offering
):
    client = api(educator_user)
    make_offering(term, code="CS0001", educator=educator, day=0)
    before = count_queries(client, "/educator/current-courses/")

    for index in range(4):
        make_offering(term, code=f"CS001{index}", educator=educator, day=index + 1)

    assert count_queries(client, "/educator/current-courses/") == before


def test_availability_does_not_scale_with_the_number_of_offerings(
    api, student_user, term, make_offering
):
    client = api(student_user)
    make_offering(term, code="CS0001")
    before = count_queries(client, "/student/available-registrations/")

    for index in range(4):
        make_offering(term, code=f"CS001{index}")

    assert count_queries(client, "/student/available-registrations/") == before


def test_list_endpoints_are_paginated(api, admin_user, department):
    for _ in range(5):
        StudentFactory(department=department)

    body = api(admin_user).get("/students/").json()

    assert set(body) == {"count", "next", "previous", "results"}
    assert body["count"] == 5


def test_a_page_is_capped_however_much_the_client_asks_for(api, admin_user, department):
    """
    Without a ceiling, `?pageSize=` is the old unpaginated behaviour with extra
    steps: anyone can ask for the whole table again and pin a worker doing it.
    """
    for _ in range(5):
        StudentFactory(department=department)

    body = api(admin_user).get("/students/?pageSize=100000").json()

    assert len(body["results"]) == 5  # fewer rows than the cap, so all of them
    assert DefaultPagination.max_page_size == 200


def test_pages_do_not_repeat_or_skip_rows(api, admin_user, department):
    """
    Pagination over an unordered queryset is undefined -- the database may
    return rows in any order, so a row can appear on two pages or on none.
    Walking every page must produce each row exactly once.
    """
    for _ in range(12):
        StudentFactory(department=department)
    client = api(admin_user)

    seen = []
    url = "/students/?pageSize=5"
    while url:
        body = client.get(url).json()
        seen.extend(row["studentId"] for row in body["results"])
        url = body["next"]
        if url:
            url = url[url.index("/students/"):]

    assert len(seen) == 12
    assert len(set(seen)) == 12, "a row appeared on more than one page"
