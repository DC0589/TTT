import csv
from importlib import import_module
from io import StringIO
from types import SimpleNamespace

from django.apps import apps
from django.db import connection
from django.test import TestCase
from django.urls import reverse

from .models import Group, GroupMembership, HRCall, HRContact, Interview, User


class HRContactTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_user("contacts-admin", is_admin=True)
        cls.other_admin = User.objects.create_user("contacts-other-admin", is_admin=True)
        cls.student = User.objects.create_user(
            "contacts-student", is_student=True, pipeline_stage=User.STAGE_INTERVIEW
        )
        cls.other_student = User.objects.create_user("contacts-other", is_student=True)
        cls.group = Group.objects.create(name="Contacts batch", admin=cls.admin)
        GroupMembership.objects.create(group=cls.group, student=cls.student)

    def test_student_navigation_and_contact_crud(self):
        self.client.force_login(self.student)
        response = self.client.get(reverse("student_hr_contacts"))
        self.assertContains(response, reverse("student_hr_contacts"))
        self.assertContains(response, "Interview Contacts")
        self.assertContains(response, "Call Log")
        data = {"name": "Recruiter", "mobile_number": "1234567890", "email": "hr@example.com", "company": "Example"}
        self.assertEqual(self.client.post(reverse("student_add_hr_contact"), data).status_code, 302)
        contact = HRContact.objects.get(student=self.student)
        response = self.client.post(reverse("student_edit_hr_contact", args=[contact.pk]), {**data, "name": "Updated"})
        self.assertEqual(response.status_code, 302)
        self.assertContains(self.client.get(reverse("student_hr_contacts")), "Updated")

    def test_staff_profile_link_and_access_scope(self):
        contact = HRContact.objects.create(
            student=self.student, name="Recruiter", mobile_number="123",
            email="hr@example.com", company="Example",
        )
        HRCall.objects.create(
            student=self.student, hr_contact=contact, call_date="2026-12-01T10:00:00Z",
            notes="Private call note",
        )
        url = reverse("admin_student_hr_contacts", args=[self.student.pk])
        self.client.force_login(self.admin)
        profile = self.client.get(reverse("admin_student_detail", args=[self.student.pk]))
        self.assertContains(profile, url)
        self.assertContains(profile, "View HR details")
        response = self.client.get(url)
        self.assertContains(response, "Recruiter")
        self.assertContains(response, "123")
        self.assertContains(response, "hr@example.com")
        self.assertContains(response, "Example")
        self.assertNotContains(response, "Call Log")
        self.assertNotContains(response, "Interview Contacts")
        self.assertNotContains(response, "Private call note")
        self.client.force_login(self.other_admin)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.client.force_login(self.other_student)
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_call_contact_choices_and_submission_are_student_scoped(self):
        own = HRContact.objects.create(student=self.student, name="Own", mobile_number="123", company="A")
        other = HRContact.objects.create(student=self.other_student, name="Private", mobile_number="456", company="B")
        self.client.force_login(self.student)
        url = reverse("student_add_hr_call")
        self.assertNotContains(self.client.get(url), "Private")
        data = {"hr_contact": other.pk, "call_type": "outgoing", "call_date": "2026-12-01T10:00"}
        response = self.client.post(url, data)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(HRCall.objects.exists())
        self.assertEqual(self.client.post(url, {**data, "hr_contact": own.pk}).status_code, 302)
        self.assertEqual(HRCall.objects.get().hr_contact, own)

    def test_staff_directory_lists_managed_students_and_hr_details(self):
        second = User.objects.create_user("second-student", is_student=True, created_by=self.admin)
        HRContact.objects.create(
            student=self.student, name="Recruiter One", mobile_number="111",
            email="one@example.com", company="Company One",
        )
        HRContact.objects.create(student=self.student, name="Recruiter Two", mobile_number="222", company="Company Two")
        HRContact.objects.create(student=self.other_student, name="Private Recruiter", mobile_number="333", company="Private")
        url = reverse("admin_hr_contacts")
        self.client.force_login(self.admin)
        response = self.client.get(url)
        for value in ("contacts-student", "Recruiter One", "one@example.com", "Company Two", "second-student", "No HR details added yet."):
            self.assertContains(response, value)
        self.assertNotContains(response, "Private Recruiter")
        self.assertNotContains(response, "Call Log")
        self.assertContains(response, f'href="{url}"')
        self.assertIn(second, response.context["page_obj"].object_list)
        hr = User.objects.create_user("contacts-hr", is_hr=True, created_by=self.admin)
        self.client.force_login(hr)
        response = self.client.get(url)
        self.assertContains(response, "Recruiter One")
        self.assertNotContains(response, "Private Recruiter")
        self.client.force_login(self.other_student)
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_staff_directory_paginates_students(self):
        User.objects.bulk_create([
            User(username=f"student-{i:02}", is_student=True, created_by=self.admin)
            for i in range(25)
        ])
        self.client.force_login(self.admin)
        response = self.client.get(reverse("admin_hr_contacts"))
        self.assertContains(response, "Page 1 of 2")
        self.assertContains(response, "Next")
        response = self.client.get(reverse("admin_hr_contacts"), {"page": 2})
        self.assertContains(response, "Page 2 of 2")
        self.assertContains(response, "student-24")

    def test_hr_details_export_includes_all_managed_students_and_is_csv_safe(self):
        User.objects.bulk_create([
            User(username=f"student-{i:02}", is_student=True, created_by=self.admin)
            for i in range(25)
        ])
        HRContact.objects.create(
            student=self.student, name="=Recruiter", mobile_number="+123",
            email="hr@example.com", company="Example, Inc",
        )
        HRContact.objects.create(student=self.student, name="Second", mobile_number="456", company="Other")
        HRContact.objects.create(student=self.other_student, name="Private", mobile_number="999", company="Hidden")
        self.client.force_login(self.admin)
        url = reverse("admin_hr_contacts_export")
        self.assertContains(self.client.get(reverse("admin_hr_contacts")), url)
        response = self.client.get(url, {"page": 1})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "text/csv; charset=utf-8")
        self.assertIn('filename="student-hr-details.csv"', response["Content-Disposition"])
        rows = list(csv.reader(StringIO(response.content.decode("utf-8"))))
        self.assertEqual(rows[0], ["Student username", "Student name", "Company", "HR name", "HR mobile", "HR email"])
        self.assertIn(["contacts-student", "contacts-student", "Example, Inc", "'=Recruiter", "'+123", "hr@example.com"], rows)
        self.assertIn(["contacts-student", "contacts-student", "Other", "Second", "456", ""], rows)
        self.assertIn(["student-24", "student-24", "", "", "", ""], rows)
        self.assertNotIn("Private", response.content.decode("utf-8"))
        hr = User.objects.create_user("export-hr", is_hr=True, created_by=self.admin)
        self.client.force_login(hr)
        self.assertEqual(self.client.get(url).status_code, 200)
        self.client.force_login(self.other_student)
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_interview_populates_and_contact_edit_updates_interview(self):
        self.client.force_login(self.student)
        data = {
            "group": self.group.pk, "company_name": "Example", "role": "Developer",
            "date_of_interview": "2026-12-10", "hr_name": "Recruiter",
            "hr_contact_number": "1234567890", "hr_email": "hr@example.com",
            "first_round_type": "technical",
        }
        response = self.client.post(reverse("student_interview_add"), {**data, "hr_contact_number": ""})
        self.assertIn("hr_contact_number", response.context["form"].errors)
        self.assertEqual(self.client.post(reverse("student_interview_add"), data).status_code, 302)
        interview = Interview.objects.get(student=self.student)
        contact = HRContact.objects.get(interview=interview)
        self.assertEqual(contact.mobile_number, "1234567890")
        self.client.post(reverse("student_edit_hr_contact", args=[contact.pk]), {
            "name": "Updated", "mobile_number": "9999999999", "company": "Example", "email": "new@example.com",
        })
        interview.refresh_from_db()
        self.assertEqual(interview.hr_name, "Updated")
        self.assertEqual(interview.hr_contact_number, "9999999999")
        self.assertEqual(self.client.post(reverse("student_interview_edit", args=[interview.pk]), {
            **data, "hr_name": "Edited from interview", "hr_contact_number": "8888888888",
        }).status_code, 302)
        contact.refresh_from_db()
        self.assertEqual(contact.name, "Edited from interview")
        self.assertEqual(contact.mobile_number, "8888888888")
        self.client.force_login(self.admin)
        self.assertContains(
            self.client.get(reverse("admin_student_hr_contacts", args=[self.student.pk])),
            "Edited from interview",
        )

    def test_existing_interview_details_are_backfilled_once(self):
        interview = Interview.objects.create(
            student=self.student, group=self.group, company_name="Legacy", role="Developer",
            date_of_interview="2026-12-10", hr_name="Existing recruiter", hr_contact_number="123",
        )
        backfill = import_module("tracker.migrations.0061_backfill_interview_hr_contacts").backfill_contacts
        backfill(apps, SimpleNamespace(connection=connection))
        backfill(apps, SimpleNamespace(connection=connection))
        contacts = HRContact.objects.filter(interview=interview)
        self.assertEqual(contacts.count(), 1)
        self.assertEqual(contacts.get().mobile_number, "123")
