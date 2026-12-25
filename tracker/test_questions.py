from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from .models import MockQuestion, User


class AdminQuestionImportTests(TestCase):
    def setUp(self):
        admin = User.objects.create_user("question-admin", is_admin=True)
        self.client.force_login(admin)

    def _upload(self, content):
        return self.client.post(
            reverse("admin_questions_import"),
            {"file": SimpleUploadedFile("questions.csv", content, content_type="text/csv")},
        )

    def test_imports_topic_question_csv(self):
        response = self._upload(
            b'topic,question\nPython,"What is a list, and when would you use one?"\n'
        )

        self.assertEqual(response.status_code, 302)
        question = MockQuestion.objects.get(text="What is a list, and when would you use one?")
        self.assertEqual(question.topic, "Python")
        self.assertEqual(question.text, "What is a list, and when would you use one?")
        self.assertEqual(question.difficulty, MockQuestion.MEDIUM)
        self.assertEqual(question.kind, MockQuestion.CONCEPT)

    def test_import_still_accepts_existing_text_column(self):
        response = self._upload(
            b"topic,difficulty,type,text,language\nPython,hard,coding,Write a function,python\n"
        )

        self.assertEqual(response.status_code, 302)
        question = MockQuestion.objects.get(text="Write a function")
        self.assertEqual(question.text, "Write a function")
        self.assertEqual(question.difficulty, MockQuestion.HARD)
        self.assertEqual(question.kind, MockQuestion.CODING)
