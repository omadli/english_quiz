import json
from unittest.mock import patch

import pytest

from apps.accounts.models import TelegramAccount, User
from apps.adminpanel.models import Broadcast

pytestmark = pytest.mark.django_db


def _admin(tg_id=111):
    user = User.objects.create(first_name="Admin")
    TelegramAccount.objects.create(user=user, telegram_id=tg_id)
    return user


def _broadcast(**kwargs):
    return Broadcast.objects.create(
        from_chat_id=1, message_id=2, mode="copy", audience="all",
        created_by_telegram_id=111, total=10, sent=4, **kwargs
    )


def test_broadcasts_endpoint_requires_admin(client, settings):
    settings.ADMIN_IDS = []
    assert client.get("/panel/api/broadcasts/").status_code == 403


def test_broadcasts_endpoint_lists_runs(client, settings):
    settings.ADMIN_IDS = [111]
    client.force_login(_admin())
    _broadcast()
    row = client.get("/panel/api/broadcasts/").json()["results"][0]
    assert row["mode"] == "copy" and row["sent"] == 4 and row["total"] == 10
    assert row["status"] == "running"


def test_pause_and_resume_through_the_api(client, settings):
    settings.ADMIN_IDS = [111]
    client.force_login(_admin())
    b = _broadcast()
    with patch("apps.adminpanel.views.bc.push_progress"):
        client.post(f"/panel/api/broadcasts/{b.id}/", data=json.dumps({"action": "pause"}),
                    content_type="application/json")
        b.refresh_from_db()
        assert b.status == "paused"
        with patch("apps.adminpanel.views.run_broadcast") as task:
            client.post(f"/panel/api/broadcasts/{b.id}/", data=json.dumps({"action": "resume"}),
                        content_type="application/json")
        task.delay.assert_called_once_with(b.id)
    b.refresh_from_db()
    assert b.status == "running"


def test_unknown_action_is_rejected(client, settings):
    settings.ADMIN_IDS = [111]
    client.force_login(_admin())
    b = _broadcast()
    resp = client.post(f"/panel/api/broadcasts/{b.id}/", data=json.dumps({"action": "nuke"}),
                       content_type="application/json")
    assert resp.status_code == 400
