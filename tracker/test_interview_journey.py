from datetime import date

from django.test import TestCase
from django.urls import reverse

from .models import Group, GroupMembership, Interview, InterviewRound, InterviewStatus, User


class InterviewJourneyTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_user("journey-admin", is_admin=True)
        cls.student = User.objects.create_user(
            "journey-student", is_student=True, pipeline_stage=User.STAGE_INTERVIEW
        )
        cls.other = User.objects.create_user("journey-other", is_student=True)
        cls.group = Group.objects.create(name="Journey batch", admin=cls.admin)
        GroupMembership.objects.create(group=cls.group, student=cls.student)

    def setUp(self):
        self.client.force_login(self.student)
        self.data = {
            "group": self.group.pk, "company_name": "Example", "role": "Developer",
            "date_of_interview": "2026-01-02", "hr_name": "Example recruiter",
            "hr_contact_number": "9876543210",
            "first_round_type": "other",
            "first_round_description": "Client round", "round_count": "3",
            "round_2_type": "other", "round_2_description": "Casual manager discussion",
            "round_3_type": "",
        }

    def create_interview(self):
        response = self.client.post(reverse("student_interview_add"), self.data)
        self.assertEqual(response.status_code, 302)
        return Interview.objects.get(student=self.student)

    def test_create_planned_rounds_with_custom_names_and_render_progress(self):
        interview = self.create_interview()
        rounds = list(interview.rounds.all())
        self.assertEqual([r.description for r in rounds], [
            "Client round", "Casual manager discussion", "Round 3 (details not set)",
        ])
        self.assertEqual(rounds[0].scheduled_date, date(2026, 1, 2))
        self.assertIsNone(rounds[1].scheduled_date)
        rounds[0].status = InterviewRound.CLEARED
        rounds[0].save(update_fields=["status"])
        rounds[1].status = InterviewRound.REJECTED
        rounds[1].save(update_fields=["status"])
        response = self.client.get(reverse("student_interview_detail", args=[interview.pk]))
        self.assertContains(response, "2 of 3 rounds completed")
        self.assertContains(response, "Casual manager discussion")
        self.client.force_login(self.admin)
        staff_response = self.client.get(reverse("admin_interview_detail", args=[interview.pk]))
        self.assertContains(staff_response, "2 of 3 rounds completed")

    def test_interview_list_shows_search_filters_and_round_progress(self):
        interview = self.create_interview()
        first_round = interview.rounds.first()
        first_round.status = InterviewRound.CLEARED
        first_round.save(update_fields=["status"])

        response = self.client.get(reverse("student_interviews"))

        self.assertContains(response, 'id="interview-search"')
        self.assertContains(response, 'id="interview-status-filter"')
        self.assertContains(response, "1 of 3 rounds completed")
        self.assertContains(response, "Casual manager discussion")
        self.assertContains(response, 'data-status="in-progress"')

    def test_setup_defaults_batch_and_requires_hr_name(self):
        response = self.client.get(reverse("student_interview_add"))

        self.assertEqual(response.context["form"]["group"].value(), self.group.pk)
        self.assertTrue(response.context["form"].fields["hr_name"].required)
        self.assertContains(response, 'aria-labelledby="optional-details-title"')
        self.assertContains(response, 'name="job_posting_url"')
        self.assertRegex(
            response.content.decode(),
            r'<select[^>]*name="round_2_type"[^>]*class="form-control"',
        )

        data = {**self.data, "hr_name": ""}
        response = self.client.post(reverse("student_interview_add"), data)

        self.assertEqual(response.status_code, 200)
        self.assertIn("hr_name", response.context["form"].errors)
        self.assertFalse(Interview.objects.filter(student=self.student).exists())

    def test_round_update_ajax_saves_without_changing_detail_route(self):
        interview = self.create_interview()
        rnd = interview.rounds.get(round_number=2)
        detail = self.client.get(reverse("student_interview_detail", args=[interview.pk]))
        self.assertContains(detail, '<dialog id="round-edit-dialog"')
        self.assertContains(detail, 'class="button button-quiet round-edit-button"')
        self.assertNotContains(detail, f'href="/student/rounds/{rnd.pk}/edit/"')
        response = self.client.post(
            reverse("interview_round_edit", args=[rnd.pk]),
            {
                "round_type": "other",
                "description": "Client round",
                "scheduled_date": "2026-01-02",
                "scheduled_time": "12:00",
                "status": "pending",
                "feedback": "",
            },
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["description"], "Client round")
        rnd.refresh_from_db()
        self.assertEqual(rnd.description, "Client round")

    def test_attended_round_can_be_saved_without_a_final_result(self):
        interview = self.create_interview()
        rnd = interview.rounds.first()
        detail = self.client.get(reverse("student_interview_detail", args=[interview.pk]))
        self.assertContains(detail, '<option value="attended">Attended</option>')
        response = self.client.post(
            reverse("interview_round_edit", args=[rnd.pk]),
            {
                "round_type": "other", "description": "Client round",
                "scheduled_date": "2026-01-02", "scheduled_time": "",
                "status": "attended", "feedback": "",
            },
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 200)
        rnd.refresh_from_db()
        self.assertEqual(rnd.status, InterviewRound.ATTENDED)
        self.assertEqual(rnd.badge, "status-in-progress")
        self.assertEqual(interview.journey["completed"], 0)
        self.assertEqual(interview.journey["next"].pk, rnd.pk)
        response = self.client.post(reverse("round_add", args=[interview.pk]), {})
        self.assertEqual(response.status_code, 400)

    def test_calendar_tracks_scheduled_rounds_and_status_changes(self):
        interview = self.create_interview()
        first, second = list(interview.rounds.all())[:2]
        day = first.scheduled_date.isoformat()
        student_url = reverse("student_calendar") + f"?view=day&date={day}"
        admin_url = reverse("admin_calendar") + f"?view=day&date={day}"

        student_calendar = self.client.get(student_url)
        self.assertEqual(len(student_calendar.context["day_events"]), 1)
        self.assertEqual(student_calendar.context["day_events"][0]["status"], "pending")
        self.assertContains(student_calendar, "Client round")
        self.assertNotContains(student_calendar, "Casual manager discussion")
        self.client.force_login(self.admin)
        admin_calendar = self.client.get(admin_url)
        self.assertEqual(len(admin_calendar.context["day_events"]), 1)
        self.assertContains(admin_calendar, "Client round")

        self.client.force_login(self.student)
        response = self.client.post(
            reverse("interview_round_edit", args=[second.pk]),
            {"round_type": "other", "description": "Casual manager discussion", "scheduled_date": day,
             "scheduled_time": "19:10", "status": "pending", "feedback": ""},
        )
        self.assertEqual(response.status_code, 302)
        for url, user in ((student_url, self.student), (admin_url, self.admin)):
            self.client.force_login(user)
            calendar = self.client.get(url)
            self.assertContains(calendar, "Casual manager discussion")
            self.assertContains(calendar, "07:10 PM")
            self.assertEqual([event["status"] for event in calendar.context["day_events"]], ["pending", "pending"])
        other_batch = Group.objects.create(name="Other batch", admin=self.admin)
        filtered = self.client.get(admin_url + f"&batch={other_batch.pk}")
        self.assertNotContains(filtered, "Casual manager discussion")

        self.client.force_login(self.student)
        response = self.client.post(
            reverse("interview_round_edit", args=[second.pk]),
            {"round_type": "other", "description": "Casual manager discussion", "scheduled_date": day,
             "scheduled_time": "19:10", "status": "attended", "feedback": ""},
        )
        self.assertEqual(response.status_code, 302)
        for url, user in ((student_url, self.student), (admin_url, self.admin)):
            self.client.force_login(user)
            calendar = self.client.get(url)
            self.assertEqual(calendar.context["day_events"][1]["status"], "attended")
            self.assertContains(calendar, "07:10 PM")
            self.assertContains(calendar, "Round 2 - Attended")

        self.client.force_login(self.student)
        response = self.client.post(
            reverse("round_update", args=[second.pk]), {"status": "pending", "feedback": ""},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.get(student_url).context["day_events"][1]["status"], "pending")
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(admin_url).context["day_events"][1]["status"], "pending")

    def test_calendar_moves_round_when_schedule_changes(self):
        interview = self.create_interview()
        rnd = interview.rounds.get(round_number=2)
        url = reverse("interview_round_edit", args=[rnd.pk])
        data = {"round_type": "other", "description": "Casual manager discussion",
                "scheduled_date": "2026-01-03", "scheduled_time": "", "status": "pending", "feedback": ""}
        self.assertEqual(self.client.post(url, data).status_code, 302)
        self.assertEqual(self.client.post(url, {**data, "scheduled_date": "2026-01-04",
                                               "scheduled_time": "15:30"}).status_code, 302)
        for user, calendar_name in ((self.student, "student_calendar"), (self.admin, "admin_calendar")):
            self.client.force_login(user)
            calendar_url = reverse(calendar_name)
            self.assertNotContains(self.client.get(calendar_url + "?view=day&date=2026-01-03"),
                                   "Casual manager discussion")
            page = self.client.get(calendar_url + "?view=day&date=2026-01-04")
            self.assertContains(page, "Casual manager discussion")
            self.assertContains(page, "03:30 PM")

    def test_round_update_ajax_returns_validation_errors(self):
        interview = self.create_interview()
        rnd = interview.rounds.get(round_number=2)
        response = self.client.post(
            reverse("interview_round_edit", args=[rnd.pk]),
            {
                "round_type": "other",
                "description": "",
                "scheduled_date": "",
                "scheduled_time": "",
                "status": "cleared",
                "feedback": "",
            },
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("description", response.json()["errors"])
        self.assertIn("feedback", response.json()["errors"])

    def test_final_result_from_journey_returns_to_interview(self):
        interview = self.create_interview()

        response = self.client.post(
            reverse("interview_status", args=[interview.pk]),
            {"final_status": "not-selected", "edit_mode": "1"},
        )

        self.assertRedirects(
            response, reverse("student_interview_detail", args=[interview.pk])
        )
        self.assertEqual(interview.final_status, "not-selected")

    def test_missing_custom_name_and_invalid_count_rejected(self):
        for data in (
            {**self.data, "first_round_description": ""},
            {**self.data, "round_2_description": ""},
            {**self.data, "round_count": "21"},
        ):
            response = self.client.post(reverse("student_interview_add"), data)
            self.assertEqual(response.status_code, 200)
            self.assertFalse(Interview.objects.filter(student=self.student).exists())

    def test_plan_reduction_protects_details_and_expands_empty_rounds(self):
        interview = self.create_interview()
        url = reverse("interview_round_plan", args=[interview.pk])
        response = self.client.post(url, {"round_count": 1})
        self.assertContains(response, "Only empty pending rounds")
        self.assertEqual(interview.rounds.count(), 3)
        self.assertEqual(self.client.post(url, {"round_count": 2}).status_code, 302)
        self.assertEqual(interview.rounds.count(), 2)
        self.assertEqual(self.client.post(url, {"round_count": 4}).status_code, 302)
        self.assertEqual(list(interview.rounds.values_list("round_number", flat=True)), [1, 2, 3, 4])
        self.assertEqual(interview.rounds.get(round_number=4).description, "Round 4 (details not set)")

    def test_edit_opportunity_with_optional_contact_details(self):
        interview = self.create_interview()
        response = self.client.post(reverse("student_interview_edit", args=[interview.pk]), {
            "group": self.group.pk, "company_name": "Example", "role": "Updated role",
            "date_of_interview": "2026-01-02", "hr_name": "Example recruiter",
            "hr_contact_number": "9876543210",
        })
        self.assertEqual(response.status_code, 302)
        interview.refresh_from_db()
        self.assertEqual(interview.role, "Updated role")

    def test_edit_round_custom_name_date_and_result(self):
        interview = self.create_interview()
        rnd = interview.rounds.get(round_number=3)
        url = reverse("interview_round_edit", args=[rnd.pk])
        data = {"round_type": "other", "description": "Client discussion",
                "scheduled_date": "2026-01-02", "scheduled_time": "12:00",
                "status": "cleared", "feedback": "Went well"}
        self.assertEqual(self.client.post(url, data).status_code, 302)
        rnd.refresh_from_db()
        self.assertEqual((rnd.description, rnd.status, rnd.feedback), ("Client discussion", "cleared", "Went well"))
        self.assertContains(self.client.post(url, {**data, "description": ""}), "Enter a name")
        self.assertContains(self.client.post(url, {**data, "feedback": ""}), "Add your feedback")

    def test_early_rejection_does_not_change_rounds(self):
        interview = self.create_interview()
        first = interview.rounds.first()
        first.status = InterviewRound.REJECTED
        first.save(update_fields=["status"])
        self.client.post(reverse("interview_status", args=[interview.pk]), {"final_status": "not-selected"})
        self.assertEqual(InterviewStatus.objects.get(interview=interview).final_status, "not-selected")
        self.assertEqual(list(interview.rounds.values_list("status", flat=True)), ["rejected", "pending", "pending"])
        last = interview.rounds.last()
        self.client.post(reverse("round_update", args=[last.pk]), {"status": "pending", "feedback": ""})
        self.assertTrue(InterviewStatus.objects.filter(interview=interview, final_status="not-selected").exists())

    def test_selected_requires_cleared_rounds_and_offer_does_not_rewrite_rounds(self):
        interview = self.create_interview()
        self.client.post(reverse("interview_status", args=[interview.pk]), {"final_status": "selected"})
        self.assertFalse(InterviewStatus.objects.filter(interview=interview).exists())
        self.client.post(reverse("student_interview_quick", args=[interview.pk]), {"action": "offer"})
        self.assertEqual(list(interview.rounds.values_list("status", flat=True)), ["pending"] * 3)

    def test_other_student_cannot_edit_plan_or_round(self):
        interview = self.create_interview()
        rnd = interview.rounds.first()
        self.client.force_login(self.other)
        self.assertEqual(self.client.post(reverse("interview_round_plan", args=[interview.pk]), {"round_count": 1}).status_code, 404)
        self.assertEqual(self.client.get(reverse("interview_round_edit", args=[rnd.pk])).status_code, 404)
