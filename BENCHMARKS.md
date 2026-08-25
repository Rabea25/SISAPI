# Benchmarks

Every number here is reproducible:

```bash
python manage.py seed --reset            # deterministic fixture (SEED=20250901)
python loadtest/queries.py               # per-endpoint SQL profile (no server)
python manage.py runserver --noreload    # in another shell
python loadtest/race.py --users 300      # concurrent registration
```

**Environment.** Python 3.14.7, Django 6.1, SQLite, `manage.py runserver`,
`DEBUG=True`. Fixture: 2,000 students · 150 courses · 60 educators ·
294 registrations · 775 patterns · 28,585 enrollments.

> Django 6.1, not the 5.2 this was originally written against — 5.2 does not
> support Python 3.14. Baseline and post-rewrite runs both use 6.1, so the
> comparison is not confounded by a framework upgrade.

---

## v0 — baseline (unmodified code, SQLite)

### Write path: concurrent registration

Students released simultaneously (`threading.Barrier`) at one lecture section.

| Users | Capacity | Enrolled | Oversold | p50 | p95 | p99 | Throughput | Failed |
|------:|---------:|---------:|---------:|----:|----:|----:|-----------:|-------:|
| 300 | 50 | 39 | 0 | 2058 ms | 4296 ms | 4548 ms | 61 req/s | 261 / 300 (87%) |
| 60 | 50 | 22 | 0 | 549 ms | 1467 ms | 2080 ms | 28 req/s | 38 / 60 (63%) |
| 12 | 3 | 3 | 0 | 181 ms | 239 ms | 249 ms | 46 req/s | 9 / 12 (75%) |
| 8 | 3 | 2 | 0 | 106 ms | 134 ms | 137 ms | 55 req/s | 6 / 8 (75%) |

Failure breakdown at 300 users: 181× `database is locked`, 80× connection reset.

**`Oversold: 0` is not a pass.** SQLite takes a global write lock, so it
serializes the concurrent writers that would otherwise collide — 87% of
students get an error instead. The system could not fill a 50-seat section
with 300 students trying; it seated 39.

The check-then-write race at `views.py:694-702` is still real and still
unfixed. SQLite is *masking* it by refusing the concurrency needed to trigger
it. v1 moves to Postgres, which permits that concurrency — the expectation
is that oversell appears there. That is the bug becoming visible, not a
regression.

> Corrects the earlier prediction that overselling would persist from the
> baseline. It cannot: on SQLite it never manifested in the first place.

### Read path: SQL per request

| Endpoint | Status | Queries | Time | Size |
|---|---|---:|---:|---:|
| `/student/info/` | 200 | 4 | 8 ms | 0.5 KB |
| `/student/grades/` | **500** | 11 | 41 ms | — |
| `/student/current-semester/` | 200 | 4 | 5 ms | 1.1 KB |
| `/student/available-registrations/` | 200 | **87** | 57 ms | 44.9 KB |
| `/student/timetable/` | 200 | 7 | 7 ms | 1.0 KB |
| `/educator/info/` | **500** | 2 | 21 ms | — |
| `/educator/current-courses/` | 200 | **19** | 26 ms | 2.2 KB |
| `/educator/course/{id}/` (123 students) | 200 | **128** | 80 ms | 12.4 KB |
| `/students/` | 200 | 2 | 79 ms | **727.9 KB** |
| `/enrollments/` | **500** | 12 | 3573 ms | — |

### Three endpoints are dead on arrival

| Endpoint | Exception | Defect |
|---|---|---|
| `/student/grades/` | `decimal.InvalidOperation` | #7 |
| `/enrollments/` | `decimal.InvalidOperation` | #7 |
| `/educator/info/` | `AttributeError: 'Department' has no attribute 'nameEn'` | #2 |

**Defect #7 is more severe than the plan recorded.** The plan assumed SQLite
would silently tolerate an out-of-range decimal and that only Postgres would
reject it. It does tolerate it *on write* — but Django's SQLite backend
quantizes `DecimalField` on *read*, and `numericGrade` (`max_digits=3,
decimal_places=2`, max value 9.99) holds a percentage of 0–100. So every read
of a graded enrollment raises. The transcript endpoint is broken today, for
every student who has ever been graded — no Postgres migration required.

### N+1 signatures confirmed

- **`available-registrations` — 77 identical prerequisite queries.** The
  queryset *does* `prefetch_related('course__prerequisites')` (`views.py:527`),
  but the loop then calls `course.prerequisites.values_list('courseCode',
  flat=True)` (`views.py:536`). `.values_list()` builds a new queryset and
  cannot use the prefetch cache, so the prefetch is silently wasted and each
  course re-queries. The `prefetch_related` looks correct and does nothing.
- **`educator/current-courses/` — 15 identical `COUNT(*)`**, one per
  registration (`views.py:832`). Defect #17.
- **`educator/course/{id}/` — three separate 40× repeated shapes** (128 queries
  for 40 rosterable students): the `.exists()` at `views.py:907`, the
  `.filter()` at `views.py:913`, and an unselected `department` lookup at
  `views.py:930`. Defect #16.
- **`/students/` — 727.9 KB in one unpaginated response.** Defect #21.

---

## v0.1 — configuration & secrets

No behavioural change intended, and none observed: every endpoint returned an
identical query count to the v0 baseline (4, 11, 4, 87, 7, 2, 19, 128, 2,
12). This is a pure configuration refactor.

Splitting settings did make one previously-impossible measurement possible —
isolating the cost of `DEBUG=True`, which the original code hardcoded:

| Config | p50 | p95 | p99 | Throughput | Enrolled | Failed |
|---|----:|----:|----:|-----------:|---------:|-------:|
| `DEBUG=True` (v0) | 2058 ms | 4296 ms | 4548 ms | 61.0 req/s | 39 / 50 | 87% |
| `DEBUG=False` (v0.1) | 2212 ms | 4034 ms | 4349 ms | 62.8 req/s | 50 / 50 | 80% |

**Turning off `DEBUG` bought essentially nothing** — p50 moved the wrong way,
throughput moved 3%, both inside run-to-run noise. Failure breakdown was
unchanged in character: 169× `database is locked`, 72× connection reset.

This is worth internalising before the performance work. `DEBUG=False` is the canonical
"first Django performance tip", and here it is irrelevant, because the
bottleneck is a lock the application never sees. Optimising without measuring
first would have burned the effort on the wrong layer. The same reasoning is
why caching and indexes are scheduled *after* the concurrency fix, not before.

---

## v1 — Postgres + Redis

**Environment change.** `postgres:16` and `redis:7` via `docker compose up -d`
(dependencies only — Django still runs natively under `manage.py runserver`,
`DEBUG=True`). Same fixture, same harness, same host.

### The race is now visible

| Users | Capacity | Enrolled | Oversold | p50 | p95 | p99 | Throughput | Failed |
|------:|---------:|---------:|---------:|----:|----:|----:|-----------:|-------:|
| 300 | 50 | 54 | **+4** | 1294 ms | 3390 ms | 3525 ms | 80.3 req/s | 122 / 300 (41%) |
| 60 | 50 | 51 | **+1** | 764 ms | 1444 ms | 2116 ms | 27.8 req/s | 0 |
| 12 | 3 | 10 | **+7** | 255 ms | 265 ms | 267 ms | 44.0 req/s | 0 |
| 8 | 3 | 8 | **+5** | 185 ms | 190 ms | 190 ms | 41.2 req/s | 0 |

Zero `database is locked` — that failure mode is gone entirely. The 122 errors
at 300 users are connection resets from `runserver`'s listen backlog, i.e. the
test harness saturating a development server, not a database limit.

**The last row is the one that matters.** Eight students, three seats, all
eight enrolled. Not a near-miss under extreme load — a 3-seat section handing
out 8 seats to 8 simultaneous requests. Every concurrent request won.

The API even narrates its own failure. Rejections that arrived *after* the
overshoot report the capacity they were checking against:

```
"Pattern 'Main Lecture' is full (54/50)"
"Pattern 'Main Lecture' is full (51/50)"
```

`views.py:694-702` counts enrollments, decides there is room, and then writes.
Between the count and the write, every other in-flight request does the same.
On SQLite the global write lock serialised those requests into a queue, so the
window never opened. Postgres uses MVCC and runs them genuinely in parallel, so
each transaction reads a snapshot taken before any of its rivals committed —
they all see the same free seats and they all take them.

Note what this means about the v0 `Oversold: 0`: it was never evidence of
correctness. SQLite was concealing the defect by refusing the concurrency that
triggers it, and paying for the concealment with an 87% error rate. **Migrating
to a better database made the observable behaviour worse.** That is the
expected result, and it is the reason the concurrency fix exists.

Fixed in v2 (atomic seat allocation). Target: `Oversold: 0` with a 0% error rate.

### Defect #7 fixed — `numericGrade`

`DecimalField(max_digits=3, decimal_places=2)` holding a percentage. Postgres
refused it outright on the very first seed:

```
django.db.utils.DataError: numeric field overflow
DETAIL: A field with precision 3, scale 2 must round to an absolute value less than 10^1.
```

Widened to `max_digits=5` (migration `0006`). `gpa`/`cgpa` were left at
`numeric(3,2)` — those really are capped at 4.00.

This resolved two of the three endpoints that were 500ing at baseline:

| Endpoint | v0 | v1 | |
|---|---|---|---|
| `/student/grades/` | **500** | 200 | fixed (#7) |
| `/enrollments/` | **500** | 200 | fixed (#7) |
| `/educator/info/` | **500** | **500** | defect #2, unrelated — fixed in the service-layer rewrite |

### Read path on Postgres

| Endpoint | Status | Queries | Time | Size |
|---|---|---:|---:|---:|
| `/student/info/` | 200 | 4 | 15 ms | 0.5 KB |
| `/student/grades/` | 200 | **41** | 41 ms | 3.4 KB |
| `/student/current-semester/` | 200 | 4 | 9 ms | 1.4 KB |
| `/student/available-registrations/` | 200 | **87** | 116 ms | 44.9 KB |
| `/student/timetable/` | 200 | 7 | 14 ms | 1.1 KB |
| `/educator/info/` | **500** | 2 | — | — |
| `/educator/current-courses/` | 200 | **19** | 88 ms | 2.2 KB |
| `/educator/course/{id}/` (123 students) | 200 | **128** | 196 ms | 12.4 KB |
| `/students/` | 200 | 2 | 87 ms | **727.9 KB** |
| `/enrollments/` | 200 | 3 | **8737 ms** | **10.2 MB** |

Query counts are unchanged from baseline — an N+1 is a code defect and does not
care which database answers it. Wall time is 2–3× higher than SQLite across the
board, which is the expected cost of real network round trips to a separate
process, and is exactly what makes the N+1s worth eliminating later:
87 round trips to localhost cost far more than 87 in-process function calls.

`/enrollments/` is now merely catastrophic rather than broken: 8.7 seconds to
serialise 10.2 MB, because no list endpoint paginates (defect #21).

### Redis

Connected and verified (`cache.set`/`get` round trip). Nothing reads from it
yet — cached payloads and the shared throttle backend come with the performance
work. It is wired now so that becomes a code change, not an infrastructure one.
Configured with `IGNORE_EXCEPTIONS`, so a dead Redis degrades to database reads
rather than taking the API down.

---

## v2 — schema rewrite + atomic seat allocation

Two changes, measured together. The schema is rebuilt around a global `Term`,
and seat allocation moves from a check-then-write sequence to a single
conditional `UPDATE` guarded by a database `CheckConstraint`.

### The race is dead

Same harness, same fixture size, same dev server as v1.

| Users | Capacity | Enrolled | Oversold | Counter drift | p50 | p95 | p99 | Throughput | Rejected as full |
|------:|---------:|---------:|---------:|--------------:|----:|----:|----:|-----------:|-----------------:|
| 300 | 50 | **50** | **0** | 0 | 2016 ms | 3379 ms | 3481 ms | 68.8 req/s | 117 |
| 60 | 50 | **50** | **0** | 0 | 866 ms | 1471 ms | 1484 ms | 39.7 req/s | 10 |
| 12 | 3 | **3** | **0** | 0 | 207 ms | 217 ms | 217 ms | 54.2 req/s | 9 |
| 8 | 3 | **3** | **0** | 0 | 164 ms | 167 ms | 167 ms | 46.2 req/s | 5 |

Latency is unchanged from v1 within noise (v1 at 300 users: p50 1294 ms, p95
3390 ms). That is the expected result and worth stating plainly: correctness
here cost nothing. A conditional `UPDATE` is not more expensive than the
`COUNT(*)` it replaced — it is cheaper, and it is one statement instead of two.

Compare the 8-user row against v1, where the same eight students took eight
seats from a three-seat section. Every seat is now accounted for, at every
concurrency level, and the section fills to exactly its capacity — no seats
lost to over-caution either.

`counter drift` is a second, independent check: `seats_taken` measured against
an actual `COUNT(*)` of enrollment rows. The denormalised counter is only
trustworthy if it agrees with the thing it summarises, and a drift of 0 across
every run says it does.

The rejection message changed too, which is the clearest single symptom:

| | |
|---|---|
| v1 | `Pattern 'Main Lecture' is full (54/50)` |
| v2 | `Section 'Main Lecture' is full (50/50)` |

v1 could report a section as 54/50 because it discovered the overshoot after
committing it. v2 cannot produce that message: the only way to take a seat is
an `UPDATE ... WHERE seats_taken < capacity`, which either applies or reports
zero rows affected.

### Why this works without a lock

```sql
UPDATE "betterAPI_schedulepattern"
   SET seats_taken = seats_taken + 1
 WHERE id = %s AND seats_taken < capacity
```

There is no window between deciding and doing, because deciding *is* doing.
Postgres evaluates the predicate and applies the increment as one atomic
operation and reports the row count: 1 means the seat is yours, 0 means it
filled up while you were asking. Concurrent callers serialise on that single
row for the duration of one increment — far cheaper than `SELECT FOR UPDATE`,
which would hold a lock across the whole request.

Failures degrade safely. One earlier 300-user run exhausted Postgres'
100-connection default (`FATAL: sorry, too many clients already`) and returned
12 HTTP 500s; **oversell was still 0 in that run**. The constraint lives in the
database, so a request that dies mid-flight cannot leave a seat oversold. That
ceiling is a `runserver` artifact — it opens one connection per request thread
— and it did not recur in the runs tabulated above, which failed only with
connection resets from the dev server's listen backlog (133 at 300 users). A
bounded gunicorn worker pool removes it; it is not a code defect.

### Retaking a failed course

Previously impossible: `Enrollment` was unique on `(student, registration)` and
`registration` had no term, so a failed course could never be taken again.

```
SE1000 in Fall 2023-2024: grade F  (attempt 1)
re-registered in Fall 2024-2025: action=created attempt=2
earlier attempt counts_toward_gpa=False  (REPLACE policy)
transcript still shows both: 2 rows
```

The retake policy is REPLACE: the newest attempt counts toward the GPA, earlier
ones stay on the transcript with `counts_toward_gpa` cleared, so the history is
visible without being counted twice.

### Business rules now enforced server-side

All of these previously either did not exist or were left to the client:

| Rule | Result |
|---|---|
| Idempotent re-submit | `created` then `no_change`; `seats_taken` 1 → 1 |
| Drop releases the seat | `seats_taken` 1 → 0 |
| Credit limit | rejected: `24 hours registered, maximum is 21` |
| Level eligibility | rejected: `IT3002 is a level 3 course; you are level 1` |
| Already-passed course | rejected: `SE1000 has already been passed` |
| Timetable clash | rejected: `GP1010 (P4-5) overlaps IS1084 (P5-6)` |
| Direct `seats_taken` overwrite | rejected by the DB: `violates check constraint "seats_taken_within_capacity"` |

The last row matters most. Every rule above is application code that a future
bug could bypass; the check constraint is the one that cannot be.

Idempotency is what makes a retry after a timeout safe. Under load a client
that never sees its response will resend — and at 300 concurrent users, 139 of
them got connection resets, so this is not hypothetical.

### Schema: rows describing terms

| | v1 | v2 |
|---|---:|---:|
| Rows identifying which terms exist | 10,000 | **3** |
| ...as | 4,000 `AcademicYear` + 6,000 `Semester` | 3 `Term` |
| Per-student term standing | (mixed into `Semester`) | 6,000 `StudentTermRecord` |
| Migrations | 6 | **1** |

`AcademicYear` and `Semester` both carried a `student` foreign key, so "Fall
2024-2025" existed 2,000 times over and the current term was located by
string-matching `GlobalSettings.current_academic_year` against
`AcademicYear.yearName`. Per-student standing (GPA, CGPA, hours) is genuinely
per-student and stays at one row per student per term; what collapsed is the
10,000 rows that were only ever restating which terms the university runs.

### Read path

| Endpoint | v1 | v2 | |
|---|---:|---:|---|
| `/student/info/` | 4 q | 5 q | |
| `/student/grades/` | 41 q | **4 q** | no longer walks per-student year→semester rows |
| `/student/current-semester/` | 4 q | 5 q | |
| `/student/available-registrations/` | 87 q | **32 q** | `.distinct()` + term scoping |
| `/student/timetable/` | 7 q | 7 q | FK comparison, not string matching |
| `/educator/info/` | **500** | **200** | defect #2 fixed |
| `/educator/current-courses/` | 19 q | 24 q | still one COUNT per offering |
| `/educator/course/{id}/` | 128 q | 109 q | still 2 queries per enrolled student |
| `/students/` | 2 q | 2 q | still unpaginated |
| `/enrollments/` | 3 q / 8.7 s | 3 q / 7.2 s | still unpaginated, 10 MB |

The transcript endpoint dropping from 41 queries to 4 is a side effect of the
schema, not an optimisation: there is no longer a per-student `AcademicYear` →
`Semester` → `Enrollment` hierarchy to walk.

**The remaining N+1s were left in deliberately.** `/educator/current-courses/`
still issues one COUNT per offering and `/educator/course/{id}/` still issues
two queries per enrolled student. Fixing them here would have folded a
performance win into a correctness change and left nothing to measure. They are
the subject of the performance pass, with these numbers as the starting point.

---

## v3 — authentication & authorization

No performance claim here; this phase closes an escalation path. Latency and
query counts are unchanged (300 users: p50 1966 ms, oversell 0, counter drift 0).

### The account is now linked to its profile

Every student and educator endpoint used to resolve the caller like this:

```python
Student.objects.get(studentId=request.user.username)
Educator.objects.get(educatorId=request.user.username)
```

That is a string that happens to match, not a foreign key, and nothing in the
database enforced it. `studentId` and `educatorId` are separate five-character
key spaces, so the same value can exist in both tables — and then the second
lookup succeeds for a student:

```
Student pk='77777' and Educator pk='77777' both exist.

  Student.objects.get(studentId='77777')   -> Mallory
  Educator.objects.get(educatorId='77777') -> Prof Collide   <-- resolved, wrong person
```

With `User` carrying a real one-to-one, the account points at exactly one
profile and the ambiguity has nowhere to live:

```
  user.role        = student
  user.student_id  = '77777'
  user.educator_id = None
```

Same account, attacking the endpoints of the educator sharing its id:

| Request | Before | Now |
|---|---|---|
| `GET /educator/info/` | 200 | **403** |
| `GET /educator/current-courses/` | 200 | **403** |
| `GET /educator/course/{id}/` | 200 | **403** |
| `PUT /educator/course/{id}/grades/` | 200 | **403** |

### Authorization matrix

Every endpoint below was previously reachable by any authenticated user.

| Caller → endpoint | Result |
|---|---|
| student → `/educator/info/`, `/educator/current-courses/`, `/educator/timetable/` | 403 |
| educator → `/student/info/`, `/student/grades/`, `/student/available-registrations/` | 403 |
| educator → own course roster | 200 |
| educator → another educator's roster | 403 |
| educator → another educator's grade entry | 403 |
| student → `/students/`, `/terms/`, `/enrollments/` (admin CRUD) | 403 |
| Teaching Assistant → coursework marks | 200 |
| Teaching Assistant → exam marks | 403 |

A role/profile mismatch is refused by the database, not just by the
application:

```
new row for relation "betterAPI_user" violates check constraint
"user_role_matches_profile"
```

### Credentials

The initial password was the national ID — a value printed on documents, stored
in plain text in this same database, and never rotated. Accounts are now created
with a random single-use password returned once to the administrator, and the
holder must replace it before the API will answer anything else:

```
pending change -> /student/info/            403
pending change -> /auth/change-password/    200
after change   -> /student/info/            200
```

`nationalId` is no longer returned by `/student/info/`.

### Tokens

`/auth/login/` now returns identity alongside the tokens, so a client no longer
has to call `/auth/me/` immediately afterwards just to find out who it is:

```json
{"access": "...", "refresh": "...", "role": "student",
 "id": "10000", "name": "Student 0000", "mustChangePassword": false}
```

Access tokens dropped from 60 to 15 minutes. An access token cannot be revoked
— it is valid until it expires regardless of what happens to the account — so
its lifetime is exactly the window a leaked one stays useful. Refresh tokens are
revocable and keep the longer life; `/auth/logout/` blacklists one:

```
logout                        200
reuse revoked refresh token   401
```

### A trap worth recording

The forced password change was first implemented as a permission listed in
`DEFAULT_PERMISSION_CLASSES`. It did nothing. DRF's `permission_classes` on a
view **replaces** the default list rather than adding to it, so the gate only
covered views that declared no permissions of their own — which was none of the
protected ones. Measured before the fix:

```
pending change -> /student/info/   200   <-- should have been 403
```

It now lives in the base class that `IsStudent`, `IsEducator` and `IsAdmin`
inherit from, so a view cannot skip it by declaring its own permissions.

---

## v4 — code restructure

No performance claim here either. This pass moves logic without changing what
the API does, so the interesting number is how little moved: query counts per
endpoint are identical to v2/v3, and the race behaves the same.

| Endpoint | v2/v3 | v4 | |
|---|---:|---:|---|
| `/student/info/` | 5 q | 5 q | |
| `/student/grades/` | 4 q | 4 q | |
| `/student/current-semester/` | 5 q | 5 q | |
| `/student/available-registrations/` | 32 q | 32 q | |
| `/student/timetable/` | 7 q | 7 q | |
| `/educator/info/` | 2 q | 2 q | |
| `/educator/current-courses/` | 15 q | 15 q | still one COUNT per offering |
| `/educator/course/{id}/` | 109 q | 109 q | still 2 queries per enrolled student |
| `/students/` | 2 q | 2 q | still unpaginated |
| `/enrollments/` | 3 q | 3 q | still unpaginated |

```
8 users / capacity 3     -> 3 enrolled, oversold 0, drift 0
300 users / capacity 50  -> 50 enrolled, oversold 0, drift 0, p50 2295 ms
```

An identical query count after a rewrite this size is the point: had a
`select_related` or a `prefetch_related` gone missing in the move, this table
would say so immediately.

### Where the code went

| | before | after |
|---|---:|---|
| `views.py` | 1,057 lines | `views/` — 539 across `admin` / `auth` / `student` / `educator` / `common` |
| `serializers.py` | 284 lines | `serializers/` — 830 across `base` / `crud` / `auth` / `student` / `educator` |
| business logic | inline in handlers | `services/` — 1,225 across `registration` / `grades` / `gpa` / `transcript` / `timetable` / `teaching` |
| error handling | `except Exception as e` per handler | `exceptions.py` — 165 lines, one handler |

The total grew, which is expected: the response shapes that used to be
dictionary literals inside `get()` are now declared types, and the same rules
that were written twice are written once. What matters is that a handler is now
three lines — fetch the caller, ask a service, hand the result to a serializer —
and that everything worth testing is reachable without an HTTP request. That is
what the test pass needs.

### snake_case model fields, camelCase JSON

`nameEn` became `name_en`, `courseCode` became `course_code`, `letterGrade`
became `letter_grade`, and so on across four models. This is the item that had
to wait: the old handlers built response dictionaries straight out of model
attributes, so renaming a field would have renamed a key in every client's
payload in the same commit.

Rather than write `nameEn = CharField(source='name_en')` a few hundred times, a
base class does it once:

```python
class CamelCaseFields:
    def get_fields(self):
        fields = super().get_fields()
        renamed = {}
        for name, field in fields.items():
            camel = to_camel_case(name)
            if camel != name:
                if field.source is None:
                    field.source = name
                ...
            renamed[camel] = field
        return renamed
```

It works in both directions, so request bodies are camelCase too. Every
endpoint's keys were compared against v3 field by field; they match, apart from
the deliberate changes listed below.

### Deliberate response changes

Not everything stayed put, and the differences are all corrections rather than
side effects of the move:

| Endpoint | Change |
|---|---|
| `/student/grades/`, `/student/current-semester/` | `numericGrade`, `coursework` and `exam` return `null` when unmarked instead of `0`. "Not marked yet" and "scored zero" are different facts and the response now distinguishes them. |
| `/student/grades/` | each course gains `hasGrade` / `isInProgress`, which the current-term endpoint already had |
| `/student/info/` | `passedCreditHours` now comes from the same function the GPA uses, so a superseded retake attempt is not counted twice |
| `/student/current-semester/` | gains `yearName` alongside `academicYear` |
| admin CRUD | serializers list their fields explicitly instead of `fields = '__all__'`, and publish camelCase; `__all__` had been leaking every column of every model it touched |
| `PUT .../grades/` | drops the always-empty `"failed": []` from success responses — failures are a 400 now, not a key in a 200 |
| all endpoints | error bodies use the envelope above |

Two things it has to handle that are easy to miss. `SerializerMethodField`
derives its method name from the *published* field name, so without
intervention `registrations_by_level` would go looking for
`get_registrationsByLevel`. And DRF resolves `validate_<field>` hooks by
published name too, which is why the password serializer validates in
`validate()` rather than in `validate_current_password`.

### One error shape

Every handler used to end with some version of:

```python
except Exception as e:
    return Response({"error": str(e)}, status=400)
```

Three problems. It catches bugs as though they were user mistakes, so a typo
reports itself as a bad request. It ships internal text — including database
errors, which quote SQL and column names — to the caller. And the shape was
whatever that handler felt like: `{"error": "..."}`, `{"detail": "..."}`,
`{"failed": [...]}`, sometimes a 200.

Code that rejects something now raises a typed error saying why, and one
handler turns those into HTTP. Every error from every endpoint:

```json
{"error": {"code": "credit_limit",
           "message": "Credit limit exceeded: 24 hours registered, maximum is 21.",
           "details": {"registrationId": 161}}}
```

`code` is stable and machine-readable; `message` is for humans; `details` only
appears when there is more to say. Anything that is *not* a deliberate
rejection is a bug, and falls through to Django's bare 500 — which says
nothing, correctly.

Measured across the API:

```
student -> /educator/info/     403  permission_denied   "This endpoint is for educators."
educator -> another roster     403  permission_denied   "You do not teach this course."
anonymous -> /student/info/    401  not_authenticated
GET /educator/course/99999/    404  offering_not_found
POST /students/ (blank names)  400  validation_error    details: per field
POST /student/register/        400  credit_limit | closed | full | already_passed |
                                    prerequisites | conflict | duplicate_type | ...
PUT  .../grades/ (one bad row) 400  batch_rejected      details.failed: [...]
```

The last one is worth its own line. A batch containing one invalid entry now
returns 400 with the failures listed and **nothing written** — re-read from the
database afterwards, the good entry in the same batch is unchanged. The old
endpoint rolled the transaction back, swallowed its own exception with a bare
`pass`, and returned 200 listing the writes it had just discarded.

### Rules that now have exactly one definition

`is_passing()` was already the single pass/fail predicate; this pass finished
the job for the rest. Prerequisite resolution, level eligibility, the credit
cap, timetable conflict detection and seat claiming live in
`services/registration.py` and are called by both the read path
(`/student/available-registrations/`) and the write path (`/student/register/`).
Previously the read path implemented none of them and the write path
implemented some, which is how the UI could offer a student a full course they
were not eligible for during a closed registration window.

Request shape validation moved to serializers, so the service can assume
well-formed input and concern itself only with rules. The old handler
interleaved `isinstance(item, dict)` checks with business logic in the same
loop.

### Still open

Throttling is still inert (no `DEFAULT_THROTTLE_RATES`), list endpoints are
still unpaginated, the two educator N+1s are still there by design, and there
are still no tests. Those are the next two passes.

---

## v5 — tests

The project had none. `tests.py` was the file `startapp` generates and nobody
touched: three lines, one unused import.

```
235 tests, 8.9 s          231 passing, 4 failing on purpose (see below)
services/  100% covered   (target was 80%)
overall     96% covered
```

| | tests | |
|---|---:|---|
| `test_permissions.py` | 68 | who may call what, and the escalation this design closes |
| `test_grade_scale.py` | 44 | letter boundaries, one pass/fail predicate |
| `test_registration_rules.py` | 24 | every rule the write path enforces |
| `test_api.py` | 18 | JSON envelope, error envelope, account lifecycle |
| `test_regressions.py` | 17 | one per defect in the audit |
| `test_grades.py` | 14 | marks, atomicity, the audit trail |
| `test_gpa.py` | 11 | credit-weighted GPA, CGPA, retake policy |
| `test_registration_flow.py` | 10 | retakes, all-or-nothing batches, availability |
| `test_query_counts.py` | 9 | N+1 detection |
| `test_timetable.py` | 7 | both timetables |
| `test_seed.py` | 7 | the benchmark fixture still generates |
| `test_concurrency.py` | 6 | the seat race |

### The one test that matters

Every other test in the suite would pass against the original code too. The
check-then-write logic was correct right up to the moment two requests
overlapped, and a test that runs one request at a time never gets there.

`test_concurrency.py` releases N threads through a `threading.Barrier` and
asserts three things: exactly `capacity` students got in, the enrollment rows
agree with `seats_taken`, and every rejection said `full`. It runs under
`django_db(transaction=True)` — the default fixture wraps each test in a
transaction and rolls it back, so threads would never see each other's writes
and the race could not happen.

To confirm it can actually fail, `_claim_seats` was temporarily reverted to the
original read-then-write sequence:

```
test_a_section_never_oversells[1-10]   assert 10 == 1
test_a_section_never_oversells[3-8]    assert  8 == 3
test_a_section_never_oversells[5-25]   assert 25 == 5
test_the_last_seat_goes_...            assert 20 == 1
4 failed, 2 passed
```

Every student got a seat every time, including twenty into a section with one.
That is the bug the whole rewrite is about, reproduced on demand in four
seconds — and worth more than a paragraph claiming it used to exist.

Note which two still passed. The `CheckConstraint` test passed under the broken
code, because twenty threads all reading `seats_taken = 0` and all writing `1`
leave the counter at 1: no constraint violation, twenty enrollments, and a
counter quietly lying about it. That is precisely why the test asserts the
counter against `COUNT(*)` rather than trusting either on its own.

### N+1s that cannot come back quietly

The three known N+1s and the missing pagination each have a test asserting the
property they violate — that the query count does not move when you add rows:

```python
@pytest.mark.xfail(strict=True, reason="defect #16: two queries per enrolled student")
def test_the_roster_does_not_scale_with_the_number_of_students(...):
    before = count_queries(client, url)
    for _ in range(5):
        enrol(StudentFactory(), registration, patterns)
    assert count_queries(client, url) == before
```

`strict=True` is the point. These fail today, which is correct and expected.
When the performance pass fixes them they start passing — and a strict xfail
that passes is reported as a **failure**, so the fix cannot land without someone
coming back and deleting the marker. The suite refuses to let a fix go
unrecorded, and equally refuses to let the N+1 return later without turning red.

### A fourth N+1, found by writing the tests

The audit listed two. Pinning query counts turned up a third, in an endpoint
that had already been rewritten:

```
21x  SELECT course_code FROM course INNER JOIN course_prerequisites ...
```

`available_offerings` prefetches `course__prerequisites` and then reads them
with `.values_list()`, which does not use the prefetch cache — it issues a
fresh query per offering. The prefetch was silently doing nothing. Logged as
defect #23 and left for the performance pass with the other two; the test is
already written and already xfailing.

### Factories, and what they deliberately do not replace

`factories.py` builds a valid row for every model, so a test states only the
part it cares about — `StudentFactory(level=1)` says nothing about national IDs
or addresses. `make_offering()` assembles a complete bookable offering in one
call, laying slots out so an offering never clashes with itself; a fixture that
violates the server's own conflict rule cannot be registered against, which is
the bug that broke the first load test.

The plan said to rebuild `manage.py seed` on top of them. **Not done, on
purpose.** The seed is deterministic because every benchmark from v0 onward was
taken against byte-identical data; regenerating that fixture through factories
would quietly invalidate every before/after number in this file. Factories are
for tests, the seed is a fixture with a different job, and the duplication
between them is cheaper than the comparison it would destroy.

### Two bugs the suite found in itself

Worth recording, because both are the kind of thing that makes a test suite
quietly stop meaning anything.

**Coverage config that parsed fine and did nothing.** The `[coverage:run]`
sections went into `pytest.ini`. coverage.py does not read `pytest.ini` — it
looks for `.coveragerc`, `setup.cfg`, `tox.ini` or `pyproject.toml`. No error,
no warning; the `omit` rules were simply ignored, so the test files counted
themselves as covered and inflated the overall figure from 81% to 88%. Moved to
`.coveragerc`.

**An order-dependent factory.** Running the modules in reverse order failed
four tests:

```
psycopg.errors.StringDataRightTruncation: value too long for type character varying(3)
INSERT INTO "betterAPI_department" (...) VALUES ('Department 118', ..., 'D118')
```

`Department.code` is three characters and `DepartmentFactory` numbered them
`D00`, `D01`, … Factory sequences are global to a pytest session, so past the
hundredth department the code no longer fit — reachable in a suite this size,
but only if the modules happened to run in an order that got there. Base-36
gives 46,656 codes in the same three characters. The suite now passes in
forward, reverse, and five shuffled module orders.

### Test settings

`API/settings/test.py` changes exactly two things, both about speed rather than
behaviour: MD5 password hashing (Django's real hasher is slow *by design* —
~100 ms a call) and a local-memory cache so the suite needs one service fewer.
Postgres is not swapped for SQLite. It cannot be: SQLite's global write lock
serialises the writes the concurrency test exists to overlap, so the test would
pass against broken code.
