"""
Deterministic seed data for benchmarking and local development.

Run:  python manage.py seed --reset

Determinism matters: the v0 baseline and every later benchmark must run
against byte-identical data, or the before/after numbers mean nothing. Every
random choice here is driven by a fixed-seed Random instance.

NOTE ON PASSWORDS: every seeded user shares one password (SEED_PASSWORD) and
one precomputed PBKDF2 hash. This is deliberate. Hashing 2000 passwords
individually takes ~3 minutes, and more importantly the real app's
"password == nationalId" scheme is being removed anyway. The load
test authenticates once per virtual user and reuses the JWT, so password
hashing never enters the measured path.
"""

import random
from django.core.management.base import BaseCommand
from django.contrib.auth.hashers import make_password
from django.contrib.auth.models import User, Group
from django.db import transaction

from betterAPI.models import (
    Student, Course, Department, Educator, Registration,
    SchedulePattern, TimeSlot, GlobalSettings, AcademicYear,
    Semester, Enrollment,
)

SEED = 20250901
SEED_PASSWORD = "loadtest-pw"

# The load test races every virtual user at this one pattern. Small capacity
# against a large concurrent cohort makes overselling obvious rather than
# something you have to squint at.
CONTENDED_COURSE_CODE = "GP1010"
CONTENDED_CAPACITY = 50

DEPARTMENTS = [
    ("CS", "Computer Science"),
    ("IS", "Information Systems"),
    ("IT", "Information Technology"),
    ("AI", "Artificial Intelligence"),
    ("SE", "Software Engineering"),
    ("GP", "General Program"),  # university-wide; views.py:516 appends this
]

EDUCATOR_TYPES = [
    "Teaching Assistant", "Lecturer", "Assistant Professor",
    "Associate Professor", "Professor",
]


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
            # Raw SQL, not Enrollment.objects.all().delete(), because of
            # defect #7: numericGrade is DecimalField(max_digits=3,
            # decimal_places=2) but holds a percentage (0-100). Django's
            # cascade collector SELECTs the rows before deleting them, and the
            # decimal converter raises InvalidOperation on any value over 9.99.
            # Kept as raw SQL because it must survive a database whose
            # enrollment rows predate the numericGrade widening.
            from django.db import connection as _conn
            with _conn.cursor() as cur:
                # Identifiers are double-quoted: the app label is "betterAPI",
                # and Postgres folds unquoted identifiers to lower case, so the
                # bare name would not resolve.
                cur.execute('DELETE FROM "betterAPI_enrollment_selected_patterns"')
                cur.execute('DELETE FROM "betterAPI_enrollment"')
            TimeSlot.objects.all().delete()
            SchedulePattern.objects.all().delete()
            Registration.objects.all().delete()
            Semester.objects.all().delete()
            AcademicYear.objects.all().delete()
            Course.objects.all().delete()
            Student.objects.all().delete()
            Educator.objects.all().delete()
            Department.objects.all().delete()
            GlobalSettings.objects.all().delete()
            User.objects.filter(is_superuser=False).delete()

        pw_hash = make_password(SEED_PASSWORD)

        depts = self._departments()
        educators = self._educators(rng, depts, opts["educators"])
        courses = self._courses(rng, depts, opts["courses"])
        students = self._students(rng, depts, opts["students"])
        self._users(students, educators, pw_hash)
        regs = self._registrations(rng, courses, educators)
        self._enrollments(rng, students, regs)
        self._settings()

        self.stdout.write(self.style.SUCCESS(
            f"\nSeeded: {len(depts)} departments, {len(courses)} courses, "
            f"{len(educators)} educators, {len(students)} students, "
            f"{len(regs)} registrations."
        ))
        self.stdout.write(self.style.SUCCESS(
            f"Login: any studentId (10000..{10000 + opts['students'] - 1}) "
            f"/ password '{SEED_PASSWORD}'"
        ))
        self.stdout.write(self.style.SUCCESS(
            f"Contended pattern: {CONTENDED_COURSE_CODE} capacity={CONTENDED_CAPACITY}"
        ))

    # ---------- builders ----------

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
            eid = str(50000 + i)
            objs.append(Educator(
                educatorId=eid,
                nameEn=f"Educator {i:03d}",
                nameAr=f"مدرس {i:03d}",
                nationalId=f"29{i:012d}",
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
            courseCode=CONTENDED_COURSE_CODE,
            courseName="University Elective (contended)",
            credits=3, level=1, type="core",
            description="Load-test target course.",
        ))

        for i in range(n - 1):
            level = (i % 4) + 1
            objs.append(Course(
                courseCode=f"{rng.choice(codes)}{level}{i:03d}"[:6],
                courseName=f"Course {i:03d} (L{level})",
                credits=rng.choice([2, 3, 3, 3, 4]),
                level=level,
                type="core" if i % 3 else "specialization",
                description=f"Auto-generated course {i:03d}.",
            ))

        # bulk_create with a PK that is a natural key: dedupe first
        seen, deduped = set(), []
        for c in objs:
            if c.courseCode not in seen:
                seen.add(c.courseCode)
                deduped.append(c)
        Course.objects.bulk_create(deduped, ignore_conflicts=True)
        courses = list(Course.objects.all())

        # department access (M2M)
        for c in courses:
            if c.courseCode == CONTENDED_COURSE_CODE:
                c.departments.set([depts["GP"]])
            else:
                picks = rng.sample(codes, rng.choice([1, 1, 2]))
                c.departments.set([depts[p] for p in picks])

        # prerequisite chains: a level-N course may require a level-(N-1) course
        by_level = {}
        for c in courses:
            by_level.setdefault(c.level, []).append(c)
        for c in courses:
            if c.courseCode == CONTENDED_COURSE_CODE:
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
            # level >= 1 so views.py:515 grants every student GP access
            level = (i % 4) + 1
            objs.append(Student(
                studentId=str(10000 + i),
                nameEn=f"Student {i:04d}",
                nameAr=f"طالب {i:04d}",
                nationalId=f"30{i:012d}",
                department=depts[codes[i % len(codes)]],
                level=level,
                earnedHours=level * 30,
                dateOfBirth="2003-01-01",
                address=f"{i} University Road",
                email=f"student{i:04d}@university.edu",
                phone=f"0111{i:07d}",
                Gender="male" if i % 2 else "female",
                nationality="Egyptian",
                status="active",
            ))
        Student.objects.bulk_create(objs, ignore_conflicts=True, batch_size=500)
        self.stdout.write(f"  students: {len(objs)}")
        return list(Student.objects.all())

    def _users(self, students, educators, pw_hash):
        # Groups the current UserCreateView expects to exist (views.py:222)
        for name in ("Student", "Educator"):
            Group.objects.get_or_create(name=name)
        student_group = Group.objects.get(name="Student")
        educator_group = Group.objects.get(name="Educator")

        existing = set(User.objects.values_list("username", flat=True))
        new = [
            User(username=s.studentId, password=pw_hash, is_active=True)
            for s in students if s.studentId not in existing
        ] + [
            User(username=e.educatorId, password=pw_hash, is_active=True)
            for e in educators if e.educatorId not in existing
        ]
        User.objects.bulk_create(new, batch_size=500)

        sids = {s.studentId for s in students}
        through = User.groups.through
        links = []
        for u in User.objects.filter(is_superuser=False).only("id", "username"):
            gid = student_group.id if u.username in sids else educator_group.id
            links.append(through(user_id=u.id, group_id=gid))
        through.objects.bulk_create(links, ignore_conflicts=True, batch_size=500)
        self.stdout.write(f"  users: {len(new)}")

    def _registrations(self, rng, courses, educators):
        regs, patterns = [], []

        contended = next(c for c in courses if c.courseCode == CONTENDED_COURSE_CODE)
        regs.append(Registration(course=contended, group_number=1,
                                 capacity=CONTENDED_CAPACITY, is_active=True))

        others = [c for c in courses if c.courseCode != CONTENDED_COURSE_CODE]
        for c in others:
            for g in range(1, rng.choice([1, 2, 2, 3]) + 1):
                regs.append(Registration(course=c, group_number=g,
                                         capacity=rng.choice([40, 60, 60, 80]),
                                         is_active=True))
        Registration.objects.bulk_create(regs, ignore_conflicts=True, batch_size=500)
        regs = list(Registration.objects.select_related("course").all())

        for r in regs:
            is_contended = r.course.courseCode == CONTENDED_COURSE_CODE
            # One lecture everyone attends, plus a lab or tutorial section.
            patterns.append(SchedulePattern(
                registration=r, pattern_name="Main Lecture", pattern_type="LEC",
                capacity=CONTENDED_CAPACITY if is_contended else r.capacity,
            ))
            if not is_contended:
                kind = rng.choice(["LAB", "TUT"])
                for s in range(1, rng.choice([1, 2, 2]) + 1):
                    patterns.append(SchedulePattern(
                        registration=r, pattern_name=f"{kind} {s}",
                        pattern_type=kind, capacity=max(10, r.capacity // 2),
                    ))
        SchedulePattern.objects.bulk_create(patterns, ignore_conflicts=True, batch_size=500)

        slots = []
        for p in SchedulePattern.objects.select_related("registration").all():
            day = rng.randint(0, 5)
            start = rng.randint(1, 9)
            slots.append(TimeSlot(
                pattern=p, educator=rng.choice(educators), day=day,
                start_period=start, end_period=start + rng.choice([1, 2]),
                location=f"Hall {rng.randint(1, 40)}",
            ))
        TimeSlot.objects.bulk_create(slots, ignore_conflicts=True, batch_size=500)

        self.stdout.write(f"  registrations: {len(regs)}  "
                          f"patterns: {len(patterns)}  timeslots: {len(slots)}")
        return regs

    def _enrollments(self, rng, students, regs):
        """
        Historic + current enrollments, so transcript and educator-roster
        endpoints have realistic volume to be slow against.

        Note how much work this is: because AcademicYear and Semester are
        per-student rows, representing ONE semester for 2000 students needs
        2000 Semester rows matched by string comparison. That is the schema
        flaw the schema rewrite removes, and it is visible right here in
        the fixture.
        """
        eligible = [r for r in regs if r.course.courseCode != CONTENDED_COURSE_CODE]
        by_reg_patterns = {}
        for p in SchedulePattern.objects.all():
            by_reg_patterns.setdefault(p.registration_id, []).append(p)

        years, sems = [], []
        for s in students:
            for yname in ("2023-2024", "2024-2025"):
                years.append(AcademicYear(student=s, yearName=yname))
        AcademicYear.objects.bulk_create(years, batch_size=1000)

        year_map = {}
        for ay in AcademicYear.objects.select_related("student").all():
            year_map[(ay.student_id, ay.yearName)] = ay

        for s in students:
            sems.append(Semester(academicYear=year_map[(s.studentId, "2023-2024")],
                                 semesterName="fall"))
            sems.append(Semester(academicYear=year_map[(s.studentId, "2023-2024")],
                                 semesterName="spring"))
            sems.append(Semester(academicYear=year_map[(s.studentId, "2024-2025")],
                                 semesterName="fall"))
        Semester.objects.bulk_create(sems, batch_size=1000)

        sem_map = {}
        for sem in Semester.objects.select_related("academicYear").all():
            key = (sem.academicYear.student_id, sem.academicYear.yearName, sem.semesterName)
            sem_map[key] = sem

        GRADES = ["A", "A-", "B+", "B", "B-", "C+", "C", "C-", "D+", "D", "F"]
        enrollments, links = [], []
        through = Enrollment.selected_patterns.through

        for s in students:
            taken = set()
            for yname, sname, graded in (("2023-2024", "fall", True),
                                         ("2023-2024", "spring", True),
                                         ("2024-2025", "fall", False)):
                sem = sem_map[(s.studentId, yname, sname)]
                picks = rng.sample(eligible, 5)
                for r in picks:
                    if r.course_id in taken:
                        continue
                    taken.add(r.course_id)
                    e = Enrollment(student=s, registration=r, semester=sem)
                    if graded:
                        g = rng.choice(GRADES)
                        e.letterGrade = g
                        e.coursework = rng.randint(20, 50)
                        e.exam = rng.randint(15, 50)
                        e.total = e.coursework + e.exam
                        # numericGrade holds the percentage directly. This is
                        # what overflowed the original numeric(3,2) column
                        # (defect #7) the moment it met a real database.
                        e.numericGrade = e.total
                    enrollments.append(e)
        Enrollment.objects.bulk_create(enrollments, batch_size=1000)

        for e in Enrollment.objects.only("id", "registration_id").iterator(chunk_size=2000):
            pats = by_reg_patterns.get(e.registration_id, [])
            for p in pats[:2]:
                links.append(through(enrollment_id=e.id, schedulepattern_id=p.id))
        through.objects.bulk_create(links, ignore_conflicts=True, batch_size=2000)

        self.stdout.write(f"  academic years: {len(years)}  semesters: {len(sems)}  "
                          f"enrollments: {len(enrollments)}  pattern links: {len(links)}")

    def _settings(self):
        GlobalSettings.objects.all().delete()
        GlobalSettings.objects.create(
            pk=1, current_academic_year="2024-2025",
            current_semester="fall", registration_open=True,
        )
        self.stdout.write("  global settings: registration_open=True")
