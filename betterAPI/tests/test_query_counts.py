"""
Query counts, pinned.

An endpoint whose query count grows with the number of rows it returns has an
N+1, and no amount of caching or hardware fixes that -- it only moves the cost.
These tests measure each endpoint twice against different amounts of data and
assert the count did not move.

The ones that currently *do* move are marked `xfail(strict=True)`. That is
deliberate: when the performance pass fixes them the test starts passing, and a
strict xfail that passes is reported as a failure -- so the fix cannot land
without someone coming back here and deleting the marker.
"""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from .factories import (
    EducatorFactory,
    EnrollmentFactory,
    SchedulePatternFactory,
    StudentFactory,
    TimeSlotFactory,
)

pytestmark = pytest.mark.django_db


def count_queries(client, url):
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
# Known N+1s. Each of these fails today, on purpose.
# ---------------------------------------------------------------------------


@pytest.mark.xfail(strict=True, reason="defect #16: two queries per enrolled student")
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


@pytest.mark.xfail(strict=True, reason="defect #17: one COUNT per offering")
def test_the_course_list_does_not_scale_with_the_number_of_offerings(
    api, educator_user, educator, term, make_offering
):
    client = api(educator_user)
    make_offering(term, code="CS0001", educator=educator, day=0)
    before = count_queries(client, "/educator/current-courses/")

    for index in range(4):
        make_offering(term, code=f"CS001{index}", educator=educator, day=index + 1)

    assert count_queries(client, "/educator/current-courses/") == before


@pytest.mark.xfail(
    strict=True,
    reason="defect #23: one prerequisite lookup per offering -- .values_list() "
           "ignores the prefetch cache",
)
def test_availability_does_not_scale_with_the_number_of_offerings(
    api, student_user, term, make_offering
):
    client = api(student_user)
    make_offering(term, code="CS0001")
    before = count_queries(client, "/student/available-registrations/")

    for index in range(4):
        make_offering(term, code=f"CS001{index}")

    assert count_queries(client, "/student/available-registrations/") == before


@pytest.mark.xfail(strict=True, reason="defect #21: list endpoints are unpaginated")
def test_list_endpoints_are_paginated(api, admin_user, department):
    for _ in range(5):
        StudentFactory(department=department)

    body = api(admin_user).get("/students/").json()

    assert isinstance(body, dict) and "results" in body


def test_an_unpaginated_list_currently_returns_every_row(api, admin_user, department):
    """
    The behaviour the test above will replace. Pinned so the change is visible
    rather than silent.
    """
    for _ in range(5):
        StudentFactory(department=department)

    body = api(admin_user).get("/students/").json()

    assert isinstance(body, list)
    assert len(body) == 5
