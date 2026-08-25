"""
Rate limiting.

The original settings had throttle classes on the views and no
`DEFAULT_THROTTLE_RATES`, which DRF resolves to `rate = None` -- and
`allow_request()` returns True immediately when the rate is None. Every
endpoint advertised a limit it did not have, and nothing said so.
"""

from contextlib import contextmanager

import pytest
from rest_framework.throttling import SimpleRateThrottle

from ..throttling import (
    AnonRateThrottle,
    LoginRateThrottle,
    RegistrationRateThrottle,
    UserRateThrottle,
)
from .factories import TEST_PASSWORD, StudentUserFactory

pytestmark = pytest.mark.django_db


@contextmanager
def rates(**overrides):
    """
    Swap in test rates.

    Not `override_settings(REST_FRAMEWORK=...)`, which looks like it should work
    and quietly does not. DRF binds `SimpleRateThrottle.THROTTLE_RATES =
    api_settings.DEFAULT_THROTTLE_RATES` at class-definition time, so the class
    holds a reference to the original dict. `api_settings` reloads on the
    setting_changed signal; the throttle class never looks at it again. A test
    written the obvious way passes while measuring the production rate.
    """
    original = SimpleRateThrottle.THROTTLE_RATES
    SimpleRateThrottle.THROTTLE_RATES = {**original, **overrides}
    try:
        yield
    finally:
        SimpleRateThrottle.THROTTLE_RATES = original


def test_rates_are_configured():
    """The regression that matters: a rate of None is a throttle that does nothing."""
    from django.conf import settings

    configured = settings.REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]
    assert set(configured) >= {"anon", "user", "login", "registration"}
    assert all(value for value in configured.values())
    # The thing that was actually broken: every throttle resolved rate=None,
    # and allow_request() returns True immediately when the rate is None.
    for throttle in (UserRateThrottle(), AnonRateThrottle(), LoginRateThrottle(),
                     RegistrationRateThrottle()):
        assert throttle.rate is not None
        assert throttle.num_requests > 0


def test_a_user_is_throttled_after_their_allowance(api, student_user, term):
    with rates(user="3/min"):
        client = api(student_user)
        codes = [client.get("/student/info/").status_code for _ in range(5)]

    assert codes == [200, 200, 200, 429, 429]


def test_a_throttled_response_uses_the_project_error_envelope(api, student_user, term):
    with rates(user="1/min"):
        client = api(student_user)
        client.get("/student/info/")
        response = client.get("/student/info/")

    assert response.status_code == 429
    body = response.json()
    assert set(body) == {"error"}
    assert body["error"]["code"] == "throttled"
    assert "Retry-After" in response.headers


def test_login_is_limited_per_account(client, db):
    """
    Bounds password guessing against one account. Keyed on the submitted
    username, so the limit follows the account being attacked rather than the
    address attacking it.
    """
    victim = StudentUserFactory()

    with rates(login="3/min"):
        codes = [
            client.post(
                "/auth/login/",
                {"username": victim.username, "password": "wrong"},
                content_type="application/json",
            ).status_code
            for _ in range(5)
        ]

    assert codes == [401, 401, 401, 429, 429]


def test_one_accounts_limit_does_not_lock_out_another(client, db):
    """
    An IP key would fail this: the load-test harness signs in 300 distinct
    students from one host, which by IP is indistinguishable from an attack.
    """
    attacked = StudentUserFactory()
    bystander = StudentUserFactory()

    with rates(login="2/min"):
        for _ in range(3):
            client.post(
                "/auth/login/",
                {"username": attacked.username, "password": "wrong"},
                content_type="application/json",
            )

        blocked = client.post(
            "/auth/login/",
            {"username": attacked.username, "password": TEST_PASSWORD},
            content_type="application/json",
        )
        allowed = client.post(
            "/auth/login/",
            {"username": bystander.username, "password": TEST_PASSWORD},
            content_type="application/json",
        )

    assert blocked.status_code == 429
    assert allowed.status_code == 200


def test_registration_has_its_own_allowance(api, student_user, term, make_offering):
    """
    A scope of its own, so a client retrying the most expensive write in the
    system in a loop cannot spend the budget the read endpoints need.
    """
    from .conftest import register_body

    registration, patterns = make_offering(term)
    body = register_body(registration, patterns)

    with rates(registration="2/min"):
        client = api(student_user)
        codes = [client.post("/student/register/", body).status_code for _ in range(4)]

    assert codes[:2] == [200, 200]
    assert codes[2:] == [429, 429]


def test_reads_are_unaffected_by_the_registration_limit(
    api, student_user, term, make_offering
):
    from .conftest import register_body

    registration, patterns = make_offering(term)

    with rates(registration="1/min", user="100/min"):
        client = api(student_user)
        client.post("/student/register/", register_body(registration, patterns))
        assert client.post("/student/register/", register_body(registration, patterns)).status_code == 429
        assert client.get("/student/info/").status_code == 200


def test_a_malformed_login_body_is_not_counted(client, db):
    """Nothing to key on and no account to protect -- the serializer rejects it."""
    with rates(login="1/min"):
        first = client.post("/auth/login/", {}, content_type="application/json")
        second = client.post("/auth/login/", {}, content_type="application/json")

    assert first.status_code == 400
    assert second.status_code == 400
