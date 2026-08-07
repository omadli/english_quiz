"""Nightly per-day snapshot. Trends are read from DailyStat because recomputing
them live means scanning every ExamQuestion ever written."""

import datetime

from django.conf import settings
from django.db.models import F
from django.utils import timezone

from apps.accounts.models import TelegramAccount, User
from apps.adminpanel.models import DailyStat
from apps.learning.models import DailySession, ExamQuestion

_PENDING = DailySession.Status.PENDING
_COMPLETED = DailySession.Status.COMPLETED


def rollup_day(day: datetime.date) -> DailyStat:
    """Write (or rewrite) one day's counters. Safe to re-run."""
    sessions = DailySession.objects.filter(date=day)
    engaged = sessions.exclude(status=_PENDING)
    answers = ExamQuestion.objects.filter(daily_session__date=day)
    # DailySession.passed is a Python property; this is its SQL twin.
    passed = engaged.filter(
        status=_COMPLETED, total__gt=0, score__gte=F("total") * settings.EXAM_PASS_RATIO
    ).count()
    stat, _ = DailyStat.objects.update_or_create(
        date=day,
        defaults={
            "new_users": User.objects.filter(date_joined__date=day).count(),
            "active_users": engaged.values("user").distinct().count(),
            "delivered": engaged.filter(delivered_at__isnull=False).count(),
            "completed": engaged.filter(status=_COMPLETED).count(),
            "passed": passed,
            "answers": answers.count(),
            "correct": answers.filter(is_correct=True).count(),
            "blocked": TelegramAccount.objects.filter(blocked_bot=True).count(),
        },
    )
    return stat


def yesterday() -> datetime.date:
    return timezone.localdate() - datetime.timedelta(days=1)
