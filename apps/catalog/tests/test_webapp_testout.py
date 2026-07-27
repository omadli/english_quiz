import hashlib
import hmac
import json
import time
from urllib.parse import urlencode

import pytest

from apps.accounts.models import TelegramAccount, User
from apps.catalog.models import Book, Unit, Word
from apps.learning.models import LearningProfile, WordProgress

TOKEN = "123:TESTTOKEN"
pytestmark = pytest.mark.django_db


def _init(uid):
    f = {
        "auth_date": str(int(time.time())),
        "user": json.dumps({"id": uid, "first_name": "G"}, separators=(",", ":")),
        "signature": "abc123",
    }
    dcs = "\n".join(f"{k}={f[k]}" for k in sorted(f))
    secret = hmac.new(b"WebAppData", TOKEN.encode(), hashlib.sha256).digest()
    f["hash"] = hmac.new(secret, dcs.encode(), hashlib.sha256).hexdigest()
    return urlencode(f)


def _course_for(uid=42, units=3, per_unit=5):
    user = User.objects.create(first_name="L")
    TelegramAccount.objects.create(user=user, telegram_id=uid)
    book = Book.objects.create(number=1, title="B1", slug="b1")
    made = {}
    first_unit = None
    for un in range(1, units + 1):
        unit = Unit.objects.create(book=book, number=un, title=f"Unit {un}", word_count=per_unit)
        first_unit = first_unit or unit
        made[un] = (unit, [
            Word.objects.create(unit=unit, en=f"u{un}w{i}", uz=f"tr{un}{i}", order=i)
            for i in range(1, per_unit + 1)
        ])
    LearningProfile.objects.create(
        user=user, onboarded=True, current_book=book, current_unit=first_unit,
    )
    return user, made


def test_units_requires_auth(client, settings):
    settings.BOT_TOKEN = TOKEN
    assert client.get("/webapp/api/testout/units/").status_code == 401


def test_units_lists_upcoming(client, settings):
    settings.BOT_TOKEN = TOKEN
    _course_for()
    r = client.get("/webapp/api/testout/units/", HTTP_X_TELEGRAM_INIT_DATA=_init(42))
    assert r.status_code == 200
    assert [u["unit"] for u in r.json()["units"]] == [1, 2, 3]


def test_build_returns_questions(client, settings):
    settings.BOT_TOKEN = TOKEN
    _user, made = _course_for()
    r = client.get(
        f"/webapp/api/testout/?target_unit_id={made[2][0].id}",
        HTTP_X_TELEGRAM_INIT_DATA=_init(42),
    )
    assert r.status_code == 200
    assert [u["unit"] for u in r.json()["units"]] == [1, 2]


def test_build_bad_target(client, settings):
    settings.BOT_TOKEN = TOKEN
    _course_for()
    r = client.get(
        "/webapp/api/testout/?target_unit_id=999999",
        HTTP_X_TELEGRAM_INIT_DATA=_init(42),
    )
    assert r.status_code == 400


def test_submit_advances_and_marks_known(client, settings):
    settings.BOT_TOKEN = TOKEN
    user, made = _course_for()
    answers = []
    for un in (1, 2):
        for w in made[un][1]:
            answers.append({"word_id": w.id, "answer": w.uz})
    for w in made[3][1]:
        answers.append({"word_id": w.id, "answer": "WRONG"})
    r = client.post(
        "/webapp/api/testout/submit/", data=json.dumps({"answers": answers}),
        content_type="application/json", HTTP_X_TELEGRAM_INIT_DATA=_init(42),
    )
    assert r.status_code == 200
    body = r.json()
    assert body["advanced_to"] == {"book": 1, "unit": 2}
    assert WordProgress.objects.filter(
        user=user, word=made[1][1][0], status=WordProgress.Status.KNOWN
    ).exists()


def test_submit_requires_auth(client, settings):
    settings.BOT_TOKEN = TOKEN
    r = client.post(
        "/webapp/api/testout/submit/", data=json.dumps({"answers": []}),
        content_type="application/json",
    )
    assert r.status_code == 401
