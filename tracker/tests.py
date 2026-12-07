import base64
import json
import re
from datetime import date, timedelta
from io import BytesIO
from smtplib import SMTPException
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError, URLError

from django.contrib.auth.hashers import check_password
from django.core import mail
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, transaction
from django.test import Client, RequestFactory, TestCase, override_settings
from django.urls import resolve, reverse
from django.utils import timezone

from .ai_interview import GeminiAPIError, generate_json
from .models import (
    Group,
    GroupMembership,
    Interview,
    InterviewRound,
    InterviewStatus,
    LearningCourse,
    MockInterviewScore,
    MockInterviewSession,
    StudentRegistrationRequest,
    User,
)


def _without_banners(response):
    """Page HTML minus the site-wide celebration banners, which list every placement."""
    return re.sub(r'<div class="ticker-wrap">.*?\n    </div>\n', "", response.content.decode(), flags=re.S)


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_user("admin", password="pw12345!", is_admin=True)
        cls.alice = User.objects.create_user("alice", password="pw12345!", is_student=True)
        cls.bob = User.objects.create_user("bob", password="pw12345!", is_student=True)
        cls.group = Group.objects.create(name="Batch A", admin=cls.admin)
        for s in (cls.alice, cls.bob):
            GroupMembership.objects.create(group=cls.group, student=s)
        cls.iv = Interview.objects.create(student=cls.alice, group=cls.group, company_name="Acme",
                                          role="Dev", date_of_interview=date.today())


class ModelTests(Base):
    def test_default_status_and_badge(self):
        self.assertEqual(self.iv.final_status, "in-progress")
        InterviewStatus.objects.create(interview=self.iv, final_status="selected")
        self.iv.refresh_from_db()
        self.assertEqual(self.iv.final_label, "Selected")

    def test_duplicate_membership_rejected(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            GroupMembership.objects.create(group=self.group, student=self.alice)

    def test_progress(self):
        InterviewRound.objects.create(interview=self.iv, round_number=1, description="x", status="cleared")
        InterviewRound.objects.create(interview=self.iv, round_number=2, description="y")
        self.assertEqual(self.iv.progress, "1/2 cleared")

    def test_superuser_is_admin(self):
        self.assertTrue(User.objects.create_superuser("root", password="x").is_admin)


PROFILE = {
    "mobile_number": "9876543210", "graduation": "B.Tech", "department": "CSE",
    "hometown": "Hyderabad", "parent_name": "Parent", "parent_mobile_number": "9876543211",
    "skills": "Python",
}


class AuthTests(Base):
    def test_password_reset_sends_email_for_student_account(self):
        self.alice.email = "alice@example.com"
        self.alice.save(update_fields=["email"])

        with (
            self.settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"),
        ):
            request = RequestFactory().post(
                reverse("password_reset"),
                {"email": self.alice.email},
                HTTP_HOST="localhost",
            )
            callback = resolve(request.path).func
            view = callback.view_class(**callback.view_initkwargs)
            view.setup(request)
            response = view.post(request)

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], reverse("password_reset_done"))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [self.alice.email])
        self.assertIn("/reset/", mail.outbox[0].body)

    def test_password_reset_accepts_username_and_staff_accounts(self):
        hr = User.objects.create_user(
            "reset-hr", "hr@example.com", "pw12345!", is_hr=True, created_by=self.admin)
        with self.settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"):
            for identifier in ("reset-hr", "HR@example.com"):
                mail.outbox.clear()
                request = RequestFactory().post(
                    reverse("password_reset"), {"email": identifier}, HTTP_HOST="localhost")
                callback = resolve(request.path).func
                view = callback.view_class(**callback.view_initkwargs)
                view.setup(request)
                response = view.post(request)
                self.assertEqual(response.status_code, 302)
                self.assertEqual([m.to for m in mail.outbox], [[hr.email]])
                self.assertIn("/reset/", mail.outbox[0].body)

    def test_password_reset_reports_email_delivery_failure(self):
        self.alice.email = "alice@example.com"
        self.alice.save(update_fields=["email"])

        with (
            self.settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"),
            patch(
                "django.contrib.auth.forms.loader.render_to_string",
                return_value="Password reset email",
            ),
            patch(
                "tracker.forms.EmailMultiAlternatives.send",
                side_effect=SMTPException("SMTP delivery failed"),
            ),
        ):
            request = RequestFactory().post(
                reverse("password_reset"),
                {"email": self.alice.email},
                HTTP_HOST="localhost",
            )
            callback = resolve(request.path).func
            view = callback.view_class(**callback.view_initkwargs)
            view.setup(request)
            with self.assertLogs("tracker.views.auth", level="ERROR"):
                response = view.post(request)

        self.assertEqual(response.status_code, 200)
        self.assertIn(
            "We couldn't send the reset email.",
            response.context_data["form"].errors.as_data()["__all__"][0].message,
        )


    def test_login_redirects_by_role(self):
        r = self.client.post(reverse("login"), {"username": "admin", "password": "pw12345!"})
        self.assertRedirects(r, reverse("admin_dashboard"))
        self.client.logout()
        r = self.client.post(reverse("login"), {"username": "alice", "password": "pw12345!"})
        self.assertRedirects(r, reverse("student_dashboard"))

    def test_hr_login_redirects_to_hr_workspace(self):
        hr = User.objects.create_user(
            "login-hr", password="pw12345!", is_hr=True, created_by=self.admin
        )

        response = self.client.post(reverse("login"), {
            "username": hr.username,
            "password": "pw12345!",
        })

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], reverse("hr_students"))

    def test_external_registration_requires_verification_and_admin_approval(self):
        self.admin.email = "admin@example.com"
        self.admin.save(update_fields=["email"])
        r = self.client.post(reverse("register"), {**PROFILE,
            "username": "dave", "email": "d@example.com",
            "password1": "S7rong-pass-99", "password2": "S7rong-pass-99"})
        registration = StudentRegistrationRequest.objects.get(username="dave")
        self.assertRedirects(r, reverse("verify_registration", args=[registration.pk]))
        self.assertFalse(User.objects.filter(username="dave").exists())
        self.assertEqual(registration.status, StudentRegistrationRequest.AWAITING_VERIFICATION)
        self.assertTrue(check_password("S7rong-pass-99", registration.password_hash))
        self.assertEqual(
            mail.outbox[0].subject,
            "Tweak Talent Technologies | Email verification code",
        )

        code = re.search(
            r"(?m)^Your email verification code is: (\d{6})$",
            mail.outbox[0].body,
        )
        self.assertIsNotNone(code)
        self.assertEqual(len(mail.outbox[0].alternatives), 1)
        self.assertEqual(mail.outbox[0].alternatives[0][1], "text/html")
        self.assertIn(code.group(1), mail.outbox[0].alternatives[0][0])
        self.assertIn("Tweak Talent Technologies", mail.outbox[0].alternatives[0][0])
        self.assertIn(
            "Warm regards,<br><strong",
            mail.outbox[0].alternatives[0][0],
        )
        self.assertIn(
            "Tweak Talent Technologies team",
            mail.outbox[0].alternatives[0][0],
        )
        self.assertIn("Hello dave,", mail.outbox[0].body)
        verify_path = reverse("verify_registration", args=[registration.pk])
        verify_page = self.client.get(verify_path)
        self.assertEqual(verify_page.status_code, 200)
        self.assertContains(verify_page, 'name="code"')
        verify_response = self.client.post(verify_path, {"code": code.group(1)})
        self.assertRedirects(
            verify_response,
            f"{reverse('registration_submitted')}?verified=1",
        )
        registration.refresh_from_db()
        self.assertEqual(registration.status, StudentRegistrationRequest.AWAITING_APPROVAL)
        self.assertFalse(User.objects.filter(username="dave").exists())
        self.assertEqual(len(mail.outbox), 1)
        replay = self.client.post(verify_path, {"code": code.group(1)})
        self.assertRedirects(replay, reverse("login"))
        self.assertEqual(len(mail.outbox), 1)

        self.client.force_login(self.admin)
        approve_url = reverse("registration_approve", args=[registration.pk])
        response = self.client.post(approve_url)
        self.assertRedirects(response, reverse("admin_registrations"))
        self.assertEqual(len(mail.outbox), 2)
        self.assertIn("Hello dave,", mail.outbox[1].body)
        self.assertIn("Your student account is approved", mail.outbox[1].alternatives[0][0])
        student = User.objects.get(username="dave")
        self.assertTrue(student.is_student)
        self.assertEqual(student.created_by, self.admin)
        self.assertTrue(check_password("S7rong-pass-99", student.password))
        registration.refresh_from_db()
        self.assertEqual(registration.status, StudentRegistrationRequest.APPROVED)
        self.assertEqual(registration.password_hash, "")
        self.assertTrue(student.check_password("S7rong-pass-99"))


    def test_rejection_notification_includes_branded_html_email(self):
        registration = StudentRegistrationRequest.objects.create(
            username="rejected-student",
            email="rejected@example.com",
            password_hash="unused",
            verification_code_hash="",
            verification_expires_at=timezone.now(),
            status=StudentRegistrationRequest.AWAITING_APPROVAL,
            verified_at=timezone.now(),
        )
        self.client.force_login(self.admin)

        response = self.client.post(
            reverse("registration_reject", args=[registration.pk])
        )

        self.assertRedirects(response, reverse("admin_registrations"))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["rejected@example.com"])
        self.assertIn("Hello rejected-student,", mail.outbox[0].body)
        self.assertIn(
            "unable to approve the account",
            mail.outbox[0].alternatives[0][0],
        )

    def test_unverified_request_cannot_be_approved(self):
        self.client.post(reverse("register"), {**PROFILE,
            "username": "eve", "email": "eve@example.com",
            "password1": "S7rong-pass-99", "password2": "S7rong-pass-99"})
        registration = StudentRegistrationRequest.objects.get(username="eve")
        self.client.force_login(self.admin)

        response = self.client.post(
            reverse("registration_approve", args=[registration.pk]))

        self.assertRedirects(response, reverse("admin_registrations"))
        self.assertFalse(User.objects.filter(username="eve").exists())
        registration.refresh_from_db()
        self.assertEqual(registration.status, StudentRegistrationRequest.AWAITING_VERIFICATION)

    def test_registration_otp_rejects_incorrect_codes_and_locks_after_five_attempts(self):
        self.client.post(reverse("register"), {**PROFILE,
            "username": "otp-student",
            "email": "otp@example.com",
            "password1": "S7rong-pass-99",
            "password2": "S7rong-pass-99",
        })
        registration = StudentRegistrationRequest.objects.get(username="otp-student")
        verify_url = reverse("verify_registration", args=[registration.pk])
        code_match = re.search(
            r"(?m)^Your email verification code is: (\d{6})$",
            mail.outbox[-1].body,
        )
        self.assertIsNotNone(code_match)
        wrong_code = "000000" if code_match.group(1) != "000000" else "000001"

        for attempt in range(4):
            response = self.client.post(verify_url, {"code": wrong_code})
            self.assertEqual(response.status_code, 200, attempt)
            registration.refresh_from_db()
            self.assertEqual(registration.verification_attempts, attempt + 1)

        response = self.client.post(verify_url, {"code": wrong_code})
        self.assertRedirects(response, reverse("register"))
        registration.refresh_from_db()
        self.assertEqual(registration.status, StudentRegistrationRequest.EXPIRED)
        self.assertEqual(registration.password_hash, "")
        self.assertEqual(registration.verification_code_hash, "")

    def test_registration_otp_can_be_resent_and_rotates_the_code(self):
        registration = StudentRegistrationRequest.objects.create(
            username="resend-student",
            email="resend@example.com",
            password_hash="stored-password-hash",
            verification_code_hash="a" * 64,
            verification_attempts=4,
            verification_last_sent_at=timezone.now() - timedelta(seconds=61),
            verification_expires_at=timezone.now() + timedelta(minutes=5),
        )
        old_code_hash = registration.verification_code_hash

        with patch("tracker.services.notifications.render_to_string", return_value="<p>Verify code</p>"):
            response = self.client.post(
                reverse("resend_registration_otp", args=[registration.pk])
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], reverse("verify_registration", args=[registration.pk]))
        self.assertEqual(len(mail.outbox), 1)
        resent_code = re.search(
            r"(?m)^Your email verification code is: (\d{6})$",
            mail.outbox[0].body,
        )
        self.assertIsNotNone(resent_code)
        registration.refresh_from_db()
        self.assertNotEqual(registration.verification_code_hash, old_code_hash)
        self.assertEqual(registration.verification_attempts, 0)
        self.assertEqual(registration.verification_resend_count, 1)
        self.assertGreater(
            registration.verification_expires_at,
            timezone.now() + timedelta(minutes=9),
        )

    def test_registration_otp_resend_enforces_cooldown_and_limit(self):
        registration = StudentRegistrationRequest.objects.create(
            username="limited-resend",
            email="limited-resend@example.com",
            password_hash="stored-password-hash",
            verification_code_hash="b" * 64,
            verification_last_sent_at=timezone.now(),
            verification_expires_at=timezone.now() + timedelta(minutes=5),
        )

        cooldown_response = self.client.post(
            reverse("resend_registration_otp", args=[registration.pk])
        )
        self.assertEqual(cooldown_response.status_code, 302)
        self.assertEqual(len(mail.outbox), 0)

        registration.verification_last_sent_at = timezone.now() - timedelta(seconds=61)
        registration.verification_resend_count = 3
        registration.save(update_fields=["verification_last_sent_at", "verification_resend_count"])
        limited_response = self.client.post(
            reverse("resend_registration_otp", args=[registration.pk])
        )
        self.assertEqual(limited_response.status_code, 302)
        self.assertEqual(len(mail.outbox), 0)
        registration.refresh_from_db()
        self.assertEqual(registration.verification_resend_count, 3)

    def test_admin_created_student_does_not_need_email_verification(self):
        self.client.force_login(self.admin)
        response = self.client.post(reverse("admin_student_add"), {
            "username": "direct-student",
            "email": "direct@example.com",
            "referred_by": "A. Referrer",
            "mobile_number": "+1 555 0100",
            "graduation": "BSc Computer Science, 2025",
            "department": "Computer Science",
            "hometown": "Springfield",
            "parent_name": "Parent Example",
            "parent_mobile_number": "+1 555 0101",
            "skills": "Python, Django",
            "password1": "T7rong-pass-99",
            "password2": "T7rong-pass-99",
        })

        student = User.objects.get(username="direct-student")
        self.assertRedirects(
            response, reverse("admin_student_detail", args=[student.pk]))
        self.assertTrue(student.is_student)
        self.assertEqual(student.created_by, self.admin)
        self.assertEqual(student.referred_by, "A. Referrer")
        self.assertEqual(student.mobile_number, "+1 555 0100")
        self.assertEqual(student.graduation, "BSc Computer Science, 2025")
        self.assertEqual(student.department, "Computer Science")
        self.assertEqual(student.hometown, "Springfield")
        self.assertEqual(student.parent_name, "Parent Example")
        self.assertEqual(student.parent_mobile_number, "+1 555 0101")
        self.assertEqual(student.skills, "Python, Django")
        self.assertFalse(StudentRegistrationRequest.objects.filter(
            username="direct-student").exists())

    def test_expired_registration_can_be_retried(self):
        self.client.post(reverse("register"), {**PROFILE,
            "username": "expired-student",
            "email": "expired@example.com",
            "password1": "T7rong-pass-99",
            "password2": "T7rong-pass-99",
        })
        registration = StudentRegistrationRequest.objects.get(username="expired-student")
        registration.verification_expires_at = timezone.now() - timedelta(minutes=1)
        registration.save(update_fields=["verification_expires_at"])

        response = self.client.post(reverse("register"), {**PROFILE,
            "username": "expired-student",
            "email": "expired@example.com",
            "password1": "T7rong-pass-99",
            "password2": "T7rong-pass-99",
        })

        retried = StudentRegistrationRequest.objects.get(
            username="expired-student",
            status=StudentRegistrationRequest.AWAITING_VERIFICATION,
        )
        self.assertRedirects(
            response, reverse("verify_registration", args=[retried.pk])
        )
        registration.refresh_from_db()
        self.assertEqual(registration.status, StudentRegistrationRequest.EXPIRED)
        self.assertEqual(registration.password_hash, "")
        self.assertEqual(registration.verification_code_hash, "")
        self.assertEqual(
            StudentRegistrationRequest.objects.filter(username="expired-student").count(),
            2,
        )

    def test_anonymous_redirected(self):
        r = self.client.get(reverse("student_dashboard"))
        self.assertEqual(r.status_code, 302)


class GuestShowcaseTests(TestCase):
    def test_guest_showcase_is_public_and_uses_illustrative_examples(self):
        request = RequestFactory().get(reverse("guest_showcase"))
        request.user = User()
        response = resolve(request.path).func(request)

        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn("START YOUR JOURNEY WITH TTT", content)
        self.assertIn("FICTIONAL EXAMPLE", content)
        self.assertIn("Mock interviews with useful feedback", content)
        self.assertIn("Actual interview rounds, organized", content)
        self.assertIn("100% Placement Institute", content)
        self.assertIn("Mock interviews powered by AI", content)
        self.assertIn(reverse("login"), content)
        self.assertIn(reverse("register"), content)


class MockInterviewTests(Base):
    def test_student_can_open_mock_interview(self):
        self.client.force_login(self.alice)
        response = self.client.get(reverse("student_mock_interview"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "AI Mock Interview")

    def test_admin_cannot_open_student_mock_interview(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("student_mock_interview"))
        self.assertEqual(response.status_code, 403)

    @override_settings(
        GEMINI_API_KEY="test-key",
        GEMINI_MODEL="gemini-test",
        GEMINI_PRIMARY_MODEL="gemini-test",
        GEMINI_FALLBACK_MODEL="gemini-lite-test",
    )
    @patch("tracker.ai_interview.urlopen")
    def test_gemini_503_is_retried(self, mock_urlopen):
        response = MagicMock()
        response.__enter__.return_value = response
        response.__exit__.return_value = False
        response.read.return_value = json.dumps({
            "candidates": [{"content": {"parts": [{"text": '{"question": "Tell me about your experience."}'}]}}]
        }).encode()
        mock_urlopen.side_effect = [
            HTTPError("https://example.test", 503, "Unavailable", {}, BytesIO()),
            response,
        ]

        with patch("tracker.ai_interview.time.sleep") as mock_sleep:
            result = generate_json([{"text": "Ask a question."}])

        self.assertEqual(result["question"], "Tell me about your experience.")
        self.assertEqual(mock_urlopen.call_count, 2)
        self.assertGreaterEqual(mock_sleep.call_args.args[0], 0.5)
        self.assertLess(mock_sleep.call_args.args[0], 1.0)

    @override_settings(
        GEMINI_API_KEY="test-key",
        GEMINI_MODEL="gemini-test",
        GEMINI_PRIMARY_MODEL="gemini-test",
        GEMINI_FALLBACK_MODEL="gemini-lite-test",
    )
    @patch("tracker.ai_interview.urlopen")
    def test_gemini_persistent_503_returns_retry_message(self, mock_urlopen):
        mock_urlopen.side_effect = [
            HTTPError("https://example.test", 503, "Unavailable", {}, BytesIO())
            for _ in range(4)
        ]

        with patch("tracker.ai_interview.time.sleep"):
            with self.assertRaisesMessage(
                GeminiAPIError,
                "The AI service is unavailable right now. Please try again shortly.",
            ):
                generate_json([{"text": "Ask a question."}])

        self.assertEqual(mock_urlopen.call_count, 4)

    @override_settings(
        GEMINI_API_KEY="test-key",
        GEMINI_MODEL="gemini-test",
        GEMINI_PRIMARY_MODEL="gemini-test",
        GEMINI_FALLBACK_MODEL="gemini-lite-test",
    )
    @patch("tracker.ai_interview.urlopen")
    def test_gemini_429_honours_retry_after(self, mock_urlopen):
        ok = MagicMock()
        ok.__enter__.return_value = ok
        ok.__exit__.return_value = False
        ok.read.return_value = json.dumps({
            "candidates": [{"content": {"parts": [{"text": '{"score": 4}'}]}}]
        }).encode()
        mock_urlopen.side_effect = [
            HTTPError("https://example.test", 429, "Too many", {"Retry-After": "2"}, BytesIO()),
            ok,
        ]
        with patch("tracker.ai_interview.time.sleep") as mock_sleep:
            self.assertEqual(generate_json([{"text": "x"}])["score"], 4)
        self.assertGreaterEqual(mock_sleep.call_args.args[0], 2)

    @override_settings(
        GEMINI_API_KEY="test-key",
        GEMINI_MODEL="gemini-test",
        GEMINI_PRIMARY_MODEL="gemini-test",
        GEMINI_FALLBACK_MODEL="gemini-lite-test",
    )
    @patch("tracker.ai_interview.urlopen")
    def test_gemini_503_falls_back_to_flash_lite(self, mock_urlopen):
        response = MagicMock()
        response.__enter__.return_value = response
        response.__exit__.return_value = False
        response.read.return_value = json.dumps({
            "candidates": [{"content": {"parts": [{"text": '{"question":"Tell me about your experience."}'}]}}]
        }).encode()
        mock_urlopen.side_effect = [
            HTTPError("https://example.test", 503, "Unavailable", {}, BytesIO()),
            HTTPError("https://example.test", 503, "Unavailable", {}, BytesIO()),
            HTTPError("https://example.test", 503, "Unavailable", {}, BytesIO()),
            response,
        ]

        with patch("tracker.ai_interview.time.sleep"):
            result = generate_json([{"text": "Ask a question."}])

        self.assertEqual(result["question"], "Tell me about your experience.")
        self.assertEqual(mock_urlopen.call_count, 4)
        self.assertIn("models/gemini-test:generateContent", mock_urlopen.call_args_list[0].args[0].full_url)
        self.assertIn("models/gemini-lite-test:generateContent", mock_urlopen.call_args_list[-1].args[0].full_url)

    @override_settings(
        GEMINI_API_KEY="test-key",
        GEMINI_MODEL="gemini-test",
        GEMINI_PRIMARY_MODEL="gemini-test",
        GEMINI_FALLBACK_MODEL="gemini-lite-test",
    )
    @patch("tracker.ai_interview.urlopen")
    def test_gemini_connection_error_is_retried(self, mock_urlopen):
        response = MagicMock()
        response.__enter__.return_value = response
        response.__exit__.return_value = False
        response.read.return_value = json.dumps({
            "candidates": [{"content": {"parts": [{"text": '{"question":"Tell me about your experience."}'}]}}]
        }).encode()
        mock_urlopen.side_effect = [URLError("connection reset"), response]

        with patch("tracker.ai_interview.time.sleep") as mock_sleep:
            result = generate_json([{"text": "Ask a question."}])

        self.assertEqual(result["question"], "Tell me about your experience.")
        self.assertEqual(mock_urlopen.call_count, 2)
        self.assertGreaterEqual(mock_sleep.call_args.args[0], 0.5)
        self.assertLess(mock_sleep.call_args.args[0], 1.0)

    @override_settings(
        GEMINI_API_KEY="test-key",
        GEMINI_MODEL="gemini-test",
        GEMINI_PRIMARY_MODEL="gemini-test",
        GEMINI_FALLBACK_MODEL="gemini-lite-test",
    )
    @patch("tracker.ai_interview.urlopen")
    def test_audio_feedback_is_sent_and_rating_is_saved(self, mock_urlopen):
        self.client.force_login(self.alice)
        session = MockInterviewSession.objects.create(
            student=self.alice, role="Data analyst"
        )
        finish_response = self.client.post(reverse("student_mock_interview_ai"), {
            "action": "finish",
            "consent": True,
            "session_id": session.pk,
            "expected_answers": 1,
            "end_reason": "Internet problem: connection dropped",
        }, content_type="application/json")
        self.assertEqual(finish_response.status_code, 200)
        response_body = {
            "candidates": [{"content": {"parts": [{"text": json.dumps({
                "score": 4,
                "answer_transcript": "I check ranges and missing values.",
                "answer_feedback": "Clear answer.",
                "camera_feedback": "Good framing.",
                "screen_feedback": "Readable screen.",
                "next_question": "What would you improve next?",
            })}]}}]
        }

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return json.dumps(response_body).encode()

        mock_urlopen.return_value = FakeResponse()
        jpeg = "data:image/jpeg;base64," + base64.b64encode(b"\xff\xd8\xfftest").decode()
        audio = "data:audio/webm;codecs=opus;base64," + base64.b64encode(b"webm-audio").decode()
        response = self.client.post(reverse("student_mock_interview_ai"), {
            "action": "feedback",
            "consent": True,
            "role": "Data analyst",
            "session_id": session.pk,
            "question_number": 1,
            "question": "How do you validate data?",
            "audio": audio,
            "frames": {"camera": jpeg, "screen": jpeg},
        }, content_type="application/json")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "queued")
        queued = session.scores.get()
        self.assertEqual(queued.status, MockInterviewScore.PENDING)
        self.assertIsNotNone(queued.payload)
        mock_urlopen.assert_not_called()

        results_response = self.client.post(reverse("student_mock_interview_ai"), {
            "action": "results",
            "consent": True,
            "session_id": session.pk,
        }, content_type="application/json")
        self.assertTrue(results_response.json()["ready"])
        session.refresh_from_db()
        self.assertEqual(str(session.rating), "4.00")
        self.assertEqual(session.expected_answers, 1)
        self.assertIsNotNone(session.completed_at)
        self.assertEqual(session.scores.get().score, 4)
        saved_score = session.scores.get()
        self.assertIsNone(saved_score.payload)
        self.assertEqual(
            saved_score.answer_transcript,
            "I check ranges and missing values.",
        )
        self.assertEqual(saved_score.answer_feedback, "Clear answer.")
        self.assertEqual(saved_score.camera_feedback, "Good framing.")
        self.assertEqual(saved_score.screen_feedback, "Readable screen.")
        request = mock_urlopen.call_args.args[0]
        payload = json.loads(request.data)
        self.assertEqual(request.get_header("X-goog-api-key"), "test-key")
        self.assertEqual(
            payload["generationConfig"]["thinkingConfig"]["thinkingLevel"],
            "LOW",
        )
        parts = payload["contents"][0]["parts"]
        self.assertEqual(parts[1]["inlineData"]["mimeType"], "audio/webm")
        self.assertEqual(parts[1]["inlineData"]["data"], audio.split(",", 1)[1])
        self.assertEqual(sum("inlineData" in part for part in parts), 3)

        self.assertEqual(results_response.json()["session_rating"], 4.0)
        self.assertEqual(results_response.json()["scores"][0]["question"], "How do you validate data?")
        self.assertNotIn("answer_transcript", results_response.json()["scores"][0])

    def test_results_poll_reports_pending_answers(self):
        self.client.force_login(self.alice)
        session = MockInterviewSession.objects.create(
            student=self.alice, role="Data analyst", expected_answers=2
        )
        MockInterviewScore.objects.create(
            session=session,
            question_number=1,
            question="How do you validate data?",
            status=MockInterviewScore.PENDING,
        )

        response = self.client.post(reverse("student_mock_interview_ai"), {
            "action": "results",
            "consent": True,
            "session_id": session.pk,
        }, content_type="application/json")

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["ready"])
        self.assertEqual(response.json()["pending_count"], 2)

        finish_response = self.client.post(reverse("student_mock_interview_ai"), {
            "action": "finish",
            "consent": True,
            "session_id": session.pk,
            "expected_answers": 1,
            "end_reason": "Internet problem: connection dropped",
        }, content_type="application/json")

        self.assertEqual(finish_response.status_code, 200)
        session.refresh_from_db()
        self.assertEqual(session.expected_answers, 2)

    def test_student_cannot_submit_audio_to_another_students_session(self):
        session = MockInterviewSession.objects.create(
            student=self.bob, role="Private role"
        )
        self.client.force_login(self.alice)

        response = self.client.post(reverse("student_mock_interview_ai"), {
            "action": "feedback",
            "consent": True,
            "role": "Developer",
            "session_id": session.pk,
            "question_number": 1,
        }, content_type="application/json")

        self.assertEqual(response.status_code, 404)
        self.assertEqual(MockInterviewScore.objects.count(), 0)

    @override_settings(GEMINI_API_KEY="test-key", GEMINI_MODEL="gemini-test")
    @patch("tracker.ai_interview.urlopen")
    def test_first_question_creates_a_student_owned_session(self, mock_urlopen):
        self.client.force_login(self.alice)

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return json.dumps({
                    "candidates": [{"content": {"parts": [{"text": json.dumps({
                        "questions": [
                            {"text": f"Question {number}?", "type": "concept"}
                            for number in range(1, 11)
                        ],
                    })}]}}]
                }).encode()

        mock_urlopen.return_value = FakeResponse()
        response = self.client.post(reverse("student_mock_interview_ai"), {
            "action": "question",
            "consent": True,
            "role": "Data analyst",
            "question_number": 1,
        }, content_type="application/json")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()["questions"]), 10)
        session = MockInterviewSession.objects.get(pk=response.json()["session_id"])
        self.assertEqual(session.student, self.alice)
        self.assertEqual(session.role, "Data analyst")

    def test_mock_interview_api_rejects_missing_consent(self):
        self.client.force_login(self.alice)
        response = self.client.post(reverse("student_mock_interview_ai"), {
            "action": "question", "role": "Developer", "question_number": 1,
        }, content_type="application/json")
        self.assertEqual(response.status_code, 400)


class EmailCommandTests(TestCase):
    @override_settings(
        EMAIL_BACKEND="django.core.mail.backends.smtp.EmailBackend",
        EMAIL_HOST="",
        EMAIL_HOST_USER="",
        EMAIL_HOST_PASSWORD="",
        DEFAULT_FROM_EMAIL="",
    )
    def test_email_command_reports_missing_smtp_configuration(self):
        with self.assertRaisesMessage(CommandError, "EMAIL_HOST"):
            call_command("test_email", to="student@example.com")


class PermissionTests(Base):
    def test_student_cannot_open_admin_pages(self):
        self.client.force_login(self.alice)
        for name in (
            "admin_dashboard", "admin_groups", "admin_students",
            "admin_mock_interviews",
        ):
            self.assertEqual(self.client.get(reverse(name)).status_code, 403)
        self.assertEqual(self.client.get(reverse("admin_group_detail", args=[self.group.pk])).status_code, 403)
        self.assertEqual(self.client.get(
            reverse("admin_student_detail", args=[self.alice.pk])).status_code, 403)

    def test_admin_cannot_open_student_pages(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse("student_dashboard")).status_code, 403)

    def test_hr_cannot_open_admin_or_mock_review_pages(self):
        hr = User.objects.create_user(
            "hr-staff", password="pw12345!", is_hr=True, created_by=self.admin
        )
        self.client.force_login(hr)
        for name in (
            "admin_reports",
            "admin_hr_user_add",
        ):
            self.assertEqual(self.client.get(reverse(name)).status_code, 403, name)
        self.assertEqual(self.client.get(reverse("admin_groups")).status_code, 200)
        self.assertEqual(
            self.client.get(reverse("admin_group_detail", args=[self.group.pk])).status_code,
            200,
        )
        self.assertEqual(self.client.get(reverse("admin_group_add")).status_code, 200)
        self.assertEqual(
            self.client.get(reverse("admin_group_edit", args=[self.group.pk])).status_code,
            403,
        )
        request = RequestFactory().get(reverse("hr_students"))
        request.user = hr
        with patch("tracker.views.students.render") as mock_render:
            from .views import hr_students

            hr_students(request)
        self.assertEqual(mock_render.call_args.args[1], "tracker/hr/students.html")

    def test_hr_can_review_and_approve_student_registrations(self):
        hr = User.objects.create_user(
            "hr-reviewer", is_hr=True, created_by=self.admin
        )
        registration = StudentRegistrationRequest.objects.create(
            username="pending-for-hr",
            email="pending-for-hr@example.com",
            password_hash="unused",
            verification_code_hash="",
            verification_expires_at=timezone.now(),
            status=StudentRegistrationRequest.AWAITING_APPROVAL,
            verified_at=timezone.now(),
        )
        request = RequestFactory().get(reverse("admin_registrations"))
        request.user = hr
        with patch("tracker.views.registrations.render") as render_mock:
            from .views import admin_registrations

            admin_registrations(request)
        self.assertEqual(render_mock.call_args.args[2]["pending_count"], 1)

        self.client.force_login(hr)
        self.assertEqual(
            self.client.get(reverse("registrations_pending_count")).json()["count"],
            1,
        )
        with patch("tracker.views.registrations.send_notification", return_value=True):
            response = self.client.post(
                reverse("registration_approve", args=[registration.pk])
            )

        self.assertEqual(response.status_code, 302)
        student = User.objects.get(username="pending-for-hr")
        self.assertEqual(student.created_by, hr)
        registration.refresh_from_db()
        self.assertEqual(registration.status, StudentRegistrationRequest.APPROVED)

    def test_student_cannot_see_others_interview(self):
        self.client.force_login(self.bob)
        url = reverse("student_interview_detail", args=[self.iv.pk])
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.post(reverse("round_add", args=[self.iv.pk]),
                                          {"description": "hack"}).status_code, 404)
        self.assertEqual(self.client.post(reverse("interview_delete", args=[self.iv.pk])).status_code, 404)

    def test_other_admin_cannot_open_group(self):
        other = User.objects.create_user("admin2", password="pw12345!", is_admin=True)
        self.client.force_login(other)
        self.assertEqual(self.client.get(reverse("admin_group_detail", args=[self.group.pk])).status_code, 404)


class ViewTests(Base):
    def test_admin_mock_reviews_filter_batch_student_topic_and_date(self):
        recent_python = MockInterviewSession.objects.create(
            student=self.alice, role="Python", rating="4.00"
        )
        older_python = MockInterviewSession.objects.create(
            student=self.alice, role="Python", rating="3.00"
        )
        older_python.created_at = timezone.now() - timedelta(days=40)
        older_python.save(update_fields=["created_at"])
        MockInterviewSession.objects.create(
            student=self.alice, role="Django", rating="5.00"
        )
        MockInterviewSession.objects.create(
            student=self.bob, role="Python", rating="2.00"
        )
        other_admin = User.objects.create_user(
            "other-admin", password="pw12345!", is_admin=True
        )
        other_group = Group.objects.create(name="Other batch", admin=other_admin)
        other_student = User.objects.create_user(
            "other-student", password="pw12345!", is_student=True
        )
        GroupMembership.objects.create(group=other_group, student=other_student)
        MockInterviewSession.objects.create(
            student=other_student, role="Private role", rating="2.00"
        )
        today = timezone.localdate()
        request = RequestFactory().get(reverse("admin_mock_interviews"), {
            "batch": self.group.pk,
            "student": self.alice.pk,
            "topic": "Python",
            "from_date": (today - timedelta(days=2)).isoformat(),
            "to_date": today.isoformat(),
        })
        request.user = self.admin

        with patch("tracker.views.mock.render") as mock_render:
            from .views import admin_mock_interviews

            admin_mock_interviews(request)

        sessions = list(mock_render.call_args.args[2]["page_obj"].object_list)
        self.assertEqual(sessions, [recent_python])

    def test_admin_mock_reviews_batch_selection_scopes_student_options(self):
        another_batch = Group.objects.create(
            name="Batch B", admin=self.admin
        )
        another_student = User.objects.create_user(
            "another-batch-student", is_student=True
        )
        GroupMembership.objects.create(
            group=another_batch, student=another_student
        )
        request = RequestFactory().get(
            reverse("admin_mock_interviews"), {"batch": self.group.pk}
        )
        request.user = self.admin

        with patch("tracker.views.mock.render") as mock_render:
            from .views import admin_mock_interviews

            admin_mock_interviews(request)

        context = mock_render.call_args.args[2]
        self.assertEqual(context["selected_batch"], self.group)
        self.assertEqual(
            set(context["students"].values_list("pk", flat=True)),
            {self.alice.pk, self.bob.pk},
        )

    def test_admin_mock_reviews_scope_unfiltered_sessions(self):
        owned_session = MockInterviewSession.objects.create(
            student=self.alice, role="Python"
        )
        hr = User.objects.create_user(
            "managed-hr", password="pw12345!", is_hr=True, created_by=self.admin
        )
        hr_student = User.objects.create_user(
            "hr-created-student", password="pw12345!", is_student=True, created_by=hr
        )
        hr_session = MockInterviewSession.objects.create(
            student=hr_student, role="Django"
        )
        other_admin = User.objects.create_user(
            "reviews-admin", password="pw12345!", is_admin=True
        )
        other_group = Group.objects.create(name="Reviews private batch", admin=other_admin)
        other_student = User.objects.create_user(
            "reviews-private", password="pw12345!", is_student=True
        )
        GroupMembership.objects.create(group=other_group, student=other_student)
        MockInterviewSession.objects.create(student=other_student, role="Private topic")
        request = RequestFactory().get(reverse("admin_mock_interviews"), {
            "batch": "invalid",
            "student": "invalid",
        })
        request.user = self.admin

        with patch("tracker.views.mock.render") as mock_render:
            from .views import admin_mock_interviews

            admin_mock_interviews(request)

        sessions = list(mock_render.call_args.args[2]["page_obj"].object_list)
        self.assertEqual({session.pk for session in sessions}, {owned_session.pk, hr_session.pk})

    def test_admin_can_create_hr_account(self):
        self.client.force_login(self.admin)

        response = self.client.post(reverse("admin_hr_user_add"), {
            "username": "new-hr",
            "email": "new-hr@example.com",
            "password1": "S7rong-HR-password-99",
            "password2": "S7rong-HR-password-99",
        })

        self.assertRedirects(
            response, reverse("admin_hr_user_add"), fetch_redirect_response=False
        )
        hr = User.objects.get(username="new-hr")
        self.assertTrue(hr.is_hr)
        self.assertFalse(hr.is_admin)
        self.assertFalse(hr.is_student)
        self.assertEqual(hr.created_by, self.admin)

    def test_hr_can_add_and_only_list_their_students(self):
        hr = User.objects.create_user(
            "hr-owner", password="pw12345!", is_hr=True, created_by=self.admin
        )
        other_hr = User.objects.create_user(
            "hr-other", password="pw12345!", is_hr=True, created_by=self.admin
        )
        User.objects.create_user(
            "other-hr-student", password="pw12345!", is_student=True, created_by=other_hr
        )
        self.client.force_login(hr)

        response = self.client.post(reverse("admin_student_add"), {
            "username": "hr-student",
            "email": "hr-student@example.com",
            "password1": "S7rong-student-password-99",
            "password2": "S7rong-student-password-99",
        })

        self.assertRedirects(
            response, reverse("hr_students"), fetch_redirect_response=False
        )
        student = User.objects.get(username="hr-student")
        self.assertTrue(student.is_student)
        self.assertEqual(student.created_by, hr)

        other_admin = User.objects.create_user("batch-owner", is_admin=True)
        other_group = Group.objects.create(name="Private batch", admin=other_admin)
        GroupMembership.objects.create(group=other_group, student=self.bob)
        request = RequestFactory().get(reverse("hr_students"))
        request.user = hr
        with patch("tracker.views.students.render") as mock_render:
            from .views import hr_students

            hr_students(request)
        visible_students = list(mock_render.call_args.args[2]["students"])
        self.assertEqual(set(visible_students), {self.alice, self.bob, student})

        batch_request = RequestFactory().get(reverse("admin_groups"))
        batch_request.user = hr
        with patch("tracker.views.batches.render") as mock_render:
            from .views import admin_groups

            admin_groups(batch_request)
        visible_batches = list(mock_render.call_args.args[2]["groups"])
        self.assertEqual(visible_batches, [self.group])
        self.assertFalse(mock_render.call_args.args[2]["can_manage"])
        self.assertEqual(
            self.client.get(reverse("admin_group_detail", args=[other_group.pk])).status_code,
            404,
        )

        admin_request = RequestFactory().get(reverse("admin_students"))
        admin_request.user = self.admin
        with patch("tracker.views.students.render") as mock_render:
            from .views import admin_students

            admin_students(admin_request)
        admin_visible_students = list(mock_render.call_args.args[2]["students"])
        self.assertIn(student, admin_visible_students)

    def test_admin_mock_reviews_paginate_sessions(self):
        for _ in range(27):
            MockInterviewSession.objects.create(student=self.alice, role="Python")
        request = RequestFactory().get(reverse("admin_mock_interviews"), {
            "batch": self.group.pk,
            "student": self.alice.pk,
            "topic": "Python",
            "page": 2,
        })
        request.user = self.admin

        with patch("tracker.views.mock.render") as mock_render:
            from .views import admin_mock_interviews

            admin_mock_interviews(request)

        context = mock_render.call_args.args[2]
        self.assertEqual(context["result_count"], 27)
        self.assertEqual(len(context["page_obj"].object_list), 2)
        self.assertTrue(context["previous_page_url"])
        self.assertIsNone(context["next_page_url"])

    def test_main_pages_render_for_each_role(self):
        self.client.force_login(self.admin)
        for name, args in (
            ("admin_dashboard", ()),
            ("admin_interviews", ()),
            ("admin_groups", ()),
            ("admin_group_add", ()),
            ("admin_students", ()),
            ("admin_student_add", ()),
            ("admin_registrations", ()),
            ("admin_courses", ()),
            ("admin_reports", ()),
            ("admin_group_detail", (self.group.pk,)),
            ("admin_student_detail", (self.alice.pk,)),
        ):
            response = self.client.get(reverse(name, args=args))
            self.assertEqual(response.status_code, 200, name)
            self.assertContains(response, "Tweak Talent")
            self.assertContains(response, "/static/css/app.css")
            self.assertNotContains(response, "cdn.tailwindcss.com")

        self.client.force_login(self.alice)
        self.alice.pipeline_stage = User.STAGE_INTERVIEW
        self.alice.save(update_fields=["pipeline_stage"])
        for name, args in (
            ("student_dashboard", ()),
            ("student_courses", ()),
            ("student_interview_questions", ()),
            ("student_interviews", ()),
            ("student_interview_add", ()),
            ("student_interview_detail", (self.iv.pk,)),
        ):
            response = self.client.get(reverse(name, args=args))
            self.assertEqual(response.status_code, 200, name)
            self.assertContains(response, "Tweak Talent")

    def test_student_directory_is_scoped_to_admin_groups(self):
        unassigned = User.objects.create_user("unassigned", is_student=True)
        self.client.force_login(self.admin)

        response = self.client.get(reverse("admin_students"))

        self.assertContains(response, "alice")
        self.assertContains(response, "bob")
        self.assertNotContains(response, "unassigned")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            self.client.get(reverse("admin_student_detail", args=[unassigned.pk])).status_code,
            404,
        )

    def test_students_created_by_admin_are_in_directory(self):
        self.client.force_login(self.admin)
        response = self.client.post(reverse("admin_student_add"), {
            "username": "created-student",
            "email": "created@example.com",
            "password1": "T7rong-pass-99",
            "password2": "T7rong-pass-99",
        })

        student = User.objects.get(username="created-student")
        self.assertEqual(student.created_by, self.admin)
        self.assertRedirects(
            response, reverse("admin_student_detail", args=[student.pk]))
        self.assertEqual(self.client.get(reverse("admin_students")).status_code, 200)
        self.assertEqual(
            self.client.get(reverse("admin_student_detail", args=[student.pk])).status_code,
            200,
        )

    def test_student_directory_supports_search_and_three_views(self):
        self.client.force_login(self.admin)
        for mode in ("cards", "table", "list"):
            response = self.client.get(reverse("admin_students"), {"view": mode})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.context["view_mode"], mode)
            self.assertContains(response, "alice")
            self.assertContains(response, "Batch A")

        response = self.client.get(
            reverse("admin_students"), {"view": "table", "q": "alice"}
        )
        self.assertContains(response, "alice")
        self.assertNotContains(response, "bob")

    def test_interviews_batches_and_students_default_to_table_view(self):
        from .views import admin_groups, admin_interviews, admin_students

        for view in (admin_interviews, admin_groups, admin_students):
            with self.subTest(view=view.__name__):
                for params, expected_mode in (
                    ({}, "table"),
                    ({"view": "cards"}, "cards"),
                    ({"view": "list"}, "list"),
                ):
                    request = RequestFactory().get("/", params)
                    request.user = self.admin
                    with patch(f"{view.__module__}.render") as render_mock:
                        view(request)
                    self.assertEqual(
                        render_mock.call_args.args[2]["view_mode"], expected_mode
                    )

    def test_registration_queue_renders_verified_applications_and_decision_actions(self):
        registration = StudentRegistrationRequest.objects.create(
            username="pending-student",
            email="pending@example.com",
            password_hash="hashed-password",
            verification_code_hash="a" * 64,
            verification_expires_at=timezone.now() + timedelta(minutes=10),
            status=StudentRegistrationRequest.AWAITING_APPROVAL,
            verified_at=timezone.now(),
        )
        self.client.force_login(self.admin)

        response = self.client.get(reverse("admin_registrations"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["pending_count"], 1)
        self.assertContains(response, "Registration review")
        self.assertContains(response, registration.email)
        self.assertContains(response, "Approve")
        self.assertContains(response, "Decline")
        self.assertContains(response, "data-confirm=")

    def test_other_admin_cannot_view_student_details(self):
        other = User.objects.create_user("admin2", is_admin=True)
        self.client.force_login(other)
        self.assertEqual(
            self.client.get(reverse("admin_student_detail", args=[self.alice.pk])).status_code,
            404,
        )

    def test_admin_creates_group_and_adds_member(self):
        self.client.force_login(self.admin)
        unassigned = User.objects.create_user("unassigned-member", is_student=True)
        r = self.client.post(reverse("admin_group_add"), {"name": "Batch B", "description": ""})
        g = Group.objects.get(name="Batch B")
        self.assertRedirects(r, reverse("admin_group_detail", args=[g.pk]))
        response = self.client.get(reverse("admin_group_member_add", args=[g.pk]))
        self.assertContains(response, "unassigned-member")
        self.assertNotContains(response, "alice")
        self.client.post(
            reverse("admin_group_member_add", args=[g.pk]),
            {"student": unassigned.pk},
        )
        self.assertTrue(g.memberships.filter(student=unassigned).exists())

    def test_student_adds_interview_only_for_own_group(self):
        outsider_group = Group.objects.create(name="Other", admin=self.admin)
        self.alice.pipeline_stage = User.STAGE_INTERVIEW
        self.alice.save(update_fields=["pipeline_stage"])
        self.client.force_login(self.alice)
        data = {"company_name": "Globex", "role": "QA", "date_of_interview": "2026-01-10",
                "time_of_interview": "10:30", "interview_type": "walk_in", "first_round_type": "technical", "hr_name": "Pat", "hr_contact_number": "555"}
        r = self.client.post(
            reverse("student_interview_add"),
            {**data, "group": outsider_group.pk},
        )
        self.assertEqual(r.status_code, 200)  # form error, nothing created
        self.assertFalse(Interview.objects.filter(company_name="Globex").exists())
        self.client.post(
            reverse("student_interview_add"),
            {**data, "group": self.group.pk},
        )
        self.assertTrue(Interview.objects.filter(company_name="Globex", student=self.alice).exists())

    def test_student_saves_hr_contact_details(self):
        self.alice.pipeline_stage = User.STAGE_INTERVIEW
        self.alice.save(update_fields=["pipeline_stage"])
        self.client.force_login(self.alice)
        response = self.client.post(reverse("student_interview_add"), {
            "group": self.group.pk,
            "company_name": "Globex",
            "role": "QA",
            "job_posting_url": "https://example.com/jobs/qa",
            "date_of_interview": "2026-01-10",
            "time_of_interview": "14:00",
            "interview_type": "referral",
            "first_round_type": "hr",
            "hr_name": "Jordan Lee",
            "hr_contact_number": "+1 555 0123",
            "hr_email": "jordan@example.com",
        })

        interview = Interview.objects.get(company_name="Globex")
        self.assertRedirects(
            response, reverse("student_interview_detail", args=[interview.pk]))
        self.assertEqual(interview.hr_name, "Jordan Lee")
        self.assertEqual(interview.hr_contact_number, "+1 555 0123")
        self.assertEqual(interview.hr_email, "jordan@example.com")
        self.assertEqual(interview.job_posting_url, "https://example.com/jobs/qa")
        self.assertContains(
            self.client.get(reverse("student_interview_detail", args=[interview.pk])),
            "jordan@example.com",
        )

    def test_interview_table_links_company_and_role_posting_for_both_dashboards(self):
        self.iv.job_posting_url = "https://example.com/jobs/dev"
        self.iv.save(update_fields=["job_posting_url"])

        self.client.force_login(self.alice)
        student_response = self.client.get(
            reverse("student_interviews"), {"view": "table"})
        self.assertContains(
            student_response,
            reverse("student_interview_detail", args=[self.iv.pk]),
        )
        self.assertContains(
            student_response,
            reverse("student_interview_edit", args=[self.iv.pk]),
        )
        self.assertContains(student_response, 'href="https://example.com/jobs/dev"')
        student_dashboard_response = self.client.get(reverse("student_dashboard"))
        self.assertContains(
            student_dashboard_response, 'href="https://example.com/jobs/dev"')

        self.client.force_login(self.admin)
        admin_response = self.client.get(
            reverse("admin_interviews"), {"view": "table"})
        self.assertContains(
            admin_response,
            reverse("admin_interview_detail", args=[self.iv.pk]),
        )
        self.assertContains(admin_response, 'href="https://example.com/jobs/dev"')
        detail_response = self.client.get(
            reverse("admin_interview_detail", args=[self.iv.pk]))
        self.assertEqual(detail_response.status_code, 200)
        self.assertContains(detail_response, "Interview rounds")

    def test_missing_job_link_is_visible_and_actionable(self):
        self.client.force_login(self.alice)
        student_response = self.client.get(reverse("student_dashboard"))
        self.assertContains(student_response, "Add job link")
        self.assertContains(
            student_response, reverse("student_interview_edit", args=[self.iv.pk]))

        self.client.force_login(self.admin)
        admin_response = self.client.get(reverse("admin_dashboard"))
        self.assertContains(admin_response, "Not provided")
        self.assertContains(
            admin_response, reverse("admin_interview_detail", args=[self.iv.pk]))

    def test_student_course_and_question_pages_show_seeded_content(self):
        self.client.force_login(self.alice)

        course_response = self.client.get(reverse("student_courses"))
        self.assertEqual(course_response.status_code, 200)
        self.assertContains(course_response, "Python")
        self.assertContains(course_response, "Suggested roadmap")
        self.assertContains(course_response, "Set up Python and learn basic syntax")
        self.assertContains(course_response, "SQL (PostgreSQL)")
        self.assertEqual(LearningCourse.objects.count(), 7)

        questions_response = self.client.get(reverse("student_interview_questions"))
        self.assertEqual(questions_response.status_code, 200)
        self.assertContains(questions_response, "PRACTICE FOR YOUR NEXT STEP")
        self.assertContains(questions_response, "What is the difference between a list and a tuple?")
        self.assertContains(questions_response, "How do migrations keep a database schema in sync with models?")

    def test_admin_can_edit_and_preview_learning_content(self):
        course = LearningCourse.objects.get(name="Python")
        self.client.force_login(self.admin)
        manager = self.client.get(reverse("admin_courses"))
        self.assertContains(manager, reverse("admin_course_edit", args=[course.pk]))
        self.assertContains(manager, reverse("admin_course_preview", args=[course.pk]))

        response = self.client.post(
            reverse("admin_course_edit", args=[course.pk]),
            {
                "name": course.name,
                "summary": "Updated Python summary",
                "level": course.level,
                "duration": course.duration,
                "prerequisites": course.prerequisites,
                "learning_outcomes": course.learning_outcomes,
                "tools": course.tools,
                "roadmap": "New roadmap step",
                "interview_questions": "New sample question",
                "sort_order": course.sort_order,
            },
        )

        self.assertRedirects(response, reverse("admin_course_edit", args=[course.pk]))
        course.refresh_from_db()
        self.assertEqual(course.summary, "Updated Python summary")
        preview = self.client.get(reverse("admin_course_preview", args=[course.pk]))
        self.assertEqual(preview.status_code, 200)
        self.assertContains(preview, "New roadmap step")
        self.assertContains(preview, "New sample question")

    def test_admin_reports_show_outcomes_and_are_group_scoped(self):
        self.iv.job_posting_url = "https://example.com/acme"
        self.iv.hr_name = "Jordan Recruiter"
        self.iv.hr_email = "jordan@example.com"
        self.iv.save(update_fields=["job_posting_url", "hr_name", "hr_email"])
        InterviewStatus.objects.create(
            interview=self.iv, final_status=InterviewStatus.SELECTED)
        not_selected = Interview.objects.create(
            student=self.bob,
            group=self.group,
            company_name="Globex",
            role="Analyst",
            job_posting_url="https://example.com/globex",
            date_of_interview=date.today(),
            hr_name="Taylor HR",
            hr_contact_number="555-0100",
            hr_email="taylor@example.com",
        )
        InterviewStatus.objects.create(
            interview=not_selected,
            final_status=InterviewStatus.NOT_SELECTED,
        )
        other_admin = User.objects.create_user("report-admin", is_admin=True)
        other_group = Group.objects.create(name="Other group", admin=other_admin)
        GroupMembership.objects.create(group=other_group, student=self.bob)
        outside_interview = Interview.objects.create(
            student=self.bob,
            group=other_group,
            company_name="Private Co",
            role="Engineer",
            date_of_interview=date.today(),
        )
        InterviewStatus.objects.create(
            interview=outside_interview,
            final_status=InterviewStatus.SELECTED,
        )

        self.client.force_login(self.admin)
        response = self.client.get(reverse("admin_reports"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Selected")
        self.assertContains(response, "Not selected")
        self.assertContains(response, "Jordan Recruiter")
        self.assertContains(response, "https://example.com/acme")
        self.assertContains(response, "https://example.com/globex")
        self.assertNotIn("Private Co", _without_banners(response))

    def test_only_admin_can_manage_courses_and_view_reports(self):
        course = LearningCourse.objects.get(name="Python")
        self.client.force_login(self.alice)
        self.assertEqual(self.client.get(reverse("admin_courses")).status_code, 403)
        self.assertEqual(
            self.client.get(reverse("admin_course_preview", args=[course.pk])).status_code,
            403,
        )
        self.assertEqual(self.client.get(reverse("admin_reports")).status_code, 403)

    def test_final_result_preserves_rounds_and_returns_to_journey_when_editing(self):
        first = InterviewRound.objects.create(
            interview=self.iv, round_number=1, description="Screening",
            status=InterviewRound.CLEARED,
        )
        last = InterviewRound.objects.create(
            interview=self.iv, round_number=2, description="Final",
            status=InterviewRound.CLEARED,
        )
        self.client.force_login(self.alice)
        url = reverse("interview_status", args=[self.iv.pk])

        selected_response = self.client.post(url, {"final_status": "selected"})

        self.assertRedirects(selected_response, reverse("student_interviews"))
        first.refresh_from_db()
        last.refresh_from_db()
        self.assertEqual(first.status, InterviewRound.CLEARED)
        self.assertEqual(last.status, InterviewRound.CLEARED)

        rejected_response = self.client.post(url, {
            "final_status": "not-selected",
            "edit_mode": "1",
        })

        self.assertRedirects(
            rejected_response, reverse("student_interview_detail", args=[self.iv.pk])
        )
        first.refresh_from_db()
        last.refresh_from_db()
        self.assertEqual(first.status, InterviewRound.CLEARED)
        self.assertEqual(last.status, InterviewRound.CLEARED)

    def test_finalized_interview_requires_edit_mode_for_round_changes(self):
        rnd = InterviewRound.objects.create(
            interview=self.iv, round_number=1, description="Technical",
            status=InterviewRound.CLEARED,
        )
        InterviewStatus.objects.create(
            interview=self.iv, final_status=InterviewStatus.SELECTED)
        self.client.force_login(self.alice)

        detail_response = self.client.get(
            reverse("student_interview_detail", args=[self.iv.pk]))
        self.assertNotContains(detail_response, "Add round")
        self.assertNotContains(detail_response, "Save result")
        self.assertNotContains(detail_response, 'class="form-control round-status"')
        self.assertContains(
            detail_response,
            reverse("student_interview_edit", args=[self.iv.pk]),
        )
        edit_response = self.client.get(
            reverse("student_interview_edit", args=[self.iv.pk]))
        self.assertNotContains(edit_response, "Add round")
        self.assertNotContains(edit_response, "Save result")
        progress_response = self.client.get(
            reverse("student_interview_progress", args=[self.iv.pk]))
        self.assertContains(progress_response, "Add round")
        self.assertContains(progress_response, "Save result")

        update_response = self.client.post(
            reverse("round_update", args=[rnd.pk]),
            {"status": "pending", "edit_mode": "1"},
        )
        self.assertEqual(update_response.status_code, 200)
        self.assertFalse(InterviewStatus.objects.filter(interview=self.iv).exists())

    def test_admin_interview_detail_is_scoped_to_admin_groups(self):
        other_admin = User.objects.create_user("another-admin", is_admin=True)
        self.client.force_login(other_admin)
        response = self.client.get(
            reverse("admin_interview_detail", args=[self.iv.pk]))
        self.assertEqual(response.status_code, 404)

    def test_removing_student_from_group_preserves_interview_history(self):
        InterviewRound.objects.create(
            interview=self.iv, round_number=1, description="Technical")
        InterviewStatus.objects.create(interview=self.iv, final_status="selected")
        another_group = Group.objects.create(name="Batch B", admin=self.admin)
        GroupMembership.objects.create(group=another_group, student=self.alice)
        other_interview = Interview.objects.create(
            student=self.alice,
            group=another_group,
            company_name="Other company",
            role="Engineer",
            date_of_interview=date.today(),
        )
        self.client.force_login(self.admin)

        response = self.client.post(
            reverse("member_remove", args=[self.group.pk, self.alice.pk]))

        self.assertRedirects(response, reverse("admin_group_detail", args=[self.group.pk]))
        self.assertFalse(GroupMembership.objects.filter(
            group=self.group, student=self.alice).exists())
        self.assertTrue(Interview.objects.filter(pk=self.iv.pk).exists())
        self.assertTrue(InterviewRound.objects.filter(interview_id=self.iv.pk).exists())
        self.assertTrue(InterviewStatus.objects.filter(interview_id=self.iv.pk).exists())
        self.assertTrue(Interview.objects.filter(pk=other_interview.pk).exists())
        self.assertTrue(GroupMembership.objects.filter(
            group=another_group, student=self.alice).exists())

        new_group = Group.objects.create(name="Batch C", admin=self.admin)
        add_response = self.client.post(
            reverse("admin_group_member_add", args=[new_group.pk]),
            {"student": self.alice.pk},
        )
        self.assertEqual(add_response.status_code, 200)
        self.assertFalse(GroupMembership.objects.filter(
            group=new_group, student=self.alice).exists())
        available_response = self.client.get(
            reverse("admin_group_member_add", args=[new_group.pk]))
        self.assertNotIn("alice", _without_banners(available_response))
        self.client.force_login(self.admin)
        group_response = self.client.get(reverse("admin_group_detail", args=[new_group.pk]))
        self.assertNotIn("Acme", _without_banners(group_response))
        same_group_response = self.client.post(
            reverse("admin_group_member_add", args=[self.group.pk]),
            {"student": self.alice.pk},
        )
        self.assertEqual(same_group_response.status_code, 200)

        self.client.force_login(self.alice)
        response = self.client.get(reverse("student_interviews"))
        self.assertContains(response, "Acme")
        self.assertContains(response, "Other company")

    def test_deleting_membership_directly_preserves_interviews(self):
        membership = GroupMembership.objects.get(group=self.group, student=self.alice)

        membership.delete()

        self.assertTrue(Interview.objects.filter(pk=self.iv.pk).exists())

    def test_ajax_add_rounds_and_validation(self):
        self.client.force_login(self.alice)
        url = reverse("round_add", args=[self.iv.pk])
        response = self.client.post(url, {"round_type": "coding", "description": "Coding test"})
        self.assertEqual(response.status_code, 201)
        self.assertIn('class="form-control round-status"', response.json()["html"])
        blocked = self.client.post(url, {"round_type": "hr", "scheduled_date": "2030-01-02", "scheduled_time": "11:30"})
        self.assertEqual(blocked.status_code, 400)  # first round still pending
        first = self.iv.rounds.get(round_number=1)
        upd = reverse("round_update", args=[first.pk])
        self.assertEqual(self.client.post(upd, {"status": "cleared"}).status_code, 400)  # feedback required
        self.assertEqual(self.client.post(upd, {"status": "cleared", "feedback": "Solid"}).status_code, 200)
        first.refresh_from_db()
        self.assertEqual(first.feedback, "Solid")
        self.assertEqual(self.client.post(url, {"round_type": "hr"}).status_code, 400)
        self.assertEqual(self.client.post(url, {"round_type": "hr", "scheduled_date": "2030-01-02"}).status_code, 400)
        ok = self.client.post(url, {"round_type": "hr", "scheduled_date": "2030-01-02", "scheduled_time": "11:30"})
        self.assertEqual(ok.status_code, 201)
        self.assertEqual(self.iv.rounds.get(round_number=2).description, "HR round")
        self.assertEqual(list(self.iv.rounds.values_list("round_number", flat=True)), [1, 2])
        self.assertEqual(self.client.post(url, {"description": "  "}).status_code, 400)
        self.assertEqual(self.client.post(url, {"round_type": "other", "scheduled_date": "2030-01-03",
                                                "scheduled_time": "10:00"}).status_code, 400)

    def test_csrf_enforced_on_ajax(self):
        from django.test import Client
        c = Client(enforce_csrf_checks=True)
        c.force_login(self.alice)
        self.assertEqual(c.post(reverse("round_add", args=[self.iv.pk]), {"description": "x"}).status_code, 403)

    def test_final_status_requires_completed_rounds(self):
        self.client.force_login(self.alice)
        url = reverse("interview_status", args=[self.iv.pk])
        self.client.post(url, {"final_status": "selected"})
        self.assertFalse(InterviewStatus.objects.filter(interview=self.iv).exists())  # no rounds
        rnd = InterviewRound.objects.create(interview=self.iv, round_number=1, description="x")
        self.client.post(url, {"final_status": "selected"})
        self.assertFalse(InterviewStatus.objects.filter(interview=self.iv).exists())  # pending round
        self.client.post(reverse("round_update", args=[rnd.pk]), {"status": "cleared", "feedback": "Went well"})
        self.client.post(url, {"final_status": "selected"})
        self.assertEqual(InterviewStatus.objects.get(interview=self.iv).final_status, "selected")

    def test_pending_round_reopens_finalized_interview(self):
        self.client.force_login(self.alice)
        rnd = InterviewRound.objects.create(
            interview=self.iv, round_number=1, description="Technical", status="cleared")
        InterviewStatus.objects.create(interview=self.iv, final_status="selected")

        response = self.client.post(
            reverse("round_update", args=[rnd.pk]), {"status": "pending"})

        self.assertEqual(response.status_code, 200)
        self.assertJSONEqual(response.content, {
            "status": "pending",
            "badge": "status-pending",
            "feedback": "",
            "final_status": "in-progress",
            "final_label": "In progress",
        })
        self.assertFalse(InterviewStatus.objects.filter(interview=self.iv).exists())


class MockProgressTests(TestCase):
    def test_progress_summarises_topics_levels_and_suggestion(self):
        from tracker.models import MockInterviewSession
        from tracker.views.mock import _mock_progress

        student = User.objects.create_user("prog", password="pw12345!", is_student=True)
        for topic, rating, level in [("Python", 2, "easy"), ("SQL", 4, "medium")]:
            MockInterviewSession.objects.create(
                student=student, role=topic, rating=rating, difficulty=level)
        progress = _mock_progress(student)
        self.assertEqual(progress["topics"][0]["topic"], "Python")
        self.assertTrue(progress["topics"][0]["weak"])
        self.assertEqual(progress["suggestion"]["topic"], "Python")
        self.assertEqual([x["level"] for x in progress["levels"]], ["Easy", "Medium"])

    def test_integrity_score_and_level(self):
        from tracker.models import MockInterviewSession

        session = MockInterviewSession(integrity_events=[{"type": "paste"}] * 3)
        self.assertEqual(session.integrity_score, 70)
        self.assertEqual(session.integrity_level, "medium")


class MockLiteModeTests(TestCase):
    def setUp(self):
        self.student = User.objects.create_user("lite", password="pw12345!", is_student=True)
        self.client.force_login(self.student)
        from tracker.models import MockInterviewSession
        self.session = MockInterviewSession.objects.create(student=self.student, role="Python")
        self.url = reverse("student_mock_interview_ai")

    def post(self, **extra):
        payload = {"action": "feedback", "consent": True, "role": "Python", "session_id": self.session.pk,
                   "question_number": 1, "question": "What is a list?", **extra}
        return self.client.post(self.url, payload, content_type="application/json")

    @patch("tracker.services.mock_scoring.generate_json", return_value={"score": 4, "answer_feedback": "Good."})
    def test_text_answer_without_camera_is_scored(self, mock_ai):
        response = self.post(text="A list is an ordered, mutable sequence.", lite=True)
        self.assertEqual(response.status_code, 200)
        from tracker.services import mock_scoring
        mock_scoring.process_pending()
        score = self.session.scores.get(question_number=1)
        self.assertEqual(score.score, 4)
        self.assertEqual(score.camera_feedback, "")
        self.assertEqual(len(mock_ai.call_args.args[0]), 1)

    def test_text_answer_requires_lite_flag(self):
        self.assertEqual(self.post(text="answer").status_code, 400)

    def test_empty_text_is_rejected(self):
        self.assertEqual(self.post(text="  ", lite=True).status_code, 400)


class PrepTrackerTests(TestCase):
    def setUp(self):
        from tracker.models import Group, GroupMembership, Interview, InterviewRound
        self.student = User.objects.create_user("prep", password="pw12345!", is_student=True)
        admin = User.objects.create_user("prepadmin", password="pw12345!", is_admin=True)
        group = Group.objects.create(name="B1", admin=admin)
        GroupMembership.objects.create(group=group, student=self.student)
        today = timezone.localdate()
        self.iv = Interview.objects.create(
            student=self.student, group=group, company_name="Acme", role="Dev",
            date_of_interview=today + timedelta(days=1))
        self.rnd = InterviewRound.objects.create(
            interview=self.iv, round_number=1, description="Technical",
            scheduled_date=today + timedelta(days=2))
        self.client.force_login(self.student)

    def test_notes_are_saved(self):
        response = self.client.post(reverse("interview_notes", args=[self.iv.pk]), {"prep_notes": "Revise SQL"})
        self.assertEqual(response.status_code, 302)
        self.iv.refresh_from_db()
        self.assertEqual(self.iv.prep_notes, "Revise SQL")

    def test_round_date_can_be_changed_but_not_by_others(self):
        url = reverse("round_schedule", args=[self.rnd.pk])
        self.assertEqual(self.client.post(url, {"scheduled_date": "2030-01-05"}).status_code, 200)
        self.rnd.refresh_from_db()
        self.assertEqual(str(self.rnd.scheduled_date), "2030-01-05")
        other = User.objects.create_user("other", password="pw12345!", is_student=True)
        self.client.force_login(other)
        self.assertEqual(self.client.post(url, {"scheduled_date": "2030-02-01"}).status_code, 404)

    def test_reminders_and_calendar(self):
        from tracker.views.calendar import _reminders
        items = _reminders(self.student)
        self.assertEqual([i["when"] for i in items], ["Tomorrow", "In 2 days"])
        response = self.client.get(reverse("student_calendar"))
        self.assertContains(response, "Acme interview")
        self.assertContains(response, "Acme: Technical")
        self.assertEqual(self.client.get(reverse("student_calendar") + "?month=bad").status_code, 200)
        self.assertContains(self.client.get(reverse("student_dashboard")), "Coming up this week")

    def test_first_round_on_interview_date_is_not_duplicated(self):
        from tracker.views.calendar import _schedule_events
        self.rnd.scheduled_date = self.iv.date_of_interview
        self.rnd.status = InterviewRound.ATTENDED
        self.rnd.save()
        events = _schedule_events(
            self.student, self.iv.date_of_interview, self.iv.date_of_interview)
        self.assertEqual([e["kind"] for e in events], ["round"])


class RetentionTests(TestCase):
    def setUp(self):
        from datetime import timedelta

        from django.utils import timezone
        self.student = User.objects.create_user("ret", password="pw", is_student=True)
        events = [{"type": "tab_hidden", "at": "x"}, {"type": "copy", "at": "x"}]
        self.old = MockInterviewSession.objects.create(
            student=self.student, role="Python", rating=4, integrity_events=events)
        MockInterviewSession.objects.filter(pk=self.old.pk).update(
            created_at=timezone.now() - timedelta(days=31))
        self.new = MockInterviewSession.objects.create(
            student=self.student, role="Python", rating=3, integrity_events=events)

    def test_purge_keeps_score_and_rating(self):
        from .retention import purge_old_mock_data
        before = MockInterviewSession.objects.get(pk=self.old.pk).integrity_score
        self.assertEqual(purge_old_mock_data(30), 1)
        old = MockInterviewSession.objects.get(pk=self.old.pk)
        self.assertEqual(old.integrity_events, [])
        self.assertEqual(old.integrity_score, before)
        self.assertEqual(old.integrity_flag_count, 2)
        self.assertEqual(float(old.rating), 4.0)
        self.assertEqual(len(MockInterviewSession.objects.get(pk=self.new.pk).integrity_events), 2)

    def test_cron_requires_secret(self):
        with self.settings(CRON_SECRET="s3"):
            self.assertEqual(self.client.get("/cron/purge-mock-data/").status_code, 403)
            ok = self.client.get("/cron/purge-mock-data/", HTTP_AUTHORIZATION="Bearer s3")
            self.assertEqual(ok.json()["purged"], 1)


class CsrfLogoutTests(TestCase):
    def test_stale_token_logout_still_logs_out(self):
        User.objects.create_user("csrfu", password="pw", is_student=True)
        client = Client(enforce_csrf_checks=True)
        client.login(username="csrfu", password="pw")
        response = client.post("/logout/")
        self.assertRedirects(response, "/login/", fetch_redirect_response=False)
        self.assertNotIn("_auth_user_id", client.session)


class AdminStudentProgressTests(TestCase):
    def test_admin_sees_mock_progress(self):
        admin = User.objects.create_user("adm9", password="pw", is_admin=True)
        student = User.objects.create_user("stu9", password="pw", is_student=True, created_by=admin)
        MockInterviewSession.objects.create(student=student, role="Python", rating=4, difficulty="easy")
        self.client.login(username="adm9", password="pw")
        response = self.client.get(f"/admin/students/{student.pk}/")
        self.assertContains(response, "Mock interview progress")
        self.assertContains(response, "By topic")
        self.assertContains(response, "Python")


class AdminDashboardBatchFilterTests(TestCase):
    def test_filter_by_batch(self):
        admin = User.objects.create_user("adm8", password="pw", is_admin=True)
        a = User.objects.create_user("inbatch", password="pw", is_student=True, created_by=admin)
        b = User.objects.create_user("otherbatch", password="pw", is_student=True, created_by=admin)
        g1 = Group.objects.create(name="B1", admin=admin)
        g2 = Group.objects.create(name="B2", admin=admin)
        GroupMembership.objects.create(group=g1, student=a)
        GroupMembership.objects.create(group=g2, student=b)
        MockInterviewSession.objects.create(student=a, role="Python", rating=4)
        self.client.login(username="adm8", password="pw")
        response = self.client.get(f"/admin/dashboard/?batch={g1.pk}")
        self.assertContains(response, "Students progress")
        self.assertContains(response, "inbatch")
        self.assertNotContains(response, "otherbatch")
        self.assertContains(response, "Mock 4.0/5")
        self.assertContains(self.client.get("/admin/dashboard/"), "otherbatch")


class InterviewTimeAndAdminCalendarTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user("adm7", password="pw", is_admin=True)
        self.stu = User.objects.create_user(
            "stu7", password="pw", is_student=True, created_by=self.admin,
            pipeline_stage=User.STAGE_INTERVIEW,
        )
        self.group = Group.objects.create(name="B7", admin=self.admin)
        GroupMembership.objects.create(group=self.group, student=self.stu)

    def test_hr_name_and_mobile_required_when_adding_interview(self):
        self.client.force_login(self.stu)
        response = self.client.post(reverse("student_interview_add"), {
            "group": self.group.pk, "company_name": "Acme", "role": "Dev",
            "date_of_interview": "2026-01-10", "first_round_type": "coding"})
        self.assertEqual(response.status_code, 200)
        self.assertIn("hr_name", response.context["form"].errors)
        response = self.client.post(reverse("student_interview_add"), {
            "group": self.group.pk, "company_name": "Acme", "role": "Dev",
            "date_of_interview": "2026-01-10", "first_round_type": "coding",
            "hr_name": "Acme recruiter"})
        self.assertIn("hr_contact_number", response.context["form"].errors)
        response = self.client.post(reverse("student_interview_add"), {
            "group": self.group.pk, "company_name": "Acme", "role": "Dev",
            "date_of_interview": "2026-01-10", "first_round_type": "coding",
            "hr_name": "Acme recruiter", "hr_contact_number": "1234567890"})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(Interview.objects.exists())

    def test_admin_calendar_shows_student_company_and_time(self):
        import datetime
        today = timezone.localdate()
        Interview.objects.create(
            student=self.stu, group=self.group, company_name="Initech", role="Dev",
            date_of_interview=today, time_of_interview=datetime.time(15, 30),
            attendance=Interview.ATTENDED)
        self.client.force_login(self.admin)
        response = self.client.get(reverse("admin_calendar"))
        self.assertContains(response, "stu7 · Initech")
        self.assertContains(response, "03:30 PM")
        other = Group.objects.create(name="B8", admin=self.admin)
        self.assertNotContains(
            self.client.get(reverse("admin_calendar") + f"?batch={other.pk}"), "Initech")


class InterviewManagementTests(TestCase):
    def setUp(self):
        import datetime
        self.admin = User.objects.create_user("adm6", password="pw", is_admin=True)
        self.stu = User.objects.create_user(
            "stu6", password="pw", is_student=True, created_by=self.admin,
            pipeline_stage=User.STAGE_INTERVIEW,
        )
        self.group = Group.objects.create(name="B6", admin=self.admin)
        GroupMembership.objects.create(group=self.group, student=self.stu)
        self.today = timezone.localdate()
        self.iv = Interview.objects.create(
            student=self.stu, group=self.group, company_name="Acme", role="Dev",
            date_of_interview=self.today, time_of_interview=datetime.time(10, 0),
            interview_type="walk_in", hr_name="H", hr_contact_number="1")
        self.form_data = {
            "group": self.group.pk, "company_name": "Acme", "role": "Dev",
            "date_of_interview": self.today.isoformat(), "time_of_interview": "11:00",
            "interview_type": "referral", "first_round_type": "hr", "hr_name": "H", "hr_contact_number": "1",
        }

    def test_duplicate_warns_then_allows_with_confirmation(self):
        self.client.force_login(self.stu)
        url = reverse("student_interview_add")
        response = self.client.post(url, self.form_data)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "already have an interview for Dev at Acme")
        self.assertContains(response, "Save anyway")
        self.assertEqual(Interview.objects.count(), 1)
        self.client.post(url, {**self.form_data, "confirm_clash": "on"})
        self.assertEqual(Interview.objects.count(), 2)

    def test_same_slot_clash_warns(self):
        self.client.force_login(self.stu)
        data = {**self.form_data, "company_name": "Other", "time_of_interview": "10:00"}
        response = self.client.post(reverse("student_interview_add"), data)
        self.assertContains(response, "same date and time")

    def test_admin_filters_and_csv_export(self):
        Interview.objects.create(
            student=self.stu, group=self.group, company_name="Globex", role="QA",
            date_of_interview=self.today, interview_type="hr_call", hr_name="Zed", hr_contact_number="999")
        self.client.force_login(self.admin)
        page = self.client.get(reverse("admin_interviews") + "?type=hr_call")
        self.assertContains(page, 'class="admin-interview-filters"')
        self.assertContains(page, 'class="admin-interview-filter-fields"')
        self.assertContains(page, 'class="form-control" id="f-student"')
        self.assertContains(page, "Globex")
        self.assertNotContains(page, ">Acme<")
        page = self.client.get(reverse("admin_interviews") + "?company=acm&view=table")
        self.assertContains(page, "Acme")
        self.assertNotContains(page, "Globex")
        csv_response = self.client.get(reverse("admin_interviews_export") + "?type=hr_call")
        body = csv_response.content.decode()
        self.assertIn("Globex", body)
        self.assertIn("Zed", body)
        self.assertNotIn("Acme", body)

    def test_trainer_note_visibility(self):
        self.client.force_login(self.admin)
        self.client.post(reverse("admin_interview_notes", args=[self.iv.pk]),
                         {"text": "Practice system design"})
        self.client.force_login(self.stu)
        detail = reverse("student_interview_detail", args=[self.iv.pk])
        self.assertNotContains(self.client.get(detail), "Practice system design")
        self.client.force_login(self.admin)
        self.client.post(reverse("admin_interview_notes", args=[self.iv.pk]),
                         {"text": "Practice system design", "visible_to_student": "on"})
        self.client.force_login(self.stu)
        self.assertContains(self.client.get(detail), "Practice system design")

    def test_quick_actions(self):
        self.client.force_login(self.stu)
        url = reverse("student_interview_quick", args=[self.iv.pk])
        self.client.post(url, {"action": "no_show"})
        self.iv.refresh_from_db()
        self.assertEqual(self.iv.attendance, "no_show")
        self.client.post(url, {"action": "no_show"})
        self.iv.refresh_from_db()
        self.assertEqual(self.iv.attendance, "")
        self.client.post(url, {"action": "offer"})
        self.iv.refresh_from_db()
        self.assertEqual(self.iv.final_status, "selected")
        other = User.objects.create_user("stuX", password="pw", is_student=True)
        self.client.force_login(other)
        self.assertEqual(self.client.post(url, {"action": "attended"}).status_code, 404)
        self.client.force_login(self.admin)
        self.client.post(reverse("admin_interview_quick", args=[self.iv.pk]), {"action": "rescheduled"})
        self.iv.refresh_from_db()
        self.assertEqual(self.iv.attendance, "rescheduled")

    def test_calendar_views_and_more_popup(self):
        self.iv.attendance = Interview.ATTENDED
        self.iv.save(update_fields=["attendance"])
        for i in range(4):
            Interview.objects.create(
                student=self.stu, group=self.group, company_name=f"Co{i}", role="R",
                date_of_interview=self.today, interview_type="walk_in", hr_name="h", hr_contact_number="1",
                attendance=Interview.ATTENDED)
        self.client.force_login(self.admin)
        base = reverse("admin_calendar")
        month = self.client.get(base)
        self.assertContains(month, "<title>Interview calendar", html=False)
        self.assertContains(month, ">Interview calendar</span>", html=False)
        self.assertContains(month, "more</button>")
        self.assertContains(month, "calendar-mobile-agenda")
        for view in ("week", "day", "list"):
            page = self.client.get(f"{base}?view={view}&date={self.today.isoformat()}")
            self.assertContains(page, "Co3")
        self.assertContains(self.client.get(base + "?view=week&date=bogus"), "calendar-week")
        self.client.force_login(self.stu)
        student_calendar = self.client.get(reverse("student_calendar") + "?view=list")
        self.assertContains(student_calendar, "<title>Interview calendar", html=False)
        self.assertContains(student_calendar, ">Interview calendar</span>", html=False)
        self.assertContains(student_calendar, "Acme")

    def test_calendar_status_colour(self):
        self.client.force_login(self.stu)
        self.client.post(reverse("student_interview_quick", args=[self.iv.pk]), {"action": "attended"})
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse("admin_calendar")), "ev-attended")


class RoundFlowTests(TestCase):
    def setUp(self):
        import datetime
        self.admin = User.objects.create_user("adm7", password="pw", is_admin=True)
        self.stu = User.objects.create_user(
            "stu7", password="pw", is_student=True, created_by=self.admin,
            pipeline_stage=User.STAGE_INTERVIEW,
        )
        self.group = Group.objects.create(name="B7", admin=self.admin)
        GroupMembership.objects.create(group=self.group, student=self.stu)
        self.client.force_login(self.stu)
        self.future = timezone.localdate() + datetime.timedelta(days=5)

    def test_first_round_created_and_result_locked_until_time_passes(self):
        self.client.post(reverse("student_interview_add"), {
            "group": self.group.pk, "company_name": "Acme", "role": "Dev",
            "date_of_interview": self.future.isoformat(), "time_of_interview": "10:00",
            "interview_type": "walk_in", "first_round_type": "coding",
            "hr_name": "H", "hr_contact_number": "1"})
        rnd = InterviewRound.objects.get()
        self.assertEqual((rnd.round_number, rnd.round_type, rnd.scheduled_date), (1, "coding", self.future))
        resp = self.client.post(reverse("round_update", args=[rnd.pk]), {"status": "cleared", "feedback": "ok"})
        self.assertEqual(resp.status_code, 400)
        InterviewRound.objects.filter(pk=rnd.pk).update(scheduled_date=timezone.localdate() - __import__("datetime").timedelta(days=1))
        resp = self.client.post(reverse("round_update", args=[rnd.pk]), {"status": "cleared", "feedback": "ok"})
        self.assertEqual(resp.status_code, 200)


class NotesReplyTests(TestCase):
    def test_student_sees_visible_notes_and_replies(self):
        from tracker.models import InterviewNote
        admin = User.objects.create_user("adm8", password="pw", is_admin=True)
        stu = User.objects.create_user("stu8", password="pw", is_student=True, created_by=admin)
        other = User.objects.create_user("oth8", password="pw", is_student=True, created_by=admin)
        group = Group.objects.create(name="B8", admin=admin)
        iv = Interview.objects.create(student=stu, group=group, company_name="Hooli", role="Dev",
                                      date_of_interview=timezone.localdate())
        shown = InterviewNote.objects.create(interview=iv, author=admin, text="Revise SQL", visible_to_student=True)
        hidden = InterviewNote.objects.create(interview=iv, author=admin, text="Secret thing")
        self.client.force_login(stu)
        page = self.client.get(reverse("student_notes"))
        self.assertContains(page, "Hooli")
        self.assertContains(page, "Revise SQL")
        self.assertNotContains(page, "Secret thing")
        self.client.post(reverse("student_note_reply", args=[shown.pk]), {"text": "Will do"})
        self.assertEqual(shown.replies.count(), 1)
        self.assertEqual(self.client.post(reverse("student_note_reply", args=[hidden.pk]), {"text": "x"}).status_code, 404)
        self.client.force_login(other)
        self.assertEqual(self.client.post(reverse("student_note_reply", args=[shown.pk]), {"text": "x"}).status_code, 404)
        self.client.force_login(admin)
        dash = self.client.get(reverse("admin_dashboard"))
        self.assertContains(dash, "New student reply")
        self.assertContains(dash, "Will do")
        self.assertContains(self.client.get(reverse("admin_interview_detail", args=[iv.pk])), "Will do")
        self.assertNotContains(self.client.get(reverse("admin_dashboard")), "New student reply")
        self.client.post(reverse("admin_note_reply", args=[shown.pk]), {"text": "Great, keep going"})
        self.assertEqual(shown.replies.count(), 2)
        self.assertEqual(self.client.post(reverse("admin_note_reply", args=[hidden.pk]), {"text": "x"}).status_code, 302)
        self.assertEqual(hidden.replies.count(), 0)
        self.assertNotContains(self.client.get(reverse("admin_dashboard")), "New student reply")
        self.client.force_login(stu)
        self.assertContains(self.client.get(reverse("student_notes")), "Great, keep going")
