from django.conf import settings
from django.db import models


class PlacementTeam(models.Model):
    slug = models.SlugField(max_length=30, unique=True)
    name = models.CharField(max_length=80, unique=True)
    lead_name = models.CharField(max_length=100)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class StudentTeamAssignment(models.Model):
    team = models.ForeignKey(PlacementTeam, on_delete=models.CASCADE, related_name="assignments")
    student = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="team_assignment",
        limit_choices_to={"is_student": True},
    )
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="student_team_assignments_made",
    )
    assigned_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["student__username"]

    def __str__(self):
        return f"{self.student} in {self.team}"


class TeamChatMessage(models.Model):
    team = models.ForeignKey(PlacementTeam, on_delete=models.CASCADE, related_name="messages")
    sender = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="team_chat_messages"
    )
    body = models.TextField(max_length=2000)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]
        indexes = [models.Index(fields=["team", "id"])]
