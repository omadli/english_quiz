# Learner Pacing Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let learners control their pace — start today (not tomorrow), auto-close stale missed days, test out of units they already know, and size the exam to the words they chose.

**Architecture:** Four independent features on the existing Django + aiogram + Celery stack. F4 edits one service function. F1 enqueues the existing delivery task at onboarding. F2 adds a `MISSED` status + a daily sweep task. F3 adds a `testout` service + 3 webapp API endpoints + a Mini App view that reuses the exam question-runner. No new dependencies.

**Tech Stack:** Django, pytest (`python -m uv run pytest`), Celery + django-celery-beat, aiogram bot, vanilla-JS Mini App (`templates/webapp/index.html`), ruff.

## Global Constraints

- Test runner: `python -m uv run pytest <path>` (uses Docker Postgres on localhost:5432; run one pytest process at a time). Lint: `python -m uv run ruff check .` — must pass (line-length 100, target py313, migrations excluded).
- Commit after every task. Work on a `feat/learner-pacing` branch (repo is normally direct-to-main; keep main clean during multi-commit work).
- `Word.order` is **1-indexed**; `current_word_order=0` is the below-first sentinel; `next_words` uses strict `order__gt`. `advance_position(profile, word)` sets the pointer to `word`.
- Mini App auth is the Telegram initData HMAC header `X-Telegram-Init-Data`; views resolve the caller with `_profile_from_request(request)` and reject `None` with 401.
- Browser automation is broken in this env — verify UI via `curl` (page HTTP 200, grep for markers), not screenshots. Tailwind classes only compile on `docker compose up -d --build web`.

---

### Task 1: F4 — Size the Mini App exam to the chosen word count

**Files:**
- Modify: `apps/learning/services/exam_app.py` (`build_exam`, ~lines 42-72)
- Test: `apps/learning/tests/test_exam_app.py`

**Interfaces:**
- Consumes: `select_exam_words(session, cap)`, `_mcq(word, field)` (both already in `exam_app.py`/`exam.py`).
- Produces: `build_exam(session, profile) -> {"sections": [...]}` — quiz section now has one question per pool word; writing/listening/speaking each have `max(1, len//2)`.

- [ ] **Step 1: Write the failing test**

Add to `apps/learning/tests/test_exam_app.py` (create the file if it doesn't already have module-level imports; if it exists, append these tests and reuse its imports):

```python
import pytest
from django.utils import timezone

from apps.accounts.models import User
from apps.catalog.models import Book, Unit, Word
from apps.learning.models import DailySession, LearningProfile, SessionWord
from apps.learning.services.exam_app import build_exam

pytestmark = pytest.mark.django_db


def _session_with(n_words: int, speaking: bool = False):
    user = User.objects.create(first_name="X")
    profile = LearningProfile.objects.create(user=user, speaking_enabled=speaking)
    book = Book.objects.create(number=1, title="B1", slug="b1")
    unit = Unit.objects.create(book=book, number=1)
    words = [
        Word.objects.create(unit=unit, en=f"w{i}", uz=f"u{i}", order=i)
        for i in range(1, n_words + 1)
    ]
    session = DailySession.objects.create(user=user, date=timezone.localdate())
    for i, w in enumerate(words, 1):
        SessionWord.objects.create(daily_session=session, word=w, order=i)
    return session, profile


def test_build_exam_quiz_covers_all_words_others_half():
    session, profile = _session_with(10)
    by_kind = {s["kind"]: s["questions"] for s in build_exam(session, profile)["sections"]}
    assert len(by_kind["quiz"]) == 10       # every word
    assert len(by_kind["writing"]) == 5     # half
    assert len(by_kind["listening"]) == 5   # half
    assert "speaking" not in by_kind


def test_build_exam_scales_up_and_includes_speaking():
    session, profile = _session_with(20, speaking=True)
    by_kind = {s["kind"]: s["questions"] for s in build_exam(session, profile)["sections"]}
    assert len(by_kind["quiz"]) == 20
    assert len(by_kind["writing"]) == 10
    assert len(by_kind["listening"]) == 10
    assert len(by_kind["speaking"]) == 10


def test_build_exam_empty_pool():
    user = User.objects.create(first_name="Y")
    profile = LearningProfile.objects.create(user=user)
    session = DailySession.objects.create(user=user, date=timezone.localdate())
    assert build_exam(session, profile) == {"sections": []}
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m uv run pytest apps/learning/tests/test_exam_app.py -q`
Expected: FAIL — quiz has 5 (not 10), writing/listening have 3 (not 5).

- [ ] **Step 3: Rewrite `build_exam`**

Replace the body of `build_exam` in `apps/learning/services/exam_app.py` with:

```python
def build_exam(session: DailySession, profile) -> dict:
    """The sectioned exam payload for the Mini App (no correct answers leaked).

    Sizes scale to the exam pool (chosen daily words + due SRS review): quiz covers
    EVERY word; writing/listening/speaking each cover half. So 10 words → 10/5/5,
    20 words → 20/10/10 — not the old fixed 5/3/3."""
    words = select_exam_words(session, settings.EXAM_REVIEW_CAP)
    if not words:
        return {"sections": []}
    half = max(1, len(words) // 2)

    def sample(n: int) -> list[Word]:
        return random.sample(words, min(n, len(words)))

    quiz_words = list(words)
    random.shuffle(quiz_words)  # don't quiz in delivery order

    sections = [
        {"kind": "quiz", "questions": [
            {"word_id": w.id, "en": w.en, "pos": w.part_of_speech,
             "ipa": w.pronunciation, "options": _mcq(w, "uz")}
            for w in quiz_words
        ]},
        {"kind": "writing", "questions": [
            {"word_id": w.id, "uz": w.uz, "definition": w.definition,
             "len": len(w.en), "first": w.en[:1]}
            for w in sample(half)
        ]},
        {"kind": "listening", "questions": [
            {"word_id": w.id, "en": w.en, "options": _mcq(w, "uz")}
            for w in sample(half)
        ]},
    ]
    if profile and profile.speaking_enabled:
        sections.append({"kind": "speaking", "questions": [
            {"word_id": w.id, "en": w.en, "uz": w.uz, "ipa": w.pronunciation}
            for w in sample(half)
        ]})
    return {"sections": sections}
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m uv run pytest apps/learning/tests/test_exam_app.py apps/catalog/tests/test_webapp_exam.py -q`
Expected: PASS (the existing `test_exam_returns_today_exam` checks section *kinds*, not counts, so it still passes).

- [ ] **Step 5: Lint + commit**

```bash
python -m uv run ruff check apps/learning/services/exam_app.py apps/learning/tests/test_exam_app.py
git add apps/learning/services/exam_app.py apps/learning/tests/test_exam_app.py
git commit -m "feat(exam): size Mini App exam to chosen word count (quiz all, others half)"
```

---

### Task 2: F1 — Deliver the first session immediately at onboarding

**Files:**
- Modify: `bot/services/users.py` (add `enqueue_first_delivery`)
- Modify: `bot/handlers/onboarding.py` (`save_wizard`)
- Modify: `bot/handlers/start.py` (`use_defaults`)
- Test: `bot/tests/test_handlers_onboarding.py`

**Interfaces:**
- Produces: `bot.services.users.enqueue_first_delivery(user_id: int) -> None` — enqueues `deliver_daily_words.delay(user_id)`.
- Consumes: `apps.learning.tasks.deliver_daily_words` (imported lazily inside the helper to avoid an import cycle).

**Context:** settings edits re-enter the onboarding wizard and also hit `save_wizard`, so the enqueue MUST be guarded on `first_time = not profile.onboarded` (read *before* `apply_wizard_data`, which flips `onboarded=True`). `run_delivery` is date-idempotent, so the 07:00 dispatch won't double-send.

- [ ] **Step 1: Write the failing test**

Append to `bot/tests/test_handlers_onboarding.py` (reuse the file's existing `_cb` helper and imports; if a `profile` fixture exists, use it — otherwise create the profile inline as shown):

```python
from unittest.mock import patch

import pytest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.fsm.storage.base import StorageKey

from apps.accounts.models import User
from apps.learning.models import LearningProfile
from bot.handlers import onboarding as ob
from bot.states.onboarding import OnboardingStates


def _state():
    return FSMContext(MemoryStorage(), StorageKey(bot_id=1, chat_id=1, user_id=1))


@pytest.mark.django_db
@pytest.mark.asyncio
@patch("bot.handlers.onboarding.enqueue_first_delivery")
@patch("bot.handlers.onboarding.apply_wizard_data")
async def test_save_wizard_first_time_enqueues_delivery(mock_apply, mock_enqueue):
    user = User.objects.create(first_name="New")
    profile = LearningProfile.objects.create(user=user, onboarded=False)
    state = _state()
    await state.set_state(OnboardingStates.confirm)
    await ob.save_wizard(ob_cb("onb:save"), state, profile=profile)
    mock_enqueue.assert_called_once_with(user.id)


@pytest.mark.django_db
@pytest.mark.asyncio
@patch("bot.handlers.onboarding.enqueue_first_delivery")
@patch("bot.handlers.onboarding.apply_wizard_data")
async def test_save_wizard_settings_edit_does_not_enqueue(mock_apply, mock_enqueue):
    user = User.objects.create(first_name="Old")
    profile = LearningProfile.objects.create(user=user, onboarded=True)
    state = _state()
    await state.set_state(OnboardingStates.confirm)
    await ob.save_wizard(ob_cb("onb:save"), state, profile=profile)
    mock_enqueue.assert_not_called()
```

Note: `ob_cb` is this file's existing callback-stub helper (the current tests call `_cb(...)`). If the helper is named `_cb`, use `_cb`; the async `callback.answer()` / `callback.message.edit_text()` must be `AsyncMock`s — copy the exact stub the existing `test ... save_wizard` test uses (around line 110-119).

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m uv run pytest bot/tests/test_handlers_onboarding.py -q -k enqueue`
Expected: FAIL — `AttributeError: ... enqueue_first_delivery` (handler doesn't import/call it yet).

- [ ] **Step 3: Add the helper**

In `bot/services/users.py`, append:

```python
def enqueue_first_delivery(user_id: int) -> None:
    """Kick off the first daily delivery right after onboarding, so a user who
    signs up today starts today instead of waiting for tomorrow's 07:00 dispatch.
    `run_delivery` is date-idempotent, so the scheduled dispatch won't double-send."""
    from apps.learning.tasks import deliver_daily_words  # lazy: avoid import cycle

    deliver_daily_words.delay(user_id)
```

- [ ] **Step 4: Wire `save_wizard`**

In `bot/handlers/onboarding.py`, update the import and handler:

```python
from bot.services.users import apply_wizard_data, enqueue_first_delivery
```

```python
@router.callback_query(OnboardingStates.confirm, F.data == "onb:save")
async def save_wizard(callback: CallbackQuery, state: FSMContext, profile: LearningProfile) -> None:
    await callback.answer()
    data = await state.get_data()
    first_time = not profile.onboarded  # settings edits re-enter this handler; only first onboard delivers
    await sync_to_async(apply_wizard_data)(profile, data)
    await state.clear()
    await callback.message.edit_text(strings.ONBOARD_DONE)
    if first_time:
        await sync_to_async(enqueue_first_delivery)(profile.user_id)
    await show_menu(callback.message)
```

- [ ] **Step 5: Wire `use_defaults`**

In `bot/handlers/start.py`, update the import and handler:

```python
from bot.services.users import enqueue_first_delivery, set_starting_position, update_profile
```

```python
@router.callback_query(F.data == "onb:defaults")
async def use_defaults(
    callback: CallbackQuery, state: FSMContext, profile: LearningProfile
) -> None:
    await callback.answer()
    first_time = not profile.onboarded
    await sync_to_async(update_profile)(profile, onboarded=True, **DEFAULTS)
    await sync_to_async(set_starting_position)(profile)
    await state.clear()
    await callback.message.edit_text(strings.ONBOARD_DONE)
    if first_time:
        await sync_to_async(enqueue_first_delivery)(profile.user_id)
    await show_menu(callback.message)
```

- [ ] **Step 6: Run tests to verify they pass**

Run: `python -m uv run pytest bot/tests/test_handlers_onboarding.py bot/tests/test_handlers_start.py -q`
Expected: PASS.

- [ ] **Step 7: Lint + commit**

```bash
python -m uv run ruff check bot/services/users.py bot/handlers/onboarding.py bot/handlers/start.py
git add bot/services/users.py bot/handlers/onboarding.py bot/handlers/start.py bot/tests/test_handlers_onboarding.py
git commit -m "feat(onboarding): deliver first session immediately (start today, not tomorrow)"
```

---

### Task 3: F2 — Abandon stale missed sessions + notify

**Files:**
- Modify: `apps/learning/models.py` (add `MISSED` status)
- Create: migration (generated) `apps/learning/migrations/00NN_dailysession_missed.py`
- Create: `apps/learning/services/decay.py`
- Modify: `apps/learning/tasks.py` (add `sweep_missed_sessions` task)
- Modify: `bot/strings.py` (add `MISSED_ABANDONED`)
- Modify: `apps/learning/management/commands/setup_periodic_tasks.py` (register daily crontab)
- Modify: `config/settings/base.py` (add `MISSED_SWEEP_HOUR`)
- Test: `apps/learning/tests/test_decay.py`

**Interfaces:**
- Produces: `apps.learning.services.decay.abandon_stale_sessions() -> list[tuple[int, int]]` — flips `date <= local_today-2` unfinished sessions to `MISSED`, pushes their non-known words back into SRS review (`LEARNING` + `next_review=today`), returns `[(telegram_id, missed_count)]` for un-blocked users to notify.
- Produces: `apps.learning.tasks.sweep_missed_sessions` (Celery task) — calls the service and sends one message per user.
- Consumes: `DailySession.Status.MISSED`, `WordProgress.Status`, `bot.sender.send_text`, `strings.MISSED_ABANDONED`.

**Why today-2:** the makeup (`api_exam`) already covers today & today-1; a session becomes unrecoverable through the normal flow exactly when it ages past that window. The dashboard already treats any non-`COMPLETED` day as missed, so `MISSED` stays consistent with existing "missed days" counts.

- [ ] **Step 1: Add the `MISSED` status**

In `apps/learning/models.py`, `class DailySession.Status`, add after `COMPLETED`:

```python
        MISSED = "missed", "Missed"
```

- [ ] **Step 2: Generate the migration**

Run: `python -m uv run python manage.py makemigrations learning`
Expected: creates `apps/learning/migrations/00NN_...` (an `AlterField` on `status` choices). `missed` (6 chars) fits `max_length=12`.

- [ ] **Step 3: Write the failing service test**

Create `apps/learning/tests/test_decay.py`:

```python
import datetime

import pytest
from django.utils import timezone

from apps.accounts.models import TelegramAccount, User
from apps.catalog.models import Book, Unit, Word
from apps.learning.models import (
    DailySession,
    LearningProfile,
    SessionWord,
    WordProgress,
)
from apps.learning.services.decay import abandon_stale_sessions

pytestmark = pytest.mark.django_db


def _user(tg_id=42, blocked=False):
    user = User.objects.create(first_name="Kid")
    TelegramAccount.objects.create(user=user, telegram_id=tg_id, blocked_bot=blocked)
    LearningProfile.objects.create(user=user, onboarded=True, is_active=True)
    return user


def _session(user, date, status=DailySession.Status.DELIVERED, n=3):
    book, _ = Book.objects.get_or_create(number=1, defaults={"title": "B1", "slug": "b1"})
    unit, _ = Unit.objects.get_or_create(book=book, number=1)
    session = DailySession.objects.create(user=user, date=date, status=status)
    for i in range(1, n + 1):
        w, _ = Word.objects.get_or_create(unit=unit, en=f"w{i}", defaults={"uz": f"u{i}", "order": i})
        SessionWord.objects.create(daily_session=session, word=w, order=i)
        WordProgress.objects.get_or_create(user=user, word=w)  # NEW by default
    return session


def test_two_day_old_session_is_abandoned():
    user = _user()
    today = timezone.localdate()
    s = _session(user, today - datetime.timedelta(days=2))
    notify = abandon_stale_sessions()
    s.refresh_from_db()
    assert s.status == DailySession.Status.MISSED
    assert notify == [(42, 1)]
    # its words are pushed back into SRS review
    for wp in WordProgress.objects.filter(user=user):
        assert wp.status == WordProgress.Status.LEARNING
        assert wp.next_review == today


def test_yesterday_makeup_is_left_alone():
    user = _user()
    s = _session(user, timezone.localdate() - datetime.timedelta(days=1))
    abandon_stale_sessions()
    s.refresh_from_db()
    assert s.status == DailySession.Status.DELIVERED  # still recoverable as makeup


def test_completed_and_missed_are_ignored():
    user = _user()
    old = timezone.localdate() - datetime.timedelta(days=5)
    done = _session(user, old, status=DailySession.Status.COMPLETED)
    already = _session(user, old - datetime.timedelta(days=1), status=DailySession.Status.MISSED)
    assert abandon_stale_sessions() == []
    done.refresh_from_db(); already.refresh_from_db()
    assert done.status == DailySession.Status.COMPLETED
    assert already.status == DailySession.Status.MISSED


def test_known_words_are_not_downgraded():
    user = _user()
    s = _session(user, timezone.localdate() - datetime.timedelta(days=2))
    WordProgress.objects.filter(user=user).update(status=WordProgress.Status.KNOWN)
    abandon_stale_sessions()
    assert not WordProgress.objects.filter(user=user).exclude(
        status=WordProgress.Status.KNOWN
    ).exists()


def test_blocked_user_abandoned_but_not_notified():
    user = _user(blocked=True)
    _session(user, timezone.localdate() - datetime.timedelta(days=2))
    assert abandon_stale_sessions() == []  # abandoned, but no notify tuple
    assert DailySession.objects.filter(status=DailySession.Status.MISSED).count() == 1
```

- [ ] **Step 4: Run test to verify it fails**

Run: `python -m uv run pytest apps/learning/tests/test_decay.py -q`
Expected: FAIL — `ModuleNotFoundError: apps.learning.services.decay`.

- [ ] **Step 5: Write the service**

Create `apps/learning/services/decay.py`:

```python
import datetime
from zoneinfo import ZoneInfo

from django.utils import timezone

from apps.learning.models import DailySession, LearningProfile, WordProgress

STALE_AFTER_DAYS = 2  # makeup covers today & today-1; older unfinished days are unrecoverable

_OPEN = [
    DailySession.Status.PENDING,
    DailySession.Status.DELIVERED,
    DailySession.Status.EXAM_SENT,
]


def _local_today(profile: LearningProfile) -> datetime.date:
    return timezone.now().astimezone(ZoneInfo(profile.timezone)).date()


def _resurrect_words(user_id: int, session: DailySession, today: datetime.date) -> None:
    """Push a missed session's not-yet-known words back into SRS review so they
    resurface in future exams (via select_exam_words) instead of being orphaned
    behind the learning pointer."""
    word_ids = list(session.words.values_list("id", flat=True))
    if not word_ids:
        return
    WordProgress.objects.filter(user_id=user_id, word_id__in=word_ids).exclude(
        status=WordProgress.Status.KNOWN
    ).update(status=WordProgress.Status.LEARNING, next_review=today)


def abandon_stale_sessions() -> list[tuple[int, int]]:
    """Close every unfinished session older than the makeup window as MISSED and
    resurrect its words. Returns [(telegram_id, missed_count)] for un-blocked users."""
    notify: list[tuple[int, int]] = []
    profiles = LearningProfile.objects.filter(
        is_active=True, onboarded=True
    ).select_related("user__telegram")
    for profile in profiles.iterator():
        today = _local_today(profile)
        cutoff = today - datetime.timedelta(days=STALE_AFTER_DAYS)
        stale = list(
            DailySession.objects.filter(
                user_id=profile.user_id, date__lte=cutoff, status__in=_OPEN
            )
        )
        if not stale:
            continue
        for session in stale:
            _resurrect_words(profile.user_id, session, today)
            session.status = DailySession.Status.MISSED
            session.save(update_fields=["status", "updated_at"])
        account = getattr(profile.user, "telegram", None)
        if account is not None and not account.blocked_bot:
            notify.append((account.telegram_id, len(stale)))
    return notify
```

- [ ] **Step 6: Run test to verify it passes**

Run: `python -m uv run pytest apps/learning/tests/test_decay.py -q`
Expected: PASS.

- [ ] **Step 7: Add the notify string**

In `bot/strings.py`, add (place near the other nudge strings):

```python
MISSED_ABANDONED = (
    "⏳ Siz {count} kunlik imtihonni o'tkazib yubordingiz. O'sha so'zlar yo'qolmadi — "
    "keyingi imtihonlaringizda takrorlab boramiz. Bugundan davom etamiz! 💪"
)
```

- [ ] **Step 8: Add the Celery task**

In `apps/learning/tasks.py`, add (top-level, near the other `@shared_task`s):

```python
@shared_task
def sweep_missed_sessions() -> None:
    from apps.learning.services.decay import abandon_stale_sessions

    for telegram_id, count in abandon_stale_sessions():
        try:
            send_text(telegram_id, strings.MISSED_ABANDONED.format(count=count))
        except Exception:  # best-effort
            pass
```

(`send_text` and `strings` are already imported at the top of `tasks.py`.)

- [ ] **Step 9: Add the setting + register the beat schedule**

In `config/settings/base.py`, near `EXAM_REVIEW_CAP`:

```python
MISSED_SWEEP_HOUR = env.int("MISSED_SWEEP_HOUR", default=1)  # daily stale-session sweep (local-ish)
```

In `apps/learning/management/commands/setup_periodic_tasks.py`, after the `dispatch_practice_polls` block (before the final success write), add:

```python
        sweep_cron, _ = CrontabSchedule.objects.get_or_create(
            minute="0", hour=str(settings.MISSED_SWEEP_HOUR),
            day_of_week="*", day_of_month="*", month_of_year="*",
        )
        PeriodicTask.objects.update_or_create(
            name="sweep_missed_sessions",
            defaults={"crontab": sweep_cron, "interval": None,
                      "task": "apps.learning.tasks.sweep_missed_sessions"},
        )
```

- [ ] **Step 10: Write + run the task test**

Add to `apps/learning/tests/test_decay.py`:

```python
from unittest.mock import patch


def test_sweep_task_sends_one_message_per_user():
    user = _user()
    _session(user, timezone.localdate() - datetime.timedelta(days=2))
    from apps.learning.tasks import sweep_missed_sessions
    with patch("apps.learning.tasks.send_text") as send:
        sweep_missed_sessions()
    send.assert_called_once()
    assert send.call_args.args[0] == 42
```

Run: `python -m uv run pytest apps/learning/tests/test_decay.py -q`
Expected: PASS.

- [ ] **Step 11: Lint + commit**

```bash
python -m uv run ruff check apps/learning config/settings/base.py bot/strings.py
git add apps/learning/models.py apps/learning/migrations apps/learning/services/decay.py apps/learning/tasks.py apps/learning/tests/test_decay.py bot/strings.py apps/learning/management/commands/setup_periodic_tasks.py config/settings/base.py
git commit -m "feat(learning): abandon stale missed sessions to MISSED + resurrect words to SRS"
```

---

### Task 4: F3 — Test-out service (`testout.py`)

**Files:**
- Create: `apps/learning/services/testout.py`
- Test: `apps/learning/tests/test_testout.py`

**Interfaces:**
- Produces:
  - `upcoming_units(profile) -> list[Unit]` — units at/after the current position, global order.
  - `build_testout(profile, target_unit_id: int | None) -> {"units": [{"unit_id", "book", "unit", "questions": [{"word_id", "en", "options"}]}]}` — sampled MCQ for the contiguous range `[current .. target]`; `{"units": []}` if the target isn't ahead of the current position.
  - `submit_testout(profile, answers: list[dict]) -> {"passed_units": [int], "advanced_to": {"book", "unit"} | None, "learned": int}` — grades per unit, advances the pointer across the contiguous passed prefix, marks passed words KNOWN + learned.
- Consumes: `advance_position` (`services/delivery.py`), `mark_learned` (`services/progress.py`), `_mcq`/`_norm` (`services/exam_app.py`).

**Note (deliberate):** MCQ options include the correct answer, so a client *could* echo it back to "pass" — same as the daily exam. Test-out is a self-declared "I know this", not a proctored exam; cheating only skips content the learner chose to skip. `// ponytail: MCQ self-report; the whole exam works this way.`

- [ ] **Step 1: Write the failing test**

Create `apps/learning/tests/test_testout.py`:

```python
import pytest

from apps.accounts.models import User
from apps.catalog.models import Book, Unit, Word
from apps.learning.models import LearningProfile, WordProgress
from apps.learning.services.testout import (
    build_testout,
    submit_testout,
    upcoming_units,
)

pytestmark = pytest.mark.django_db


def _course(units=3, per_unit=5):
    book = Book.objects.create(number=1, title="B1", slug="b1")
    made = {}
    for un in range(1, units + 1):
        unit = Unit.objects.create(book=book, number=un, title=f"Unit {un}", word_count=per_unit)
        made[un] = (unit, [
            Word.objects.create(unit=unit, en=f"u{un}w{i}", uz=f"tr{un}{i}", order=i)
            for i in range(1, per_unit + 1)
        ])
    return book, made


def _profile_at(book, unit, order=0):
    user = User.objects.create(first_name="L")
    return LearningProfile.objects.create(
        user=user, onboarded=True, current_book=book, current_unit=unit,
        current_word_order=order,
    )


def _answers_for(build_result, correct_units):
    """Build a submit payload; answer correctly only for units in `correct_units`."""
    words = {w.id: w for _u, ws in None.__class__ and [] or [] for w in ws}  # placeholder
    out = []
    for u in build_result["units"]:
        for q in u["questions"]:
            w = Word.objects.get(id=q["word_id"])
            out.append({"word_id": w.id, "answer": w.uz if u["unit"] in correct_units else "WRONG"})
    return out


def test_upcoming_units_from_current():
    book, made = _course()
    profile = _profile_at(book, made[2][0])
    nums = [u.number for u in upcoming_units(profile)]
    assert nums == [2, 3]  # current and ahead, not unit 1


def test_build_testout_range_inclusive():
    book, made = _course()
    profile = _profile_at(book, made[1][0])
    res = build_testout(profile, made[3][0].id)
    assert [u["unit"] for u in res["units"]] == [1, 2, 3]
    assert all(u["questions"] for u in res["units"])


def test_build_testout_rejects_target_behind_current():
    book, made = _course()
    profile = _profile_at(book, made[3][0])
    assert build_testout(profile, made[1][0].id)["units"] == []


def test_submit_advances_across_passed_prefix():
    book, made = _course()
    profile = _profile_at(book, made[1][0])
    res = build_testout(profile, made[3][0].id)
    answers = _answers_for(res, correct_units={1, 2})  # pass 1,2; fail 3
    out = submit_testout(profile, answers)
    assert out["passed_units"] == [made[1][0].id, made[2][0].id]
    assert out["advanced_to"] == {"book": 1, "unit": 2}
    profile.refresh_from_db()
    assert profile.current_unit_id == made[2][0].id
    assert profile.current_word_order == made[2][1][-1].order  # end of unit 2
    # unit-1 & unit-2 words are KNOWN; unit-3 untouched
    known = set(WordProgress.objects.filter(
        user=profile.user, status=WordProgress.Status.KNOWN
    ).values_list("word_id", flat=True))
    assert made[1][1][0].id in known and made[2][1][0].id in known
    assert made[3][1][0].id not in known


def test_submit_first_unit_fail_no_advance():
    book, made = _course()
    profile = _profile_at(book, made[1][0])
    res = build_testout(profile, made[2][0].id)
    out = submit_testout(profile, _answers_for(res, correct_units=set()))
    assert out["passed_units"] == []
    assert out["advanced_to"] is None
    profile.refresh_from_db()
    assert profile.current_unit_id == made[1][0].id  # unchanged
```

Replace the broken `_answers_for` placeholder line with a clean implementation:

```python
def _answers_for(build_result, correct_units):
    out = []
    for u in build_result["units"]:
        for q in u["questions"]:
            w = Word.objects.get(id=q["word_id"])
            answer = w.uz if u["unit"] in correct_units else "WRONG"
            out.append({"word_id": w.id, "answer": answer})
    return out
```

(Delete the first `_answers_for` stub entirely — keep only this clean one.)

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m uv run pytest apps/learning/tests/test_testout.py -q`
Expected: FAIL — `ModuleNotFoundError: apps.learning.services.testout`.

- [ ] **Step 3: Write the service**

Create `apps/learning/services/testout.py`:

```python
import random

from django.db import transaction
from django.db.models import Q

from apps.catalog.models import Unit, Word
from apps.learning.models import WordProgress
from apps.learning.services.delivery import advance_position
from apps.learning.services.exam_app import _mcq, _norm
from apps.learning.services.progress import mark_learned

PASS_RATIO = 0.8
SAMPLE_PER_UNIT = 5


def upcoming_units(profile) -> list[Unit]:
    """Units at or after the learner's current position, in global (book, unit) order."""
    qs = Unit.objects.select_related("book").order_by("book__number", "number")
    if profile.current_unit_id is not None:
        u = profile.current_unit
        qs = qs.filter(
            Q(book__number__gt=u.book.number)
            | (Q(book__number=u.book.number) & Q(number__gte=u.number))
        )
    return list(qs)


def _range_units(profile, target_unit_id: int | None) -> list[Unit]:
    """Contiguous units from the current position through `target_unit_id` (inclusive),
    or [] if the target isn't ahead of the current position."""
    units = upcoming_units(profile)
    out = []
    for u in units:
        out.append(u)
        if u.id == target_unit_id:
            return out
    return []  # target never reached — not ahead / unknown


def build_testout(profile, target_unit_id: int | None) -> dict:
    units = _range_units(profile, target_unit_id)
    payload = []
    for u in units:
        words = list(u.words.all())
        chosen = random.sample(words, min(SAMPLE_PER_UNIT, len(words)))
        payload.append({
            "unit_id": u.id,
            "book": u.book.number,
            "unit": u.number,
            "questions": [
                {"word_id": w.id, "en": w.en, "options": _mcq(w, "uz")}
                for w in chosen
            ],
        })
    return {"units": payload}


def submit_testout(profile, answers: list[dict]) -> dict:
    """Grade per unit (>=PASS_RATIO), advance across the contiguous passed prefix from
    the current position, mark those words KNOWN + learned."""
    words = {
        w.id: w
        for w in Word.objects.filter(
            id__in={a.get("word_id") for a in answers}
        ).select_related("unit")
    }
    tally: dict[int, list[int]] = {}  # unit_id -> [correct, total]
    for a in answers:
        w = words.get(a.get("word_id"))
        if w is None:
            continue
        c = tally.setdefault(w.unit_id, [0, 0])
        c[1] += 1
        if _norm(a.get("answer", "")) == _norm(w.uz):
            c[0] += 1
    passed = {uid for uid, (c, t) in tally.items() if t and c / t >= PASS_RATIO}

    prefix: list[Unit] = []
    for u in upcoming_units(profile):  # walk from current; stop at first non-passed unit
        if u.id in passed:
            prefix.append(u)
        else:
            break
    if not prefix:
        return {"passed_units": [], "advanced_to": None, "learned": 0}

    learned = 0
    last_word = None
    with transaction.atomic():
        for u in prefix:
            uwords = list(u.words.all().order_by("order"))
            for w in uwords:
                wp, _ = WordProgress.objects.get_or_create(user=profile.user, word=w)
                if wp.status != WordProgress.Status.KNOWN or wp.next_review is not None:
                    wp.status = WordProgress.Status.KNOWN
                    wp.next_review = None  # KNOWN stays out of review rotation, doesn't flood exams
                    wp.save(update_fields=["status", "next_review", "updated_at"])
            learned += mark_learned(profile.user, [w.id for w in uwords])
            if uwords:
                last_word = uwords[-1]
        if last_word is not None:
            advance_position(profile, last_word)
    return {
        "passed_units": [u.id for u in prefix],
        "advanced_to": {"book": prefix[-1].book.number, "unit": prefix[-1].number},
        "learned": learned,
    }
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m uv run pytest apps/learning/tests/test_testout.py -q`
Expected: PASS.

- [ ] **Step 5: Lint + commit**

```bash
python -m uv run ruff check apps/learning/services/testout.py apps/learning/tests/test_testout.py
git add apps/learning/services/testout.py apps/learning/tests/test_testout.py
git commit -m "feat(learning): test-out service (build/submit) for known units"
```

---

### Task 5: F3 — Test-out webapp API endpoints

**Files:**
- Modify: `apps/catalog/views.py` (add 3 views)
- Modify: `config/urls.py` (add 3 routes)
- Test: `apps/catalog/tests/test_webapp_testout.py`

**Interfaces:**
- Produces (routes, all under `/webapp/api/`):
  - `GET testout/units/` → `{"units": [{"id", "book", "unit", "title", "word_count"}]}`
  - `GET testout/?target_unit_id=<id>` → `build_testout` payload, or `400 {"error":"bad target"}`.
  - `POST testout/submit/` (JSON `{"answers":[{"word_id","answer"}]}`) → `submit_testout` result.
- Consumes: `_profile_from_request` (401 on `None`), `apps.learning.services.testout`.

- [ ] **Step 1: Write the failing test**

Create `apps/catalog/tests/test_webapp_testout.py` (reuse the initData `_init` helper pattern from `test_webapp_exam.py`):

```python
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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m uv run pytest apps/catalog/tests/test_webapp_testout.py -q`
Expected: FAIL — 404 (routes don't exist).

- [ ] **Step 3: Add the views**

In `apps/catalog/views.py`, add after `api_submit_exam` (keep the `@csrf_exempt`/`require_POST` decorator style used by neighbours):

```python
@csrf_exempt  # auth is the initData HMAC, not a session cookie
def api_testout_units(request):
    """Units the learner can test out of (at/after their current position)."""
    profile = _profile_from_request(request)
    if profile is None:
        return JsonResponse({"error": "unauthorized"}, status=401)
    from apps.learning.services.testout import upcoming_units

    units = [
        {"id": u.id, "book": u.book.number, "unit": u.number,
         "title": u.title, "word_count": u.word_count}
        for u in upcoming_units(profile)
    ]
    return JsonResponse({"units": units})


@csrf_exempt  # auth is the initData HMAC, not a session cookie
def api_testout(request):
    """Build a test-out quiz for the contiguous range [current .. target_unit_id]."""
    profile = _profile_from_request(request)
    if profile is None:
        return JsonResponse({"error": "unauthorized"}, status=401)
    raw = request.GET.get("target_unit_id")
    target_id = int(raw) if raw and raw.isdigit() else None
    from apps.learning.services.testout import build_testout

    result = build_testout(profile, target_id)
    if not result["units"]:
        return JsonResponse({"error": "bad target"}, status=400)
    return JsonResponse(result)


@csrf_exempt  # auth is the initData HMAC, not a session cookie
@require_POST
def api_testout_submit(request):
    """Grade a test-out server-side, advance the pointer, mark passed units learned."""
    profile = _profile_from_request(request)
    if profile is None:
        return JsonResponse({"error": "unauthorized"}, status=401)
    try:
        payload = json.loads(request.body or b"{}")
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({"error": "bad json"}, status=400)
    answers = payload.get("answers") if isinstance(payload, dict) else None
    if not isinstance(answers, list):
        return JsonResponse({"error": "bad answers"}, status=400)
    from apps.learning.services.testout import submit_testout

    return JsonResponse(submit_testout(profile, answers))
```

- [ ] **Step 4: Add the routes**

In `config/urls.py`, add alongside the other `webapp/api/` paths:

```python
    path("webapp/api/testout/units/", catalog_views.api_testout_units, name="webapp_testout_units"),
    path("webapp/api/testout/", catalog_views.api_testout, name="webapp_testout"),
    path("webapp/api/testout/submit/", catalog_views.api_testout_submit, name="webapp_testout_submit"),
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `python -m uv run pytest apps/catalog/tests/test_webapp_testout.py -q`
Expected: PASS.

- [ ] **Step 6: Lint + commit**

```bash
python -m uv run ruff check apps/catalog/views.py config/urls.py apps/catalog/tests/test_webapp_testout.py
git add apps/catalog/views.py config/urls.py apps/catalog/tests/test_webapp_testout.py
git commit -m "feat(webapp): test-out API (units, build, submit)"
```

---

### Task 6: F3 — Test-out Mini App view

**Files:**
- Modify: `templates/webapp/index.html` (add `showTestout*` functions + an entry point in `showToday`)

**Interfaces:**
- Consumes the Task 5 routes. Reuses the existing `showExam` runner idioms: `esc`, `setHeader`, `setContent`, `setBack`, `loading`, `message`, `initData`, `getJSON`, MCQ `data-v`/`.js-xopt` pattern.

**Verification:** browser automation is broken here; verify by (a) `python -m uv run python manage.py check`, (b) after `docker compose up -d --build web`, `curl -s http://localhost:8001/webapp/ | grep -c showTestout` returns ≥1, and (c) manual check in Telegram.

- [ ] **Step 1: Add the API helpers + view functions**

In `templates/webapp/index.html`, immediately after the `showExam` function closes (the `}` on the line before `// ---- PROFIL tab`), insert:

```javascript
    // ---- Test-out: "men bu unitlarni bilaman" -----------------------------
    async function apiTestoutUnits() { return getJSON("api/testout/units/"); }
    async function apiTestoutBuild(targetId) { return getJSON(`api/testout/?target_unit_id=${targetId}`); }
    async function submitTestout(answers) {
      const res = await fetch("/webapp/api/testout/submit/", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Telegram-Init-Data": initData },
        body: JSON.stringify({ answers }),
      });
      if (!res.ok) throw new Error(res.status);
      return res.json();
    }

    async function showTestoutPicker() {
      setHeader("Bilaman", "Test topshirib o'tkazish"); setBack(() => setTab("today")); loading();
      let units = [];
      try { units = (await apiTestoutUnits()).units || []; } catch (e) { return message("Hozircha ochilmadi."); }
      if (!units.length) return message("Barcha unitlar allaqachon ochilgan. 🎉");
      setContent("px-4 py-4 pb-24 space-y-3",
        `<div class="rounded-2xl bg-card border border-line p-4">
           <div class="text-[15px] font-bold">🎓 Qaysi unitgacha bilasiz?</div>
           <p class="text-[12px] text-muted mt-1">Tanlagan unitgacha bo'lgan barcha so'zlardan qisqa test. O'tsangiz — o'sha unitlar o'rganilgan hisoblanadi va keyingisidan davom etasiz.</p>
         </div>` +
        units.map((u) =>
          `<button data-id="${u.id}" class="js-to w-full rounded-2xl bg-card border border-line p-3.5 text-left active:scale-[.99] transition">
             <span class="font-semibold">Book ${u.book} · Unit ${u.unit}</span>
             <span class="text-[12px] text-muted"> · ${u.word_count} so'z</span>
           </button>`).join(""));
      contentEl.querySelectorAll(".js-to").forEach((el) =>
        el.addEventListener("click", () => showTestout(Number(el.dataset.id))));
    }

    async function showTestout(targetId) {
      setHeader("Bilaman testi", ""); setBack(() => showTestoutPicker()); loading();
      let data;
      try { data = await apiTestoutBuild(targetId); } catch (e) { return message("Test ochilmadi. Qaytadan urining."); }
      const queue = [];
      (data.units || []).forEach((u) => u.questions.forEach((q) => queue.push(q)));
      if (!queue.length) return message("Bu oraliqда savol yo'q.");
      const answers = [];
      let i = 0;
      function record(answer) {
        answers.push({ word_id: queue[i].word_id, answer: answer || "" });
        i++;
        (i >= queue.length) ? finish() : render();
      }
      async function finish() {
        loading(); setBack(null);
        let r;
        try { r = await submitTestout(answers); } catch (e) { return message("Yuborishda xatolik."); }
        const ok = (r.passed_units || []).length > 0;
        const head = ok
          ? `<div class="text-6xl a-pop">🎓</div>
             <div class="text-xl font-black">${r.passed_units.length} ta unit o'rganildi!</div>
             <p class="text-sm text-muted">Keyingi: <span class="hl">Book ${r.advanced_to.book} · Unit ${r.advanced_to.unit}</span> dan davom etasiz.</p>`
          : `<div class="text-6xl a-pop">📚</div>
             <div class="text-lg font-bold">Hali tayyor emas</div>
             <p class="text-sm text-muted">Birinchi unit 80% dan o'tmadi — hozirgi joyingizdan o'rganib boramiz.</p>`;
        setContent("px-4 py-12 pb-24 text-center space-y-3",
          head +
          `<button id="to-done" class="mt-3 rounded-2xl bg-accent text-accent-ink font-semibold px-7 py-3 active:scale-95 transition">Yopish</button>`);
        document.getElementById("to-done").addEventListener("click", () => setTab("today"));
      }
      const progress = () => `<div class="h-1.5 rounded-full bg-line overflow-hidden mb-4"><div class="h-full bg-accent" style="width:${Math.round((i / queue.length) * 100)}%"></div></div>`;
      const mcq = (q) => q.options.map((o) => `<button class="js-topt w-full rounded-2xl bg-card border border-line p-3.5 text-left text-[15px] active:scale-[.99] transition" data-v="${esc(o)}">${esc(o)}</button>`).join("");
      function render() {
        const q = queue[i];
        setHeader(`Bilaman · ${i + 1}/${queue.length}`, "");
        setContent("px-4 py-5 pb-24 space-y-3", progress() +
          `<div class="text-center mb-4"><div class="text-3xl font-bold tracking-tight">${esc(q.en)}</div><div class="text-[11px] text-muted mt-2">To'g'ri tarjimani tanlang</div></div>` + mcq(q));
        contentEl.querySelectorAll(".js-topt").forEach((el) => el.addEventListener("click", () => {
          if (contentEl.dataset.answered) return;
          contentEl.dataset.answered = "1";
          el.classList.add("ring-2", "ring-accent");
          if (tg && tg.HapticFeedback) tg.HapticFeedback.impactOccurred("light");
          setTimeout(() => { delete contentEl.dataset.answered; record(el.dataset.v); }, 200);
        }));
      }
      render();
    }
```

- [ ] **Step 2: Add the entry point in `showToday`**

In `showToday`, the has-words branch builds its content with `makeupCard + examBtn + words.map(...)`. Add a test-out button after the exam button. Change that concatenation to include a `testoutBtn`, and define it just above `setContent`:

```javascript
      const testoutBtn = `<button id="t-testout" class="w-full rounded-2xl bg-card border border-line font-semibold py-3 text-sm text-muted active:scale-[.99] transition">🎓 Oldingi unitlarni bilaman — test topshirib o'tkazish</button>`;
```

Then update the `setContent(...)` content argument from:

```javascript
        makeupCard + examBtn + words.map(wordCard).join(""));
```

to:

```javascript
        makeupCard + examBtn + testoutBtn + words.map(wordCard).join(""));
```

And after the existing `t-exam`/`t-makeup` listeners, add:

```javascript
      document.getElementById("t-testout").addEventListener("click", () => showTestout ? showTestoutPicker() : null);
```

Also add the same button to the empty-today state: in the empty branch's button grid, append a third button and its handler:

```javascript
               <button id="e-testout" class="col-span-2 rounded-xl bg-card border border-line font-semibold py-2.5 text-sm active:scale-95 transition">🎓 Bilaman — test topshirib o'tkazish</button>
```

```javascript
        document.getElementById("e-testout").addEventListener("click", () => showTestoutPicker());
```

- [ ] **Step 3: Verify the template parses + endpoint reachable**

Run: `python -m uv run python manage.py check`
Expected: `System check identified no issues`.

Rebuild web and curl-verify:

```bash
docker compose up -d --build web
curl -s http://localhost:8001/webapp/ | grep -c "showTestout"
```
Expected: `≥ 2` (definition + call site).

- [ ] **Step 4: Commit**

```bash
git add templates/webapp/index.html
git commit -m "feat(webapp): test-out Mini App view (pick target unit, quiz, advance)"
```

---

### Task 7: Full suite + lint gate

**Files:** none (verification only)

- [ ] **Step 1: Run the whole test suite**

Run: `python -m uv run pytest -q`
Expected: all pass (no regressions in exam/scheduling/onboarding tests).

- [ ] **Step 2: Lint the repo**

Run: `python -m uv run ruff check .`
Expected: no errors.

- [ ] **Step 3: Confirm beat registration is idempotent**

Run: `python -m uv run python manage.py setup_periodic_tasks`
Expected: `periodic tasks registered` (creates/updates `sweep_missed_sessions`).

- [ ] **Step 4: Final commit (if anything changed)**

```bash
git add -A
git commit -m "chore: learner-pacing suite green" --allow-empty
```

---

## Self-Review

**Spec coverage:**
- F1 (start today) → Task 2. ✓
- F2 (abandon stale + notify + resurrect words + MISSED status + daily task) → Task 3. ✓
- F3 (test-out: service, API, UI; contiguous range; ≥80%/unit; advance prefix; KNOWN+learned) → Tasks 4, 5, 6. ✓
- F4 (exam sizing: quiz=all pool, others half) → Task 1. ✓
- "navbatdagi unitlar" — no task (consequence of F1/F3 pointer). ✓

**Placeholder scan:** the only placeholder was the intentionally-broken `_answers_for` stub in Task 4 Step 1, which Step 1's follow-up replaces with a clean version (called out explicitly). No TBD/TODO elsewhere.

**Type consistency:** `abandon_stale_sessions() -> list[(telegram_id, count)]` used identically in the service (Task 3 Step 5) and task (Step 8). `build_testout`/`submit_testout`/`upcoming_units` signatures match across service (Task 4), API (Task 5), and UI calls (Task 6). `_mcq`/`_norm` imported from `exam_app` where they're defined. `advance_position(profile, word)` sets `current_word_order` to the passed word's `order` — Task 4's "advance to end of unit" passes the last (`order`-max) word, matching the 1-indexed invariant.
