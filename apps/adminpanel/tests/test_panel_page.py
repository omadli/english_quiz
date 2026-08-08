import pytest

from apps.accounts.models import TelegramAccount, User

pytestmark = pytest.mark.django_db


def _admin(tg_id=111):
    user = User.objects.create(first_name="Admin")
    TelegramAccount.objects.create(user=user, telegram_id=tg_id)
    return user


def test_panel_page_is_forbidden_without_admin(client, settings):
    settings.ADMIN_IDS = []
    assert client.get("/panel/").status_code == 403


def test_panel_page_renders_for_admin(client, settings):
    settings.ADMIN_IDS = [111]
    client.force_login(_admin())
    resp = client.get("/panel/")
    assert resp.status_code == 200
    body = resp.content.decode()
    assert "/panel/api/" in body  # the SPA knows where its data is
    assert 'api("overview/")' in body
    assert "X-Telegram-Init-Data" in body  # ...and carries Mini App auth


def test_panel_page_wires_every_tab(client, settings):
    settings.ADMIN_IDS = [111]
    client.force_login(_admin())
    body = client.get("/panel/").content.decode()
    for marker in ('api("users/', 'api("groups/', 'api("words/',
                   "showUsers", "showUser", "runAction"):
        assert marker in body
