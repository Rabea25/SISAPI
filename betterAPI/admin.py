from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from .models import (
    User,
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


@admin.register(Term)
class TermAdmin(admin.ModelAdmin):
    list_display = ("__str__", "year_start", "season", "is_current",
                    "registration_open", "max_credit_hours")
    list_filter = ("season", "is_current", "registration_open")


@admin.register(Department)
class DepartmentAdmin(admin.ModelAdmin):
    list_display = ("code", "name")
    search_fields = ("code", "name")


@admin.register(Student)
class StudentAdmin(admin.ModelAdmin):
    list_display = ("student_id", "name_en", "department", "level", "earned_hours", "status")
    list_filter = ("department", "level", "status")
    search_fields = ("student_id", "name_en", "name_ar", "email")
    list_select_related = ("department",)


@admin.register(Educator)
class EducatorAdmin(admin.ModelAdmin):
    list_display = ("educator_id", "name_en", "type", "department")
    list_filter = ("type", "department")
    search_fields = ("educator_id", "name_en", "name_ar", "email")
    list_select_related = ("department",)


@admin.register(Course)
class CourseAdmin(admin.ModelAdmin):
    list_display = ("course_code", "course_name", "credits", "level", "type")
    list_filter = ("level", "type", "departments")
    search_fields = ("course_code", "course_name")
    filter_horizontal = ("prerequisites", "departments")


@admin.register(StudentTermRecord)
class StudentTermRecordAdmin(admin.ModelAdmin):
    list_display = ("student", "term", "gpa", "cgpa", "registered_hours", "earned_hours")
    list_filter = ("term",)
    search_fields = ("student__student_id", "student__name_en")
    list_select_related = ("student", "term")


class SchedulePatternInline(admin.TabularInline):
    model = SchedulePattern
    extra = 0
    readonly_fields = ("seats_taken",)


@admin.register(Registration)
class RegistrationAdmin(admin.ModelAdmin):
    list_display = ("__str__", "course", "term", "group_number", "is_active")
    list_filter = ("term", "is_active")
    search_fields = ("course__course_code", "course__course_name")
    list_select_related = ("course", "term")
    inlines = [SchedulePatternInline]


@admin.register(SchedulePattern)
class SchedulePatternAdmin(admin.ModelAdmin):
    list_display = ("__str__", "pattern_type", "capacity", "seats_taken", "seats_remaining")
    list_filter = ("pattern_type", "registration__term")
    search_fields = ("pattern_name", "registration__course__course_code")
    list_select_related = ("registration__course",)
    # seats_taken is maintained by the registration service's conditional
    # UPDATE. Editing it by hand here would let an admin walk straight past
    # the capacity check.
    readonly_fields = ("seats_taken",)


@admin.register(TimeSlot)
class TimeSlotAdmin(admin.ModelAdmin):
    list_display = ("__str__", "day", "start_period", "end_period", "location", "educator")
    list_filter = ("day", "educator")
    list_select_related = ("pattern__registration__course", "educator")


@admin.register(Enrollment)
class EnrollmentAdmin(admin.ModelAdmin):
    list_display = ("student", "registration", "attempt_number", "counts_toward_gpa",
                    "letter_grade", "total")
    list_filter = ("registration__term", "letter_grade", "counts_toward_gpa")
    search_fields = ("student__student_id", "student__name_en",
                     "registration__course__course_code")
    list_select_related = ("student", "registration__course", "registration__term")
    filter_horizontal = ("selected_patterns",)


@admin.register(GradeAuditLog)
class GradeAuditLogAdmin(admin.ModelAdmin):
    list_display = ("enrollment", "changed_by", "changed_at",
                    "old_letter", "new_letter")
    list_filter = ("changed_at",)
    search_fields = ("enrollment__student__student_id",)
    list_select_related = ("enrollment__student", "changed_by")
    # Append-only: an audit trail an admin can edit is not an audit trail.
    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    list_display = ("username", "role", "student", "educator",
                    "must_change_password", "is_staff")
    list_filter = ("role", "must_change_password", "is_staff", "is_superuser")
    search_fields = ("username",)
    list_select_related = ("student", "educator")
    fieldsets = BaseUserAdmin.fieldsets + (
        ("SIS profile", {"fields": ("role", "student", "educator",
                                    "must_change_password")}),
    )
    add_fieldsets = BaseUserAdmin.add_fieldsets + (
        ("SIS profile", {"fields": ("role", "student", "educator")}),
    )
