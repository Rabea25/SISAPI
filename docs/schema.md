# Data model

## Before

```mermaid
erDiagram
    Department  ||--o{ Student       : "has"
    Department  ||--o{ Educator      : "has"
    Department  }o--o{ Course        : "may offer"
    Course      }o--o{ Course        : "prerequisite of"

    Student     ||--o{ AcademicYear  : "owns"
    AcademicYear||--o{ Semester      : "owns"
    Semester    }o--o{ Course        : "courses (unused)"

    Course      ||--o{ Registration  : "offered as"
    Registration||--o{ SchedulePattern : "split into"
    SchedulePattern ||--o{ TimeSlot  : "meets at"
    Educator    ||--o{ TimeSlot      : "teaches"

    Student     ||--o{ Enrollment    : "enrolls"
    Registration||--o{ Enrollment    : "receives"
    Semester    ||--o{ Enrollment    : "recorded in"
    Enrollment  }o--o{ SchedulePattern : "selected"

    GlobalSettings {
        char current_academic_year "free text, e.g. 2024-2025"
        char current_semester "free text, e.g. fall"
        bool registration_open
    }
    AcademicYear {
        int yearId PK
        int student_id FK "one row per student"
        char yearName "free text, string-matched"
    }
    Semester {
        int semesterId PK
        int academicYear_id FK "so also one per student"
        char semesterName
        decimal gpa
        decimal cgpa
        int registeredHours
        int earnedHours
    }
    Registration {
        int id PK
        int course_id FK
        int group_number
        int capacity
        bool is_active "no term link at all"
    }
    Enrollment {
        int id PK
        int student_id FK
        int registration_id FK
        int semester_id FK "term lives here, not on the offering"
        decimal numericGrade
        char letterGrade
    }
```

### What is wrong with it

**Terms are per-student rows.** `AcademicYear` has a `student` FK, and `Semester`
hangs off `AcademicYear`. So "Fall 2024-2025" is not *a* row — it is 2,000 rows,
one per student. The seed fixture makes this concrete: representing four years
for 2,000 students costs **4,000 `AcademicYear` + 6,000 `Semester` rows** that
between them describe about twelve real terms.

**Which term is "now" is decided by string comparison.** `GlobalSettings` stores
`current_academic_year` and `current_semester` as free text, and code finds a
student's current term by matching those strings against `yearName` /
`semesterName` (`views.py:743-746`). Nothing constrains the two sides to agree.
A typo silently returns an empty timetable.

**Course offerings have no term at all.** `Registration` lost its `semester` FK
in migration `0003`, so an offering is eternal — there is no way to ask "what was
offered in Spring 2024". `Enrollment` carries a `semester` FK instead, which
means the term lives on the *enrollment* rather than on the thing being enrolled
in. Two students can be in the same section in different semesters.

**Retaking a failed course is impossible.** `Enrollment` is
`unique_together (student, registration)`, and `registration` is not term-scoped.
Fail CS101 group 1 and you can never register for CS101 group 1 again — the
database forbids it. For a Student Information System this is a fatal omission.

**`Semester.courses` is dead.** An M2M that nothing reads or writes.

**Cascades delete real data.** `Student.department` is `CASCADE`: deleting a
department deletes its students. `TimeSlot.educator` is `CASCADE`: deleting an
educator erases those classes from every student's timetable.

---

## After (implemented)

```mermaid
erDiagram
    Department  ||--o{ Student           : "has"
    Department  ||--o{ Educator          : "has"
    Department  }o--o{ Course            : "may offer"
    Course      }o--o{ Course            : "prerequisite of"

    Term        ||--o{ Registration      : "scopes"
    Term        ||--o{ StudentTermRecord : "scopes"
    Student     ||--o{ StudentTermRecord : "has one per term"

    Course      ||--o{ Registration      : "offered as"
    Registration||--o{ SchedulePattern   : "split into"
    SchedulePattern ||--o{ TimeSlot      : "meets at"
    Educator    |o--o{ TimeSlot          : "teaches"

    Student     ||--o{ Enrollment        : "enrolls"
    Registration||--o{ Enrollment        : "receives"
    Enrollment  }o--o{ SchedulePattern   : "selected"
    Enrollment  ||--o{ GradeAuditLog     : "grade changes"

    Term {
        int id PK
        int year_start "2024 means 2024-2025"
        char season "fall, spring or summer"
        bool is_current "at most one true, enforced by DB"
        bool registration_open
        int max_credit_hours "registration ceiling"
    }
    StudentTermRecord {
        int id PK
        int student_id FK
        int term_id FK
        decimal gpa
        decimal cgpa
        int registered_hours
        int earned_hours
    }
    Registration {
        int id PK
        int course_id FK
        int term_id FK "NEW, offerings are term-scoped"
        int group_number
        bool is_active
    }
    SchedulePattern {
        int id PK
        int registration_id FK
        int capacity
        int seats_taken "NEW, CHECK seats_taken lte capacity"
    }
    Enrollment {
        int id PK
        int student_id FK
        int registration_id FK "term reached through here"
        int attempt_number "NEW, retakes"
        bool counts_toward_gpa "NEW, retake policy"
        decimal numeric_grade
        char letter_grade "choices, one grade scale"
    }
    GradeAuditLog {
        int id PK
        int enrollment_id FK
        int changed_by_id FK "auth user, SET_NULL"
        int old_coursework
        int new_coursework
        int old_exam
        int new_exam
        char old_letter
        char new_letter
        datetime changed_at
    }
```

### What changed, and why

| Before | After | Fixes |
|---|---|---|
| `AcademicYear` + `Semester`, per student | `Term`, one global row per (year, season) | 10,000 rows collapse to ~12 |
| `GlobalSettings` strings | `Term.is_current` flag | no more string matching |
| `Semester` held GPA *and* identified the term | `StudentTermRecord` holds GPA; `Term` identifies the term | one row, one job |
| `Registration` has no term | `Registration.term` FK, unique `(course, term, group_number)` | offerings become historical records |
| `Enrollment.semester` FK | term reached through `registration` | term lives on the offering, not the enrollment |
| unique `(student, registration)` | `registration` is term-scoped, plus `attempt_number` | **retakes become possible** |
| capacity counted by `COUNT(*)` at request time | `seats_taken` column + `CHECK` constraint | the database enforces capacity |
| `CASCADE` on department / educator | `PROTECT` / `SET_NULL` | deleting a department stops deleting students |
| no grade history | `GradeAuditLog` | who changed which mark, when |

The `Semester` → `Term` + `StudentTermRecord` split is the heart of it. The
current model conflates *"which term is this"* with *"how did this student do in
it"*, which is why `Semester.calculate_gpa(self, student)` takes a `student`
argument for a row that is already per-student — the confusion in the schema
leaking upward into the API.

---

## Notes on the implementation

**Capacity moved.** `Registration` no longer has a `capacity` column. Seats are
allocated on `SchedulePattern`, which is the level students actually choose, and
having a second capacity number one level up would have meant two sources of
truth for the same fact.

**The `is_current` singleton is enforced by the database**, not by a `save()`
override: a partial unique index over rows where `is_current` is true. A bulk
update cannot bypass it the way it could bypass model-level validation.

**`seats_taken` is denormalised, and that is the point.** It exists so a seat
can be claimed with one conditional statement:

```sql
UPDATE "betterAPI_schedulepattern"
   SET seats_taken = seats_taken + 1
 WHERE id = %s AND seats_taken < capacity
```

`CheckConstraint(seats_taken <= capacity)` backs it up. Application code can be
bypassed by the next bug; the constraint cannot.

**Unmarked is not zero.** `Enrollment.coursework` and `.exam` are nullable and
default to NULL. A letter grade and a percentage are only assigned once every
component is present, so a partially marked course carries a running `total`
but no grade, and contributes nothing to the GPA. With these defaulting to 0,
entering coursework alone scored the unsat exam as zero, stamped a failing
grade, and counted it -- a student's GPA collapsed mid-term and recovered at
the end.

**Field names are snake_case; the JSON stays camelCase.** `nameEn` became
`name_en`, `courseCode` became `course_code`, and so on. This had to wait until
serializers owned the response shape: the old views built their dictionaries
straight out of model attributes, so renaming a field would have renamed a key
in every client payload at the same time. Serializers publish a camelCase name
over a snake_case source, in both directions, so the two names are now
independent -- see `betterAPI/serializers/base.py`.

**What is still deliberately left alone.** Two educator endpoints contain N+1
queries. Fixing them inside a correctness change would have left the
performance work with nothing to measure; the current query counts are recorded
in `BENCHMARKS.md`.

**Migrations were squashed** from six to a single `0001_initial`. There is no
production data to preserve, so the migration history was noise describing how a
schema that no longer exists got to a state it is no longer in.
