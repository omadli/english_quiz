import hashlib
import hmac
import json
import time
from urllib.parse import urlencode

import pytest
from django.urls import reverse

from apps.accounts.models import TelegramAccount, User
from apps.learning.models import LearningProfile
from apps.mywords.models import UserText, UserWord

TOKEN = "123:TESTTOKEN"
pytestmark = pytest.mark.django_db


def _init(uid):
    f = {
        "auth_date": str(int(time.time())),
        "user": json.dumps({"id": uid, "first_name": "G"}, separators=(",", ":")),
        "signature": "abc123",  # real clients send it; Telegram folds it into the hash
    }
    dcs = "\n".join(f"{k}={f[k]}" for k in sorted(f))
    secret = hmac.new(b"WebAppData", TOKEN.encode(), hashlib.sha256).digest()
    f["hash"] = hmac.new(secret, dcs.encode(), hashlib.sha256).hexdigest()
    return urlencode(f)


def _learner(uid=42, name="Kid"):
    user = User.objects.create(first_name=name)
    TelegramAccount.objects.create(user=user, telegram_id=uid)
    LearningProfile.objects.create(user=user)
    return user


def _post(client, url, payload, uid=42):
    return client.post(
        url, json.dumps(payload), content_type="application/json",
        HTTP_X_TELEGRAM_INIT_DATA=_init(uid),
    )


@pytest.fixture(autouse=True)
def _token(settings):
    settings.BOT_TOKEN = TOKEN


def test_mywords_requires_auth(client):
    assert client.get(reverse("webapp_mywords")).status_code == 401


def test_mytexts_requires_auth(client):
    assert client.get(reverse("webapp_mytexts")).status_code == 401


def test_mark_requires_auth(client):
    assert client.post(reverse("webapp_mytexts_mark")).status_code == 401


def test_mywords_bad_json_is_400(client):
    _learner()
    resp = client.post(
        reverse("webapp_mywords"), "not json", content_type="application/json",
        HTTP_X_TELEGRAM_INIT_DATA=_init(42),
    )
    assert resp.status_code == 400


def test_mywords_add_set_uz_delete_roundtrip(client):
    _learner()
    url = reverse("webapp_mywords")
    data = _post(client, url, {"add": [{"en": "dragonfruit"}]}).json()
    assert data["pending_count"] == 1
    word = data["words"][0]
    assert word["en"] == "dragonfruit"
    assert str(word["id"]).startswith("u")

    data = _post(client, url, {"set_uz": {"id": word["my_id"], "uz": "ajdar mevasi"}}).json()
    assert data["pending_count"] == 0
    assert data["words"][0]["uz"] == "ajdar mevasi"

    data = _post(client, url, {"delete": [word["my_id"]]}).json()
    assert data["words"] == []


def test_mywords_are_isolated_per_user(client):
    _learner(42)
    _learner(77, "Other")
    url = reverse("webapp_mywords")
    _post(client, url, {"add": [{"en": "mine"}]}, uid=42)
    data = client.get(url, HTTP_X_TELEGRAM_INIT_DATA=_init(77)).json()
    assert data["words"] == []


def test_mytexts_create_detail_and_delete(client):
    user = _learner()
    url = reverse("webapp_mytexts")
    text_id = _post(client, url, {"content": "  The quick dragonfruit.  "}).json()["id"]

    listing = client.get(url, HTTP_X_TELEGRAM_INIT_DATA=_init(42)).json()["texts"]
    assert listing[0]["title"].startswith("The quick")

    UserWord.objects.create(user=user, en="quick", uz="tez")
    detail = client.get(f"{url}?id={text_id}", HTTP_X_TELEGRAM_INIT_DATA=_init(42)).json()
    assert detail["content"] == "The quick dragonfruit."
    assert "quick" in detail["known"]

    _post(client, url, {"delete": text_id})
    assert not UserText.objects.filter(pk=text_id).exists()


def test_mytexts_detail_of_foreign_text_is_404(client):
    other = _learner(77, "Other")
    _learner(42)
    text = UserText.objects.create(user=other, title="T", content="x")
    url = f"{reverse('webapp_mytexts')}?id={text.pk}"
    assert client.get(url, HTTP_X_TELEGRAM_INIT_DATA=_init(42)).status_code == 404


def test_mark_adds_words_and_reports_pending(client):
    user = _learner()
    text = UserText.objects.create(user=user, title="T", content="dragonfruit tree")
    resp = _post(
        client, reverse("webapp_mytexts_mark"),
        {"text_id": text.pk, "words": ["dragonfruit", "tree", 7]},
    ).json()
    assert resp["added"] == 2
    assert set(resp["pending"]) == {"dragonfruit", "tree"}
    assert UserWord.objects.filter(user=user, source_text=text).count() == 2


def test_mark_without_words_is_400(client):
    _learner()
    resp = _post(client, reverse("webapp_mytexts_mark"), {"text_id": 1})
    assert resp.status_code == 400
