# Admin panel (A qism) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Adminlar uchun bitta SPA (`/panel/`) — botdan `/admin`, Mini App'dan va brauzerdan ochiladigan, statistika ko'rsatadigan va foydalanuvchilarni to'liq boshqaradigan panel.

**Architecture:** Yangi `apps/adminpanel` app: `services/` da butun agregat mantiq, `views.py` faqat auth + JSON, `templates/admin/panel.html` bitta SPA. Auth `apps/accounts/services/adminauth.py` da — Mini App uchun initData, brauzer uchun Django sessiyasi, ikkalasi ham `settings.ADMIN_IDS` bilan tekshiriladi. 50k+ uchun trendlar kechalik `DailyStat` rollup'idan o'qiladi, ro'yxatlar server tomonda sahifalanadi.

**Tech Stack:** Django 6, Postgres (testlarda sqlite), Celery + Redis + django-celery-beat, aiogram 3, Tailwind (Docker build `templates/**` ni skanerlaydi), pytest + pytest-django.

**Spec:** `docs/superpowers/specs/2026-08-07-admin-panel-broadcast-design.md` (A qism)

## Global Constraints

- **Test buyrug'i:** `DATABASE_URL="sqlite://:memory:" .venv/Scripts/python.exe -m pytest <path> -q`
- **Lint:** `.venv/Scripts/python.exe -m ruff check .` — har commitdan oldin toza bo'lishi shart. `line-length = 100`.
- **Har task oxirida** to'liq suite yashil bo'lsin: `DATABASE_URL="sqlite://:memory:" .venv/Scripts/python.exe -m pytest -q` (hozir 447 test).
- **Django admin `/admin/` tegilmaydi** — panel `/panel/` da.
- **`templates/webapp/index.html` va `apps/catalog/views.py` ga panel kodi qo'shilmaydi** (1390 / 470 qator, allaqachon katta).
- **Barcha yozuv amallari `AdminAction` yozuvi qoldiradi.**
- **Migratsiyalar faqat qo'shimcha (additive)**, default qiymat bilan — prod'da ma'lumot yo'qolmasin.
- **Foydalanuvchiga ko'rinadigan matn o'zbekcha**, kod/identifikatorlar inglizcha (repo konvensiyasi).
- **`ADMIN_IDS` bo'sh bo'lsa hech kim admin emas** — "bo'sh = hamma" xatosi bo'lmasin.

---

### Task 1: Admin auth

**Files:**
- Modify: `config/settings/base.py` (ADMIN_IDS)
- Create: `apps/accounts/services/adminauth.py`
- Test: `apps/accounts/tests/test_adminauth.py`

**Interfaces:**
- Consumes: `apps.common.webapp_auth.parse_init_data(init_data: str) -> WebAppInitData | None`
- Produces:
  - `settings.ADMIN_IDS: list[int]`
  - `is_admin(telegram_id: int | None) -> bool`
  - `admin_from_request(request) -> TelegramAccount | None`

- [ ] **Step 1: Write the failing test**

`apps/accounts/tests/test_adminauth.py`:

```python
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
    request = rf.get("/panel/api/overview/", HTTP_X_TELEGRAM_INIT_DATA=_init_data({"id": 111, "first_name": "Admin"}))
    assert admin_from_request(request).telegram_id == 111


def test_admin_from_request_rejects_non_admin_and_forgery(rf, settings):
    settings.BOT_TOKEN = TOKEN
    settings.ADMIN_IDS = [111]
    _account(222)
    ok_sig_wrong_user = rf.get("/x/", HTTP_X_TELEGRAM_INIT_DATA=_init_data({"id": 222, "first_name": "NotAdmin"}))
    assert admin_from_request(ok_sig_wrong_user) is None
    forged = rf.get("/x/", HTTP_X_TELEGRAM_INIT_DATA="user=%7B%22id%22%3A111%7D&hash=deadbeef")
    assert admin_from_request(forged) is None
    assert admin_from_request(rf.get("/x/")) is None


def test_admin_from_request_accepts_web_session(rf, settings):
    settings.ADMIN_IDS = [111]
    account = _account(111)
    request = rf.get("/panel/")
    request.user = account.user
    assert admin_from_request(request).telegram_id == 111


def test_web_session_without_telegram_account_is_not_admin(rf, settings):
    settings.ADMIN_IDS = [111]
    request = rf.get("/panel/")
    request.user = User.objects.create(first_name="NoTG")
    assert admin_from_request(request) is None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `DATABASE_URL="sqlite://:memory:" .venv/Scripts/python.exe -m pytest apps/accounts/tests/test_adminauth.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'apps.accounts.services.adminauth'`

- [ ] **Step 3: Add the setting**

`config/settings/base.py` — `MISSED_SWEEP_HOUR` qatoridan keyin:

```python
# Admin panel (/panel/) — Telegram user ids, comma separated. Empty = nobody.
ADMIN_IDS = [int(x) for x in env.list("ADMIN_IDS", default=[]) if str(x).strip().lstrip("-").isdigit()]
```

- [ ] **Step 4: Write the auth module**

`apps/accounts/services/adminauth.py`:

```python
"""Who may open /panel/. Admins come from settings.ADMIN_IDS (an .env list), not
from the database — there is no way to grant yourself admin through the app."""

from django.conf import settings

from apps.accounts.models import TelegramAccount
from apps.common.webapp_auth import parse_init_data


def is_admin(telegram_id: int | None) -> bool:
    return telegram_id is not None and telegram_id in set(settings.ADMIN_IDS)


def admin_from_request(request) -> TelegramAccount | None:
    """The calling admin, or None. Two entry points, one rule: inside Telegram the
    Mini App sends signed initData; in a browser the session cookie from the
    existing 6-digit login is used. Both resolve to a telegram_id that must be
    in ADMIN_IDS."""
    data = parse_init_data(request.headers.get("X-Telegram-Init-Data", ""))
    telegram_id = data.user.id if data is not None else None
    if telegram_id is None:
        user = getattr(request, "user", None)
        account = getattr(user, "telegram", None) if getattr(user, "is_authenticated", False) else None
        telegram_id = account.telegram_id if account is not None else None
    if not is_admin(telegram_id):
        return None
    return TelegramAccount.objects.select_related("user").filter(telegram_id=telegram_id).first()
```

- [ ] **Step 5: Run the tests**

Run: `DATABASE_URL="sqlite://:memory:" .venv/Scripts/python.exe -m pytest apps/accounts/tests/test_adminauth.py -q`
Expected: PASS (6 passed)

- [ ] **Step 6: Commit**

(`Readme.md` hujjati Task 13 da — barcha env o'zgaruvchilari bir joyda yoziladi.)

```bash
git add config/settings/base.py apps/accounts/services/adminauth.py apps/accounts/tests/test_adminauth.py
git commit -m "feat(admin): ADMIN_IDS auth for the panel (initData or web session)"
```

---

### Task 2: `adminpanel` app + models + indexes

**Files:**
- Create: `apps/adminpanel/__init__.py`, `apps/adminpanel/apps.py`, `apps/adminpanel/models.py`, `apps/adminpanel/migrations/__init__.py`
- Modify: `config/settings/base.py` (INSTALLED_APPS)
- Modify: `apps/learning/models.py` (DailySession.date index)
- Modify: `apps/accounts/models.py` (User.date_joined index)
- Test: `apps/adminpanel/tests/__init__.py`, `apps/adminpanel/tests/test_models.py`

**Interfaces:**
- Produces: `apps.adminpanel.models.DailyStat`, `apps.adminpanel.models.AdminAction`

**Note on indexes:** FK ustunlarini Django avtomatik indekslaydi, shuning uchun `LearningProfile.current_unit` uchun alohida indeks **kerak emas** (spec'da sanalgan edi). `TelegramAccount.blocked_bot` ham tashlab yuboriladi: `blocked_bot=False` qatorlarning katta ko'pchiligi — bunday past kardinallikdagi indeksdan planner foydalanmaydi. Qoladi: `DailySession.date` (kunlik agregatlar uchun haqiqiy yutuq) va `User.date_joined` (yangi foydalanuvchi statistikasi).

- [ ] **Step 1: Write the failing test**

`apps/adminpanel/tests/test_models.py`:

```python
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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `DATABASE_URL="sqlite://:memory:" .venv/Scripts/python.exe -m pytest apps/adminpanel/tests/test_models.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'apps.adminpanel'`

- [ ] **Step 3: Create the app**

`apps/adminpanel/__init__.py` — bo'sh fayl.
`apps/adminpanel/migrations/__init__.py` — bo'sh fayl.
`apps/adminpanel/tests/__init__.py` — bo'sh fayl.

`apps/adminpanel/apps.py`:

```python
from django.apps import AppConfig


class AdminPanelConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.adminpanel"
    label = "adminpanel"
```

`apps/adminpanel/models.py`:

```python
from django.conf import settings
from django.db import models

from apps.common.models import TimeStampedModel


class DailyStat(models.Model):
    """One row per day, written by the nightly rollup. The panel reads trends from
    here instead of scanning ExamQuestion (~18M rows/year at 50k learners)."""

    date = models.DateField(unique=True)
    new_users = models.PositiveIntegerField(default=0)
    active_users = models.PositiveIntegerField(default=0)
    delivered = models.PositiveIntegerField(default=0)
    completed = models.PositiveIntegerField(default=0)
    passed = models.PositiveIntegerField(default=0)
    answers = models.PositiveIntegerField(default=0)
    correct = models.PositiveIntegerField(default=0)
    blocked = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ("-date",)

    def __str__(self) -> str:
        return f"DailyStat({self.date})"


class AdminAction(TimeStampedModel):
    """Audit trail: every write an admin makes through the panel."""

    admin_telegram_id = models.BigIntegerField(db_index=True)
    action = models.CharField(max_length=20)
    target_user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    payload = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"AdminAction({self.action}, by={self.admin_telegram_id})"
```

- [ ] **Step 4: Register the app**

`config/settings/base.py` — INSTALLED_APPS ichida `"apps.relations",` dan keyin:

```python
    "apps.adminpanel",
```

- [ ] **Step 5: Add the indexes**

`apps/learning/models.py` — `DailySession.date`:

```python
    date = models.DateField(db_index=True)
```

`apps/accounts/models.py` — `User.date_joined`:

```python
    date_joined = models.DateTimeField(default=timezone.now, db_index=True)
```

- [ ] **Step 6: Make migrations**

Run:
```bash
.venv/Scripts/python.exe manage.py makemigrations adminpanel learning accounts
```
Expected: `adminpanel/migrations/0001_initial.py`, `learning/migrations/00XX_...`, `accounts/migrations/000X_...` yaratiladi (AddIndex/AlterField).

- [ ] **Step 7: Run the tests**

Run: `DATABASE_URL="sqlite://:memory:" .venv/Scripts/python.exe -m pytest apps/adminpanel/tests/test_models.py -q`
Expected: PASS (2 passed)

- [ ] **Step 8: Commit**

```bash
git add apps/adminpanel config/settings/base.py apps/learning/models.py apps/learning/migrations apps/accounts/models.py apps/accounts/migrations
git commit -m "feat(admin): adminpanel app with DailyStat + AdminAction, stat indexes"
```

---

### Task 3: Nightly rollup

**Files:**
- Create: `apps/adminpanel/services/__init__.py`, `apps/adminpanel/services/rollup.py`
- Create: `apps/adminpanel/tasks.py`
- Create: `apps/adminpanel/management/__init__.py`, `apps/adminpanel/management/commands/__init__.py`, `apps/adminpanel/management/commands/backfill_stats.py`
- Modify: `config/settings/base.py` (ROLLUP_HOUR)
- Modify: `apps/learning/management/commands/setup_periodic_tasks.py`
- Test: `apps/adminpanel/tests/test_rollup.py`

**Interfaces:**
- Consumes: `DailyStat`, `apps.learning.models.DailySession`, `apps.learning.models.ExamQuestion`, `apps.accounts.models.User`, `apps.accounts.models.TelegramAccount`
- Produces:
  - `apps.adminpanel.services.rollup.rollup_day(day: datetime.date) -> DailyStat`
  - `apps.adminpanel.tasks.rollup_daily_stats()` (celery task, kechagi kunni yozadi)
  - `python manage.py backfill_stats --days N`

**Why `passed` is computed in SQL:** `DailySession.passed` — Python property, uni agregatda ishlatib bo'lmaydi. SQL ekvivalenti: `status=COMPLETED AND total > 0 AND score >= total * EXAM_PASS_RATIO` (`F` ifodasi bilan, sqlite va Postgres'da bir xil ishlaydi).

- [ ] **Step 1: Write the failing test**

`apps/adminpanel/tests/test_rollup.py`:

```python
import datetime

import pytest
from django.utils import timezone

from apps.accounts.models import TelegramAccount, User
from apps.adminpanel.models import DailyStat
from apps.adminpanel.services.rollup import rollup_day
from apps.catalog.models import Book, Unit, Word
from apps.learning.models import DailySession, ExamQuestion

pytestmark = pytest.mark.django_db
DAY = datetime.date(2026, 8, 1)


@pytest.fixture
def word():
    book = Book.objects.create(number=1, title="B1", slug="b1")
    unit = Unit.objects.create(book=book, number=1)
    return Word.objects.create(unit=unit, en="a", uz="a", order=1)


def _learner(tg_id: int, blocked: bool = False) -> User:
    user = User.objects.create(first_name=f"U{tg_id}")
    TelegramAccount.objects.create(user=user, telegram_id=tg_id, blocked_bot=blocked)
    return user


def test_rollup_counts_the_day(word):
    passed_user = _learner(1)
    failed_user = _learner(2)
    _learner(3, blocked=True)

    s1 = DailySession.objects.create(
        user=passed_user, date=DAY, status=DailySession.Status.COMPLETED, score=8, total=10,
        delivered_at=timezone.now(),
    )
    s2 = DailySession.objects.create(
        user=failed_user, date=DAY, status=DailySession.Status.COMPLETED, score=2, total=10,
        delivered_at=timezone.now(),
    )
    for i, (session, correct) in enumerate([(s1, True), (s2, False)]):
        ExamQuestion.objects.create(
            daily_session=session, word=word, question_type="en_uz", poll_id=f"p{i}",
            options=[], correct_option=0, is_correct=correct,
        )

    stat = rollup_day(DAY)
    assert stat.active_users == 2
    assert stat.completed == 2
    assert stat.passed == 1          # 8/10 passes, 2/10 does not
    assert stat.answers == 2 and stat.correct == 1
    assert stat.blocked == 1


def test_rollup_ignores_pending_sessions_and_other_days(word):
    user = _learner(1)
    DailySession.objects.create(user=user, date=DAY)  # pending -> not active
    DailySession.objects.create(
        user=_learner(2), date=DAY - datetime.timedelta(days=1),
        status=DailySession.Status.DELIVERED,
    )
    stat = rollup_day(DAY)
    assert stat.active_users == 0 and stat.delivered == 0


def test_rollup_is_idempotent(word):
    user = _learner(1)
    DailySession.objects.create(user=user, date=DAY, status=DailySession.Status.DELIVERED)
    rollup_day(DAY)
    rollup_day(DAY)
    assert DailyStat.objects.filter(date=DAY).count() == 1
```

- [ ] **Step 2: Run test to verify it fails**

Run: `DATABASE_URL="sqlite://:memory:" .venv/Scripts/python.exe -m pytest apps/adminpanel/tests/test_rollup.py -q`
Expected: FAIL — `No module named 'apps.adminpanel.services'`

- [ ] **Step 3: Write the rollup service**

`apps/adminpanel/services/__init__.py` — bo'sh fayl.

`apps/adminpanel/services/rollup.py`:

```python
"""Nightly per-day snapshot. Trends are read from DailyStat because recomputing
them live means scanning every ExamQuestion ever written."""

import datetime

from django.conf import settings
from django.db.models import F
from django.utils import timezone

from apps.accounts.models import TelegramAccount, User
from apps.adminpanel.models import DailyStat
from apps.learning.models import DailySession, ExamQuestion

_PENDING = DailySession.Status.PENDING
_COMPLETED = DailySession.Status.COMPLETED


def rollup_day(day: datetime.date) -> DailyStat:
    """Write (or rewrite) one day's counters. Safe to re-run."""
    sessions = DailySession.objects.filter(date=day)
    engaged = sessions.exclude(status=_PENDING)
    answers = ExamQuestion.objects.filter(daily_session__date=day)
    # DailySession.passed is a Python property; this is its SQL twin.
    passed = engaged.filter(
        status=_COMPLETED, total__gt=0, score__gte=F("total") * settings.EXAM_PASS_RATIO
    ).count()
    stat, _ = DailyStat.objects.update_or_create(
        date=day,
        defaults={
            "new_users": User.objects.filter(date_joined__date=day).count(),
            "active_users": engaged.values("user").distinct().count(),
            "delivered": engaged.filter(delivered_at__isnull=False).count(),
            "completed": engaged.filter(status=_COMPLETED).count(),
            "passed": passed,
            "answers": answers.count(),
            "correct": answers.filter(is_correct=True).count(),
            "blocked": TelegramAccount.objects.filter(blocked_bot=True).count(),
        },
    )
    return stat


def yesterday() -> datetime.date:
    return timezone.localdate() - datetime.timedelta(days=1)
```

- [ ] **Step 4: Run the tests**

Run: `DATABASE_URL="sqlite://:memory:" .venv/Scripts/python.exe -m pytest apps/adminpanel/tests/test_rollup.py -q`
Expected: PASS (3 passed)

- [ ] **Step 5: Add the celery task and the backfill command**

`apps/adminpanel/tasks.py`:

```python
from celery import shared_task

from apps.adminpanel.services.rollup import rollup_day, yesterday


@shared_task
def rollup_daily_stats() -> None:
    rollup_day(yesterday())
```

`apps/adminpanel/management/__init__.py`, `apps/adminpanel/management/commands/__init__.py` — bo'sh fayllar.

`apps/adminpanel/management/commands/backfill_stats.py`:

```python
import datetime

from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.adminpanel.services.rollup import rollup_day


class Command(BaseCommand):
    help = "Rebuild DailyStat rows for the last N days (idempotent)."

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=30)

    def handle(self, *args, **options):
        today = timezone.localdate()
        for i in range(options["days"], 0, -1):
            day = today - datetime.timedelta(days=i)
            rollup_day(day)
        self.stdout.write(self.style.SUCCESS(f"backfilled {options['days']} days"))
```

- [ ] **Step 6: Schedule it**

`config/settings/base.py` — `ADMIN_IDS` yonida:

```python
ROLLUP_HOUR = env.int("ROLLUP_HOUR", default=2)  # nightly DailyStat rollup
```

`apps/learning/management/commands/setup_periodic_tasks.py` — oxiridagi crontab bloklari qatoriga:

```python
        rollup_cron, _ = CrontabSchedule.objects.get_or_create(
            minute="0", hour=str(settings.ROLLUP_HOUR),
            day_of_week="*", day_of_month="*", month_of_year="*",
        )
        PeriodicTask.objects.update_or_create(
            name="rollup_daily_stats",
            defaults={"crontab": rollup_cron, "interval": None,
                      "task": "apps.adminpanel.tasks.rollup_daily_stats"},
        )
```

- [ ] **Step 7: Extend the periodic-task test**

`apps/learning/tests/test_setup_periodic_tasks.py` oxiriga yangi test qo'shing (fayl uslubi: har guruh uchun alohida funksiya + idempotentlik tekshiruvi):

```python
def test_setup_registers_rollup_crontab():
    from django_celery_beat.models import PeriodicTask

    call_command("setup_periodic_tasks")
    task = PeriodicTask.objects.get(name="rollup_daily_stats")
    assert task.task == "apps.adminpanel.tasks.rollup_daily_stats"
    assert task.crontab is not None
    # idempotent
    call_command("setup_periodic_tasks")
    assert PeriodicTask.objects.filter(name="rollup_daily_stats").count() == 1
```

Run: `DATABASE_URL="sqlite://:memory:" .venv/Scripts/python.exe -m pytest apps/learning/tests/test_setup_periodic_tasks.py -q`
Expected: PASS (5 passed)

- [ ] **Step 8: Commit**

```bash
git add apps/adminpanel config/settings/base.py apps/learning/management/commands/setup_periodic_tasks.py apps/learning/tests/test_setup_periodic_tasks.py
git commit -m "feat(admin): nightly DailyStat rollup + backfill command"
```

---

### Task 4: Overview stats + endpoint

**Files:**
- Create: `apps/adminpanel/services/stats.py`
- Create: `apps/adminpanel/views.py`
- Modify: `config/urls.py`
- Test: `apps/adminpanel/tests/test_overview.py`

**Interfaces:**
- Consumes: `admin_from_request`, `DailyStat`, `rollup_day`
- Produces:
  - `apps.adminpanel.services.stats.overview(days: int = 30) -> dict` — kalitlar: `today`, `totals`, `trend`
  - `apps.adminpanel.views.api_overview(request)` → `GET /panel/api/overview/`
  - `apps.adminpanel.views.admin_required(view)` — dekorator, 403 qaytaradi

`overview()` qaytaradigan shakl (keyingi tasklar shunga tayanadi):

```python
{
  "today": {"new_users": 3, "active": 120, "delivered": 118, "completed": 90, "passed": 71},
  "totals": {"users": 5000, "onboarded": 4800, "active": 4100, "paused": 120, "blocked": 200},
  "trend": [{"date": "2026-08-01", "new_users": 3, "active_users": 120,
             "passed": 71, "accuracy": 78}, ...]
}
```

- [ ] **Step 1: Write the failing test**

`apps/adminpanel/tests/test_overview.py`:

```python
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
    DailyStat.objects.create(date=day, new_users=4, active_users=10, passed=6, answers=20, correct=15)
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
```

> Diqqat: oxirgi test `DailySession.repeat` maydoniga tayanadi — u **Task 5** da qo'shiladi. Shuning uchun bu testni hozir yozing, lekin Task 4 oxirida u FAIL bo'lib turadi: uni `@pytest.mark.xfail(reason="repeat maydoni Task 5 da qo'shiladi", strict=True)` bilan belgilang va Task 5 da xfail'ni olib tashlang.

- [ ] **Step 2: Run test to verify it fails**

Run: `DATABASE_URL="sqlite://:memory:" .venv/Scripts/python.exe -m pytest apps/adminpanel/tests/test_overview.py -q`
Expected: FAIL — `cannot import name 'overview'`

- [ ] **Step 3: Write the stats service**

`apps/adminpanel/services/stats.py`:

```python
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
    return qs.filter(status=_COMPLETED, total__gt=0, score__gte=F("total") * settings.EXAM_PASS_RATIO)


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
        for s in DailyStat.objects.filter(date__gte=today - datetime.timedelta(days=days)).order_by("date")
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
```

- [ ] **Step 4: Write the view + route**

`apps/adminpanel/views.py`:

```python
import functools

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt

from apps.accounts.services.adminauth import admin_from_request
from apps.adminpanel.services import stats


def admin_required(view):
    """403 for anyone who is not in ADMIN_IDS. The resolved TelegramAccount is
    passed to the view so actions can record who did what."""

    @functools.wraps(view)
    def wrapper(request, *args, **kwargs):
        account = admin_from_request(request)
        if account is None:
            return JsonResponse({"error": "forbidden"}, status=403)
        return view(request, account, *args, **kwargs)

    return wrapper


@csrf_exempt  # auth is the initData HMAC or the session, not a CSRF token
@admin_required
def api_overview(request, account):
    return JsonResponse(stats.overview())
```

`config/urls.py` — `from apps.adminpanel import views as adminpanel_views` importi va marshrut:

```python
    path("panel/api/overview/", adminpanel_views.api_overview, name="panel_overview"),
```

- [ ] **Step 5: Add the endpoint test**

`apps/adminpanel/tests/test_overview.py` oxiriga:

```python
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
```

- [ ] **Step 6: Run the tests**

Run: `DATABASE_URL="sqlite://:memory:" .venv/Scripts/python.exe -m pytest apps/adminpanel/tests/test_overview.py -q`
Expected: PASS (4 passed, 1 xfailed)

- [ ] **Step 7: Commit**

```bash
git add apps/adminpanel config/urls.py
git commit -m "feat(admin): overview stats endpoint"
```

---

### Task 5: `DailySession.repeat` + `waived` (pacing gate integration)

**Files:**
- Modify: `apps/learning/models.py`
- Modify: `apps/learning/services/deliver.py`
- Modify: `apps/adminpanel/tests/test_overview.py` (xfail'ni olib tashlash)
- Test: `apps/learning/tests/test_delivery_pacing.py` (qo'shimcha testlar)

**Interfaces:**
- Produces:
  - `DailySession.repeat: bool` — yetkazish pauzada bo'lgan kun
  - `DailySession.waived: bool` — admin kechirgan kun (qarz hisoblanmaydi)
  - `deliver.is_repeat_day(session) -> bool` endi maydonni o'qiydi

**Nega ikkalasi bitta migratsiyada:** `is_repeat_day` hozir har chaqiruvda `SessionWord` bo'yicha so'rov qiladi — panelda "pauzadagilar" ni sanash uchun bu 50k marta so'rov degani. Bayroq yetkazish paytida bir marta yoziladi va indekslangan `WHERE repeat = true` ga aylanadi. `waived` esa admin "pauzani ochish" amali uchun (spec A5).

- [ ] **Step 1: Write the failing tests**

`apps/learning/tests/test_delivery_pacing.py` oxiriga:

```python
def test_paused_delivery_marks_the_session_as_repeat(learner):
    """The panel counts paused learners with WHERE repeat = true — the flag must
    be written at delivery time, not derived per row."""
    _skipped(learner, _day(1))
    _skipped(learner, _day(2))
    session, _ = _deliver(learner, _day(3))
    session.refresh_from_db()
    assert session.repeat is True
    assert deliver_mod.is_repeat_day(session) is True


def test_normal_delivery_is_not_a_repeat(learner):
    session, _ = _deliver(learner, _day(1))
    session.refresh_from_db()
    assert session.repeat is False


def test_waived_days_are_not_owed(learner):
    """Admin 'pauzani ochish': the day stays in history exactly as it was, but it
    no longer holds the gate shut."""
    s1 = _skipped(learner, _day(1))
    s2 = _skipped(learner, _day(2))
    DailySession.objects.filter(id__in=[s1.id, s2.id]).update(waived=True)

    s3, send3 = _deliver(learner, _day(3))
    assert _words(s3) == ["w7", "w8", "w9"]  # new words, gate open
    assert "to'xtatildi" not in send3.call_args.args[1]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `DATABASE_URL="sqlite://:memory:" .venv/Scripts/python.exe -m pytest apps/learning/tests/test_delivery_pacing.py -q`
Expected: FAIL — `TypeError: DailySession() got unexpected keyword arguments: 'repeat'` / `'waived'`

- [ ] **Step 3: Add the fields**

`apps/learning/models.py` — `DailySession` ichida, `completed_late` yonida:

```python
    # Delivery was paused: these words are a re-delivery of the backlog, not a
    # fresh batch. Written once at delivery so the panel can count paused
    # learners with an indexed query instead of deriving it per session.
    repeat = models.BooleanField(default=False)
    # An admin cleared this day: it stays in history untouched, but the pacing
    # gate stops counting it as owed.
    waived = models.BooleanField(default=False)
```

- [ ] **Step 4: Wire them into the gate**

`apps/learning/services/deliver.py`:

`_debt_sessions` siklini to'liq shunga almashtiring — `waived` **zanjirni uzmaydi**,
faqat o'sha kunni qarzdan chiqaradi (aks holda kechirilgan bitta kun undan
oldingi barcha haqiqiy qarzlarni ham yashirib yuborardi):

```python
    for session in DailySession.objects.filter(user_id=user_id, date__lt=date).order_by("-date")[
        :_DEBT_SCAN
    ]:
        if session.passed:
            break
        if session.waived:
            continue  # admin cleared this day — neither owed nor a chain breaker
        if _offered(session) and session.words.exists():
            out.append(session)
    return out
```

`is_repeat_day` — endi maydonni o'qiydi:

```python
def is_repeat_day(session: DailySession) -> bool:
    """Were today's words a re-delivery of the backlog? Written by run_delivery at
    delivery time: a fact about the session, so it cannot flip mid-day, and the
    panel can count paused learners with WHERE repeat = true."""
    return session.repeat
```

`run_delivery` — sessiyani saqlashda bayroqni yozing:

```python
    if not paused:
        advance_position(profile, words[-1])
    session.status = DailySession.Status.DELIVERED
    session.delivered_at = timezone.now()
    session.repeat = paused
    session.save(update_fields=["status", "delivered_at", "repeat", "updated_at"])
    return session
```

- [ ] **Step 5: Make the migration**

Run: `.venv/Scripts/python.exe manage.py makemigrations learning`
Expected: `learning/migrations/00XX_dailysession_repeat_dailysession_waived.py`

- [ ] **Step 6: Un-xfail the overview test**

`apps/adminpanel/tests/test_overview.py` — `test_overview_counts_paused_learners` dan `@pytest.mark.xfail(...)` qatorini olib tashlang.

- [ ] **Step 7: Run the tests**

Run: `DATABASE_URL="sqlite://:memory:" .venv/Scripts/python.exe -m pytest apps/learning/tests/test_delivery_pacing.py apps/adminpanel -q`
Expected: PASS (barchasi, xfail yo'q)

- [ ] **Step 8: Commit**

```bash
git add apps/learning apps/adminpanel/tests/test_overview.py
git commit -m "feat(admin): DailySession.repeat + waived, gate skips waived days"
```

---

### Task 6: Users list

**Files:**
- Modify: `apps/adminpanel/services/stats.py`
- Modify: `apps/adminpanel/views.py`
- Modify: `config/urls.py`
- Test: `apps/adminpanel/tests/test_users_list.py`

**Interfaces:**
- Produces:
  - `stats.user_list(q: str = "", status: str = "all", book: int | None = None, page: int = 1) -> dict`
    → `{"results": [...], "total": int, "page": int, "pages": int}`
  - `GET /panel/api/users/?q=&status=&book=&page=`

Har element: `{id, name, username, telegram_id, book, unit, words_per_session, streak_placeholder…}` — aniq shakl kodda.

- [ ] **Step 1: Write the failing test**

`apps/adminpanel/tests/test_users_list.py`:

```python
import pytest
from django.utils import timezone

from apps.accounts.models import TelegramAccount, User
from apps.adminpanel.services.stats import user_list
from apps.catalog.models import Book, Unit
from apps.learning.models import DailySession, LearningProfile

pytestmark = pytest.mark.django_db


@pytest.fixture
def units():
    book = Book.objects.create(number=1, title="B1", slug="b1")
    return book, Unit.objects.create(book=book, number=3)


def _learner(tg_id, name, username="", book=None, unit=None, **kw):
    user = User.objects.create(first_name=name)
    TelegramAccount.objects.create(
        user=user, telegram_id=tg_id, username=username, blocked_bot=kw.pop("blocked", False)
    )
    LearningProfile.objects.create(
        user=user, onboarded=True, current_book=book, current_unit=unit, **kw
    )
    return user


def test_user_list_returns_position_and_pagination(units):
    book, unit = units
    _learner(1, "Ali", "ali", book, unit)
    _learner(2, "Vali", "vali", book, unit)
    data = user_list()
    assert data["total"] == 2 and data["pages"] == 1
    row = next(r for r in data["results"] if r["telegram_id"] == 1)
    assert row["name"] == "Ali" and row["book"] == 1 and row["unit"] == 3


def test_user_list_searches_name_username_and_id(units):
    book, unit = units
    _learner(1, "Ali", "ali_uz", book, unit)
    _learner(2, "Vali", "vali_uz", book, unit)
    assert user_list(q="ali")["total"] == 1
    assert user_list(q="vali_uz")["total"] == 1
    assert user_list(q="2")["total"] == 1          # telegram_id
    assert user_list(q="zzz")["total"] == 0


def test_user_list_filters_by_status(units):
    book, unit = units
    _learner(1, "Active", book=book, unit=unit)
    _learner(2, "Blocked", book=book, unit=unit, blocked=True)
    _learner(3, "Off", book=book, unit=unit, is_active=False)
    paused = _learner(4, "Paused", book=book, unit=unit)
    DailySession.objects.create(
        user=paused, date=timezone.localdate(), status=DailySession.Status.DELIVERED, repeat=True
    )
    assert user_list(status="active")["total"] == 2   # 1 va 4: bloklanmagan + is_active
    assert user_list(status="blocked")["total"] == 1
    assert user_list(status="inactive")["total"] == 1
    assert user_list(status="paused")["total"] == 1


def test_user_list_filters_by_book(units):
    book, unit = units
    other = Book.objects.create(number=2, title="B2", slug="b2")
    _learner(1, "A", book=book, unit=unit)
    _learner(2, "B", book=other, unit=None)
    assert user_list(book=1)["total"] == 1
```

- [ ] **Step 2: Run test to verify it fails**

Run: `DATABASE_URL="sqlite://:memory:" .venv/Scripts/python.exe -m pytest apps/adminpanel/tests/test_users_list.py -q`
Expected: FAIL — `cannot import name 'user_list'`

- [ ] **Step 3: Implement**

`apps/adminpanel/services/stats.py` — qo'shing (fayl boshiga `from django.db.models import Q` importini qo'shing):

```python
PAGE_SIZE = 50


def user_list(q: str = "", status: str = "all", book: int | None = None, page: int = 1) -> dict:
    """Server-side search + filter + pagination. At 50k learners the panel must
    never pull the whole table."""
    qs = LearningProfile.objects.select_related(
        "user", "user__telegram", "current_book", "current_unit"
    )
    q = (q or "").strip()
    if q:
        cond = (
            Q(user__first_name__icontains=q)
            | Q(user__last_name__icontains=q)
            | Q(user__telegram__username__icontains=q)
        )
        if q.isdigit():
            cond |= Q(user__telegram__telegram_id=int(q))
        qs = qs.filter(cond)
    if status == "active":
        qs = qs.filter(is_active=True, user__telegram__blocked_bot=False)
    elif status == "blocked":
        qs = qs.filter(user__telegram__blocked_bot=True)
    elif status == "inactive":
        qs = qs.filter(is_active=False)
    elif status == "paused":
        qs = qs.filter(
            user__daily_sessions__date=timezone.localdate(),
            user__daily_sessions__repeat=True,
        )
    if book is not None:
        qs = qs.filter(current_book__number=book)

    total = qs.count()
    page = max(1, page)
    start = (page - 1) * PAGE_SIZE
    rows = [
        {
            "id": p.user_id,
            "name": p.user.full_name,
            "username": getattr(p.user.telegram, "username", ""),
            "telegram_id": getattr(p.user.telegram, "telegram_id", None),
            "blocked": getattr(p.user.telegram, "blocked_bot", False),
            "is_active": p.is_active,
            "onboarded": p.onboarded,
            "book": p.current_book.number if p.current_book else None,
            "unit": p.current_unit.number if p.current_unit else None,
            "words_per_session": p.words_per_session,
            "joined": p.user.date_joined.date().isoformat(),
        }
        for p in qs.order_by("-user__date_joined")[start:start + PAGE_SIZE]
    ]
    return {
        "results": rows,
        "total": total,
        "page": page,
        "pages": max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE),
    }
```

- [ ] **Step 4: Add the view + route**

`apps/adminpanel/views.py`:

```python
def _int_or_none(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


@csrf_exempt
@admin_required
def api_users(request, account):
    return JsonResponse(
        stats.user_list(
            q=request.GET.get("q", ""),
            status=request.GET.get("status", "all"),
            book=_int_or_none(request.GET.get("book")),
            page=_int_or_none(request.GET.get("page")) or 1,
        )
    )
```

`config/urls.py`:

```python
    path("panel/api/users/", adminpanel_views.api_users, name="panel_users"),
```

- [ ] **Step 5: Run the tests**

Run: `DATABASE_URL="sqlite://:memory:" .venv/Scripts/python.exe -m pytest apps/adminpanel -q`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add apps/adminpanel config/urls.py
git commit -m "feat(admin): paginated user list with search and filters"
```

---

### Task 7: User detail

**Files:**
- Modify: `apps/adminpanel/services/stats.py`, `apps/adminpanel/views.py`, `config/urls.py`
- Test: `apps/adminpanel/tests/test_user_detail.py`

**Interfaces:**
- Consumes: `apps.learning.services.dashboard.build_dashboard(user, days=30)`, `apps.catalog.views._profile_payload`? **Yo'q** — sozlamalar shakli shu yerda qayta yoziladi (catalog view'iga bog'lanmaslik uchun).
- Produces: `stats.user_detail(user_id: int) -> dict | None`, `GET /panel/api/users/<int:user_id>/`

- [ ] **Step 1: Write the failing test**

`apps/adminpanel/tests/test_user_detail.py`:

```python
import pytest
from django.utils import timezone

from apps.accounts.models import TelegramAccount, User
from apps.adminpanel.services.stats import user_detail
from apps.catalog.models import Book, Unit, Word
from apps.learning.models import DailySession, LearningProfile, SessionWord

pytestmark = pytest.mark.django_db


def test_user_detail_returns_profile_position_sessions_and_words():
    user = User.objects.create(first_name="Ali")
    TelegramAccount.objects.create(user=user, telegram_id=1, username="ali")
    book = Book.objects.create(number=1, title="B1", slug="b1")
    unit = Unit.objects.create(book=book, number=2)
    word = Word.objects.create(unit=unit, en="apple", uz="olma", order=1)
    LearningProfile.objects.create(
        user=user, onboarded=True, current_book=book, current_unit=unit, words_per_session=7
    )
    session = DailySession.objects.create(
        user=user, date=timezone.localdate(), status=DailySession.Status.COMPLETED,
        score=9, total=10,
    )
    SessionWord.objects.create(daily_session=session, word=word, order=1)

    data = user_detail(user.id)
    assert data["name"] == "Ali" and data["username"] == "ali"
    assert data["settings"]["words_per_session"] == 7
    assert data["position"] == {"book": 1, "unit": 2}
    assert data["sessions"][0]["score"] == 9 and data["sessions"][0]["passed"] is True
    assert data["today_words"] == ["apple"]
    assert "dashboard" in data


def test_user_detail_returns_none_for_unknown_user():
    assert user_detail(999999) is None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `DATABASE_URL="sqlite://:memory:" .venv/Scripts/python.exe -m pytest apps/adminpanel/tests/test_user_detail.py -q`
Expected: FAIL — `cannot import name 'user_detail'`

- [ ] **Step 3: Implement**

`apps/adminpanel/services/stats.py` — qo'shing:

```python
def user_detail(user_id: int) -> dict | None:
    """Everything the panel shows on one learner. Reuses build_dashboard so the
    admin sees exactly the charts the learner sees."""
    from apps.learning.services.dashboard import build_dashboard

    profile = (
        LearningProfile.objects.select_related(
            "user", "user__telegram", "current_book", "current_unit"
        )
        .filter(user_id=user_id)
        .first()
    )
    if profile is None:
        return None
    user = profile.user
    account = getattr(user, "telegram", None)
    today = timezone.localdate()
    sessions = [
        {
            "date": s.date.isoformat(),
            "status": s.status,
            "score": s.score,
            "total": s.total,
            "passed": s.passed,
            "repeat": s.repeat,
            "waived": s.waived,
        }
        for s in DailySession.objects.filter(user=user).order_by("-date")[:10]
    ]
    today_session = DailySession.objects.filter(user=user, date=today).first()
    today_words = (
        list(today_session.words.order_by("order").values_list("en", flat=True))
        if today_session else []
    )
    return {
        "id": user.id,
        "name": user.full_name,
        "username": getattr(account, "username", ""),
        "telegram_id": getattr(account, "telegram_id", None),
        "blocked": getattr(account, "blocked_bot", False),
        "joined": user.date_joined.date().isoformat(),
        "position": {
            "book": profile.current_book.number if profile.current_book else None,
            "unit": profile.current_unit.number if profile.current_unit else None,
        },
        "settings": {
            "words_per_session": profile.words_per_session,
            "study_weekdays": profile.study_weekdays,
            "morning_time": profile.morning_time.strftime("%H:%M"),
            "exam_time": profile.exam_time.strftime("%H:%M"),
            "audio_enabled": profile.audio_enabled,
            "audio_repeat": profile.audio_repeat,
            "en_voice": profile.en_voice,
            "uz_voice": profile.uz_voice,
            "nudges_enabled": profile.nudges_enabled,
            "speaking_enabled": profile.speaking_enabled,
            "is_active": profile.is_active,
        },
        "sessions": sessions,
        "today_words": today_words,
        "dashboard": build_dashboard(user),
    }
```

- [ ] **Step 4: Add the view + route**

`apps/adminpanel/views.py`:

```python
@csrf_exempt
@admin_required
def api_user_detail(request, account, user_id: int):
    data = stats.user_detail(user_id)
    if data is None:
        return JsonResponse({"error": "not found"}, status=404)
    return JsonResponse(data)
```

`config/urls.py`:

```python
    path("panel/api/users/<int:user_id>/", adminpanel_views.api_user_detail, name="panel_user"),
```

- [ ] **Step 5: Run the tests**

Run: `DATABASE_URL="sqlite://:memory:" .venv/Scripts/python.exe -m pytest apps/adminpanel -q`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add apps/adminpanel config/urls.py
git commit -m "feat(admin): user detail endpoint"
```

---

### Task 8: Admin actions

**Files:**
- Create: `apps/learning/services/profile_settings.py` (ko'chirish)
- Modify: `apps/catalog/views.py` (ko'chirilganini import qiladi)
- Create: `apps/adminpanel/services/actions.py`
- Modify: `apps/adminpanel/views.py`, `config/urls.py`
- Test: `apps/adminpanel/tests/test_actions.py`

**Interfaces:**
- Consumes: `apps.learning.services.profile_settings.clean_settings(payload: dict) -> dict`, `AdminAction`
- Produces: `actions.apply_action(admin_telegram_id: int, user_id: int, action: str, payload: dict) -> dict` → `{"ok": True, ...}` yoki `{"error": "..."}`; `POST /panel/api/users/<int:user_id>/`

Ruxsat etilgan `action` qiymatlari: `settings`, `position`, `waive`, `activate`, `deactivate`, `delete`.

- [ ] **Step 1: Move the settings validator into a service**

Sozlama validatsiyasi hozir `apps/catalog/views.py` da **private** `_clean_settings` — endi uchinchi chaqiruvchi paydo bo'lyapti (Mini App profili, guardian, admin). Boshqa app'ning view modulidan `_` bilan boshlanadigan funksiyani import qilish chirigan bog'lanish; uni servisga ko'chiramiz. Xatti-harakat o'zgarmaydi, mavjud testlar (endpointlar orqali) uni qoplaydi.

`apps/learning/services/profile_settings.py` yarating va `apps/catalog/views.py` dan `_as_int`, `_parse_hhmm`, `_clean_settings` funksiyalarini **ayni holicha** ko'chiring; `_clean_settings` → `clean_settings` deb nomlang. Modul boshiga kerakli importlar: `import datetime`, `from apps.common.tts import EN_VOICES, UZ_VOICES`.

`apps/catalog/views.py` da o'sha uchta funksiyani o'chiring va importga qo'shing:

```python
from apps.learning.services.profile_settings import clean_settings
```

hamda ikkala chaqiruv joyini (`api_profile`, `api_ward_settings`) `clean_settings(...)` ga o'zgartiring.

Run: `DATABASE_URL="sqlite://:memory:" .venv/Scripts/python.exe -m pytest apps/catalog -q`
Expected: PASS (ko'chirish xatti-harakatni o'zgartirmagani tasdiqlanadi)

```bash
git add apps/learning/services/profile_settings.py apps/catalog/views.py
git commit -m "refactor: move settings validation out of catalog views into a service"
```

- [ ] **Step 2: Write the failing test**

`apps/adminpanel/tests/test_actions.py`:

```python
import datetime

import pytest
from django.utils import timezone

from apps.accounts.models import TelegramAccount, User
from apps.adminpanel.models import AdminAction
from apps.adminpanel.services.actions import apply_action
from apps.catalog.models import Book, Unit
from apps.learning.models import DailySession, LearningProfile

pytestmark = pytest.mark.django_db


@pytest.fixture
def learner():
    user = User.objects.create(first_name="Ali")
    TelegramAccount.objects.create(user=user, telegram_id=1)
    book = Book.objects.create(number=1, title="B1", slug="b1")
    Unit.objects.create(book=book, number=1)
    Unit.objects.create(book=book, number=5)
    LearningProfile.objects.create(user=user, onboarded=True)
    return user


def test_settings_action_saves_validated_fields(learner):
    result = apply_action(111, learner.id, "settings", {"words_per_session": 15, "exam_time": "21:30"})
    assert result["ok"] is True
    learner.learning_profile.refresh_from_db()
    assert learner.learning_profile.words_per_session == 15
    assert learner.learning_profile.exam_time.strftime("%H:%M") == "21:30"


def test_settings_action_drops_invalid_values(learner):
    apply_action(111, learner.id, "settings", {"words_per_session": 9999})
    learner.learning_profile.refresh_from_db()
    assert learner.learning_profile.words_per_session == 10  # unchanged default


def test_position_action_moves_the_learner(learner):
    result = apply_action(111, learner.id, "position", {"book": 1, "unit": 5})
    assert result["ok"] is True
    profile = learner.learning_profile
    profile.refresh_from_db()
    assert profile.current_unit.number == 5 and profile.current_word_order == 0


def test_position_action_rejects_unknown_unit(learner):
    assert "error" in apply_action(111, learner.id, "position", {"book": 9, "unit": 9})


def test_waive_action_clears_the_backlog(learner):
    today = timezone.localdate()
    for i in (1, 2):
        DailySession.objects.create(
            user=learner, date=today - datetime.timedelta(days=i),
            status=DailySession.Status.DELIVERED, exam_stage=2,
        )
    result = apply_action(111, learner.id, "waive", {})
    assert result["waived"] == 2
    assert DailySession.objects.filter(user=learner, waived=True).count() == 2


def test_activate_and_deactivate(learner):
    apply_action(111, learner.id, "deactivate", {})
    learner.learning_profile.refresh_from_db()
    assert learner.learning_profile.is_active is False
    apply_action(111, learner.id, "activate", {})
    learner.learning_profile.refresh_from_db()
    assert learner.learning_profile.is_active is True


def test_delete_action_removes_the_user(learner):
    assert apply_action(111, learner.id, "delete", {})["ok"] is True
    assert not User.objects.filter(id=learner.id).exists()


def test_unknown_action_is_rejected(learner):
    assert "error" in apply_action(111, learner.id, "nuke", {})


def test_every_action_is_audited(learner):
    apply_action(111, learner.id, "deactivate", {})
    entry = AdminAction.objects.get()
    assert entry.admin_telegram_id == 111 and entry.action == "deactivate"
    assert entry.target_user_id == learner.id
```

- [ ] **Step 3: Run test to verify it fails**

Run: `DATABASE_URL="sqlite://:memory:" .venv/Scripts/python.exe -m pytest apps/adminpanel/tests/test_actions.py -q`
Expected: FAIL — `No module named 'apps.adminpanel.services.actions'`

- [ ] **Step 4: Implement**

`apps/adminpanel/services/actions.py`:

```python
"""Admin writes. Every one of them lands in AdminAction — a panel that can delete
a learner needs a record of who did it."""

from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.adminpanel.models import AdminAction
from apps.catalog.models import Unit
from apps.learning.services.profile_settings import clean_settings
from apps.learning.models import DailySession, LearningProfile

ACTIONS = ("settings", "position", "waive", "activate", "deactivate", "delete")


def _audit(admin_telegram_id: int, action: str, user: User | None, payload: dict) -> None:
    AdminAction.objects.create(
        admin_telegram_id=admin_telegram_id, action=action, target_user=user, payload=payload
    )


def apply_action(admin_telegram_id: int, user_id: int, action: str, payload: dict) -> dict:
    if action not in ACTIONS:
        return {"error": "unknown action"}
    profile = LearningProfile.objects.select_related("user").filter(user_id=user_id).first()
    if profile is None:
        return {"error": "not found"}
    user = profile.user

    if action == "settings":
        updates = clean_settings(payload if isinstance(payload, dict) else {})
        if updates:
            for key, value in updates.items():
                setattr(profile, key, value)
            profile.save(update_fields=[*updates.keys(), "updated_at"])
        _audit(admin_telegram_id, action, user, updates)
        return {"ok": True, "updated": sorted(updates)}

    if action == "position":
        unit = (
            Unit.objects.select_related("book")
            .filter(book__number=payload.get("book"), number=payload.get("unit"))
            .first()
        )
        if unit is None:
            return {"error": "unknown unit"}
        profile.current_book = unit.book
        profile.current_unit = unit
        profile.current_word_order = 0  # start of that unit
        profile.save(update_fields=["current_book", "current_unit", "current_word_order", "updated_at"])
        _audit(admin_telegram_id, action, user, {"book": unit.book.number, "unit": unit.number})
        return {"ok": True}

    if action == "waive":
        # Past days only — today's exam is not owed yet, excusing it in advance
        # would hand out a free day rather than clear a backlog.
        owed = DailySession.objects.filter(
            user=user, waived=False, date__lt=timezone.localdate()
        ).exclude(status=DailySession.Status.COMPLETED)
        count = owed.update(waived=True)
        _audit(admin_telegram_id, action, user, {"sessions": count})
        return {"ok": True, "waived": count}

    if action in ("activate", "deactivate"):
        profile.is_active = action == "activate"
        profile.save(update_fields=["is_active", "updated_at"])
        _audit(admin_telegram_id, action, user, {})
        return {"ok": True}

    # delete
    with transaction.atomic():
        _audit(admin_telegram_id, action, None, {"user_id": user_id, "name": user.full_name})
        user.delete()
    return {"ok": True}
```

- [ ] **Step 5: Add the POST branch to the view**

`apps/adminpanel/views.py` — `api_user_detail` ni almashtiring:

```python
@csrf_exempt
@admin_required
def api_user_detail(request, account, user_id: int):
    if request.method == "POST":
        try:
            payload = json.loads(request.body or b"{}")
        except (json.JSONDecodeError, UnicodeDecodeError):
            return JsonResponse({"error": "bad json"}, status=400)
        if not isinstance(payload, dict):
            return JsonResponse({"error": "bad payload"}, status=400)
        result = actions.apply_action(
            account.telegram_id, user_id, payload.get("action", ""), payload.get("payload", {})
        )
        return JsonResponse(result, status=400 if "error" in result else 200)
    data = stats.user_detail(user_id)
    if data is None:
        return JsonResponse({"error": "not found"}, status=404)
    return JsonResponse(data)
```

Fayl boshiga: `import json` va `from apps.adminpanel.services import actions, stats`.

- [ ] **Step 6: Add the endpoint test**

`apps/adminpanel/tests/test_actions.py` oxiriga:

```python
def test_action_endpoint_requires_admin(client, settings, learner):
    settings.ADMIN_IDS = []
    resp = client.post(
        f"/panel/api/users/{learner.id}/",
        data='{"action": "delete"}', content_type="application/json",
    )
    assert resp.status_code == 403
    assert User.objects.filter(id=learner.id).exists()
```

- [ ] **Step 7: Run the tests**

Run: `DATABASE_URL="sqlite://:memory:" .venv/Scripts/python.exe -m pytest apps/adminpanel -q`
Expected: PASS

- [ ] **Step 8: Commit**

```bash
git add apps/adminpanel
git commit -m "feat(admin): user actions (settings, position, waive, activate, delete) with audit"
```

---

### Task 9: Groups + words endpoints

**Files:**
- Modify: `apps/adminpanel/services/stats.py`, `apps/adminpanel/views.py`, `config/urls.py`
- Test: `apps/adminpanel/tests/test_groups_words.py`

**Interfaces:**
- Produces:
  - `stats.group_quizzes(page: int = 1) -> dict` — `{"results": [...], "total", "page", "pages"}`
  - `stats.word_stats() -> dict` — `{"hardest": [...], "by_unit": [...]}`
  - `GET /panel/api/groups/`, `GET /panel/api/words/`

- [ ] **Step 1: Write the failing test**

`apps/adminpanel/tests/test_groups_words.py`:

```python
import datetime

import pytest

from apps.accounts.models import User
from apps.adminpanel.services.stats import group_quizzes, word_stats
from apps.catalog.models import Book, Unit, Word
from apps.learning.models import DailySession, ExamQuestion
from apps.quiz.models import GroupQuizParticipant, GroupQuizSession

pytestmark = pytest.mark.django_db


def test_group_quizzes_lists_sessions_with_participant_counts():
    book = Book.objects.create(number=1, title="B1", slug="b1")
    session = GroupQuizSession.objects.create(
        chat_id=-100, book=book, unit_ids=[1], question_count=5,
        status=GroupQuizSession.Status.FINISHED,
    )
    GroupQuizParticipant.objects.create(session=session, telegram_id=1, full_name="A", correct_count=4)
    GroupQuizParticipant.objects.create(session=session, telegram_id=2, full_name="B", correct_count=2)

    data = group_quizzes()
    assert data["total"] == 1
    row = data["results"][0]
    assert row["participants"] == 2 and row["chat_id"] == -100 and row["top"] == "A"


def test_word_stats_ranks_the_hardest_words():
    user = User.objects.create(first_name="U")
    book = Book.objects.create(number=1, title="B1", slug="b1")
    unit = Unit.objects.create(book=book, number=1)
    easy = Word.objects.create(unit=unit, en="easy", uz="oson", order=1)
    hard = Word.objects.create(unit=unit, en="hard", uz="qiyin", order=2)
    session = DailySession.objects.create(user=user, date=datetime.date(2026, 8, 1))
    for i in range(3):
        ExamQuestion.objects.create(
            daily_session=session, word=hard, question_type="en_uz", poll_id=f"h{i}",
            options=[], correct_option=0, is_correct=False,
        )
    ExamQuestion.objects.create(
        daily_session=session, word=easy, question_type="en_uz", poll_id="e0",
        options=[], correct_option=0, is_correct=False,
    )
    hardest = word_stats()["hardest"]
    assert hardest[0]["en"] == "hard" and hardest[0]["wrong"] == 3
```

- [ ] **Step 2: Run test to verify it fails**

Run: `DATABASE_URL="sqlite://:memory:" .venv/Scripts/python.exe -m pytest apps/adminpanel/tests/test_groups_words.py -q`
Expected: FAIL — `cannot import name 'group_quizzes'`

- [ ] **Step 3: Implement**

`apps/adminpanel/services/stats.py` — qo'shing (importlarga `from django.db.models import Count` va `from apps.quiz.models import GroupQuizSession` ni qo'shing):

```python
def group_quizzes(page: int = 1) -> dict:
    qs = GroupQuizSession.objects.select_related("book").annotate(n=Count("participants"))
    total = qs.count()
    page = max(1, page)
    start = (page - 1) * PAGE_SIZE
    rows = []
    for session in qs.order_by("-created_at")[start:start + PAGE_SIZE]:
        top = session.participants.order_by("-correct_count", "total_time").first()
        rows.append({
            "id": session.id,
            "chat_id": session.chat_id,
            "book": session.book.number if session.book else None,
            "status": session.status,
            "questions": session.question_count,
            "participants": session.n,
            "top": top.full_name if top else "",
            "created": session.created_at.date().isoformat(),
        })
    return {
        "results": rows, "total": total, "page": page,
        "pages": max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE),
    }


def word_stats() -> dict:
    from apps.learning.models import ExamQuestion

    hardest = [
        {"en": r["word__en"], "uz": r["word__uz"], "wrong": r["wrong"]}
        for r in ExamQuestion.objects.filter(is_correct=False)
        .values("word__en", "word__uz")
        .annotate(wrong=Count("id"))
        .order_by("-wrong")[:20]
    ]
    by_unit = [
        {"book": r["current_book__number"], "unit": r["current_unit__number"], "learners": r["n"]}
        for r in LearningProfile.objects.filter(current_unit__isnull=False)
        .values("current_book__number", "current_unit__number")
        .annotate(n=Count("id"))
        .order_by("current_book__number", "current_unit__number")
    ]
    return {"hardest": hardest, "by_unit": by_unit}
```

- [ ] **Step 4: Add views + routes**

`apps/adminpanel/views.py`:

```python
@csrf_exempt
@admin_required
def api_groups(request, account):
    return JsonResponse(stats.group_quizzes(page=_int_or_none(request.GET.get("page")) or 1))


@csrf_exempt
@admin_required
def api_words(request, account):
    return JsonResponse(stats.word_stats())
```

`config/urls.py`:

```python
    path("panel/api/groups/", adminpanel_views.api_groups, name="panel_groups"),
    path("panel/api/words/", adminpanel_views.api_words, name="panel_words"),
```

- [ ] **Step 5: Run the tests**

Run: `DATABASE_URL="sqlite://:memory:" .venv/Scripts/python.exe -m pytest apps/adminpanel -q`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add apps/adminpanel config/urls.py
git commit -m "feat(admin): group quiz and word stats endpoints"
```

---

### Task 10: Panel SPA — shell + dashboard

**Files:**
- Create: `templates/admin/panel.html`
- Modify: `apps/adminpanel/views.py` (panel sahifasi), `config/urls.py`
- Test: `apps/adminpanel/tests/test_panel_page.py`

**Interfaces:**
- Consumes: `GET /panel/api/overview/`
- Produces: `GET /panel/` — HTML sahifa (admin bo'lmasa 403)

**UI eslatmasi:** ijro paytida `frontend-design` skill'ini yuklang. Dizayn tili mavjud "highlighter gold" bilan bir xil (`templates/web/dashboard.html` va `templates/webapp/index.html` ga qarang). Tailwind Docker build'da `templates/**` ni skanerlaydi — yangi klasslar avtomatik kompilyatsiya bo'ladi. Grafiklar **inline SVG**, tashqi kutubxona **yo'q** (CSP va offline uchun).

- [ ] **Step 1: Write the failing test**

`apps/adminpanel/tests/test_panel_page.py`:

```python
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
    assert "/panel/api/" in body              # the SPA knows where its data is
    assert 'api("overview/")' in body         # (the full path is concatenated at runtime)
    assert "X-Telegram-Init-Data" in body     # ...and carries Mini App auth
```

- [ ] **Step 2: Run test to verify it fails**

Run: `DATABASE_URL="sqlite://:memory:" .venv/Scripts/python.exe -m pytest apps/adminpanel/tests/test_panel_page.py -q`
Expected: FAIL — 404

- [ ] **Step 3: Add the page view + route**

`apps/adminpanel/views.py`:

```python
from django.shortcuts import render


@admin_required
def panel(request, account):
    """The admin SPA. Same page in the Telegram Mini App and in a browser — the
    difference is only which credential the fetches carry."""
    return render(request, "admin/panel.html", {"admin_name": account.user.full_name})
```

`config/urls.py`:

```python
    path("panel/", adminpanel_views.panel, name="panel"),
```

- [ ] **Step 4: Write the SPA shell**

`templates/admin/panel.html` — Telegram WebApp SDK, initData ni ushlaydigan fetch helper, tab bar va Dashboard tabi:

```html
{% load static %}
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover" />
<title>Admin panel</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<link rel="stylesheet" href="{% static 'css/app.css' %}" />
<div class="min-h-screen bg-surface text-ink">
  <header class="px-4 py-3 border-b border-line flex items-center justify-between">
    <div>
      <h1 class="text-[17px] font-bold">Admin panel</h1>
      <p id="sub" class="text-[12px] text-muted">{{ admin_name }}</p>
    </div>
    <button id="reload" class="rounded-xl bg-card border border-line px-3 py-1.5 text-sm">↻</button>
  </header>
  <nav class="flex gap-1 px-3 py-2 border-b border-line overflow-x-auto">
    <button data-tab="dash" class="js-tab rounded-xl px-3 py-1.5 text-sm">📊 Dashboard</button>
    <button data-tab="users" class="js-tab rounded-xl px-3 py-1.5 text-sm">👤 Foydalanuvchilar</button>
    <button data-tab="groups" class="js-tab rounded-xl px-3 py-1.5 text-sm">👥 Guruhlar</button>
    <button data-tab="words" class="js-tab rounded-xl px-3 py-1.5 text-sm">📚 So'zlar</button>
  </nav>
  <main id="content" class="px-4 py-4"></main>
</div>
<script>
  const tg = window.Telegram && window.Telegram.WebApp;
  if (tg) { tg.ready(); tg.expand(); }
  const initData = (tg && tg.initData) || "";
  const contentEl = document.getElementById("content");
  const esc = (s) => (s == null ? "" : String(s)).replace(/[&<>"]/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

  // One credential rule for every call: initData inside Telegram, session cookie
  // in a browser. The server accepts either and checks ADMIN_IDS.
  async function api(path, options = {}) {
    const res = await fetch("/panel/api/" + path, {
      ...options,
      headers: { "Content-Type": "application/json", "X-Telegram-Init-Data": initData },
    });
    if (!res.ok) throw new Error(res.status);
    return res.json();
  }
  const loading = () => { contentEl.innerHTML = `<p class="text-center text-sm text-muted py-10">Yuklanmoqda…</p>`; };

  const card = (label, value, hint = "") => `
    <div class="rounded-2xl bg-card border border-line p-4">
      <div class="text-[11px] text-muted">${esc(label)}</div>
      <div class="text-2xl font-black tracking-tight mt-0.5">${esc(value)}</div>
      ${hint ? `<div class="text-[11px] text-muted mt-0.5">${esc(hint)}</div>` : ""}
    </div>`;

  // Inline SVG sparkline — no chart library (CSP-safe, works offline).
  function sparkline(points, key) {
    if (!points.length) return `<p class="text-xs text-muted">Ma'lumot yo'q.</p>`;
    const vals = points.map((p) => p[key]);
    const max = Math.max(...vals, 1);
    const step = 100 / Math.max(1, points.length - 1);
    const d = vals.map((v, i) => `${i === 0 ? "M" : "L"}${(i * step).toFixed(1)},${(30 - (v / max) * 28).toFixed(1)}`).join(" ");
    return `<svg viewBox="0 0 100 30" preserveAspectRatio="none" class="w-full h-16">
        <path d="${d}" fill="none" stroke="currentColor" stroke-width="1.2" class="text-accent" />
      </svg>`;
  }

  async function showDash() {
    loading();
    const d = await api("overview/");
    contentEl.innerHTML = `
      <div class="grid grid-cols-2 gap-2.5">
        ${card("Bugun yangi", d.today.new_users)}
        ${card("Bugun faol", d.today.active)}
        ${card("Imtihon topshirdi", d.today.completed)}
        ${card("O'tdi", d.today.passed)}
      </div>
      <div class="grid grid-cols-2 gap-2.5 mt-2.5">
        ${card("Jami foydalanuvchi", d.totals.users)}
        ${card("Faol", d.totals.active)}
        ${card("Pauzada", d.totals.paused, "yangi so'zlar to'xtatilgan")}
        ${card("Bloklagan", d.totals.blocked)}
      </div>
      <div class="rounded-2xl bg-card border border-line p-4 mt-2.5">
        <div class="text-[12px] font-semibold mb-1">Kunlik faol foydalanuvchilar (30 kun)</div>
        ${sparkline(d.trend, "active_users")}
      </div>
      <div class="rounded-2xl bg-card border border-line p-4 mt-2.5">
        <div class="text-[12px] font-semibold mb-1">Imtihon aniqligi %</div>
        ${sparkline(d.trend, "accuracy")}
      </div>`;
  }

  const TABS = { dash: showDash };
  function setTab(name) {
    document.querySelectorAll(".js-tab").forEach((el) =>
      el.classList.toggle("bg-accent", el.dataset.tab === name) ||
      el.classList.toggle("text-accent-ink", el.dataset.tab === name));
    (TABS[name] || showDash)().catch(() => {
      contentEl.innerHTML = `<p class="text-center text-sm text-muted py-10">Xatolik — qayta urinib ko'ring.</p>`;
    });
  }
  document.querySelectorAll(".js-tab").forEach((el) =>
    el.addEventListener("click", () => setTab(el.dataset.tab)));
  document.getElementById("reload").addEventListener("click", () => setTab("dash"));
  setTab("dash");
</script>
```

- [ ] **Step 5: Run the tests + JS syntax check**

Run: `DATABASE_URL="sqlite://:memory:" .venv/Scripts/python.exe -m pytest apps/adminpanel -q`
Expected: PASS

JS sintaksisini tekshiring (repo'dagi yagona statik tekshiruv):
```bash
python -c "import re,pathlib;p=pathlib.Path('templates/admin/panel.html');open('/tmp/panel.js','w',encoding='utf-8').write('\n'.join(re.findall(r'<script>(.*?)</script>',p.read_text(encoding='utf-8'),re.S)))"
node --check /tmp/panel.js
```
Expected: xatosiz

- [ ] **Step 6: Commit**

```bash
git add templates/admin apps/adminpanel config/urls.py
git commit -m "feat(admin): panel SPA shell with dashboard tab"
```

---

### Task 11: Panel SPA — users, groups, words tabs

**Files:**
- Modify: `templates/admin/panel.html`
- Test: `apps/adminpanel/tests/test_panel_page.py` (marker tekshiruvi)

**Interfaces:**
- Consumes: `GET /panel/api/users/`, `GET /panel/api/users/<id>/`, `POST /panel/api/users/<id>/`, `GET /panel/api/groups/`, `GET /panel/api/words/`

- [ ] **Step 1: Write the failing test**

`apps/adminpanel/tests/test_panel_page.py` oxiriga:

```python
def test_panel_page_wires_every_tab(client, settings):
    settings.ADMIN_IDS = [111]
    client.force_login(_admin())
    body = client.get("/panel/").content.decode()
    for marker in ("panel/api/users/", "panel/api/groups/", "panel/api/words/",
                   "showUsers", "showUser", "runAction"):
        assert marker in body
```

- [ ] **Step 2: Run test to verify it fails**

Run: `DATABASE_URL="sqlite://:memory:" .venv/Scripts/python.exe -m pytest apps/adminpanel/tests/test_panel_page.py -q`
Expected: FAIL — `assert 'showUsers' in body`

- [ ] **Step 3: Add the tabs**

`templates/admin/panel.html` — `const TABS = { dash: showDash };` qatoridan **oldin** qo'shing:

```javascript
  let userQuery = { q: "", status: "all", page: 1 };

  async function showUsers() {
    loading();
    const p = new URLSearchParams(userQuery);
    const d = await api("users/?" + p.toString());
    contentEl.innerHTML = `
      <div class="flex gap-2 mb-3">
        <input id="u-q" value="${esc(userQuery.q)}" placeholder="Ism, username yoki id…"
               class="flex-1 rounded-xl bg-card border border-line px-3 py-2 text-sm" />
        <select id="u-status" class="rounded-xl bg-card border border-line px-2 py-2 text-sm">
          ${["all", "active", "paused", "blocked", "inactive"].map((s) =>
            `<option value="${s}" ${s === userQuery.status ? "selected" : ""}>${s}</option>`).join("")}
        </select>
      </div>
      <p class="text-[11px] text-muted mb-2">${d.total} ta natija · ${d.page}/${d.pages}</p>
      <div class="space-y-2">${d.results.map((u) => `
        <button data-id="${u.id}" class="js-user w-full text-left rounded-xl bg-card border border-line p-3">
          <div class="flex items-center justify-between gap-2">
            <span class="font-semibold text-[14px]">${esc(u.name)}</span>
            <span class="text-[11px] text-muted">${u.book ? "B" + u.book + " · U" + u.unit : "—"}</span>
          </div>
          <div class="text-[11px] text-muted">${u.username ? "@" + esc(u.username) : u.telegram_id}
            ${u.blocked ? " · 🚫 bloklagan" : ""}${u.is_active ? "" : " · ⏸ nofaol"}</div>
        </button>`).join("")}</div>
      <div class="flex justify-between mt-3">
        <button id="u-prev" class="rounded-xl bg-card border border-line px-3 py-1.5 text-sm">‹</button>
        <button id="u-next" class="rounded-xl bg-card border border-line px-3 py-1.5 text-sm">›</button>
      </div>`;
    document.getElementById("u-q").addEventListener("change", (e) => {
      userQuery = { ...userQuery, q: e.target.value, page: 1 }; showUsers();
    });
    document.getElementById("u-status").addEventListener("change", (e) => {
      userQuery = { ...userQuery, status: e.target.value, page: 1 }; showUsers();
    });
    document.getElementById("u-prev").addEventListener("click", () => {
      if (userQuery.page > 1) { userQuery.page--; showUsers(); }
    });
    document.getElementById("u-next").addEventListener("click", () => {
      if (userQuery.page < d.pages) { userQuery.page++; showUsers(); }
    });
    contentEl.querySelectorAll(".js-user").forEach((el) =>
      el.addEventListener("click", () => showUser(el.dataset.id)));
  }

  async function runAction(userId, action, payload = {}) {
    const result = await api(`users/${userId}/`, {
      method: "POST", body: JSON.stringify({ action, payload }),
    });
    if (tg && tg.HapticFeedback) tg.HapticFeedback.notificationOccurred("success");
    return result;
  }

  async function showUser(userId) {
    loading();
    const u = await api(`users/${userId}/`);
    const s = u.settings;
    contentEl.innerHTML = `
      <button id="u-back" class="text-sm text-muted mb-3">‹ Ro'yxat</button>
      <div class="rounded-2xl bg-card border border-line p-4">
        <div class="text-[16px] font-bold">${esc(u.name)}</div>
        <div class="text-[12px] text-muted">${u.username ? "@" + esc(u.username) : ""} · ${u.telegram_id}
          · ${esc(u.joined)} dan</div>
        <div class="text-[12px] mt-1">📍 Book ${u.position.book ?? "—"} · Unit ${u.position.unit ?? "—"}</div>
      </div>
      <div class="rounded-2xl bg-card border border-line p-4 mt-2.5 space-y-2">
        <div class="text-[12px] font-semibold">⚙️ Sozlamalar</div>
        <label class="flex items-center justify-between text-sm">Kunlik so'z
          <input id="a-wps" type="number" min="1" max="50" value="${s.words_per_session}"
                 class="w-20 rounded-lg bg-surface border border-line px-2 py-1 text-right" /></label>
        <label class="flex items-center justify-between text-sm">Ertalab
          <input id="a-morning" type="time" value="${s.morning_time}"
                 class="rounded-lg bg-surface border border-line px-2 py-1" /></label>
        <label class="flex items-center justify-between text-sm">Imtihon
          <input id="a-exam" type="time" value="${s.exam_time}"
                 class="rounded-lg bg-surface border border-line px-2 py-1" /></label>
        <button id="a-save" class="w-full rounded-xl bg-accent text-accent-ink py-2 font-semibold text-sm">💾 Saqlash</button>
      </div>
      <div class="rounded-2xl bg-card border border-line p-4 mt-2.5 space-y-2">
        <div class="text-[12px] font-semibold">🛠 Amallar</div>
        <div class="flex gap-2">
          <input id="a-book" type="number" placeholder="Book" class="w-20 rounded-lg bg-surface border border-line px-2 py-1 text-sm" />
          <input id="a-unit" type="number" placeholder="Unit" class="w-20 rounded-lg bg-surface border border-line px-2 py-1 text-sm" />
          <button id="a-pos" class="flex-1 rounded-xl bg-card border border-line py-2 text-sm">📍 Ko'chirish</button>
        </div>
        <button id="a-waive" class="w-full rounded-xl bg-card border border-line py-2 text-sm">⏸ Pauzani ochish</button>
        <button id="a-toggle" class="w-full rounded-xl bg-card border border-line py-2 text-sm">
          ${s.is_active ? "🚫 Nofaol qilish" : "✅ Faollashtirish"}</button>
        <button id="a-del" class="w-full rounded-xl bg-rose-500/10 border border-rose-500/40 text-rose-400 py-2 text-sm">🗑 O'chirish</button>
      </div>
      <div class="rounded-2xl bg-card border border-line p-4 mt-2.5">
        <div class="text-[12px] font-semibold mb-1">Oxirgi imtihonlar</div>
        ${u.sessions.map((x) => `<div class="text-[12px] text-muted">${esc(x.date)} · ${x.score ?? "—"}/${x.total ?? "—"}
          ${x.passed ? "✅" : (x.status === "completed" ? "📚" : "…")}${x.repeat ? " 🔁" : ""}${x.waived ? " ⏭" : ""}</div>`).join("")
          || `<p class="text-xs text-muted">Hali yo'q.</p>`}
      </div>`;
    document.getElementById("u-back").addEventListener("click", showUsers);
    document.getElementById("a-save").addEventListener("click", async () => {
      await runAction(userId, "settings", {
        words_per_session: Number(document.getElementById("a-wps").value),
        morning_time: document.getElementById("a-morning").value,
        exam_time: document.getElementById("a-exam").value,
      });
      showUser(userId);
    });
    document.getElementById("a-pos").addEventListener("click", async () => {
      await runAction(userId, "position", {
        book: Number(document.getElementById("a-book").value),
        unit: Number(document.getElementById("a-unit").value),
      });
      showUser(userId);
    });
    document.getElementById("a-waive").addEventListener("click", async () => {
      await runAction(userId, "waive"); showUser(userId);
    });
    document.getElementById("a-toggle").addEventListener("click", async () => {
      await runAction(userId, s.is_active ? "deactivate" : "activate"); showUser(userId);
    });
    // Deleting is irreversible: make the admin type the name, no browser confirm()
    // (a modal dialog freezes the Telegram webview).
    document.getElementById("a-del").addEventListener("click", async () => {
      const btn = document.getElementById("a-del");
      if (btn.dataset.armed !== "1") {
        btn.dataset.armed = "1";
        btn.textContent = "🗑 Rostdan? Yana bosing";
        setTimeout(() => { btn.dataset.armed = "0"; btn.textContent = "🗑 O'chirish"; }, 4000);
        return;
      }
      await runAction(userId, "delete");
      showUsers();
    });
  }

  async function showGroups() {
    loading();
    const d = await api("groups/");
    contentEl.innerHTML = `<p class="text-[11px] text-muted mb-2">${d.total} ta sessiya</p>
      <div class="space-y-2">${d.results.map((g) => `
        <div class="rounded-xl bg-card border border-line p-3">
          <div class="flex justify-between text-sm"><span>Chat ${g.chat_id}</span><span class="text-muted">${esc(g.status)}</span></div>
          <div class="text-[11px] text-muted">${esc(g.created)} · ${g.participants} ishtirokchi · ${g.questions} savol
            ${g.top ? " · 🏆 " + esc(g.top) : ""}</div>
        </div>`).join("") || `<p class="text-sm text-muted">Hali guruh quizi yo'q.</p>`}</div>`;
  }

  async function showWords() {
    loading();
    const d = await api("words/");
    contentEl.innerHTML = `
      <div class="rounded-2xl bg-card border border-line p-4">
        <div class="text-[12px] font-semibold mb-1">Eng qiyin so'zlar</div>
        ${d.hardest.map((w) => `<div class="text-[12px] flex justify-between">
          <span><b class="text-emerald-400">${esc(w.en)}</b> — ${esc(w.uz)}</span>
          <span class="text-rose-400">${w.wrong}</span></div>`).join("")
          || `<p class="text-xs text-muted">Ma'lumot yo'q.</p>`}
      </div>
      <div class="rounded-2xl bg-card border border-line p-4 mt-2.5">
        <div class="text-[12px] font-semibold mb-1">Foydalanuvchilar unitlar bo'yicha</div>
        ${d.by_unit.map((r) => `<div class="text-[12px] flex justify-between">
          <span>Book ${r.book} · Unit ${r.unit}</span><span class="text-muted">${r.learners}</span></div>`).join("")
          || `<p class="text-xs text-muted">Ma'lumot yo'q.</p>`}
      </div>`;
  }
```

Va `TABS` ni almashtiring:

```javascript
  const TABS = { dash: showDash, users: showUsers, groups: showGroups, words: showWords };
```

`reload` tugmasi joriy tabni qayta yuklasin:

```javascript
  let currentTab = "dash";
  document.getElementById("reload").addEventListener("click", () => setTab(currentTab));
```

va `setTab` boshiga `currentTab = name;` qatorini qo'shing.

- [ ] **Step 4: Run the tests + JS check**

Run: `DATABASE_URL="sqlite://:memory:" .venv/Scripts/python.exe -m pytest apps/adminpanel -q`
Expected: PASS

```bash
python -c "import re,pathlib;p=pathlib.Path('templates/admin/panel.html');open('/tmp/panel.js','w',encoding='utf-8').write('\n'.join(re.findall(r'<script>(.*?)</script>',p.read_text(encoding='utf-8'),re.S)))"
node --check /tmp/panel.js
```
Expected: xatosiz

- [ ] **Step 5: Commit**

```bash
git add templates/admin apps/adminpanel
git commit -m "feat(admin): panel users, groups and words tabs with actions"
```

---

### Task 12: Bot `/admin`

**Files:**
- Create: `bot/handlers/admin.py`
- Modify: `bot/factory.py`, `bot/strings.py`
- Test: `bot/tests/test_handlers_admin.py`

**Interfaces:**
- Consumes: `is_admin`, `stats.overview()`, `settings.WEBAPP_URL`
- Produces: `/admin` komandasi — qisqa statistika + `📊 Panel` WebApp tugmasi

- [ ] **Step 1: Write the failing test**

`bot/tests/test_handlers_admin.py`:

```python
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from bot.handlers import admin

pytestmark = pytest.mark.asyncio

OVERVIEW = {
    "today": {"new_users": 3, "active": 12, "delivered": 12, "completed": 9, "passed": 7},
    "totals": {"users": 100, "onboarded": 90, "active": 80, "paused": 4, "blocked": 5},
    "trend": [],
}


@patch("bot.handlers.admin.panel_url", return_value="https://x/panel/")
@patch("bot.handlers.admin.overview", return_value=OVERVIEW)
async def test_admin_shows_stats_and_panel_button(mock_overview, mock_url):
    message = AsyncMock()
    await admin.cmd_admin(message, user=MagicMock(id=1))
    text = message.answer.call_args.args[0]
    assert "100" in text and "4" in text  # totals reach the admin
    markup = message.answer.call_args.kwargs["reply_markup"]
    assert markup.inline_keyboard[0][0].web_app.url == "https://x/panel/"


@patch("bot.handlers.admin.panel_url", return_value=None)
@patch("bot.handlers.admin.overview", return_value=OVERVIEW)
async def test_admin_works_without_webapp_url(mock_overview, mock_url):
    message = AsyncMock()
    await admin.cmd_admin(message, user=MagicMock(id=1))
    assert message.answer.call_args.kwargs.get("reply_markup") is None


def test_is_admin_filter_blocks_everyone_else(settings):
    settings.ADMIN_IDS = [111]
    event = MagicMock()
    event.from_user.id = 222
    assert admin.IsAdmin()._allowed(event) is False
    event.from_user.id = 111
    assert admin.IsAdmin()._allowed(event) is True
```

- [ ] **Step 2: Run test to verify it fails**

Run: `DATABASE_URL="sqlite://:memory:" .venv/Scripts/python.exe -m pytest bot/tests/test_handlers_admin.py -q`
Expected: FAIL — `No module named 'bot.handlers.admin'`

- [ ] **Step 3: Implement**

`bot/strings.py` oxiriga:

```python
ADMIN_STATS = (
    "🛠 <b>Admin panel</b>\n\n"
    "📅 <b>Bugun</b>\n"
    "· Yangi: <b>{today_new}</b>\n"
    "· Faol: <b>{today_active}</b>\n"
    "· Imtihon: <b>{today_completed}</b> topshirdi, <b>{today_passed}</b> o'tdi\n\n"
    "👥 <b>Jami</b>\n"
    "· Foydalanuvchi: <b>{users}</b> (faol: <b>{active}</b>)\n"
    "· Pauzada: <b>{paused}</b> · Bloklagan: <b>{blocked}</b>"
)
```

`bot/handlers/admin.py`:

```python
from aiogram import Router
from aiogram.filters import BaseFilter, Command
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    TelegramObject,
    WebAppInfo,
)
from asgiref.sync import sync_to_async
from django.conf import settings

from apps.accounts.models import User
from apps.accounts.services.adminauth import is_admin
from apps.adminpanel.services.stats import overview
from bot import strings

router = Router()


class IsAdmin(BaseFilter):
    """Admin-only router. Non-admins get no reply at all — the command's existence
    is not advertised."""

    def _allowed(self, event: TelegramObject) -> bool:
        user = getattr(event, "from_user", None)
        return user is not None and is_admin(user.id)

    async def __call__(self, event: TelegramObject) -> bool:
        return self._allowed(event)


router.message.filter(IsAdmin())


def panel_url() -> str | None:
    base = settings.WEBAPP_URL
    if not base:
        return None
    return base.split("/webapp")[0].rstrip("/") + "/panel/"


@router.message(Command("admin"))
async def cmd_admin(message: Message, user: User) -> None:
    data = await sync_to_async(overview)()
    text = strings.ADMIN_STATS.format(
        today_new=data["today"]["new_users"],
        today_active=data["today"]["active"],
        today_completed=data["today"]["completed"],
        today_passed=data["today"]["passed"],
        users=data["totals"]["users"],
        active=data["totals"]["active"],
        paused=data["totals"]["paused"],
        blocked=data["totals"]["blocked"],
    )
    url = panel_url()
    markup = None
    if url:
        markup = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="📊 Panel", web_app=WebAppInfo(url=url))
        ]])
    await message.answer(text, reply_markup=markup)
```

- [ ] **Step 4: Register the router**

`bot/factory.py` — importlarga `admin` ni qo'shing va **birinchi** registratsiya qiling (admin filtri boshqa handlerlarga xalaqit bermaydi, chunki router o'z filtriga ega):

```python
    dp.include_router(admin.router)
```

- [ ] **Step 5: Run the tests**

Run: `DATABASE_URL="sqlite://:memory:" .venv/Scripts/python.exe -m pytest bot/tests/test_handlers_admin.py -q`
Expected: PASS (3 passed)

- [ ] **Step 6: Full suite + lint**

Run:
```bash
DATABASE_URL="sqlite://:memory:" .venv/Scripts/python.exe -m pytest -q
.venv/Scripts/python.exe -m ruff check .
```
Expected: hammasi PASS, lint toza

- [ ] **Step 7: Commit**

```bash
git add bot config/urls.py
git commit -m "feat(admin): /admin command with quick stats and panel button"
```

---

### Task 13: Deploy hujjati va prod tekshiruvi

**Files:**
- Modify: `Readme.md`
- Modify: `docs/superpowers/plans/2026-08-07-admin-panel.md` (bajarilgan deb belgilash)

- [ ] **Step 1: Document the rollout**

`Readme.md` ga qo'shing:

```markdown
### Admin panel

- `.env`: `ADMIN_IDS=1334765613` (vergul bilan bir nechta), ixtiyoriy `ROLLUP_HOUR=2`.
- Deploy'dan keyin bir marta:
  - `python manage.py migrate`
  - `python manage.py setup_periodic_tasks`  (kechalik `rollup_daily_stats`)
  - `python manage.py backfill_stats --days 60`  (trend grafiklari uchun tarix)
- Ochish: botda `/admin`, yoki brauzerda `https://<host>/panel/` (avval `/login/`).
```

- [ ] **Step 2: Verify on prod after deploy**

```bash
curl -s -o /dev/null -w "%{http_code}\n" https://english.omadli.uz/panel/          # 403 (admin emas)
curl -s -o /dev/null -w "%{http_code}\n" https://english.omadli.uz/panel/api/overview/  # 403
```
Expected: ikkalasi ham `403` — auth ochiq qolmaganini tasdiqlaydi.

- [ ] **Step 3: Commit**

```bash
git add Readme.md docs/superpowers/plans/2026-08-07-admin-panel.md
git commit -m "docs: admin panel rollout steps"
```

---

## Keyingi qadam

B qism (broadcast xizmati) — alohida plan: `docs/superpowers/plans/2026-08-XX-broadcast.md`. U shu plandagi `admin_required`, `AdminAction` va panel SPA'siga tayanadi, shuning uchun **shu plan tugab, prod'da tekshirilgandan keyin** yoziladi.
