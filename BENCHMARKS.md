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

## Phase 0 — Baseline (unmodified code)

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
it. Phase 2 moves to Postgres, which permits that concurrency — the expectation
is that oversell appears there. That is the bug becoming visible, not a
regression.

> Corrects the plan's Phase 2 note, which predicted overselling would persist
> from the baseline. It cannot: on SQLite it never manifested in the first place.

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

## Phase 1 — Configuration & secrets

No behavioural change intended, and none observed: every endpoint returned an
identical query count to the Phase 0 baseline (4, 11, 4, 87, 7, 2, 19, 128, 2,
12). Phase 1 is a pure configuration refactor.

Splitting settings did make one previously-impossible measurement possible —
isolating the cost of `DEBUG=True`, which the original code hardcoded:

| Config | p50 | p95 | p99 | Throughput | Enrolled | Failed |
|---|----:|----:|----:|-----------:|---------:|-------:|
| `DEBUG=True` (Phase 0) | 2058 ms | 4296 ms | 4548 ms | 61.0 req/s | 39 / 50 | 87% |
| `DEBUG=False` (Phase 1) | 2212 ms | 4034 ms | 4349 ms | 62.8 req/s | 50 / 50 | 80% |

**Turning off `DEBUG` bought essentially nothing** — p50 moved the wrong way,
throughput moved 3%, both inside run-to-run noise. Failure breakdown was
unchanged in character: 169× `database is locked`, 72× connection reset.

This is worth internalising before Phase 8. `DEBUG=False` is the canonical
"first Django performance tip", and here it is irrelevant, because the
bottleneck is a lock the application never sees. Optimising without measuring
first would have burned the effort on the wrong layer. The same reasoning is
why caching and indexes are scheduled *after* the concurrency fix, not before.
