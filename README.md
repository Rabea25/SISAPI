# SISAPI

A university Student Information System: course registration, grade entry,
transcripts and timetables. Django + DRF on Postgres and Redis.

I wrote the first version of this while learning Django. It claimed to be a
"fast, optimized" alternative to a slow institutional SIS and none of that was
true — it ran on SQLite, had no caching, no pagination, no tests, and its
throttling was decorative. Worse, the one thing it existed to do — hundreds of
students registering at the same moment — was guarded by a check-then-write
race that oversells seats under exactly the load it was built for.

This is the rebuild. Every claim below has a number behind it in
[BENCHMARKS.md](BENCHMARKS.md).

---

## The headline

Eight students, three seats, released simultaneously:

```
before   8 enrolled into a 3-seat section    (5 seats oversold, silently)
after    3 enrolled, 5 rejected with "full", counter matches reality
```

The original asked the database whether there was room and then wrote if the
answer was yes:

```python
if pattern.enrollments.count() >= pattern.capacity:   # read
    raise ...
enrollment.selected_patterns.set(patterns)            # write
```

Between those two statements is a window every concurrent request walks
through. SQLite hid it by refusing the concurrency — 87% of requests died with
`database is locked` — so the bug only appeared once the project moved to a
database that actually runs transactions in parallel.

The fix is not a lock. It is to stop reading and then writing, and make the
decision *be* the write:

```sql
UPDATE schedulepattern SET seats_taken = seats_taken + 1
 WHERE id = %s AND seats_taken < capacity
```

One statement. The database evaluates the condition and applies the increment
atomically and reports how many rows it touched: 1 means the seat is yours, 0
means it filled up. There is no window because there is no gap. A
`CheckConstraint (seats_taken <= capacity)` sits behind it, so even a future bug
that writes the counter some other way cannot oversell — the database refuses.

At 300 concurrent users: **0 oversold, 0 counter drift, 241 req/s**.

---

## Numbers

| | v0 (original) | v6 (now) |
|---|---:|---:|
| database | SQLite | Postgres 16 |
| server | `runserver` | gunicorn, 40 workers |
| 300-user registration burst | oversells, 87% errors | 241 req/s, p50 899 ms, **0 oversold** |
| educator roster (51 students) | 109 queries · 168 ms | **6 queries · 25 ms** |
| `/enrollments/` | 6,319 ms · 9.6 MB | **25 ms · 17.6 KB** |
| available registrations | 32 queries · 69 ms | 10 cold / **4 warm** · 19 ms |
| tests | 0 | **282** |
| known defects | 23 | **0** |

Full before/after, including the two silent failures that cost me the most
time, is in [BENCHMARKS.md](BENCHMARKS.md).

---

## Design

**Schema.** `Term` is one global row per (year, season). The original made
`AcademicYear` and `Semester` *per student* — "Fall 2024-2025" existed as 2,000
rows, matched by string comparison against a settings singleton. Offerings had
no term at all, so combined with `unique(student, registration)` **retaking a
failed course was impossible**. Before/after diagrams: [docs/schema.md](docs/schema.md).

**Seats live on `SchedulePattern`**, not on the offering — that is the level
students actually choose. `seats_taken` is denormalised on purpose so a seat can
be claimed in one conditional statement.

**Services own the rules.** `betterAPI/services/` holds plain functions over
domain objects — no `request`, no `Response` — which is what lets the
concurrency test drive registration from N threads directly. Views fetch the
caller, ask a service, hand the result to a serializer.

**Authorization is a foreign key, not a naming convention.** Views used to do
`Student.objects.get(studentId=request.user.username)`. That is a string that
happens to match, and since student and educator ids are separate 5-character
spaces, a student whose id collided with an educator's resolved successfully as
that educator and could grade their courses. The account now points at its
profile through a real one-to-one, and a DB constraint stops the role and the
profile disagreeing.

**Python is snake_case, JSON is camelCase.** One serializer base class
publishes a camelCase name over a snake_case source, in both directions, rather
than `nameEn = CharField(source='name_en')` a few hundred times.

**One error envelope**, from every endpoint:

```json
{"error": {"code": "credit_limit",
           "message": "Credit limit exceeded: 24 hours registered, maximum is 21.",
           "details": {"registrationId": 161}}}
```

`code` is stable and machine-readable. Anything that is *not* a deliberate
rejection is a bug and falls through to a bare 500 — the original shipped
`str(e)`, which meant database errors quoting SQL went to the caller.

**Cache what is stable, never what is live.** The term's course catalogue is
identical for every student in a cohort and is cached; seat counts change
several times a second during registration week and are read live on every
request, then merged. Caching the whole response would be faster and wrong.

---

## Running it

```bash
docker compose up -d          # Postgres + Redis only; the app runs natively
cp .env.example .env          # then set SECRET_KEY
pip install -r requirements.txt
python manage.py migrate
python manage.py seed         # 2,000 students, 150 courses, 3 terms
gunicorn -c gunicorn.conf.py API.wsgi:application
```

Any seeded student id (`10000`–`11999`) logs in with password `loadtest-pw`.

**API documentation** is generated from the serializers, not written by hand:

| | |
|---|---|
| `/api/docs/` | Swagger UI |
| `/api/redoc/` | ReDoc |
| `/api/schema/` | raw OpenAPI 3 |
| `/health/` | liveness — touches no dependency |
| `/health/ready/` | readiness — Postgres + Redis, 503 if either is down |

This replaced a 615-line hand-maintained `API.md` that documented `Semester`,
`AcademicYear` and `GlobalSettings` — none of which still existed. A generated
schema cannot describe a field that isn't there.

---

## Tests

```bash
pytest                                  # 282 tests, ~10 s
pytest --cov --cov-report=term          # 100% on services/
```

Needs Postgres, and deliberately does not substitute SQLite: its global write
lock serialises exactly the writes the concurrency test exists to overlap, so
the suite would pass against broken code.

The one that matters is `test_concurrency.py`. Every other test would pass
against the original implementation too — check-then-write is correct until two
requests overlap. That one was verified by reverting the fix and watching it
fail:

```
test_a_section_never_oversells[1-10]   assert 10 == 1
test_the_last_seat_goes_...            assert 20 == 1
```

Twenty students into a one-seat section. A concurrency test you have not seen
fail is decoration.

---

## Load testing

```bash
python loadtest/race.py --users 300 --set-capacity 50
python loadtest/queries.py
```

`race.py` releases N authenticated users through a `threading.Barrier` and reads
oversell **from the database afterwards**, not from HTTP responses — the whole
point is that the API used to report success for writes it should have
rejected. `queries.py` profiles SQL per endpoint in-process and flags repeated
query shapes.

---

## Layout

```
betterAPI/
  models.py          Term, Registration, SchedulePattern, Enrollment, audit log
  services/          the rules: registration, grades, gpa, transcript, timetable
  views/             thin: fetch caller, call service, serialize
  serializers/       owns the JSON contract (base.py does the camelCase)
  permissions.py     roles + object-level ownership
  exceptions.py      typed domain errors, one DRF handler
  caching.py         keys and invalidation
  throttling.py      per-account login limits
  observability.py   JSON logs, request ids
  tests/             282 tests
loadtest/            race.py, queries.py
docs/schema.md       before/after data model
BENCHMARKS.md        every measurement, including the mistakes
```

## Not done

nginx in front of multiple gunicorn replicas, and the scaling curve that would
show where the database becomes the ceiling. Deliberately last: load-balancing
a broken concurrency model only breaks it faster.
