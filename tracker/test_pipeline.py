from unittest.mock import patch

from django.http import HttpResponse
from django.test import TestCase
from django.urls import reverse

from .models import User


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

    def test_all_student_stages_can_open_mock_practice(self):
        for stage, _ in User.PIPELINE_STAGES:
            with self.subTest(stage=stage):
                self.student.pipeline_stage = stage
                self.student.save(update_fields=["pipeline_stage"])
                with patch(
                    "tracker.views.mock.check_health",
                    return_value={"status": "up", "message": "Available"},
                ):
                    health_response = self.client.get(reverse("student_mock_interview_health"))
                with patch("tracker.views.mock.render", return_value=HttpResponse()):
                    response = self.client.get(reverse("student_mock_interview"))

                self.assertTrue(self.student.can_take_mocks)
                self.assertEqual(health_response.status_code, 200)
                self.assertEqual(response.status_code, 200)


