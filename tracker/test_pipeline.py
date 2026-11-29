import json
from unittest.mock import patch

from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.http import HttpResponse
from django.test import RequestFactory, TestCase
from django.urls import reverse
from django.utils import timezone

from .models import (
    PlacementTeam,
    StudentTeamAssignment,
    TeamChatMessage,
    User,
    Group,
    Interview,
    InterviewRound,
)


class PipelineStageAccessTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user("pipeline-admin", password="test-pass", is_admin=True)
        self.student = User.objects.create_user("pipeline-student", password="test-pass", is_student=True)
        self.client.force_login(self.student)

    def test_learning_student_cannot_add_interviews(self):
        response = self.client.get(reverse("student_interview_add"))

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], reverse("student_interviews"))

    def test_interview_and_offer_stages_can_open_interview_form(self):
        for stage in (User.STAGE_INTERVIEW, User.STAGE_OFFER):
            with self.subTest(stage=stage):
                self.student.pipeline_stage = stage
                self.student.save(update_fields=["pipeline_stage"])
                with patch("tracker.views.interviews.render", return_value=HttpResponse()):
                    response = self.client.get(reverse("student_interview_add"))
                self.assertEqual(response.status_code, 200)

    def test_interview_stage_cannot_start_mock_or_run_health_check(self):
        self.student.pipeline_stage = User.STAGE_INTERVIEW
        self.student.save(update_fields=["pipeline_stage"])

        question_response = self.client.post(
            reverse("student_mock_interview_ai"),
            data=json.dumps({"action": "question", "consent": True}),
            content_type="application/json",
        )
        health_response = self.client.get(reverse("student_mock_interview_health"))

        self.assertEqual(question_response.status_code, 403)
        self.assertEqual(health_response.status_code, 403)


class PlacementTeamTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_user("team-admin", password="test-pass", is_admin=True)
        cls.alice = User.objects.create_user(
            "team-alice", password="test-pass", is_student=True,
            pipeline_stage=User.STAGE_INTERVIEW,
        )
        cls.bob = User.objects.create_user(
            "team-bob", password="test-pass", is_student=True,
            pipeline_stage=User.STAGE_OFFER,
        )
        cls.loki = PlacementTeam.objects.get(slug="loki")
        cls.ges = PlacementTeam.objects.get(slug="ges")

    def test_student_can_only_access_assigned_team_chat(self):
        StudentTeamAssignment.objects.create(team=self.loki, student=self.alice)
        request = RequestFactory().get("/")
        request.user = self.alice
        from .views.pipeline import _chat_team_for_user

        self.assertEqual(_chat_team_for_user(request, self.loki.slug), self.loki)
        with self.assertRaises(PermissionDenied):
            _chat_team_for_user(request, self.ges.slug)

    def test_chat_post_is_shared_and_attached_to_the_assigned_team(self):
        StudentTeamAssignment.objects.create(team=self.loki, student=self.alice)
        self.client.force_login(self.alice)

        response = self.client.post(
            reverse("team_chat_messages", args=[self.loki.slug]),
            {"body": "Interview prep at 3 PM"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(TeamChatMessage.objects.get().team, self.loki)
        self.assertTrue(response.json()["message"]["is_mine"])

    def test_student_can_have_only_one_placement_team(self):
        StudentTeamAssignment.objects.create(team=self.loki, student=self.alice)

        with self.assertRaises(IntegrityError), transaction.atomic():
            StudentTeamAssignment.objects.create(team=self.ges, student=self.alice)

    def test_team_message_poll_is_scoped_to_selected_team(self):
        StudentTeamAssignment.objects.create(team=self.loki, student=self.alice)
        StudentTeamAssignment.objects.create(team=self.ges, student=self.bob)
        TeamChatMessage.objects.create(team=self.loki, sender=self.alice, body="Loki only")
        self.client.force_login(self.admin)

        response = self.client.get(reverse("team_chat_messages", args=[self.ges.slug]))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["messages"], [])

    def test_admin_can_assign_an_unassigned_interview_student(self):
        self.client.force_login(self.admin)

        response = self.client.post(reverse("admin_team_tracker"), {
            "team": self.loki.slug,
            "action": "assign",
            "student_ids": [str(self.alice.pk)],
        })

        self.assertEqual(response.status_code, 302)
        assignment = StudentTeamAssignment.objects.get(student=self.alice)
        self.assertEqual(assignment.team, self.loki)
        self.assertEqual(assignment.assigned_by, self.admin)

    def test_tracker_shows_only_selected_team_interviews_and_feedback(self):
        group = Group.objects.create(name="Team batch", admin=self.admin)
        StudentTeamAssignment.objects.create(team=self.loki, student=self.alice)
        StudentTeamAssignment.objects.create(team=self.ges, student=self.bob)
        for student in (self.alice, self.bob):
            interview = Interview.objects.create(
                student=student, group=group, company_name="Example",
                role="Developer", date_of_interview=timezone.localdate(),
            )
            InterviewRound.objects.create(
                interview=interview, round_number=1, description="Technical",
                feedback="Feedback",
            )
        self.client.force_login(self.admin)
        with patch("tracker.views.pipeline.render", return_value=HttpResponse()) as render:
            response = self.client.get(reverse("admin_team_tracker"), {"team": self.loki.slug})

        self.assertEqual(response.status_code, 200)
        context = render.call_args.args[2]
        self.assertEqual([student.pk for student in context["roster"]], [self.alice.pk])
        self.assertEqual([interview.student_id for interview in context["upcoming_interviews"]], [self.alice.pk])
        self.assertEqual([rnd.interview.student_id for rnd in context["feedback_rounds"]], [self.alice.pk])

    def test_admin_can_update_stage_before_team_assignment(self):
        self.client.force_login(self.admin)

        response = self.client.post(reverse("admin_team_tracker"), {
            "team": self.loki.slug,
            "action": "stage",
            "student_id": self.alice.pk,
            "pipeline_stage": User.STAGE_MOCK,
        })

        self.assertEqual(response.status_code, 302)
        self.alice.refresh_from_db()
        self.assertEqual(self.alice.pipeline_stage, User.STAGE_MOCK)
