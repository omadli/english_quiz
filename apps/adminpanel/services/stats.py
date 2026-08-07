"""Every panel aggregate lives here; views only do auth + JSON.

Trends read DailyStat (nightly rollup). Only "today" and the current totals are
computed live — those are small, indexed counts."""

import datetime

from django.conf import settings
from django.db.models import F
from django.utils import timezone

from apps.accounts.models import TelegramAccount, User
from apps.adminpanel.models import DailyStat
from apps.learning.models import DailySession, LearningProfile

_PENDING = DailySession.Status.PENDING
_COMPLETED = DailySession.Status.COMPLETED


def _passed_q(qs):
    return qs.filter(
        status=_COMPLETED, total__gt=0, score__gte=F("total") * settings.EXAM_PASS_RATIO
    )


def overview(days: int = 30) -> dict:
    today = timezone.localdate()
    engaged = DailySession.objects.filter(date=today).exclude(status=_PENDING)
    profiles = LearningProfile.objects.filter(onboarded=True)
    trend = [
        {
            "date": s.date.isoformat(),
            "new_users": s.new_users,
            "active_users": s.active_users,
            "passed": s.passed,
            "accuracy": round(s.correct / s.answers * 100) if s.answers else 0,
        }
        for s in DailyStat.objects.filter(
            date__gte=today - datetime.timedelta(days=days)
        ).order_by("date")
    ]
    return {
        "today": {
            "new_users": User.objects.filter(date_joined__date=today).count(),
            "active": engaged.values("user").distinct().count(),
            "delivered": engaged.filter(delivered_at__isnull=False).count(),
            "completed": engaged.filter(status=_COMPLETED).count(),
            "passed": _passed_q(engaged).count(),
        },
        "totals": {
            "users": User.objects.count(),
            "onboarded": profiles.count(),
            "active": profiles.filter(is_active=True, user__telegram__blocked_bot=False).count(),
            "paused": DailySession.objects.filter(date=today, repeat=True).count(),
            "blocked": TelegramAccount.objects.filter(blocked_bot=True).count(),
        },
        "trend": trend,
    }
