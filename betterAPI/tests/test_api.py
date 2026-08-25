"""
The HTTP contract: the JSON envelope, the error envelope, and the account
lifecycle.
"""

import pytest
from django.contrib.auth import get_user_model

from .conftest import register_body
from .factories import TEST_PASSWORD, EnrollmentFactory, StudentFactory

User = get_user_model()
pytestmark = pytest.mark.django_db


# ---------------------------------------------------------------------------
# camelCase in, camelCase out
# ---------------------------------------------------------------------------


def is_camel(key):
    return "_" not in key and not key[0].isupper()


def walk_keys(payload):
    if isinstance(payload, dict):
        for key, value in payload.items():
            yield key
            yield from walk_keys(value)
    elif isinstance(payload, list):
        for item in payload:
            yield from walk_keys(item)


def test_student_endpoints_publish_camelcase(api, student_user, term, make_offering, student):
    registration, patterns = make_offering(term)
    EnrollmentFactory(
        student=student, registration=registration, selected_patterns=patterns,
        letter_grade="B", coursework=30, exam=30, total=60,
    )
    client = api(student_user)

    for url in [
        "/student/info/",
        "/student/grades/",
        "/student/current-semester/",
        "/student/timetable/",
    ]:
        payload = client.get(url).json()
        offenders = [k for k in walk_keys(payload) if not is_camel(k)]
        assert offenders == [], f"{url} leaked snake_case: {offenders}"


def test_availability_keys_are_camelcase_except_the_level_map(
    api, student_user, term, make_offering
):
    make_offering(term)
    payload = api(student_user).get("/student/available-registrations/").json()

    # The keys of registrationsByLevel are course levels -- data, not field
    # names -- so they are left exactly as they are.
    levels = payload.pop("registrationsByLevel")
    assert all(key.isdigit() for key in levels)
    assert [k for k in walk_keys(payload) if not is_camel(k)] == []
    assert [k for k in walk_keys(levels) if not is_camel(k)] == []


def test_admin_crud_accepts_and_returns_camelcase(api, admin_user, department):
    client = api(admin_user)

    created = client.post(
        "/students/",
        {
            "studentId": "90001", "nameEn": "Test Person", "nameAr": "اختبار",
            "nationalId": "39999999999991", "department": department.code,
            "level": 1, "dateOfBirth": "2004-05-05", "address": "1 Test Street",
        },
    )
    assert created.status_code == 201
    assert created.json()["nameEn"] == "Test Person"
    assert [k for k in walk_keys(created.json()) if not is_camel(k)] == []

    patched = client.patch("/student/90001/", {"earnedHours": 12})
    assert patched.status_code == 200
    assert patched.json()["earnedHours"] == 12


def test_national_id_is_not_in_the_student_profile(api, student_user, term):
    """
    Government identity data that no screen needs, handed to the client on
    every profile load.
    """
    payload = api(student_user).get("/student/info/").json()
    assert "nationalId" not in payload


# ---------------------------------------------------------------------------
# One error envelope
# ---------------------------------------------------------------------------


def assert_envelope(response, status, code):
    assert response.status_code == status, response.content[:300]
    body = response.json()
    assert set(body) == {"error"}, body
    assert set(body["error"]) <= {"code", "message", "details"}
    assert body["error"]["code"] == code
    assert isinstance(body["error"]["message"], str) and body["error"]["message"]
    return body["error"]


def test_unauthenticated_error_shape(api, term):
    assert_envelope(api().get("/student/info/"), 401, "not_authenticated")


def test_forbidden_error_shape(api, student_user, term):
    error = assert_envelope(api(student_user).get("/educator/info/"), 403, "permission_denied")
    assert error["message"] == "This endpoint is for educators."


def test_not_found_error_shape(api, educator_user, term):
    assert_envelope(
        api(educator_user).get("/educator/course/999999/"), 404, "offering_not_found"
    )


def test_validation_error_carries_per_field_details(api, admin_user, department):
    response = api(admin_user).post(
        "/students/",
        {"studentId": "90002", "nameEn": "", "nameAr": "",
         "nationalId": "39999999999992", "department": department.code,
         "dateOfBirth": "2004-01-01", "address": "x"},
    )
    error = assert_envelope(response, 400, "validation_error")
    assert set(error["details"]) == {"nameEn", "nameAr"}


def test_domain_errors_carry_their_own_code(api, student_user, term, make_offering):
    registration, patterns = make_offering(term)
    term.registration_open = False
    term.save()

    error = assert_envelope(
        api(student_user).post("/student/register/", register_body(registration, patterns)),
        400, "closed",
    )
    assert "closed" in error["message"].lower()


def test_missing_current_term_is_one_answer_everywhere(api, student_user, db):
    """
    This used to surface four different ways across the API: a 200 with a null
    body, a 409 with {"error": ...}, a 409 with {"detail": ...}, and a 500 from
    reading an attribute off None.
    """
    for url in ["/student/current-semester/", "/student/available-registrations/",
                "/student/timetable/"]:
        assert_envelope(api(student_user).get(url), 409, "no_current_term")


def test_an_internal_error_does_not_leak_its_message(api, student_user, term, monkeypatch):
    """
    `except Exception as e: return Response({"error": str(e)})` shipped internal
    text -- database errors quote SQL and column names -- to whoever called the
    endpoint. Unhandled exceptions are bugs and must say nothing.
    """
    from ..services import transcript as transcript_service

    def explode(*args, **kwargs):
        raise RuntimeError("SELECT secret FROM internals -- do not show this")

    monkeypatch.setattr(transcript_service, "build_transcript", explode)

    with pytest.raises(RuntimeError):
        # Django re-raises in tests rather than rendering a 500 page; the point
        # is that the DRF handler declined to turn it into a response body.
        api(student_user).get("/student/grades/")


# ---------------------------------------------------------------------------
# Accounts
# ---------------------------------------------------------------------------


def test_login_returns_identity_alongside_the_tokens(client, student_user, student):
    response = client.post(
        "/auth/login/",
        {"username": student_user.username, "password": TEST_PASSWORD},
        content_type="application/json",
    )

    body = response.json()
    assert response.status_code == 200
    assert body["role"] == "student"
    assert body["id"] == student.student_id
    assert body["name"] == student.name_en
    assert body["mustChangePassword"] is False


def test_a_new_account_gets_a_random_password_not_the_national_id(
    api, admin_user, student
):
    response = api(admin_user).post("/user/create/", {"id": student.student_id, "type": "student"})

    assert response.status_code == 201
    initial = response.json()["initialPassword"]
    assert initial != student.national_id
    assert len(initial) >= 16
    assert response.json()["mustChangePassword"] is True

    user = User.objects.get(username=student.student_id)
    assert user.check_password(initial)
    assert user.role == User.Role.STUDENT
    assert user.student_id == student.student_id


def test_everything_is_refused_until_the_initial_password_is_replaced(
    api, client, admin_user, student, term
):
    initial = api(admin_user).post(
        "/user/create/", {"id": student.student_id, "type": "student"}
    ).json()["initialPassword"]
    user = User.objects.get(username=student.student_id)

    assert api(user).get("/student/info/").status_code == 403

    changed = api(user).post(
        "/auth/change-password/",
        {"currentPassword": initial, "newPassword": "corr3ct-h0rse-batt"},
    )
    assert changed.status_code == 200

    user.refresh_from_db()
    assert user.must_change_password is False
    assert api(user).get("/student/info/").status_code == 200


def test_a_password_change_rejects_a_wrong_current_password(api, student_user):
    error = assert_envelope(
        api(student_user).post(
            "/auth/change-password/",
            {"currentPassword": "not-it", "newPassword": "corr3ct-h0rse-batt"},
        ),
        400, "validation_error",
    )
    assert "currentPassword" in error["details"]


def test_a_password_change_runs_djangos_validators(api, student_user):
    error = assert_envelope(
        api(student_user).post(
            "/auth/change-password/",
            {"currentPassword": TEST_PASSWORD, "newPassword": "abc"},
        ),
        400, "validation_error",
    )
    assert "newPassword" in error["details"]


def test_logout_revokes_the_refresh_token(client, student_user):
    tokens = client.post(
        "/auth/login/",
        {"username": student_user.username, "password": TEST_PASSWORD},
        content_type="application/json",
    ).json()

    logout = client.post(
        "/auth/logout/", {"refresh": tokens["refresh"]},
        content_type="application/json",
        HTTP_AUTHORIZATION=f"Bearer {tokens['access']}",
    )
    assert logout.status_code == 200

    reuse = client.post(
        "/auth/refresh/", {"refresh": tokens["refresh"]}, content_type="application/json"
    )
    assert reuse.status_code == 401


def test_current_user_reports_the_role_and_profile(api, student_user, student):
    body = api(student_user).get("/auth/me/").json()
    assert body == {
        "id": student.student_id,
        "username": student_user.username,
        "name": student.name_en,
        "role": "student",
        "isStaff": False,
        "mustChangePassword": False,
    }
