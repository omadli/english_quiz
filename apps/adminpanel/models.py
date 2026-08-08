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


class Broadcast(TimeStampedModel):
    """One send-to-everyone run. Created only after the admin confirms, so there
    are no draft rows; progress lives in cursor_id + the counters, which makes a
    restart resumable."""

    class Mode(models.TextChoices):
        FORWARD = "forward", "Forward"
        COPY = "copy", "Copy"

    class Audience(models.TextChoices):
        ALL = "all", "All"
        ACTIVE = "active", "Active"
        BOOK = "book", "Book"

    class Status(models.TextChoices):
        RUNNING = "running", "Running"
        PAUSED = "paused", "Paused"
        DONE = "done", "Done"
        CANCELLED = "cancelled", "Cancelled"

    from_chat_id = models.BigIntegerField()
    message_id = models.BigIntegerField()
    mode = models.CharField(max_length=8, choices=Mode.choices)
    audience = models.CharField(max_length=8, choices=Audience.choices)
    audience_book = models.PositiveSmallIntegerField(null=True, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.RUNNING)
    cursor_id = models.BigIntegerField(default=0)  # last TelegramAccount.id handled
    total = models.PositiveIntegerField(default=0)
    sent = models.PositiveIntegerField(default=0)
    blocked = models.PositiveIntegerField(default=0)
    failed = models.PositiveIntegerField(default=0)
    created_by_telegram_id = models.BigIntegerField()
    progress_chat_id = models.BigIntegerField(null=True, blank=True)
    progress_message_id = models.BigIntegerField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-created_at",)

    @property
    def handled(self) -> int:
        return self.sent + self.blocked + self.failed

    def __str__(self) -> str:
        return f"Broadcast({self.mode}, {self.audience}, {self.status})"


class BroadcastFailure(models.Model):
    """Only the ones that went wrong — 50k rows per broadcast would be pure cost.
    The cursor is enough to resume; this table is what a retry pass reads."""

    broadcast = models.ForeignKey(Broadcast, on_delete=models.CASCADE, related_name="failures")
    telegram_id = models.BigIntegerField()
    reason = models.CharField(max_length=200)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return f"BroadcastFailure({self.telegram_id})"
