"""Shared fixtures."""

import json

import pytest
from django.core.cache import cache
from rest_framework_simplejwt.tokens import AccessToken

from .factories import (
    AdminUserFactory,
    CourseFactory,
    DepartmentFactory,
    EducatorFactory,
    EducatorUserFactory,
    RegistrationFactory,
    SchedulePatternFactory,
    StudentFactory,
    StudentUserFactory,
    TermFactory,
    TimeSlotFactory,
)


@pytest.fixture(autouse=True)
def clear_throttle_history():
    """
    Throttle counters live in the cache and are keyed per user or per username,
    not per test. Without this a test that makes several requests inherits the
    tally of whatever ran before it, and the suite starts failing based on
    execution order.
    """
    cache.clear()
    yield
    cache.clear()


class ApiClient:
    """A Django test client that speaks JSON and carries a bearer token."""

    def __init__(self, client, user=None):
        self.client = client
        self.headers = {}
        if user is not None:
            self.headers["HTTP_AUTHORIZATION"] = f"Bearer {AccessToken.for_user(user)}"

    def get(self, url):
        return self.client.get(url, **self.headers)

    def post(self, url, body=None):
        return self._write(self.client.post, url, body)

    def put(self, url, body=None):
        return self._write(self.client.put, url, body)

    def patch(self, url, body=None):
        return self._write(self.client.patch, url, body)

    def delete(self, url):
        return self.client.delete(url, **self.headers)

    def _write(self, method, url, body):
        return method(
            url,
            json.dumps(body if body is not None else {}),
            content_type="application/json",
            **self.headers,
        )


@pytest.fixture
def api(client):
    """`api(user)` -> an authenticated client. `api()` -> anonymous."""

    def _api(user=None):
        return ApiClient(client, user)

    return _api


@pytest.fixture
def department(db):
    return DepartmentFactory(code="CS", name="Computer Science")


@pytest.fixture
def term(db):
    return TermFactory(is_current=True, registration_open=True)


@pytest.fixture
def past_term(db):
    return TermFactory(year_start=2023, season="fall")


@pytest.fixture
def student(department):
    return StudentFactory(department=department, level=2)


@pytest.fixture
def student_user(student):
    return StudentUserFactory(student=student)


@pytest.fixture
def educator(department):
    return EducatorFactory(department=department)


@pytest.fixture
def educator_user(educator):
    return EducatorUserFactory(educator=educator)


@pytest.fixture
def admin_user(db):
    return AdminUserFactory()


@pytest.fixture
def make_offering(department):
    """
    Build a complete, bookable offering in one call.

    Returns (registration, [patterns]). Slots are laid out so an offering never
    clashes with itself -- each pattern gets its own pair of periods -- because
    a fixture that violates the server's own conflict rule cannot be registered
    against, which is exactly the bug that broke the first load test.
    """

    def _make(
        term,
        code=None,
        credits=3,
        level=1,
        capacity=30,
        types=("LEC",),
        day=0,
        first_period=1,
        educator=None,
        prerequisites=(),
        departments=None,
        is_active=True,
    ):
        course = CourseFactory(
            **({"course_code": code} if code else {}),
            credits=credits,
            level=level,
            departments=departments if departments is not None else [department],
            prerequisites=prerequisites,
        )
        registration = RegistrationFactory(
            course=course, term=term, is_active=is_active
        )
        patterns = []
        for index, kind in enumerate(types):
            pattern = SchedulePatternFactory(
                registration=registration,
                pattern_type=kind,
                pattern_name=f"{kind} {index + 1}",
                capacity=capacity,
            )
            start = first_period + index * 2
            TimeSlotFactory(
                pattern=pattern,
                educator=educator or EducatorFactory(department=department),
                day=day,
                start_period=start,
                end_period=start + 1,
            )
            patterns.append(pattern)
        return registration, patterns

    return _make


@pytest.fixture
def offering(term, make_offering):
    """One plain single-section offering in the current term."""
    return make_offering(term)


def select(patterns):
    """The request body shape for choosing one section of each type."""
    return [{"patternId": p.id} for p in patterns]


def register_body(registration, patterns):
    return [{"registrationId": registration.id, "schedulePatterns": select(patterns)}]


def service_items(registration, patterns):
    """The same thing, in the validated shape the service consumes."""
    return [
        {
            "registration_id": registration.id,
            "schedule_patterns": [{"pattern_id": p.id} for p in patterns],
        }
    ]
