"""
Registration load test: latency percentiles AND correctness under concurrency.

The interesting number here is not throughput. It is `oversold`: how many
students the API let into a section that had no room for them.

    python loadtest/race.py --users 300

Design notes:
  * Tokens are fetched BEFORE the measured window. Django hashes passwords with
    PBKDF2 (~100ms by design), so logging in inside the hot loop would measure
    the hasher rather than the registration logic.
  * All workers wait on a threading.Barrier and are released together. Staggered
    arrivals hide check-then-write races; simultaneous ones expose them.
  * Oversell is read from the database afterwards, not inferred from HTTP
    responses -- the whole point is that the API reports success for writes it
    should have rejected.
"""

import argparse, json, os, statistics, sys, threading, time
from concurrent.futures import ThreadPoolExecutor

import django
import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "API.settings.dev")
django.setup()

from betterAPI.models import Enrollment, Registration, SchedulePattern, Term  # noqa: E402


def pct(values, p):
    if not values:
        return 0.0
    values = sorted(values)
    k = (len(values) - 1) * (p / 100)
    lo, hi = int(k), min(int(k) + 1, len(values) - 1)
    return values[lo] + (values[hi] - values[lo]) * (k - lo)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8000")
    ap.add_argument("--users", type=int, default=300)
    ap.add_argument("--course", default="GP1010")
    ap.add_argument("--first-student", type=int, default=10000)
    ap.add_argument("--password", default="loadtest-pw")
    ap.add_argument("--label", default="baseline")
    ap.add_argument("--set-capacity", type=int, default=None,
                    help="Override the target pattern capacity (persisted).")
    args = ap.parse_args()

    term = Term.current()
    reg = Registration.objects.select_related("course", "term").get(
        course__course_code=args.course, group_number=1, term=term)
    pattern = SchedulePattern.objects.get(registration=reg, pattern_type="LEC")

    # Clean slate so repeated runs are comparable. seats_taken is reset with
    # the enrollments it counts -- leaving a stale counter behind would make
    # the next run start against a section that believes it is already full.
    deleted = Enrollment.objects.filter(registration=reg).delete()[0]
    if args.set_capacity is not None:
        pattern.capacity = args.set_capacity
    pattern.seats_taken = 0
    pattern.save(update_fields=["capacity", "seats_taken"])

    print(f"Target: {args.course} reg#{reg.id} pattern#{pattern.id} "
          f"term={term}  capacity={pattern.capacity}  "
          f"(cleared {deleted} prior enrollments)")
    print(f"Users:  {args.users} concurrent\n")

    # ---- pre-flight: authenticate outside the measured window ----
    print("Authenticating...", end=" ", flush=True)
    tokens = {}

    def login(i):
        sid = str(args.first_student + i)
        try:
            r = requests.post(f"{args.url}/auth/login/",
                              json={"username": sid, "password": args.password},
                              timeout=30)
            if r.status_code == 200:
                tokens[sid] = r.json()["access"]
        except Exception:
            pass

    with ThreadPoolExecutor(max_workers=32) as ex:
        list(ex.map(login, range(args.users)))
    print(f"{len(tokens)}/{args.users} tokens acquired\n")
    if len(tokens) < args.users:
        print("WARNING: some logins failed; results will understate contention.")

    # ---- measured window ----
    barrier = threading.Barrier(len(tokens))
    results = []
    lock = threading.Lock()
    payload = json.dumps([{"registrationId": reg.id,
                           "schedulePatterns": [{"patternId": pattern.id}]}])

    def register(item):
        sid, token = item
        headers = {"Authorization": f"Bearer {token}",
                   "Content-Type": "application/json"}
        barrier.wait()                      # release everyone at once
        t0 = time.perf_counter()
        try:
            r = requests.post(f"{args.url}/student/register/", data=payload,
                              headers=headers, timeout=60)
            elapsed = (time.perf_counter() - t0) * 1000
            body = r.text[:200]
            ok = False
            if r.status_code == 200:
                try:
                    ok = any(row.get("action") == "created"
                             for row in r.json().get("results", []))
                except Exception:
                    pass
            with lock:
                results.append((r.status_code, elapsed, ok, body))
        except Exception as e:
            elapsed = (time.perf_counter() - t0) * 1000
            with lock:
                results.append((0, elapsed, False, f"{type(e).__name__}: {e}"[:200]))

    print("Firing...", flush=True)
    wall0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=len(tokens)) as ex:
        list(ex.map(register, list(tokens.items())))
    wall = time.perf_counter() - wall0

    # ---- report ----
    lat = [e for _, e, _, _ in results]
    codes, errors = {}, {}
    api_success = 0
    for code, _, ok, body in results:
        codes[code] = codes.get(code, 0) + 1
        if ok:
            api_success += 1
        else:
            key = body.strip()[:120]
            errors[key] = errors.get(key, 0) + 1

    in_pattern = Enrollment.objects.filter(selected_patterns=pattern).count()
    pattern.refresh_from_db()
    oversold = max(0, in_pattern - pattern.capacity)
    # The denormalised counter and the enrollment rows are two independent
    # records of the same fact. If they disagree, the counter is lying and the
    # capacity check it guards is worthless.
    drift = pattern.seats_taken - in_pattern

    print(f"\n{'='*62}\n  RESULT [{args.label}]\n{'='*62}")
    print(f"  wall clock          {wall:8.2f} s")
    print(f"  throughput          {len(results)/wall:8.1f} req/s")
    print(f"  latency p50         {pct(lat,50):8.1f} ms")
    print(f"  latency p95         {pct(lat,95):8.1f} ms")
    print(f"  latency p99         {pct(lat,99):8.1f} ms")
    print(f"  latency max         {max(lat) if lat else 0:8.1f} ms")
    print(f"  mean                {statistics.mean(lat) if lat else 0:8.1f} ms")
    print(f"\n  status codes        {codes}")
    print(f"  API said 'created'  {api_success}")
    print(f"\n  {'-'*58}")
    print(f"  pattern capacity    {pattern.capacity:8d}")
    print(f"  actually enrolled   {in_pattern:8d}")
    print(f"  seats_taken counter {pattern.seats_taken:8d}")
    print(f"  counter drift       {drift:8d}   <-- must be 0")
    print(f"  OVERSOLD            {oversold:8d}   <-- must be 0")
    print(f"  {'-'*58}")
    if errors:
        print("\n  error/rejection breakdown (top 6):")
        for msg, n in sorted(errors.items(), key=lambda x: -x[1])[:6]:
            print(f"    {n:5d}x  {msg}")
    print()


if __name__ == "__main__":
    main()
