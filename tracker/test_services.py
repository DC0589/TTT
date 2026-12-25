from unittest.mock import patch

from django.test import TestCase, override_settings

from tracker import tasks
from tracker.ai_interview import GeminiAPIError
from tracker.models import (
    Company,
    DatabaseStorageSnapshot,
    LeaveRequest,
    PlacedStudent,
    StudentBreak,
    User,
)
from tracker.services.placements import placed_company_names


class CompanyDedupeTests(TestCase):
    def test_variants_share_one_company(self):
        a = PlacedStudent.objects.create(name="A", company="Deloitte")
        b = PlacedStudent.objects.create(name="B", company="deloitte Pvt Ltd")
        self.assertEqual(a.company_ref_id, b.company_ref_id)
        self.assertEqual(Company.objects.count(), 1)

    def test_placed_company_names_unique(self):
        PlacedStudent.objects.create(name="A", company="HCL")
        PlacedStudent.objects.create(name="B", company="hcl")
        self.assertEqual(len(placed_company_names()), 1)


class TaskRunnerTests(TestCase):
    def test_sync_runs_inline_and_swallows_errors(self):
        self.assertEqual(tasks.enqueue(lambda x: x + 1, 1).result(), 2)

        def boom():
            raise RuntimeError("x")

        self.assertIsNone(tasks.enqueue(boom).result())

    @override_settings(BACKGROUND_TASKS="thread")
    def test_thread_mode_returns_result(self):
        self.assertEqual(tasks.enqueue(lambda: 5).result(timeout=5), 5)


class StorageTests(TestCase):
    def test_usage_numbers_and_levels(self):
        from tracker.services import storage

        usage = storage.database_usage()
        self.assertEqual(usage["limit"], 1024 * 1024 * 1024)
        self.assertEqual(usage["free"], usage["limit"] - usage["used"])
        self.assertIn(usage["level"], {"ok", "warning", "critical"})
        mb = 1024 * 1024
        for used, level in ((100 * mb, "ok"), (800 * mb, "warning"), (1000 * mb, "critical")):
            with patch.object(storage, "_sqlite_usage", return_value=(used, [])):
                self.assertEqual(storage.database_usage()["level"], level)

    def test_page_is_admin_only(self):
        from django.urls import reverse

        from tracker.models import User

        admin = User.objects.create_user("sadm", password="pw-12345", is_admin=True)
        hr = User.objects.create_user("shr", password="pw-12345", is_hr=True, created_by=admin)
        student = User.objects.create_user("sstu", password="pw-12345", is_student=True)
        self.client.force_login(admin)
        self.assertContains(self.client.get(reverse("storage_usage")), "Database storage")
        for other in (hr, student):
            self.client.force_login(other)
            self.assertEqual(self.client.get(reverse("storage_usage")).status_code, 403)

    def test_storage_page_reads_snapshot_without_recomputing_usage(self):
        from django.urls import reverse
        from tracker.services import storage

        admin = User.objects.create_user("storage-admin", password="pw-12345", is_admin=True)
        DatabaseStorageSnapshot.objects.create(
            pk=1,
            usage={
                "vendor": "postgresql", "used_label": "10 MB", "free_label": "1014 MB",
                "limit_label": "1.0 GB", "percent": 1.0, "bar_percent": 1.0,
                "level": "ok", "tables": [],
            },
        )
        self.client.force_login(admin)
        with patch.object(storage, "database_usage", side_effect=AssertionError("unexpected live check")):
            response = self.client.get(reverse("storage_usage"))
        self.assertContains(response, "10 MB")

    @override_settings(CRON_SECRET="cron-test-secret")
    def test_storage_cron_requires_secret_and_saves_snapshot(self):
        from django.urls import reverse
        from tracker.services import storage

        usage = {"percent": 12.5, "used_label": "128 MB"}
        url = reverse("cron_check_storage")
        self.assertEqual(self.client.get(url).status_code, 403)
        with patch.object(storage, "database_usage", return_value=usage):
            response = self.client.get(url, headers={"Authorization": "Bearer cron-test-secret"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(DatabaseStorageSnapshot.objects.get(pk=1).usage, usage)


@override_settings(CRON_SECRET="cron-test-secret")
class DailyMaintenanceCronTests(TestCase):
    def test_daily_maintenance_runs_without_checking_storage(self):
        from django.urls import reverse

        url = reverse("cron_daily_maintenance")
        self.assertEqual(self.client.get(url).status_code, 403)

        with (
            patch("tracker.services.attendance.auto_close_stale", return_value=2),
            patch("tracker.services.account_lock.lock_inactive_students", return_value=1),
            patch("tracker.retention.purge_old_mock_data", return_value=3),
            patch("tracker.services.storage.refresh_database_usage") as refresh_storage,
        ):
            response = self.client.get(url, headers={"Authorization": "Bearer cron-test-secret"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {
            "attendance_closed": 2,
            "students_locked": 1,
            "mock_data_purged": 3,
        })
        refresh_storage.assert_not_called()


class MockQueueTests(TestCase):
    def setUp(self):
        from tracker.models import MockInterviewSession, User

        self.student = User.objects.create_user("mock1", password="pw-12345", is_student=True)
        self.session = MockInterviewSession.objects.create(student=self.student, role="Python")
        self.client.force_login(self.student)

    def submit(self, number):
        import json

        from django.urls import reverse

        return self.client.post(
            reverse("student_mock_interview_ai"),
            json.dumps({
                "action": "feedback", "consent": True, "role": "Python", "lite": True,
                "session_id": self.session.pk, "question_number": number,
                "question": f"Question {number}?", "text": "My answer",
            }),
            content_type="application/json",
        )

    @patch("tracker.services.mock_scoring.generate_json", return_value={"score": 4, "answer_feedback": "Good."})
    def test_answers_are_queued_without_calling_the_ai_then_scored(self, generate):
        from tracker.models import MockInterviewScore
        from tracker.services import mock_scoring

        for number in (3, 1, 2, 10, 5):
            self.assertEqual(self.submit(number).json()["status"], "queued")
        generate.assert_not_called()
        self.assertEqual(self.submit(3).status_code, 409)

        self.assertEqual(mock_scoring.process_pending(max_items=10), 5)
        done = MockInterviewScore.objects.filter(session=self.session, status="complete")
        self.assertEqual(sorted(done.values_list("question_number", flat=True)), [1, 2, 3, 5, 10])
        self.assertFalse(MockInterviewScore.objects.filter(payload__isnull=False).exists())
        self.session.refresh_from_db()
        self.assertEqual(float(self.session.rating), 4.0)

    @override_settings(MOCK_SCORING_PER_MINUTE=2)
    @patch("tracker.services.mock_scoring.generate_json", return_value={"score": 3, "answer_feedback": "ok"})
    def test_scoring_respects_the_per_minute_budget(self, generate):
        from tracker.services import mock_scoring

        for number in range(1, 6):
            self.submit(number)
        self.assertEqual(mock_scoring.process_pending(max_items=10), 2)
        self.assertEqual(mock_scoring.process_pending(max_items=10), 0)
        self.assertEqual(generate.call_count, 2)

    @patch("tracker.services.mock_scoring.generate_json", side_effect=GeminiAPIError("busy"))
    def test_failed_scoring_is_retried_later_then_marked_failed(self, _generate):
        from datetime import timedelta

        from django.utils import timezone

        from tracker.models import MockInterviewScore
        from tracker.services import mock_scoring

        self.submit(1)
        for expected_attempts in range(1, mock_scoring.MAX_ATTEMPTS + 1):
            mock_scoring.process_pending()
            score = MockInterviewScore.objects.get()
            self.assertEqual(score.attempts, expected_attempts)
            if expected_attempts < mock_scoring.MAX_ATTEMPTS:
                self.assertEqual(score.status, "pending")
                self.assertGreater(score.next_attempt_at, timezone.now())
                MockInterviewScore.objects.update(
                    next_attempt_at=timezone.now() - timedelta(seconds=1),
                    last_attempt_at=timezone.now() - timedelta(minutes=5),
                )
        score.refresh_from_db()
        self.assertEqual(score.status, "failed")
        self.assertIsNotNone(score.payload)

        self.assertEqual(mock_scoring.retry_failed(self.session), 1)
        score.refresh_from_db()
        self.assertEqual((score.status, score.attempts), ("pending", 0))

    @override_settings(MOCK_BANK_MIN_SETS=2)
    def test_question_bank_is_served_once_it_has_enough_unseen_sets(self):
        import json

        from django.urls import reverse

        from tracker.models import MockQuestionSet

        questions = [{"text": f"Q{n}?", "type": "concept"} for n in range(10)]
        for n in range(3):
            MockQuestionSet.objects.create(
                topic="Python", difficulty="medium", test_type="interview", question_style="scenario",
                questions=[{**q, "text": f"{q['text']} v{n}"} for q in questions],
            )
        served = set()
        with patch("tracker.services.question_sets.generate_json") as generate:
            for _ in range(2):
                response = self.client.post(
                    reverse("student_mock_interview_ai"),
                    json.dumps({"action": "question", "consent": True, "role": "Python", "difficulty": "medium"}),
                    content_type="application/json",
                )
                self.assertEqual(response.status_code, 200)
                served.add(response.json()["questions"][0]["text"])
            generate.assert_not_called()
        self.assertEqual(len(served), 2)

    @patch("tracker.services.question_sets.generate_json")
    def test_generated_questions_are_stored_for_reuse(self, generate):
        import json

        from django.urls import reverse

        from tracker.models import MockQuestionSet

        generate.return_value = {"questions": [{"text": f"Q{n}?", "type": "concept"} for n in range(10)]}
        response = self.client.post(
            reverse("student_mock_interview_ai"),
            json.dumps({"action": "question", "consent": True, "role": "Python", "difficulty": "medium"}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(MockQuestionSet.objects.filter(topic="Python").count(), 1)


@override_settings(CRON_SECRET="cron-test-secret")
class MockScoringCronTests(TestCase):
    def test_requires_the_secret(self):
        from django.urls import reverse

        url = reverse("cron_score_mock")
        self.assertEqual(self.client.get(url).status_code, 403)
        ok = self.client.get(url, headers={"Authorization": "Bearer cron-test-secret"})
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.json(), {"scored": 0})


class MockSessionFlowTests(TestCase):
    def setUp(self):
        from tracker.models import MockInterviewSession, User

        self.student = User.objects.create_user("flow1", password="pw-12345", is_student=True)
        self.other = User.objects.create_user("flow2", password="pw-12345", is_student=True)
        self.session = MockInterviewSession.objects.create(student=self.student, role="Python")
        self.client.force_login(self.student)

    def call(self, **payload):
        import json

        from django.urls import reverse

        return self.client.post(
            reverse("student_mock_interview_ai"),
            json.dumps({"consent": True, "session_id": self.session.pk, **payload}),
            content_type="application/json",
        )

    def test_ending_before_ten_questions_requires_a_reason(self):
        self.assertEqual(self.call(action="finish", expected_answers=4).status_code, 400)
        self.assertEqual(self.call(action="finish", expected_answers=4, end_reason="  ok ").status_code, 400)
        self.session.refresh_from_db()
        self.assertIsNone(self.session.completed_at)
        response = self.call(
            action="finish", expected_answers=4, end_reason="Internet or connection problem: wifi dropped"
        )
        self.assertEqual(response.status_code, 200)
        self.session.refresh_from_db()
        self.assertIsNotNone(self.session.completed_at)
        self.assertIn("wifi dropped", self.session.end_reason)

    def test_finishing_all_ten_needs_no_reason(self):
        self.assertEqual(self.call(action="finish", expected_answers=10).status_code, 200)
        self.session.refresh_from_db()
        self.assertEqual(self.session.end_reason, "")

    def test_end_reason_is_shown_to_the_admin(self):
        from django.urls import reverse

        from tracker.models import User

        self.call(action="finish", expected_answers=3, end_reason="I ran out of time: had to leave")
        admin = User.objects.create_user("flowadmin", password="pw-12345", is_admin=True)
        self.student.created_by = admin
        self.student.save()
        self.client.force_login(admin)
        page = self.client.get(reverse("admin_mock_interviews"))
        self.assertContains(page, "I ran out of time: had to leave")
        self.assertContains(self.client.get(reverse("admin_student_detail", args=[self.student.pk])), "Ended early")

    @patch("tracker.services.mock_scoring.generate_json", return_value={"score": 5, "answer_feedback": "Great."})
    def test_drain_scores_queued_answers_from_any_session_and_results_finish_them(self, _generate):


        from tracker.models import MockInterviewScore, MockInterviewSession

        mine = MockInterviewSession.objects.create(student=self.other, role="SQL")
        MockInterviewScore.objects.create(
            session=mine, question_number=1, question="Q?", status="pending",
            payload={"parts": [{"text": "x"}], "audio": False, "lite": True},
        )
        self.assertEqual(self.call(action="drain").json()["scored"], 1)
        self.assertEqual(MockInterviewScore.objects.get(session=mine).status, "complete")
        # The results poll also drives scoring for the session being viewed.
        self.session.expected_answers = 1
        self.session.save()
        MockInterviewScore.objects.create(
            session=self.session, question_number=1, question="Q?", status="pending",
            payload={"parts": [{"text": "x"}], "audio": False, "lite": True},
        )
        results = self.call(action="results").json()
        self.assertTrue(results["ready"])
        self.assertEqual(results["retryable"], 0)

    def test_student_cannot_retry_or_finish_someone_elses_session(self):
        self.client.force_login(self.other)
        self.assertEqual(self.call(action="retry").status_code, 404)
        self.assertEqual(self.call(action="finish", expected_answers=10).status_code, 404)

    @override_settings(MOCK_SCORING_PER_MINUTE=12)
    def test_a_claimed_answer_is_not_scored_twice(self):
        from tracker.models import MockInterviewScore
        from tracker.services import mock_scoring

        score = MockInterviewScore.objects.create(
            session=self.session, question_number=1, question="Q?", status="pending",
            payload={"parts": [{"text": "x"}], "audio": False, "lite": True},
        )
        self.assertTrue(mock_scoring._claim(score))
        self.assertFalse(mock_scoring._claim(score))


class MockModeTests(MockSessionFlowTests):
    test_ending_before_ten_questions_requires_a_reason = None
    test_finishing_all_ten_needs_no_reason = None
    test_end_reason_is_shown_to_the_admin = None
    test_drain_scores_queued_answers_from_any_session_and_results_finish_them = None
    test_student_cannot_retry_or_finish_someone_elses_session = None
    test_a_claimed_answer_is_not_scored_twice = None

    @patch("tracker.views.mock.question_sets.serve")
    def test_session_records_mode_and_reason(self, serve):
        from tracker.models import MockInterviewSession, MockQuestionSet

        serve.return_value = MockQuestionSet.objects.create(
            topic="Python", difficulty="medium", questions=[{"question": "Q?"}] * 10
        )
        response = self.call(action="question", role="Python", lite=True, mode_reason="3g, measured 0.4 Mbps")
        session = MockInterviewSession.objects.get(pk=response.json()["session_id"])
        self.assertEqual((session.mode, session.mode_reason), ("practice", "3g, measured 0.4 Mbps"))
        response = self.call(action="question", role="Python")
        self.assertEqual(MockInterviewSession.objects.get(pk=response.json()["session_id"]).mode, "full")


class AnnouncementTests(TestCase):
    def setUp(self):
        from tracker.models import User

        self.admin = User.objects.create_user("annadmin", password="pw-12345", is_admin=True)
        self.student = User.objects.create_user("annstudent", password="pw-12345", is_student=True)

    def make(self, title, start_hours, end_hours, **extra):
        from datetime import timedelta

        from django.utils import timezone

        from tracker.models import Announcement

        now = timezone.now()
        return Announcement.objects.create(
            title=title, message="Hello all", start_at=now + timedelta(hours=start_hours),
            end_at=now + timedelta(hours=end_hours), **extra,
        )

    def test_only_live_announcements_for_the_right_audience_are_shown(self):
        from django.urls import reverse

        self.make("Live now", -1, 5)
        self.make("Too early", 2, 5)
        self.make("Expired", -5, -1)
        self.make("Paused", -1, 5, is_active=False)
        self.make("Staff only", -1, 5, audience="staff")
        self.client.force_login(self.student)
        page = self.client.get(reverse("student_dashboard"))
        self.assertContains(page, "Live now")
        for hidden in ("Too early", "Expired", "Paused", "Staff only"):
            self.assertNotContains(page, hidden)
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse("admin_dashboard")), "Staff only")

    def test_popup_shows_once_per_login(self):
        from django.urls import reverse

        self.make("Live now", -1, 5)
        self.client.force_login(self.student)
        url = reverse("student_dashboard")
        self.assertContains(self.client.get(url), "Live now")
        self.assertNotContains(self.client.get(url), "Live now")
        self.client.logout()
        self.client.force_login(self.student)
        self.assertContains(self.client.get(url), "Live now")

    def test_admin_can_create_validate_and_delete(self):
        from django.urls import reverse

        from tracker.models import Announcement

        self.client.force_login(self.admin)
        url = reverse("admin_announcement_add")
        bad = self.client.post(url, {
            "title": "T", "message": "M", "audience": "all",
            "start_at": "2026-10-20T10:00", "end_at": "2026-10-19T10:00", "is_active": "on",
        })
        self.assertContains(bad, "The end must be after the start.")
        ok = self.client.post(url, {
            "title": "Holiday", "message": "Closed on Friday", "audience": "all",
            "start_at": "2026-10-20T10:00", "end_at": "2026-10-25T10:00", "is_active": "on",
        })
        self.assertRedirects(ok, reverse("admin_announcements"))
        item = Announcement.objects.get(title="Holiday")
        self.assertEqual(item.created_by, self.admin)
        self.assertContains(self.client.get(reverse("admin_announcements")), "Holiday")
        self.client.post(reverse("admin_announcement_delete", args=[item.pk]))
        self.assertFalse(Announcement.objects.exists())

    def test_hr_can_manage_and_sees_popup(self):
        from django.urls import reverse

        from tracker.models import User

        hr = User.objects.create_user("annhr", password="pw-12345", is_hr=True)
        self.make("For staff", -1, 5, audience="staff")
        self.client.force_login(hr)
        self.assertEqual(self.client.get(reverse("admin_announcements")).status_code, 200)
        self.assertContains(self.client.get(reverse("hr_students")), "For staff")

    def test_students_cannot_manage_announcements(self):
        from django.urls import reverse

        self.client.force_login(self.student)
        self.assertEqual(self.client.get(reverse("admin_announcements")).status_code, 403)
        self.assertEqual(self.client.post(reverse("admin_announcement_add"), {}).status_code, 403)


class PlacedCompanyFilterTests(TestCase):
    def test_clicking_a_company_filters_the_list(self):
        from django.urls import reverse

        from tracker.models import Company, PlacedStudent, User

        admin = User.objects.create_user("pfadmin", password="pw-12345", is_admin=True)
        PlacedStudent.objects.create(name="Asha Rao", company="LTIMindtree", year=2026)
        PlacedStudent.objects.create(name="Ravi Kumar", company="Deloitte", year=2026)
        self.client.force_login(admin)
        ltim = Company.objects.get(name="LTIMindtree")
        page = self.client.get(reverse("admin_placed_students"), {"company": ltim.pk})
        self.assertContains(page, "Asha Rao")
        self.assertNotContains(page, "Ravi Kumar")
        self.assertContains(self.client.get(reverse("admin_placed_students")), "Ravi Kumar")


class SharedAdminDataTests(TestCase):
    def test_partner_admin_sees_and_manages_the_same_data(self):
        from django.urls import reverse

        from tracker.models import Group, User

        main = User.objects.create_user("mainadmin", password="pw-12345", is_admin=True)
        partner = User.objects.create_user(
            "partneradmin", password="pw-12345", is_admin=True, shares_data_with=main
        )
        batch = Group.objects.create(name="Shared batch", admin=main)
        student = User.objects.create_user("sharedstud", password="pw-12345", is_student=True, created_by=main)
        self.client.force_login(partner)
        self.assertContains(self.client.get(reverse("admin_groups")), "Shared batch")
        self.assertContains(self.client.get(reverse("admin_students")), student.username)
        self.assertEqual(partner.data_owner, main)
        self.assertEqual(set(partner.team_ids), {main.pk, partner.pk})
        self.assertEqual(
            self.client.get(reverse("admin_group_detail", args=[batch.pk])).status_code, 200
        )


class MockFocusAreaTests(TestCase):
    def test_clean_focus_only_accepts_areas_of_the_topic(self):
        from tracker.mock_topics import MOCK_TOPICS, clean_focus

        self.assertEqual(clean_focus("Python", "recursion"), "recursion")
        self.assertEqual(clean_focus("Python", "joins"), "")
        self.assertEqual(clean_focus("Custom role", "recursion"), "")
        self.assertEqual(clean_focus("Python", None), "")
        for topic, info in MOCK_TOPICS.items():
            self.assertTrue(info["areas"], topic)

    def test_clean_custom_topics(self):
        from tracker.mock_topics import clean_custom_topics

        self.assertEqual(
            clean_custom_topics("looping conditions,  data types, Data Types;\n<b>OOP>"),
            "looping conditions, data types, bOOP",
        )
        self.assertEqual(clean_custom_topics(None), "")
        self.assertEqual(clean_custom_topics(" , ;"), "")
        self.assertLessEqual(len(clean_custom_topics(", ".join(["x" * 30] * 8))), 120)

    def test_prompt_is_limited_to_the_chosen_focus(self):
        from tracker.services import question_sets

        focused = question_sets.build_prompt("Python", "medium", focus="recursion")
        self.assertIn("specifically about 'recursion'", focused)
        self.assertNotIn("Draw from these focus areas", focused)
        overall = question_sets.build_prompt("Python", "medium")
        self.assertIn("Draw from these focus areas", overall)

    def test_stored_sets_are_kept_per_focus(self):
        from tracker.models import MockQuestionSet
        from tracker.services import question_sets

        user = User.objects.create_user("focus-student", "f@example.com", "pw12345!", is_student=True)
        questions = [{"text": f"Q{n}?", "type": "concept"} for n in range(10)]
        question_sets.store("Python", "medium", questions, "recursion")
        question_sets.store("Python", "medium", questions, "")
        self.assertEqual(MockQuestionSet.objects.filter(topic="Python").count(), 2)
        with override_settings(MOCK_BANK_MIN_SETS=1):
            self.assertEqual(question_sets.serve(user, "Python", "medium", "recursion").focus, "recursion")
            self.assertEqual(question_sets.serve(user, "Python", "medium").focus, "")
            self.assertIsNone(question_sets.serve(user, "Python", "medium", "generators and iterators"))


class AccountLockTests(TestCase):
    DESKTOP_AGENT = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "Chrome/120.0.0.0 Safari/537.36"
    )
    MOBILE_AGENT = (
        "Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 "
        "Chrome/120.0.0.0 Mobile Safari/537.36"
    )

    def setUp(self):
        from datetime import timedelta
        from django.utils import timezone
        self.now = timezone.now()
        self.admin = User.objects.create_user("boss", password="x", is_admin=True)
        self.student = User.objects.create_user("stu", password="x", is_student=True, created_by=self.admin)
        self.old = self.now - timedelta(days=5)

    def _age(self, user, when):
        User.objects.filter(pk=user.pk).update(date_joined=when, last_login=when)
        user.refresh_from_db()

    def _login_log(self, user, agent, last_seen):
        from .models import LoginLog

        log = LoginLog.objects.create(user=user, user_agent=agent)
        LoginLog.objects.filter(pk=log.pk).update(last_seen=last_seen)
        return log

    def test_device_classification_filters_existing_logs(self):
        from .models import LoginLog
        from .services import account_lock

        agents = (
            (self.DESKTOP_AGENT, True),
            ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Safari/605.1.15", True),
            ("Mozilla/5.0 (X11; Linux x86_64) Firefox/120.0", True),
            ("Mozilla/5.0 (X11; CrOS x86_64 15000.0.0) Chrome/120.0", True),
            (self.MOBILE_AGENT, False),
            ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0) Mobile Safari/605.1.15", False),
            ("Mozilla/5.0 (iPad; CPU OS 17_0) Safari/605.1.15", False),
            ("Mozilla/5.0 (Linux; Android 13; Tablet) Safari/537.36", False),
            ("", False),
            ("unrecognized browser", False),
        )
        for agent, expected in agents:
            with self.subTest(agent=agent):
                log = self._login_log(self.student, agent, self.now)
                self.assertEqual(
                    LoginLog.objects.filter(account_lock.desktop_login_filter(), pk=log.pk).exists(),
                    expected,
                )

    def test_mobile_and_last_login_do_not_reset_clock_but_desktop_activity_does(self):
        from datetime import datetime
        from django.utils import timezone
        from .services import account_lock

        friday = timezone.make_aware(datetime(2026, 1, 2, 12))
        monday = timezone.make_aware(datetime(2026, 1, 5, 12))
        tuesday = timezone.make_aware(datetime(2026, 1, 6, 12))
        self._age(self.student, friday)
        User.objects.filter(pk=self.student.pk).update(last_login=tuesday)
        self.student.refresh_from_db()
        self._login_log(self.student, self.MOBILE_AGENT, tuesday)
        self.assertEqual(account_lock.last_activity(self.student), friday)
        with override_settings(INACTIVITY_LOCK_DAYS=2):
            self.assertTrue(account_lock.lock_if_inactive(self.student, tuesday))
            User.objects.filter(pk=self.student.pk).update(is_locked=False, locked_at=None)
            self.student.refresh_from_db()
            self._login_log(self.student, self.DESKTOP_AGENT, monday)
            self.assertEqual(account_lock.last_activity(self.student), monday)
            self.assertFalse(account_lock.lock_if_inactive(self.student, tuesday))

    def test_bulk_sweep_uses_same_device_rule_and_unlock_resets_clock(self):
        from datetime import datetime
        from django.utils import timezone
        from .services import account_lock

        friday = timezone.make_aware(datetime(2026, 1, 2, 12))
        monday = timezone.make_aware(datetime(2026, 1, 5, 12))
        tuesday = timezone.make_aware(datetime(2026, 1, 6, 12))
        self._age(self.student, friday)
        self._login_log(self.student, self.MOBILE_AGENT, tuesday)
        other = User.objects.create_user("desktop-student", is_student=True)
        self._age(other, friday)
        self._login_log(other, self.DESKTOP_AGENT, monday)
        with override_settings(INACTIVITY_LOCK_DAYS=2), patch(
            "tracker.services.account_lock.timezone.now", return_value=tuesday
        ):
            self.assertEqual(account_lock.lock_inactive_students(), 1)
            self.student.refresh_from_db()
            other.refresh_from_db()
            self.assertTrue(self.student.is_locked)
            self.assertFalse(other.is_locked)
            account_lock.unlock(self.student)
            self.assertEqual(account_lock.lock_inactive_students(), 0)

    def test_login_signal_and_heartbeat_keep_mobile_activity_out_of_clock(self):
        from django.contrib.auth import login
        from django.contrib.sessions.middleware import SessionMiddleware
        from django.test import RequestFactory
        from .models import LoginLog
        from .services import account_lock, sessions

        self._age(self.student, self.old)
        request = RequestFactory().get("/", HTTP_USER_AGENT=self.MOBILE_AGENT)
        SessionMiddleware(lambda req: None).process_request(request)
        login(request, self.student, backend="django.contrib.auth.backends.ModelBackend")
        request.user = self.student
        sessions.heartbeat(request)
        self.student.refresh_from_db()
        self.assertEqual(LoginLog.objects.get(user=self.student).user_agent, self.MOBILE_AGENT)
        self.assertGreater(self.student.last_login, self.old)
        self.assertEqual(account_lock.last_activity(self.student), self.old)

    def test_inactive_student_is_locked(self):
        from .services import account_lock
        self._age(self.student, self.old)
        self.assertTrue(account_lock.lock_if_inactive(self.student))
        self.assertTrue(User.objects.get(pk=self.student.pk).is_locked)

    def test_student_in_staff_batch_is_not_locked(self):
        from .models import Group, GroupMembership
        from .services import account_lock

        batch = Group.objects.create(name="staff", admin=self.admin)
        GroupMembership.objects.create(group=batch, student=self.student)
        self._age(self.student, self.old)

        self.assertFalse(account_lock.lock_if_inactive(self.student))
        self.assertFalse(User.objects.get(pk=self.student.pk).is_locked)
        self.assertEqual(account_lock.lock_inactive_students(), 0)

    def test_student_in_other_batch_is_still_locked(self):
        from .models import Group, GroupMembership
        from .services import account_lock

        batch = Group.objects.create(name="Python cohort", admin=self.admin)
        GroupMembership.objects.create(group=batch, student=self.student)
        self._age(self.student, self.old)

        self.assertTrue(account_lock.lock_if_inactive(self.student))
        self.student.refresh_from_db()
        self.assertTrue(self.student.is_locked)

        bulk_student = User.objects.create_user(
            "bulk-python-student", is_student=True, created_by=self.admin,
        )
        GroupMembership.objects.create(group=batch, student=bulk_student)
        self._age(bulk_student, self.old)
        self.assertEqual(account_lock.lock_inactive_students(), 1)
        bulk_student.refresh_from_db()
        self.assertTrue(bulk_student.is_locked)

    def test_recent_student_and_admin_not_locked(self):
        from .services import account_lock
        self.assertFalse(account_lock.lock_if_inactive(self.student))
        self._age(self.admin, self.old)
        self.assertFalse(account_lock.lock_if_inactive(self.admin))

    def test_bulk_sweep_and_unlock_resets_clock(self):
        from .services import account_lock
        self._age(self.student, self.old)
        self.assertEqual(account_lock.lock_inactive_students(), 1)
        account_lock.unlock(self.student)
        self.assertFalse(account_lock.lock_if_inactive(self.student))
        self.assertEqual(account_lock.lock_inactive_students(), 0)

    def test_weekends_do_not_count_toward_inactivity(self):
        from datetime import datetime
        from django.utils import timezone
        from .services import account_lock

        friday = timezone.make_aware(datetime(2026, 1, 2, 12))
        self._age(self.student, friday)
        with override_settings(INACTIVITY_LOCK_DAYS=2):
            self.assertFalse(account_lock.lock_if_inactive(
                self.student, timezone.make_aware(datetime(2026, 1, 4, 12))
            ))
            self.assertFalse(account_lock.lock_if_inactive(
                self.student, timezone.make_aware(datetime(2026, 1, 5, 12))
            ))
            self.assertTrue(account_lock.lock_if_inactive(
                self.student, timezone.make_aware(datetime(2026, 1, 6, 12))
            ))

    def test_approved_leave_and_admin_break_dates_do_not_count(self):
        from datetime import date, datetime
        from django.utils import timezone
        from .services import account_lock

        friday = timezone.make_aware(datetime(2026, 1, 2, 12))
        self._age(self.student, friday)
        LeaveRequest.objects.create(
            student=self.student,
            start_date=date(2026, 1, 5),
            end_date=date(2026, 1, 5),
            reason="Approved leave",
            status=LeaveRequest.APPROVED,
        )
        StudentBreak.objects.create(
            admin=self.admin,
            name="Winter break",
            start_date=date(2026, 1, 6),
            end_date=date(2026, 1, 6),
        )
        with override_settings(INACTIVITY_LOCK_DAYS=2):
            self.assertFalse(account_lock.lock_if_inactive(
                self.student, timezone.make_aware(datetime(2026, 1, 7, 12))
            ))
            self.assertTrue(account_lock.lock_if_inactive(
                self.student, timezone.make_aware(datetime(2026, 1, 8, 12))
            ))

    def test_login_form_reports_locked(self):
        from django.test import RequestFactory
        from .forms import LockAwareAuthenticationForm
        self._age(self.student, self.old)
        form = LockAwareAuthenticationForm(
            RequestFactory().post("/login/"), data={"username": "stu", "password": "x"}
        )
        self.assertFalse(form.is_valid())
        self.assertTrue(form.account_locked)

    def test_managed_students_scope(self):
        from .services import account_lock
        self.assertIn(self.student, account_lock.managed_students(self.admin))


class SupportChatTests(TestCase):
    def setUp(self):
        from django.test import RequestFactory
        self.rf = RequestFactory()
        self.admin = User.objects.create_user("boss", password="x", is_admin=True)
        self.student = User.objects.create_user("stu", password="x", is_student=True, created_by=self.admin)
        self.other_admin = User.objects.create_user("other", password="x", is_admin=True)

    def _call(self, name, user, method="get", data=None, **kwargs):
        from django.urls import resolve, reverse
        url = reverse(name, kwargs=kwargs)
        request = getattr(self.rf, method)(url, data or {}, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        request.user = user
        request.session = {}
        match = resolve(url)
        return match.func(request, **match.kwargs)

    def test_student_message_reaches_staff_and_unread_clears(self):
        import json
        from .services import support
        response = self._call("student_support", self.student, "post", {"body": " hello "})
        self.assertEqual(json.loads(response.content)["messages"][0]["body"], "hello")
        self.assertEqual(support.unread_for_staff(self.admin), 1)
        self.assertEqual(support.unread_for_staff(self.other_admin), 0)
        self._call("staff_support_poll", self.admin, pk=self.student.pk)
        self.assertEqual(support.unread_for_staff(self.admin), 0)

    def test_staff_reply_marks_student_unread_and_poll_returns_it(self):
        import json
        from .services import support
        self._call("staff_support_chat", self.admin, "post", {"body": "On it"}, pk=self.student.pk)
        self.assertTrue(support.student_has_unread(self.student))
        data = json.loads(self._call("student_support_poll", self.student).content)
        self.assertEqual(data["messages"][0]["role"], "Admin")
        self.assertFalse(support.student_has_unread(self.student))

    def test_empty_message_rejected_and_staff_scope_enforced(self):
        from django.http import Http404
        self.assertEqual(self._call("student_support", self.student, "post", {"body": "  "}).status_code, 400)
        with self.assertRaises(Http404):
            self._call("staff_support_chat", self.other_admin, pk=self.student.pk)

    def test_chat_renders_for_student_and_staff(self):
        student_page = self._call("student_support", self.student).content.decode()
        self.assertIn("Chat with Admin &amp; HR", student_page)
        self.assertIn("Start a conversation", student_page)
        self.assertIn('aria-label="Conversation messages"', student_page)
        self.assertIn("Send message", student_page)
        staff_page = self._call("staff_support_chat", self.admin, pk=self.student.pk).content.decode()
        self.assertIn("Chat with stu", staff_page)
        self.assertIn("Student chats", staff_page)


class ParentDetailsValidationTests(TestCase):
    def _form(self, **over):
        from .forms import StudentForm
        data = {
            "username": "newstu", "email": "n@example.com", "password1": "Str0ng-pass-99", "password2": "Str0ng-pass-99",
            "mobile_number": "9876543210", "parent_name": "Ramesh Kumar", "parent_mobile_number": "9876543211",
        }
        data.update(over)
        return StudentForm(data)

    def test_valid(self):
        self.assertTrue(self._form().is_valid())

    def test_short_parent_name_rejected(self):
        form = self._form(parent_name="Ram")
        self.assertFalse(form.is_valid())
        self.assertIn("parent_name", form.errors)

    def test_same_numbers_rejected_even_with_formatting(self):
        form = self._form(parent_mobile_number="98765 43210")
        self.assertFalse(form.is_valid())
        self.assertIn("parent_mobile_number", form.errors)
