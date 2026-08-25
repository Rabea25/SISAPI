"""
Per-endpoint SQL query profiler.

Latency tells you an endpoint is slow. Query count tells you WHY. An endpoint
whose query count scales with the number of rows it returns has an N+1, and no
amount of caching or extra hardware fixes that -- it just moves the cost.

    python loadtest/queries.py

Runs in-process against the Django test client; no server required.

Every measurement is taken with a COLD cache. That keeps the numbers
comparable with the ones recorded before any caching existed, and it measures
the work rather than the memo of it. Endpoints that are cached are then
measured a second time warm, and both are reported -- the gap between the two
is the cache's actual contribution.
"""

import os, sys, time, re
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "API.settings.dev")

import django
django.setup()
from django.conf import settings
settings.ALLOWED_HOSTS = ["testserver", "localhost", "127.0.0.1"]

from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from betterAPI.models import Educator, Registration, Enrollment, TimeSlot

PASSWORD = "loadtest-pw"


def normalize(sql):
    """Collapse literals so repeated-shape queries group together."""
    sql = re.sub(r"\b\d+\b", "?", sql)
    sql = re.sub(r"'[^']*'", "?", sql)
    sql = re.sub(r"\s+", " ", sql)
    return sql[:110]


def token(client, username):
    r = client.post("/auth/login/", {"username": username, "password": PASSWORD},
                    content_type="application/json")
    assert r.status_code == 200, (username, r.status_code, r.content[:200])
    return r.json()["access"]


def profile(label, client, method, url, tok, body=None, warm=False):
    """Measure one request. Cold by default; `warm=True` measures a repeat."""
    from django.core.cache import cache

    if not warm:
        cache.clear()
    headers = {"HTTP_AUTHORIZATION": f"Bearer {tok}"}
    crashed = None
    with CaptureQueriesContext(connection) as ctx:
        t0 = time.perf_counter()
        try:
            if method == "GET":
                r = client.get(url, **headers)
            else:
                r = client.post(url, body, content_type="application/json", **headers)
        except Exception as exc:
            r = None
            crashed = f"{type(exc).__name__}: {exc}"
        elapsed = (time.perf_counter() - t0) * 1000

    if crashed:
        print(f"\n  {label}")
        print(f"    {method} {url}")
        print(f"    *** CRASHED after {len(ctx.captured_queries)} queries, "
              f"{elapsed:.1f} ms")
        print(f"    *** {crashed}")
        return len(ctx.captured_queries), elapsed

    n = len(ctx.captured_queries)
    shapes = Counter(normalize(q["sql"]) for q in ctx.captured_queries)
    dupes = [(s, c) for s, c in shapes.most_common(3) if c > 1]

    size = len(r.content)
    print(f"\n  {label}")
    print(f"    {method} {url}")
    print(f"    status {r.status_code}   {elapsed:8.1f} ms   "
          f"{n:5d} queries   {size/1024:7.1f} KB"
          f"{'   [warm cache]' if warm else ''}")
    if dupes:
        print(f"    repeated query shapes (N+1 signature):")
        for s, c in dupes:
            print(f"      {c:5d}x  {s}")
    return n, elapsed


def main():
    c = Client()

    print("=" * 78)
    print("  SQL QUERY PROFILE  [baseline]")
    print("=" * 78)

    stok = token(c, "10000")
    profile("student profile", c, "GET", "/student/info/", stok)
    profile("full transcript", c, "GET", "/student/grades/", stok)
    profile("current semester", c, "GET", "/student/current-semester/", stok)
    profile("available registrations", c, "GET", "/student/available-registrations/", stok)
    # The same call again, against the catalogue the previous one built. Seat
    # counts are still read live -- only the catalogue is cached.
    profile("available registrations", c, "GET", "/student/available-registrations/",
            stok, warm=True)
    profile("student timetable", c, "GET", "/student/timetable/", stok)

    # Pick the educator whose roster is largest -- that is where an N+1 hurts.
    best, best_n, best_reg = None, 0, None
    from betterAPI.models import Term
    current_term = Term.current()
    for e in Educator.objects.all()[:60]:
        # Scoped to the current term so this matches what
        # /educator/current-courses/ actually returns.
        regs = Registration.objects.filter(
            patterns__time_slots__educator=e, term=current_term
        ).distinct()
        for r in regs:
            n = Enrollment.objects.filter(
                registration=r, selected_patterns__time_slots__educator=e
            ).distinct().count()
            if n > best_n:
                best, best_n, best_reg = e, n, r
    print(f"\n  [busiest educator: {best.educator_id} "
          f"teaching reg#{best_reg.id} with {best_n} enrolled students]")

    etok = token(c, best.educator_id)
    profile("educator info", c, "GET", "/educator/info/", etok)
    profile("educator courses", c, "GET", "/educator/current-courses/", etok)
    profile(f"educator roster ({best_n} students)", c, "GET",
            f"/educator/course/{best_reg.id}/", etok)

    print("\n" + "=" * 78)
    print("  Admin list endpoints (no pagination -- defect #21)")
    print("=" * 78)
    # get_user_model(), not django.contrib.auth.models.User -- the project has
    # its own AUTH_USER_MODEL now and the stock one has no table.
    from django.contrib.auth import get_user_model
    User = get_user_model()
    admin, _ = User.objects.get_or_create(
        username="benchadmin",
        defaults={"is_staff": True, "is_superuser": True, "role": User.Role.ADMIN})
    admin.is_staff = True
    admin.is_superuser = True
    admin.role = User.Role.ADMIN
    admin.must_change_password = False
    admin.set_password(PASSWORD)
    admin.save()
    atok = token(c, "benchadmin")
    profile("all students", c, "GET", "/students/", atok)
    profile("all enrollments", c, "GET", "/enrollments/", atok)
    print()


if __name__ == "__main__":
    main()
