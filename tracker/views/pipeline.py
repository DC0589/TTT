from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Avg, Count, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from ..models import (
    Interview,
    InterviewRound,
    PlacementTeam,
    StudentTeamAssignment,
    TeamChatMessage,
    User,
)
from ..permissions import admin_required

ASSIGNABLE_STAGES = (User.STAGE_INTERVIEW, User.STAGE_OFFER)


@admin_required
def admin_team_tracker(request):
    teams = list(PlacementTeam.objects.all())
    if not teams:
        return render(request, "tracker/admin/team_tracker.html", {
            "teams": teams,
            "team": None,
            "stage_choices": User.PIPELINE_STAGES,
        })

    team_slug = request.POST.get("team", "") if request.method == "POST" else request.GET.get("team", "")
    team = get_object_or_404(PlacementTeam, slug=team_slug) if team_slug else teams[0]

    if request.method == "POST":
        action = request.POST.get("action")
        if action == "assign":
            raw_ids = request.POST.getlist("student_ids")
            try:
                student_ids = list(dict.fromkeys(int(value) for value in raw_ids))
            except ValueError:
                messages.error(request, "Select valid students to assign.")
                return _team_tracker_redirect(team)
            if not student_ids or len(student_ids) != len(raw_ids):
                messages.error(request, "Select one or more eligible students.")
                return _team_tracker_redirect(team)

            try:
                with transaction.atomic():
                    students = list(User.objects.select_for_update(of=("self",)).filter(
                        pk__in=student_ids,
                        is_student=True,
                        pipeline_stage__in=ASSIGNABLE_STAGES,
                        team_assignment__isnull=True,
                    ))
                    if len(students) != len(student_ids):
                        messages.error(request, "One or more students are no longer eligible or already belong to a team.")
                    else:
                        StudentTeamAssignment.objects.bulk_create([
                            StudentTeamAssignment(team=team, student=student, assigned_by=request.user)
                            for student in students
                        ])
                        messages.success(request, f"Assigned {len(students)} student(s) to {team.name}.")
            except IntegrityError:
                messages.error(request, "A student was assigned to another team at the same time. Refresh and try again.")
            return _team_tracker_redirect(team)

        if action == "move":
            assignment = get_object_or_404(
                StudentTeamAssignment.objects.select_related("student"),
                team=team,
                student_id=request.POST.get("student_id"),
            )
            target_team = get_object_or_404(PlacementTeam, slug=request.POST.get("target_team"))
            assignment.team = target_team
            assignment.assigned_by = request.user
            assignment.save(update_fields=["team", "assigned_by"])
            messages.success(request, f"Moved {assignment.student.username} to {target_team.name}.")
            return _team_tracker_redirect(target_team)

        if action == "remove":
            assignment = get_object_or_404(
                StudentTeamAssignment,
                team=team,
                student_id=request.POST.get("student_id"),
            )
            student_name = assignment.student.username
            assignment.delete()
            messages.success(request, f"Removed {student_name} from {team.name}.")
            return _team_tracker_redirect(team)

        if action == "stage":
            student = get_object_or_404(
                User.objects.filter(
                    Q(team_assignment__team=team) | Q(team_assignment__isnull=True)
                ),
                is_student=True,
                pk=request.POST.get("student_id"),
            )
            stage = request.POST.get("pipeline_stage")
            if stage not in dict(User.PIPELINE_STAGES):
                messages.error(request, "Select a valid student stage.")
            else:
                student.pipeline_stage = stage
                student.save(update_fields=["pipeline_stage"])
                messages.success(request, f"Updated {student.username}'s stage.")
            return _team_tracker_redirect(team)

        messages.error(request, "That team action is not supported.")
        return _team_tracker_redirect(team)

    roster = User.objects.filter(
        is_student=True,
        team_assignment__team=team,
    ).annotate(
        mock_count=Count("mock_interview_sessions", distinct=True),
        mock_avg=Avg("mock_interview_sessions__rating"),
        interview_count=Count("interviews", distinct=True),
    ).order_by("username")
    student_ids = StudentTeamAssignment.objects.filter(
        team=team
    ).values_list("student_id", flat=True)
    upcoming_interviews = Interview.objects.filter(
        student_id__in=student_ids,
        date_of_interview__gte=timezone.localdate(),
    ).select_related("student", "status").order_by(
        "date_of_interview", "time_of_interview", "company_name"
    )[:20]
    feedback_rounds = InterviewRound.objects.filter(
        interview__student_id__in=student_ids,
    ).exclude(feedback="").select_related(
        "interview", "interview__student"
    ).order_by("-interview__date_of_interview", "-round_number")[:20]
    eligible_students = User.objects.filter(
        is_student=True,
        pipeline_stage__in=ASSIGNABLE_STAGES,
        team_assignment__isnull=True,
    ).order_by("username")
    unassigned_page = Paginator(
        User.objects.filter(is_student=True, team_assignment__isnull=True).order_by("username"),
        50,
    ).get_page(request.GET.get("page"))
    return render(request, "tracker/admin/team_tracker.html", {
        "teams": teams,
        "team": team,
        "roster": roster,
        "eligible_students": eligible_students,
        "unassigned_page": unassigned_page,
        "upcoming_interviews": upcoming_interviews,
        "feedback_rounds": feedback_rounds,
        "stage_choices": User.PIPELINE_STAGES,
        "team_chat_url": reverse("team_chat", args=[team.slug]),
    })


def _team_tracker_redirect(team):
    return redirect(f"{reverse('admin_team_tracker')}?team={team.slug}")


def _chat_team_for_user(request, team_slug):
    team = get_object_or_404(PlacementTeam, slug=team_slug)
    if request.user.is_admin:
        return team
    if request.user.is_student and StudentTeamAssignment.objects.filter(
        team=team, student=request.user
    ).exists():
        return team
    raise PermissionDenied


@login_required
def team_chat(request, team_slug):
    team = _chat_team_for_user(request, team_slug)
    chat_messages = list(
        TeamChatMessage.objects.filter(team=team).select_related("sender").order_by("-id")[:50]
    )
    chat_messages.reverse()
    return render(request, "tracker/team_chat.html", {
        "team": team,
        "chat_messages": chat_messages,
        "latest_message_id": chat_messages[-1].pk if chat_messages else 0,
    })


@login_required
@require_http_methods(["GET", "POST"])
def team_chat_messages(request, team_slug):
    team = _chat_team_for_user(request, team_slug)
    if request.method == "POST":
        body = request.POST.get("body", "").strip()
        if not body:
            return JsonResponse({"error": "Message cannot be empty."}, status=400)
        if len(body) > 2000:
            return JsonResponse({"error": "Messages must be 2000 characters or fewer."}, status=400)
        chat_message = TeamChatMessage.objects.create(
            team=team, sender=request.user, body=body,
        )
        return JsonResponse({"message": _serialize_chat_message(chat_message, request.user)})

    try:
        after_id = max(0, int(request.GET.get("after", "0")))
    except ValueError:
        return JsonResponse({"error": "Invalid message cursor."}, status=400)
    chat_messages = TeamChatMessage.objects.filter(
        team=team, pk__gt=after_id,
    ).select_related("sender").order_by("id")[:100]
    return JsonResponse({
        "messages": [
            _serialize_chat_message(chat_message, request.user)
            for chat_message in chat_messages
        ],
    })


def _serialize_chat_message(chat_message, viewer):
    sender_name = chat_message.sender.get_full_name().strip() or chat_message.sender.username
    return {
        "id": chat_message.pk,
        "sender": sender_name,
        "is_mine": chat_message.sender_id == viewer.pk,
        "body": chat_message.body,
        "created_at": timezone.localtime(chat_message.created_at).strftime("%b %d, %I:%M %p"),
    }
