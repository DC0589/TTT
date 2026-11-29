from django.db import models
from django.utils import timezone


class DatabaseStorageSnapshot(models.Model):
    checked_at = models.DateTimeField(default=timezone.now)
    usage = models.JSONField()
