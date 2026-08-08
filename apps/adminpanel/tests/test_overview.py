import datetime

import pytest
from django.utils import timezone

from apps.accounts.models import TelegramAccount, User
from apps.adminpanel.models import DailyStat
from apps.adminpanel.services.stats import overview
from apps.learning.models import DailySession, LearningProfile

pytestmark = pytest.mark.django_db


def _learner(tg_id: int, **profile_kwargs) -> User:
    user = User.objects.create(first_name=f"U{tg_id}")
    TelegramAccount.objects.create(
        user=user, telegram_id=tg_id, blocked_bot=profile_kwargs.pop("blocked", False)
    )
    LearningProfile.objects.create(user=user, **{"onboarded": True, **profile_kwargs})
    return user


def test_overview_counts_today_and_totals():
    today = timezone.localdate()
    a, b = _learner(1), _learner(2)
    _learner(3, is_active=False)
    _learner(4, blocked=True)
    DailySession.objects.create(
        user=a, date=today, status=DailySession.Status.COMPLETED, score=9, total=10,
        delivered_at=timezone.now(),
    )
    DailySession.objects.create(
        user=b, date=today, status=DailySession.Status.DELIVERED, delivered_at=timezone.now(),
    )

    data = overview()
    assert data["today"]["active"] == 2
    assert data["today"]["completed"] == 1
    assert data["today"]["passed"] == 1
    assert data["totals"]["users"] == 4
    assert data["totals"]["blocked"] == 1
    assert data["totals"]["active"] == 2  # onboarded, is_active, not blocked


def test_overview_trend_comes_from_the_rollup():
    day = timezone.localdate() - datetime.timedelta(days=1)
    DailyStat.objects.create(
        date=day, new_users=4, active_users=10, passed=6, answers=20, correct=15
    )
    trend = overview()["trend"]
    assert trend[-1]["date"] == day.isoformat()
    assert trend[-1]["accuracy"] == 75  # 15/20


def test_overview_counts_paused_learners():
    today = timezone.localdate()
    user = _learner(1)
    DailySession.objects.create(
        user=user, date=today, status=DailySession.Status.DELIVERED, repeat=True,
    )
    assert overview()["totals"]["paused"] == 1


def test_overview_endpoint_requires_admin(client, settings):
    settings.ADMIN_IDS = []
    assert client.get("/panel/api/overview/").status_code == 403


def test_overview_endpoint_serves_admins(client, settings):
    settings.ADMIN_IDS = [111]
    user = _learner(111)
    client.force_login(user)
    resp = client.get("/panel/api/overview/")
    assert resp.status_code == 200
    assert "today" in resp.json() and "trend" in resp.json()


def test_overview_includes_the_recent_audit_trail():
    """An audit log nobody can read is half a feature — the panel shows it."""
    from apps.adminpanel.models import AdminAction

    target = _learner(9)
    AdminAction.objects.create(
        admin_telegram_id=111, action="waive", target_user=target, payload={"sessions": 2}
    )
    entry = overview()["recent_actions"][0]
    assert entry["action"] == "waive"
    assert entry["target"] == target.full_name
    assert entry["admin"] == 111


def test_audit_timestamps_are_local_not_utc(settings):
    """Stored UTC rendered raw shows an admin in Tashkent a time 5 hours off."""
    import datetime

    from django.utils import timezone

    from apps.adminpanel.models import AdminAction

    action = AdminAction.objects.create(admin_telegram_id=111, action="waive")
    AdminAction.objects.filter(id=action.id).update(
        created_at=datetime.datetime(2026, 8, 8, 23, 30, tzinfo=datetime.UTC)
    )
    shown = overview()["recent_actions"][0]["at"]
    expected = timezone.localtime(
        datetime.datetime(2026, 8, 8, 23, 30, tzinfo=datetime.UTC)
    ).strftime("%d.%m %H:%M")
    assert shown == expected
    assert shown != "08.08 23:30"  # i.e. it is not the raw UTC value
