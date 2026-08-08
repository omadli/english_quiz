"""The panel accepts a session cookie, so its write endpoints must not be
blanket-CSRF-exempt: any page on the internet could otherwise make a logged-in
admin's browser POST `delete` here. initData callers carry no cookie and must
stay exempt."""

import hashlib
import hmac
import json
import time
from urllib.parse import urlencode

import pytest
from django.test import Client

from apps.accounts.models import TelegramAccount, User
from apps.learning.models import LearningProfile

TOKEN = "123:TESTTOKEN"
pytestmark = pytest.mark.django_db


def _init_data(user: dict, token: str = TOKEN) -> str:
    fields = {
        "auth_date": str(int(time.time())),
        "user": json.dumps(user, separators=(",", ":")),
        "signature": "abc123",
    }
    dcs = "\n".join(f"{k}={fields[k]}" for k in sorted(fields))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, dcs.encode(), hashlib.sha256).hexdigest()
    return urlencode(fields)


def _person(tg_id: int, name: str) -> User:
    user = User.objects.create(first_name=name)
    TelegramAccount.objects.create(user=user, telegram_id=tg_id)
    LearningProfile.objects.create(user=user, onboarded=True)
    return user


def test_session_write_without_csrf_token_is_rejected(settings):
    settings.ADMIN_IDS = [111]
    admin = _person(111, "Admin")
    victim = _person(222, "Victim")

    client = Client(enforce_csrf_checks=True)
    client.force_login(admin)
    resp = client.post(
        f"/panel/api/users/{victim.id}/",
        data=json.dumps({"action": "delete"}),
        content_type="application/json",
    )
    assert resp.status_code == 403
    assert User.objects.filter(id=victim.id).exists()  # nothing was destroyed


def test_session_write_with_csrf_token_is_accepted(settings):
    settings.ADMIN_IDS = [111]
    admin = _person(111, "Admin")
    target = _person(222, "Target")

    client = Client(enforce_csrf_checks=True)
    client.force_login(admin)
    client.get("/panel/")  # the page sets the CSRF cookie
    token = client.cookies["csrftoken"].value
    resp = client.post(
        f"/panel/api/users/{target.id}/",
        data=json.dumps({"action": "deactivate"}),
        content_type="application/json",
        HTTP_X_CSRFTOKEN=token,
    )
    assert resp.status_code == 200
    target.learning_profile.refresh_from_db()
    assert target.learning_profile.is_active is False


def test_init_data_write_needs_no_csrf_token(settings):
    """The Mini App sends no cookie — its HMAC is the credential."""
    settings.BOT_TOKEN = TOKEN
    settings.ADMIN_IDS = [111]
    _person(111, "Admin")
    target = _person(222, "Target")

    client = Client(enforce_csrf_checks=True)
    resp = client.post(
        f"/panel/api/users/{target.id}/",
        data=json.dumps({"action": "deactivate"}),
        content_type="application/json",
        HTTP_X_TELEGRAM_INIT_DATA=_init_data({"id": 111, "first_name": "Admin"}),
    )
    assert resp.status_code == 200
    target.learning_profile.refresh_from_db()
    assert target.learning_profile.is_active is False


def test_reads_do_not_need_a_csrf_token(settings):
    settings.ADMIN_IDS = [111]
    client = Client(enforce_csrf_checks=True)
    client.force_login(_person(111, "Admin"))
    assert client.get("/panel/api/overview/").status_code == 200


def test_cross_origin_write_is_rejected_even_with_a_stolen_token(settings):
    """The actual attack shape: another site posting with the admin's cookies. A
    token check alone would not catch it — Django's origin check does, and this
    pins that the hand-run middleware performs it."""
    settings.ADMIN_IDS = [111]
    admin = _person(111, "Admin")
    victim = _person(222, "Victim")

    client = Client(enforce_csrf_checks=True)
    client.force_login(admin)
    client.get("/panel/", secure=True)
    token = client.cookies["csrftoken"].value
    resp = client.post(
        f"/panel/api/users/{victim.id}/",
        data=json.dumps({"action": "delete"}),
        content_type="application/json",
        HTTP_X_CSRFTOKEN=token,
        HTTP_ORIGIN="https://evil.example",
        secure=True,
    )
    assert resp.status_code == 403
    assert User.objects.filter(id=victim.id).exists()
