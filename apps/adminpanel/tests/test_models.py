import datetime

import pytest

from apps.accounts.models import User
from apps.adminpanel.models import AdminAction, DailyStat

pytestmark = pytest.mark.django_db


def test_daily_stat_is_unique_per_date():
    DailyStat.objects.create(date=datetime.date(2026, 8, 1), new_users=5)
    stat, created = DailyStat.objects.update_or_create(
        date=datetime.date(2026, 8, 1), defaults={"new_users": 7}
    )
    assert created is False and stat.new_users == 7
    assert DailyStat.objects.count() == 1


def test_admin_action_records_who_did_what():
    target = User.objects.create(first_name="T")
    action = AdminAction.objects.create(
        admin_telegram_id=111, action="waive", target_user=target, payload={"sessions": 2}
    )
    assert action.created_at is not None
    assert action.payload["sessions"] == 2
