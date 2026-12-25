"""Lock student accounts after INACTIVITY_LOCK_DAYS inactive working days."""
from datetime import timedelta

from django.conf import settings
from django.db.models import Max, Q
from django.db.models.functions import Coalesce, Greatest
from django.utils import timezone

from ..models import GroupMembership, LeaveRequest, LoginLog, StudentBreak, User

LOCKED_MESSAGE = (
    "Your account is locked because you did not use a desktop or laptop for {days} working days. "
    "Please contact your administrator or HR to unlock it."
)

DESKTOP_MARKERS = ("windows nt", "macintosh", "x11", "linux", "cros")
NON_DESKTOP_MARKERS = (
    "mobile", "android", "iphone", "ipad", "ipod", "tablet", "kindle", "silk",
    "playbook", "windows phone", "iemobile", "opera mini", "opera mobi",
)


def desktop_login_filter(prefix=""):
    """Recognize desktop browser user agents; ambiguous or missing agents do not count."""
    field = f"{prefix}user_agent__icontains"
    desktop = Q()
    for marker in DESKTOP_MARKERS:
        desktop |= Q(**{field: marker})
    non_desktop = Q()
    for marker in NON_DESKTOP_MARKERS:
        non_desktop |= Q(**{field: marker})
    return desktop & ~non_desktop


def inactivity_limit():
    return timedelta(days=settings.INACTIVITY_LOCK_DAYS)


def locked_message():
    return LOCKED_MESSAGE.format(days=settings.INACTIVITY_LOCK_DAYS)


def last_activity(user):
    """Most recent desktop activity, unlock or account creation."""
    seen = LoginLog.objects.filter(desktop_login_filter(), user=user).aggregate(
        latest=Max("last_seen")
    )["latest"]
    return max(t for t in (user.date_joined, user.unlocked_at, seen) if t)


def lock(user):
    user.is_locked = True
    user.locked_at = timezone.now()
    user.save(update_fields=["is_locked", "locked_at"])


def _owner_admin_ids(student):
    admin_ids = set(student.student_groups.values_list("admin_id", flat=True))
    creator = student.created_by
    if creator:
        if creator.is_admin:
            admin_ids.add(creator.pk)
        elif creator.created_by_id:
            admin_ids.add(creator.created_by_id)
    return {
        admin.shares_data_with_id or admin.pk
        for admin in User.objects.filter(pk__in=admin_ids, is_admin=True).only(
            "pk", "shares_data_with_id"
        )
    }


def _date_range(start, end):
    day = start
    while day <= end:
        yield day
        day += timedelta(days=1)


def _inactive_working_days(student, last_active, now):
    first_day = timezone.localdate(last_active) + timedelta(days=1)
    last_day = timezone.localdate(now)
    if first_day > last_day:
        return 0

    excluded = set()
    for start, end in LeaveRequest.objects.filter(
        student=student,
        status=LeaveRequest.APPROVED,
        start_date__lte=last_day,
        end_date__gte=first_day,
    ).values_list("start_date", "end_date"):
        excluded.update(_date_range(max(start, first_day), min(end, last_day)))

    owner_ids = _owner_admin_ids(student)
    if owner_ids:
        for start, end in StudentBreak.objects.filter(
            admin_id__in=owner_ids,
            start_date__lte=last_day,
            end_date__gte=first_day,
        ).values_list("start_date", "end_date"):
            excluded.update(_date_range(max(start, first_day), min(end, last_day)))

    return sum(
        day.weekday() < 5 and day not in excluded
        for day in _date_range(first_day, last_day)
    )


def _has_exceeded_inactivity(student, last_active, now):
    return _inactive_working_days(student, last_active, now) >= settings.INACTIVITY_LOCK_DAYS


def is_staff_batch_student(user):
    """Students assigned to the batch named Staff are exempt from inactivity locking."""
    if not user.is_student:
        return False
    return GroupMembership.objects.filter(
        student=user,
        group__admin__is_admin=True,
        group__name__iexact="Staff",
    ).exists()


def lock_if_inactive(user, now=None):
    """Lock a student after enough inactive working days. Returns whether it is locked."""
    if not user.is_student or user.is_admin or user.is_hr:
        return False
    if is_staff_batch_student(user):
        if user.is_locked:
            unlock(user)
        return False
    if user.is_locked:
        return True
    now = now or timezone.now()
    if _has_exceeded_inactivity(user, last_activity(user), now):
        lock(user)
        return True
    return False


def lock_inactive_students():
    """Lock inactive students, excluding weekends and approved/scheduled leave."""
    now = timezone.now()
    batch_locked_students = User.objects.filter(
        is_student=True,
        is_locked=True,
        memberships__group__admin__is_admin=True,
        memberships__group__name__iexact="Staff",
    ).distinct()
    for student in batch_locked_students:
        unlock(student)

    staff_batch_student_ids = GroupMembership.objects.filter(
        group__admin__is_admin=True,
        group__name__iexact="Staff",
    ).values("student_id")
    candidates = (
        User.objects.filter(is_student=True, is_admin=False, is_hr=False, is_locked=False)
        .exclude(pk__in=staff_batch_student_ids)
        .annotate(
            latest_seen=Max(
                "login_logs__last_seen", filter=desktop_login_filter("login_logs__")
            ),
            last_active=Greatest(
                "date_joined",
                Coalesce("unlocked_at", "date_joined"),
                Coalesce("latest_seen", "date_joined"),
            ),
        )
        .filter(last_active__lte=now - timedelta(days=1))
    )
    stale_ids = [
        student.pk
        for student in candidates
        if _has_exceeded_inactivity(student, student.last_active, now)
    ]
    return User.objects.filter(pk__in=stale_ids).update(is_locked=True, locked_at=now)


def unlock(user):
    user.is_locked = False
    user.locked_at = None
    user.unlocked_at = timezone.now()
    user.save(update_fields=["is_locked", "locked_at", "unlocked_at"])


def managed_students(staff):
    """Students an admin or HR user may unlock."""
    if staff.is_admin:
        return User.objects.filter(is_student=True).filter(
            Q(memberships__group__admin=staff.data_owner)
            | Q(created_by__in=staff.team_ids)
            | Q(created_by__created_by__in=staff.team_ids)
        ).distinct()
    if staff.created_by_id:
        return User.objects.filter(is_student=True).filter(
            Q(created_by=staff) | Q(memberships__group__admin=staff.data_owner)
        ).distinct()
    return User.objects.filter(is_student=True, created_by=staff)
