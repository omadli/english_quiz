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
