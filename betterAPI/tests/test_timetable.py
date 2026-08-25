"""
Timetables, both sides.

The student version used to work out "which enrollments are current" by
matching two free-text strings -- a year name and a season label -- against
per-student AcademicYear and Semester rows. It is a foreign key comparison now.
"""

import pytest

from ..services import timetable as timetable_service
from .factories import EnrollmentFactory

pytestmark = pytest.mark.django_db


def test_a_student_timetable_covers_every_selected_section(
    student, term, make_offering, educator
):
    registration, patterns = make_offering(
        term, types=("LEC", "LAB"), day=1, first_period=1, educator=educator
    )
    EnrollmentFactory(
        student=student, registration=registration, selected_patterns=patterns
    )

    entries = timetable_service.student_timetable(student, term)

    assert len(entries) == 2
    assert {e.pattern_type for e in entries} == {"LEC", "LAB"}
    assert all(e.educator == educator.name_en for e in entries)
    assert all(e.day_name == "Sunday" for e in entries)


def test_a_student_timetable_is_ordered_by_day_then_period(
    student, term, make_offering
):
    late, late_patterns = make_offering(term, code="CS0001", day=3, first_period=5)
    early, early_patterns = make_offering(term, code="CS0002", day=0, first_period=1)
    EnrollmentFactory(student=student, registration=late, selected_patterns=late_patterns)
    EnrollmentFactory(student=student, registration=early, selected_patterns=early_patterns)

    entries = timetable_service.student_timetable(student, term)

    assert [(e.day, e.start) for e in entries] == sorted((e.day, e.start) for e in entries)
    assert entries[0].course_code == "CS0002"


def test_a_student_timetable_excludes_other_terms(
    student, term, past_term, make_offering
):
    old, old_patterns = make_offering(past_term, code="CS0001")
    EnrollmentFactory(student=student, registration=old, selected_patterns=old_patterns)

    assert timetable_service.student_timetable(student, term) == []


def test_an_educator_timetable_lists_what_they_teach(term, educator, make_offering):
    mine, _ = make_offering(term, code="CS0001", educator=educator, day=2)
    make_offering(term, code="CS0002", day=3)  # somebody else's

    entries = timetable_service.educator_timetable(educator, term)

    assert [e.course_code for e in entries] == ["CS0001"]
    assert entries[0].group_number == mine.group_number


def test_an_educator_timetable_excludes_other_terms(term, past_term, educator, make_offering):
    make_offering(past_term, educator=educator)
    assert timetable_service.educator_timetable(educator, term) == []


def test_the_educator_timetable_endpoint_renders(api, educator_user, educator, term, make_offering):
    make_offering(term, code="CS0001", educator=educator, day=4, first_period=3)

    body = api(educator_user).get("/educator/timetable/").json()

    assert body["educatorId"] == educator.educator_id
    assert body["semester"] == "Fall"
    assert [entry["courseCode"] for entry in body["timetable"]] == ["CS0001"]
    assert body["timetable"][0]["dayName"] == "Wednesday"


def test_the_student_timetable_endpoint_renders(api, student_user, student, term, make_offering):
    registration, patterns = make_offering(term, code="CS0001", day=0)
    EnrollmentFactory(student=student, registration=registration, selected_patterns=patterns)

    body = api(student_user).get("/student/timetable/").json()

    assert body["studentId"] == student.student_id
    assert body["academicYear"] == term.year_name
    assert len(body["timetable"]) == 1
