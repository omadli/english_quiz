import hashlib
import hmac
import json
import time
from urllib.parse import urlencode

import pytest

from apps.accounts.models import TelegramAccount, User
from apps.accounts.services.adminauth import admin_from_request, is_admin

TOKEN = "123:TESTTOKEN"
pytestmark = pytest.mark.django_db


def _init_data(user: dict, token: str = TOKEN) -> str:
    """`user` must carry first_name — aiogram's WebAppUser rejects it otherwise."""
    fields = {
        "auth_date": str(int(time.time())),
        "user": json.dumps(user, separators=(",", ":")),
        "signature": "abc123",
    }
    dcs = "\n".join(f"{k}={fields[k]}" for k in sorted(fields))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, dcs.encode(), hashlib.sha256).hexdigest()
    return urlencode(fields)


def _account(tg_id: int) -> TelegramAccount:
    user = User.objects.create(first_name="A")
    return TelegramAccount.objects.create(user=user, telegram_id=tg_id)


def test_is_admin_reads_settings(settings):
    settings.ADMIN_IDS = [111]
    assert is_admin(111) is True
    assert is_admin(222) is False
    assert is_admin(None) is False


def test_empty_admin_ids_means_nobody(settings):
    """Bo'sh ro'yxat 'hamma admin' degani EMAS."""
    settings.ADMIN_IDS = []
    assert is_admin(111) is False


def test_admin_from_request_accepts_init_data(rf, settings):
    settings.BOT_TOKEN = TOKEN
    settings.ADMIN_IDS = [111]
    _account(111)
    signed = _init_data({"id": 111, "first_name": "Admin"})
    request = rf.get("/panel/api/overview/", HTTP_X_TELEGRAM_INIT_DATA=signed)
    account, via = admin_from_request(request)
    assert account.telegram_id == 111 and via == "initdata"


def test_admin_from_request_rejects_non_admin_and_forgery(rf, settings):
    settings.BOT_TOKEN = TOKEN
    settings.ADMIN_IDS = [111]
    _account(222)
    signed = _init_data({"id": 222, "first_name": "NotAdmin"})
    assert admin_from_request(rf.get("/x/", HTTP_X_TELEGRAM_INIT_DATA=signed)) == (None, "")
    forged = rf.get("/x/", HTTP_X_TELEGRAM_INIT_DATA="user=%7B%22id%22%3A111%7D&hash=deadbeef")
    assert admin_from_request(forged) == (None, "")
    assert admin_from_request(rf.get("/x/")) == (None, "")


def test_admin_from_request_accepts_web_session(rf, settings):
    settings.ADMIN_IDS = [111]
    account = _account(111)
    request = rf.get("/panel/")
    request.user = account.user
    resolved, via = admin_from_request(request)
    assert resolved.telegram_id == 111 and via == "session"


def test_web_session_without_telegram_account_is_not_admin(rf, settings):
    settings.ADMIN_IDS = [111]
    request = rf.get("/panel/")
    request.user = User.objects.create(first_name="NoTG")
    assert admin_from_request(request) == (None, "")
