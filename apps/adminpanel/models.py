from django.conf import settings
from django.db import models

from apps.common.models import TimeStampedModel


class DailyStat(models.Model):
    """One row per day, written by the nightly rollup. The panel reads trends from
    here instead of scanning ExamQuestion (~18M rows/year at 50k learners)."""

    date = models.DateField(unique=True)
    new_users = models.PositiveIntegerField(default=0)
    active_users = models.PositiveIntegerField(default=0)
    delivered = models.PositiveIntegerField(default=0)
    completed = models.PositiveIntegerField(default=0)
    passed = models.PositiveIntegerField(default=0)
    answers = models.PositiveIntegerField(default=0)
    correct = models.PositiveIntegerField(default=0)
    blocked = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ("-date",)

    def __str__(self) -> str:
        return f"DailyStat({self.date})"


class AdminAction(TimeStampedModel):
    """Audit trail: every write an admin makes through the panel."""

    admin_telegram_id = models.BigIntegerField(db_index=True)
    action = models.CharField(max_length=20)
    target_user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    payload = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"AdminAction({self.action}, by={self.admin_telegram_id})"
