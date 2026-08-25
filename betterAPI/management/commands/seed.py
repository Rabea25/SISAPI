"""
Deterministic seed data for benchmarking and local development.

Run:  python manage.py seed --reset

Determinism matters: the v0 baseline and every later benchmark must run
against byte-identical data, or the before/after numbers mean nothing. Every
random choice here is driven by a fixed-seed Random instance.

NOTE ON PASSWORDS: every seeded user shares one password (SEED_PASSWORD) and
one precomputed PBKDF2 hash. This is deliberate. Hashing 2000 passwords
individually takes ~3 minutes, and more importantly the real app's
"password == national_id" scheme is being removed anyway. The load
test authenticates once per virtual user and reuses the JWT, so password
hashing never enters the measured path.
"""

import random

from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Count

from betterAPI.models import (
    GRADE_POINTS,
    PASSING_GRADES,
    Course,
    Department,
    Educator,
    Enrollment,
    GradeAuditLog,
    Registration,
    SchedulePattern,
    Student,
    StudentTermRecord,
    Term,
    TimeSlot,
)

User = get_user_model()

SEED = 20250901
SEED_PASSWORD = "loadtest-pw"

# The load test races every virtual user at this one pattern. Small capacity
# against a large concurrent cohort makes overselling obvious rather than
# something you have to squint at.
CONTENDED_COURSE_CODE = "GP1010"
CONTENDED_CAPACITY = 50

# (year_start, season, is_current). Two completed terms then the live one, so
# transcripts have history and the current term has in-progress courses.
TERMS = [
    (2023, "fall", False),
    (2023, "spring", False),
    (2024, "fall", True),
]

DEPARTMENTS = [
    ("CS", "Computer Science"),
    ("IS", "Information Systems"),
    ("IT", "Information Technology"),
    ("AI", "Artificial Intelligence"),
    ("SE", "Software Engineering"),
    ("GP", "General Program"),  # university-wide; every student gets access
]

EDUCATOR_TYPES = [
    "Teaching Assistant", "Lecturer", "Assistant Professor",
    "Associate Professor", "Professor",
]

GRADES = ["A", "A-", "B+", "B", "B-", "C+", "C", "C-", "D+", "D", "F"]


class Command(BaseCommand):
    help = "Populate the database with deterministic benchmark data."

    def add_arguments(self, parser):
        parser.add_argument("--students", type=int, default=2000)
        parser.add_argument("--courses", type=int, default=150)
        parser.add_argument("--educators", type=int, default=60)
        parser.add_argument("--reset", action="store_true",
                            help="Delete existing seed data first.")

    @transaction.atomic
    def handle(self, *args, **opts):
        rng = random.Random(SEED)

        if opts["reset"]:
            self.stdout.write("Resetting...")
            # Order matters: Registration.term and StudentTermRecord.term are
            # PROTECT, so terms cannot go until everything pointing at them has.
            GradeAuditLog.objects.all().delete()
            Enrollment.objects.all().delete()
            TimeSlot.objects.all().delete()
            SchedulePattern.objects.all().delete()
            Registration.objects.all().delete()
            StudentTermRecord.objects.all().delete()
            Term.objects.all().delete()
            Course.objects.all().delete()
            # Student.department / Educator.department are PROTECT now, so
            # departments must outlive the people in them.
            Student.objects.all().delete()
            Educator.objects.all().delete()
            Department.objects.all().delete()
            User.objects.filter(is_superuser=False).delete()

        pw_hash = make_password(SEED_PASSWORD)

        terms = self._terms()
        depts = self._departments()
        educators = self._educators(rng, depts, opts["educators"])
        courses = self._courses(rng, depts, opts["courses"])
        students = self._students(rng, depts, opts["students"])
        self._users(students, educators, pw_hash)
        regs = self._registrations(rng, courses, educators, terms)
        self._enrollments(rng, students, regs, terms)
        self._sync_seats()

        current = next(t for t in terms if t.is_current)
        self.stdout.write(self.style.SUCCESS(
            f"\nSeeded: {len(depts)} departments, {len(courses)} courses, "
            f"{len(educators)} educators, {len(students)} students, "
            f"{len(regs)} offerings across {len(terms)} terms."
        ))
        self.stdout.write(self.style.SUCCESS(
            f"Current term: {current} (registration_open={current.registration_open})"
        ))
        self.stdout.write(self.style.SUCCESS(
            f"Login: any student_id (10000..{10000 + opts['students'] - 1}) "
            f"/ password '{SEED_PASSWORD}'"
        ))
        self.stdout.write(self.style.SUCCESS(
            f"Contended pattern: {CONTENDED_COURSE_CODE} capacity={CONTENDED_CAPACITY}"
        ))

    # ---------- builders ----------

    def _terms(self):
        objs = []
        for year, season, is_current in TERMS:
            objs.append(Term(
                year_start=year, season=season, is_current=is_current,
                registration_open=is_current, max_credit_hours=21,
            ))
        Term.objects.bulk_create(objs, ignore_conflicts=True)
        terms = sorted(Term.objects.all(), key=lambda t: t.sort_key)
        self.stdout.write(f"  terms: {len(terms)}")
        return terms

    def _departments(self):
        objs = [Department(code=c, name=n, desc=f"{n} department")
                for c, n in DEPARTMENTS]
        Department.objects.bulk_create(objs, ignore_conflicts=True)
        self.stdout.write(f"  departments: {len(objs)}")
        return {d.code: d for d in Department.objects.all()}

    def _educators(self, rng, depts, n):
        codes = [c for c in depts if c != "GP"]
        objs = []
        for i in range(n):
            objs.append(Educator(
                educator_id=str(50000 + i),
                name_en=f"Educator {i:03d}",
                name_ar=f"مدرس {i:03d}",
                national_id=f"29{i:012d}",
                type=EDUCATOR_TYPES[i % len(EDUCATOR_TYPES)],
                department=depts[rng.choice(codes)],
                email=f"educator{i:03d}@university.edu",
                phone=f"0100{i:07d}",
            ))
        Educator.objects.bulk_create(objs, ignore_conflicts=True)
        self.stdout.write(f"  educators: {len(objs)}")
        return list(Educator.objects.all())

    def _courses(self, rng, depts, n):
        codes = [c for c in depts if c != "GP"]
        objs = []

        # The contended course is GP + level 1 + no prerequisites, so that
        # every seeded student is unconditionally eligible for it. Any
        # eligibility failure during the load test would otherwise masquerade
        # as a capacity result.
        objs.append(Course(
            course_code=CONTENDED_COURSE_CODE,
            course_name="University Elective (contended)",
            credits=3, level=1, type="core",
            description="Load-test target course.",
        ))

        for i in range(n - 1):
            level = (i % 4) + 1
            objs.append(Course(
                course_code=f"{rng.choice(codes)}{level}{i:03d}"[:6],
                course_name=f"Course {i:03d} (L{level})",
                credits=rng.choice([2, 3, 3, 3, 4]),
                level=level,
                type="core" if i % 3 else "specialization",
                description=f"Auto-generated course {i:03d}.",
            ))

        seen, deduped = set(), []
        for c in objs:
            if c.course_code not in seen:
                seen.add(c.course_code)
                deduped.append(c)
        Course.objects.bulk_create(deduped, ignore_conflicts=True)
        courses = list(Course.objects.all())

        for c in courses:
            if c.course_code == CONTENDED_COURSE_CODE:
                c.departments.set([depts["GP"]])
            else:
                picks = rng.sample(codes, rng.choice([1, 1, 2]))
                c.departments.set([depts[p] for p in picks])

        by_level = {}
        for c in courses:
            by_level.setdefault(c.level, []).append(c)
        for c in courses:
            if c.course_code == CONTENDED_COURSE_CODE:
                continue
            lower = by_level.get(c.level - 1, [])
            if lower and rng.random() < 0.45:
                c.prerequisites.set(rng.sample(lower, min(len(lower), rng.choice([1, 1, 2]))))

        self.stdout.write(f"  courses: {len(courses)}")
        return courses

    def _students(self, rng, depts, n):
        codes = [c for c in depts if c != "GP"]
        objs = []
        for i in range(n):
            # level >= 1 so every student has GP access
            level = (i % 4) + 1
            objs.append(Student(
                student_id=str(10000 + i),
                name_en=f"Student {i:04d}",
                name_ar=f"طالب {i:04d}",
                national_id=f"30{i:012d}",
                department=depts[codes[i % len(codes)]],
                level=level,
                earned_hours=level * 30,
                date_of_birth="2003-01-01",
                address=f"{i} University Road",
                email=f"student{i:04d}@university.edu",
                phone=f"0111{i:07d}",
                gender="male" if i % 2 else "female",
                nationality="Egyptian",
                status="active",
            ))
        Student.objects.bulk_create(objs, ignore_conflicts=True, batch_size=500)
        self.stdout.write(f"  students: {len(objs)}")
        return list(Student.objects.all())

    def _users(self, students, educators, pw_hash):
        """
        Accounts linked to their profile by a real one-to-one, and tagged with
        a role. Group membership no longer decides anything -- authorization
        reads User.role and User.student / User.educator.

        must_change_password is False for seeded accounts: the fixture exists
        to be logged into by the load test, and a forced password change would
        block every request it makes.
        """
        existing = set(User.objects.values_list("username", flat=True))
        new = [
            User(username=s.student_id, password=pw_hash, is_active=True,
                 role=User.Role.STUDENT, student=s, must_change_password=False)
            for s in students if s.student_id not in existing
        ] + [
            User(username=e.educator_id, password=pw_hash, is_active=True,
                 role=User.Role.EDUCATOR, educator=e, must_change_password=False)
            for e in educators if e.educator_id not in existing
        ]
        User.objects.bulk_create(new, batch_size=500)
        self.stdout.write(f"  users: {len(new)} "
                          f"({len(students)} student / {len(educators)} educator)")

    def _registrations(self, rng, courses, educators, terms):
        """
        Offerings are term-scoped now, so the same course appears once per term
        it was actually taught in. Past terms get one group per course (enough
        to hang a transcript off); the current term gets the full 1-3 groups
        students are registering into.
        """
        current = next(t for t in terms if t.is_current)
        past = [t for t in terms if not t.is_current]
        contended = next(c for c in courses if c.course_code == CONTENDED_COURSE_CODE)
        others = [c for c in courses if c.course_code != CONTENDED_COURSE_CODE]

        regs = [Registration(course=contended, term=current, group_number=1, is_active=True)]
        for c in others:
            for g in range(1, rng.choice([1, 2, 2, 3]) + 1):
                regs.append(Registration(course=c, term=current, group_number=g, is_active=True))
        for term in past:
            for c in others:
                regs.append(Registration(course=c, term=term, group_number=1, is_active=False))

        Registration.objects.bulk_create(regs, ignore_conflicts=True, batch_size=500)
        regs = list(Registration.objects.select_related("course", "term").all())

        patterns = []
        for r in regs:
            is_contended = r.course.course_code == CONTENDED_COURSE_CODE
            base = CONTENDED_CAPACITY if is_contended else rng.choice([40, 60, 60, 80])
            patterns.append(SchedulePattern(
                registration=r, pattern_name="Main Lecture",
                pattern_type="LEC", capacity=base,
            ))
            if not is_contended:
                kind = rng.choice(["LAB", "TUT"])
                for s in range(1, rng.choice([1, 2, 2]) + 1):
                    patterns.append(SchedulePattern(
                        registration=r, pattern_name=f"{kind} {s}",
                        pattern_type=kind, capacity=max(10, base // 2),
                    ))
        SchedulePattern.objects.bulk_create(patterns, ignore_conflicts=True, batch_size=500)

        # Timetable assignment. Two rules, both of which the previous purely
        # random version broke: a course must not clash with itself (its own
        # lecture and lab used to land on the same period), and the contended
        # course must never clash with anything, or the load test would measure
        # conflict rejections instead of seat contention.
        #
        # Ordinary teaching happens days 0-4, periods 1-10. Day 5 periods 11-12
        # are reserved for the contended course alone.
        slots = []
        by_reg = {}
        for p in SchedulePattern.objects.select_related("registration__course").order_by("id"):
            by_reg.setdefault(p.registration_id, []).append(p)

        for reg_id, reg_patterns in by_reg.items():
            is_contended = (
                reg_patterns[0].registration.course.course_code == CONTENDED_COURSE_CODE
            )
            if is_contended:
                slots.append(TimeSlot(
                    pattern=reg_patterns[0], educator=rng.choice(educators),
                    day=5, start_period=11, end_period=12,
                    location="Main Auditorium",
                ))
                continue

            used = set()
            for p in reg_patterns:
                for _ in range(20):
                    day = rng.randint(0, 4)
                    start = rng.randint(1, 8)
                    end = start + rng.choice([1, 2])
                    cells = {(day, period) for period in range(start, end + 1)}
                    if not (cells & used):
                        used |= cells
                        slots.append(TimeSlot(
                            pattern=p, educator=rng.choice(educators), day=day,
                            start_period=start, end_period=end,
                            location=f"Hall {rng.randint(1, 40)}",
                        ))
                        break
        TimeSlot.objects.bulk_create(slots, ignore_conflicts=True, batch_size=500)

        self.stdout.write(f"  offerings: {len(regs)}  "
                          f"patterns: {len(patterns)}  timeslots: {len(slots)}")
        return regs

    def _occupied_cells(self):
        """
        (day, period) cells each offering costs a student, for the two patterns
        the enrollment builder actually links. Used to keep generated schedules
        internally consistent -- a fixture that violates the server's own
        conflict rule cannot be registered against.
        """
        patterns_by_reg = {}
        for p in SchedulePattern.objects.order_by("id"):
            patterns_by_reg.setdefault(p.registration_id, []).append(p)

        slots_by_pattern = {}
        for s in TimeSlot.objects.all():
            slots_by_pattern.setdefault(s.pattern_id, []).append(s)

        cells = {}
        for reg_id, pats in patterns_by_reg.items():
            occupied = set()
            for p in pats[:2]:
                for s in slots_by_pattern.get(p.id, []):
                    occupied |= {(s.day, period)
                                 for period in range(s.start_period, s.end_period + 1)}
            cells[reg_id] = occupied
        return cells

    def _enrollments(self, rng, students, regs, terms):
        """
        Two graded terms of history plus in-progress current-term courses.

        Compare this with what the old schema demanded: representing these same
        three terms for 2000 students needed 4000 AcademicYear rows and 6000
        Semester rows, because both carried a `student` foreign key. Here it is
        three Term rows plus one StudentTermRecord per student per term, and
        the term a course belongs to is a foreign key rather than a string.
        """
        current = next(t for t in terms if t.is_current)
        past = [t for t in terms if not t.is_current]

        by_term = {}
        for r in regs:
            if r.course.course_code == CONTENDED_COURSE_CODE:
                continue  # left empty so the race starts from zero seats taken
            by_term.setdefault(r.term_id, []).append(r)

        patterns_by_reg = {}
        for p in SchedulePattern.objects.all():
            patterns_by_reg.setdefault(p.registration_id, []).append(p)

        credits = {c.course_code: c.credits for c in Course.objects.all()}

        enrollments = []
        records = []

        cells = self._occupied_cells()

        for s in students:
            taken = set()
            cumulative_points = 0.0
            cumulative_credits = 0

            for term in past:
                pool = by_term[term.id]
                # Clashes are only meaningful within a term -- last year's
                # Tuesday morning does not block this year's.
                occupied = set()
                term_points = 0.0
                term_credits = 0
                term_earned = 0
                for r in self._pick(rng, pool, 5, taken, occupied, cells):
                    taken.add(r.course_id)
                    occupied |= cells.get(r.id, set())
                    grade = rng.choice(GRADES)
                    course_credits = credits[r.course_id]
                    coursework = rng.randint(20, 50)
                    exam = rng.randint(15, 50)
                    enrollments.append(Enrollment(
                        student=s, registration=r,
                        letter_grade=grade, coursework=coursework, exam=exam,
                        total=coursework + exam,
                        # numeric_grade holds the percentage directly. This is
                        # what overflowed the original numeric(3,2) column
                        # (defect #7) the moment it met a real database.
                        numeric_grade=coursework + exam,
                    ))
                    term_points += GRADE_POINTS[grade] * course_credits
                    term_credits += course_credits
                    if grade in PASSING_GRADES:
                        term_earned += course_credits

                cumulative_points += term_points
                cumulative_credits += term_credits
                records.append(StudentTermRecord(
                    student=s, term=term,
                    gpa=round(term_points / term_credits, 2) if term_credits else 0,
                    cgpa=round(cumulative_points / cumulative_credits, 2)
                    if cumulative_credits else 0,
                    registered_hours=term_credits, earned_hours=term_earned,
                ))

            current_credits = 0
            occupied = set()
            for r in self._pick(rng, by_term[current.id], 4, taken, occupied, cells):
                taken.add(r.course_id)
                occupied |= cells.get(r.id, set())
                current_credits += credits[r.course_id]
                enrollments.append(Enrollment(student=s, registration=r))

            records.append(StudentTermRecord(
                student=s, term=current,
                gpa=0,
                cgpa=round(cumulative_points / cumulative_credits, 2)
                if cumulative_credits else 0,
                registered_hours=current_credits, earned_hours=0,
            ))

        Enrollment.objects.bulk_create(enrollments, batch_size=1000)
        StudentTermRecord.objects.bulk_create(records, batch_size=1000)

        through = Enrollment.selected_patterns.through
        links = []
        for e in Enrollment.objects.only("id", "registration_id").iterator(chunk_size=2000):
            for p in patterns_by_reg.get(e.registration_id, [])[:2]:
                links.append(through(enrollment_id=e.id, schedulepattern_id=p.id))
        through.objects.bulk_create(links, ignore_conflicts=True, batch_size=2000)

        self.stdout.write(f"  enrollments: {len(enrollments)}  "
                          f"term records: {len(records)}  pattern links: {len(links)}")

    @staticmethod
    def _pick(rng, pool, count, taken, occupied, cells):
        """
        Choose up to `count` offerings that clash with neither each other nor
        anything already on the student's timetable.
        """
        chosen = []
        busy = set(occupied)
        for r in rng.sample(pool, min(len(pool), count * 6)):
            if len(chosen) >= count:
                break
            if r.course_id in taken or any(c.course_id == r.course_id for c in chosen):
                continue
            wants = cells.get(r.id, set())
            if wants & busy:
                continue
            busy |= wants
            chosen.append(r)
        return chosen

    def _sync_seats(self):
        """
        Backfill seats_taken from the enrollments just created.

        Where the generated cohort is larger than the section's nominal
        capacity, capacity is widened to match rather than dropping students:
        a section that historically ran with N people had room for N. Without
        this the CheckConstraint would (correctly) reject the fixture. The
        contended section is exempt -- it stays at exactly CONTENDED_CAPACITY
        with zero seats taken, which is what the load test measures against.
        """
        counts = dict(
            SchedulePattern.objects.annotate(n=Count("enrollments"))
            .values_list("id", "n")
        )
        patterns = list(SchedulePattern.objects.select_related("registration__course"))
        widened = 0
        for p in patterns:
            taken = counts.get(p.id, 0)
            p.seats_taken = taken
            if taken > p.capacity:
                p.capacity = taken + 5
                widened += 1
        SchedulePattern.objects.bulk_update(
            patterns, ["seats_taken", "capacity"], batch_size=500
        )

        contended = SchedulePattern.objects.filter(
            registration__course__course_code=CONTENDED_COURSE_CODE
        ).first()
        self.stdout.write(
            f"  seats backfilled: {sum(counts.values())} across {len(patterns)} "
            f"patterns ({widened} capacities widened); contended section "
            f"{contended.seats_taken}/{contended.capacity}"
        )
