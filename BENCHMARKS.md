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
