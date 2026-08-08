# Broadcast xizmati (B qism) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Admin botga xabar forward qilsa, uni barcha (yoki tanlangan) foydalanuvchilarga forward yoki copy qilib yuboradigan, uzilishdan omon qoladigan va Telegram limitlarini hurmat qiladigan xizmat.

**Architecture:** Yuborish mantiqi (`bot/broadcast_sender.py`) DB'ga tegmaydi — u chunk oladi, natija qaytaradi. Celery task (`apps/adminpanel/tasks.py::run_broadcast`) kursorni surib, hisoblagichlarni yozadi va **o'zini qayta navbatga qo'yadi**: har task ~20 sekund, ya'ni deploy yoki restart ko'pi bilan bitta chunkni yo'qotadi. Auditoriya so'rovi bitta joyda (`services/audience.py`) — tasdiq oldidagi son va chunk bir xil ta'rifdan kelib chiqishi shart.

**Tech Stack:** Django 6, Postgres, Celery + Redis, aiogram 3 (`forward_message` / `copy_message`), pytest.

**Spec:** `docs/superpowers/specs/2026-08-07-admin-panel-broadcast-design.md` (B qism)

## Global Constraints

- **Test buyrug'i:** `DATABASE_URL="sqlite://:memory:" .venv/Scripts/python.exe -m pytest <path> -q`
- **Lint:** `.venv/Scripts/python.exe -m ruff check .` — toza bo'lishi shart, `line-length = 100`.
- **Har task oxirida** to'liq suite yashil: hozir **504** test.
- **Telegram bitta bot uchun ~30 xabar/sekund beradi.** Ko'proq parallellik tezlashtirmaydi — faqat 429 keltiradi. `BROADCAST_RATE` default **25/s**.
- **Yuborish qatlami DB'ga yozmaydi** — chaqiruvchi task yozadi.
- **Bitta Bot sessiyasi butun chunk uchun** (`bot/sender.py` har xabarga yangi sessiya ochadi — 50k da falokat).
- **Faqat forward qilingan xabar** oqimni boshlaydi; adminning oddiy xabarlariga tegilmaydi.
- Foydalanuvchiga ko'rinadigan matn o'zbekcha, kod inglizcha.
- Migratsiyalar qo'shimcha (additive).

**Spec'dan bitta ataylab chekinish:** spec alohida `broadcast` celery queue'sini aytadi. **Qilinmaydi.** Worker `celery -A config worker -l info` bilan faqat standart queue'ni eshitadi (`compose.yaml:47`); alohida queue ikkala compose faylini ham o'zgartirishni talab qiladi va biri esdan chiqsa **broadcast jimgina umuman ishlamaydi**. U hal qiladigan "kunlik tasklarni bloklash" muammosi bu yerda yo'q: har chunk ~20 s va o'zini qayta navbatga qo'yadi, ya'ni bir vaqtda bitta slotni band qiladi.

---

### Task 1: Modellar + auditoriya so'rovi

**Files:**
- Modify: `apps/adminpanel/models.py`
- Create: `apps/adminpanel/services/audience.py`
- Modify: `config/settings/base.py`
- Test: `apps/adminpanel/tests/test_audience.py`

**Interfaces:**
- Produces:
  - `Broadcast` (holatlar: `running|paused|done|cancelled`), `BroadcastFailure`
  - `audience_count(audience: str, book: int | None = None) -> int`
  - `audience_chunk(audience: str, book: int | None, after_id: int, limit: int) -> list[tuple[int, int]]` — `[(account_id, telegram_id)]`, `account_id` bo'yicha o'sish tartibida
  - `settings.BROADCAST_RATE` (25.0), `settings.BROADCAST_CHUNK` (500)

- [ ] **Step 1: Write the failing test**

`apps/adminpanel/tests/test_audience.py`:

```python
import pytest

from apps.accounts.models import TelegramAccount, User
from apps.adminpanel.services.audience import audience_chunk, audience_count
from apps.catalog.models import Book
from apps.learning.models import LearningProfile

pytestmark = pytest.mark.django_db


def _learner(tg_id, *, blocked=False, active=True, onboarded=True, book=None):
    user = User.objects.create(first_name=f"U{tg_id}")
    account = TelegramAccount.objects.create(user=user, telegram_id=tg_id, blocked_bot=blocked)
    LearningProfile.objects.create(
        user=user, onboarded=onboarded, is_active=active, current_book=book
    )
    return account


@pytest.fixture
def book():
    return Book.objects.create(number=1, title="B1", slug="b1")


def test_all_excludes_only_blockers(book):
    _learner(1, book=book)
    _learner(2, blocked=True)
    _learner(3, active=False)      # inactive still counts as "hamma"
    _learner(4, onboarded=False)
    assert audience_count("all") == 3


def test_active_excludes_inactive_and_unonboarded(book):
    _learner(1, book=book)
    _learner(2, active=False)
    _learner(3, onboarded=False)
    _learner(4, blocked=True)
    assert audience_count("active") == 1


def test_book_narrows_to_learners_on_that_book(book):
    other = Book.objects.create(number=2, title="B2", slug="b2")
    _learner(1, book=book)
    _learner(2, book=other)
    _learner(3, book=None)
    assert audience_count("book", 1) == 1
    assert audience_count("book", 2) == 1


def test_chunk_walks_the_cursor_without_repeats(book):
    accounts = [_learner(i, book=book) for i in range(1, 6)]
    first = audience_chunk("all", None, after_id=0, limit=2)
    assert [tg for _id, tg in first] == [1, 2]
    second = audience_chunk("all", None, after_id=first[-1][0], limit=2)
    assert [tg for _id, tg in second] == [3, 4]
    third = audience_chunk("all", None, after_id=second[-1][0], limit=2)
    assert [tg for _id, tg in third] == [5]
    assert audience_chunk("all", None, after_id=accounts[-1].id, limit=2) == []


def test_unknown_audience_is_empty_not_everyone(book):
    """A typo must not turn into 'send to all 50k'."""
    _learner(1, book=book)
    assert audience_count("nonsense") == 0
    assert audience_chunk("nonsense", None, 0, 10) == []
```

- [ ] **Step 2: Run test to verify it fails**

Run: `DATABASE_URL="sqlite://:memory:" .venv/Scripts/python.exe -m pytest apps/adminpanel/tests/test_audience.py -q`
Expected: FAIL — `No module named 'apps.adminpanel.services.audience'`

- [ ] **Step 3: Add the settings**

`config/settings/base.py` — `ROLLUP_HOUR` yonida:

```python
# Broadcast. Telegram caps a bot at ~30 messages/second overall, so more workers
# do not help — they only produce 429s. Chunks are small so a deploy loses one.
BROADCAST_RATE = env.float("BROADCAST_RATE", default=25.0)
BROADCAST_CHUNK = env.int("BROADCAST_CHUNK", default=500)
```

- [ ] **Step 4: Add the models**

`apps/adminpanel/models.py` — faylning oxiriga:

```python
class Broadcast(TimeStampedModel):
    """One send-to-everyone run. Created only after the admin confirms, so there
    are no draft rows; progress lives in cursor_id + the counters, which makes a
    restart resumable."""

    class Mode(models.TextChoices):
        FORWARD = "forward", "Forward"
        COPY = "copy", "Copy"

    class Audience(models.TextChoices):
        ALL = "all", "All"
        ACTIVE = "active", "Active"
        BOOK = "book", "Book"

    class Status(models.TextChoices):
        RUNNING = "running", "Running"
        PAUSED = "paused", "Paused"
        DONE = "done", "Done"
        CANCELLED = "cancelled", "Cancelled"

    from_chat_id = models.BigIntegerField()
    message_id = models.BigIntegerField()
    mode = models.CharField(max_length=8, choices=Mode.choices)
    audience = models.CharField(max_length=8, choices=Audience.choices)
    audience_book = models.PositiveSmallIntegerField(null=True, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.RUNNING)
    cursor_id = models.BigIntegerField(default=0)  # last TelegramAccount.id handled
    total = models.PositiveIntegerField(default=0)
    sent = models.PositiveIntegerField(default=0)
    blocked = models.PositiveIntegerField(default=0)
    failed = models.PositiveIntegerField(default=0)
    created_by_telegram_id = models.BigIntegerField()
    progress_chat_id = models.BigIntegerField(null=True, blank=True)
    progress_message_id = models.BigIntegerField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-created_at",)

    @property
    def handled(self) -> int:
        return self.sent + self.blocked + self.failed

    def __str__(self) -> str:
        return f"Broadcast({self.mode}, {self.audience}, {self.status})"


class BroadcastFailure(models.Model):
    """Only the ones that went wrong — 50k rows per broadcast would be pure cost.
    The cursor is enough to resume; this table is what a retry pass reads."""

    broadcast = models.ForeignKey(Broadcast, on_delete=models.CASCADE, related_name="failures")
    telegram_id = models.BigIntegerField()
    reason = models.CharField(max_length=200)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return f"BroadcastFailure({self.telegram_id})"
```

- [ ] **Step 5: Write the audience resolver**

`apps/adminpanel/services/audience.py`:

```python
"""Who a broadcast goes to. One definition, used by both the confirmation count
and the chunk fetch — if they could drift, the admin would approve one number and
a different set of people would receive it."""

from django.db.models import QuerySet

from apps.accounts.models import TelegramAccount

ALL = "all"
ACTIVE = "active"
BOOK = "book"


def audience_qs(audience: str, book: int | None = None) -> QuerySet[TelegramAccount]:
    """Unknown audience -> empty, never everyone: a typo must not become a send."""
    qs = TelegramAccount.objects.filter(blocked_bot=False)
    if audience == ALL:
        return qs
    if audience in (ACTIVE, BOOK):
        qs = qs.filter(
            user__learning_profile__is_active=True, user__learning_profile__onboarded=True
        )
        if audience == BOOK:
            return qs.filter(user__learning_profile__current_book__number=book)
        return qs
    return TelegramAccount.objects.none()


def audience_count(audience: str, book: int | None = None) -> int:
    return audience_qs(audience, book).count()


def audience_chunk(
    audience: str, book: int | None, after_id: int, limit: int
) -> list[tuple[int, int]]:
    """`[(account_id, telegram_id)]` after the cursor, oldest id first."""
    return list(
        audience_qs(audience, book)
        .filter(id__gt=after_id)
        .order_by("id")
        .values_list("id", "telegram_id")[:limit]
    )
```

- [ ] **Step 6: Make the migration and run the tests**

Run:
```bash
.venv/Scripts/python.exe manage.py makemigrations adminpanel
DATABASE_URL="sqlite://:memory:" .venv/Scripts/python.exe -m pytest apps/adminpanel/tests/test_audience.py -q
```
Expected: `0002_broadcast_broadcastfailure.py` yaratiladi; 5 passed

- [ ] **Step 7: Commit**

```bash
git add apps/adminpanel config/settings/base.py
git commit -m "feat(broadcast): Broadcast/BroadcastFailure models + audience resolver"
```

---

### Task 2: Yuborish qatlami

**Files:**
- Create: `bot/broadcast_sender.py`
- Test: `bot/tests/test_broadcast_sender.py`

**Interfaces:**
- Produces:
  - `ChunkResult` dataclass: `sent: int`, `blocked: list[int]`, `failures: list[tuple[int, str]]`
  - `send_chunk(mode: str, from_chat_id: int, message_id: int, telegram_ids: list[int], rate: float) -> ChunkResult`

**Nega DB yo'q:** bu qatlam faqat yuboradi. Bloklaganlarni belgilash va xato yozuvlarini yaratish — chaqiruvchi taskning ishi. Shu tufayli test uchun DB ham, migratsiya ham kerak emas.

- [ ] **Step 1: Write the failing test**

`bot/tests/test_broadcast_sender.py`:

```python
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter

from bot import broadcast_sender

FAST = 10_000.0  # rate high enough that pacing never sleeps in tests


def _bot(**kwargs):
    bot = AsyncMock()
    bot.session.close = AsyncMock()
    for name, value in kwargs.items():
        setattr(bot, name, value)
    return bot


def test_forward_sends_one_message_per_recipient():
    bot = _bot()
    with patch.object(broadcast_sender, "_make_bot", return_value=bot):
        result = broadcast_sender.send_chunk("forward", 5, 7, [1, 2, 3], FAST)
    assert result.sent == 3 and result.blocked == [] and result.failures == []
    assert bot.forward_message.await_count == 3
    assert bot.copy_message.await_count == 0
    chat_ids = [c.kwargs["chat_id"] for c in bot.forward_message.await_args_list]
    assert chat_ids == [1, 2, 3]


def test_copy_uses_copy_message():
    bot = _bot()
    with patch.object(broadcast_sender, "_make_bot", return_value=bot):
        result = broadcast_sender.send_chunk("copy", 5, 7, [1], FAST)
    assert result.sent == 1
    assert bot.copy_message.await_count == 1 and bot.forward_message.await_count == 0


def test_blocked_users_are_reported_not_failed():
    bot = _bot(forward_message=AsyncMock(side_effect=[
        None,
        TelegramForbiddenError(method=MagicMock(), message="bot was blocked by the user"),
        None,
    ]))
    with patch.object(broadcast_sender, "_make_bot", return_value=bot):
        result = broadcast_sender.send_chunk("forward", 5, 7, [1, 2, 3], FAST)
    assert result.sent == 2 and result.blocked == [2] and result.failures == []


def test_bad_request_becomes_a_failure_and_the_run_continues():
    bot = _bot(forward_message=AsyncMock(side_effect=[
        TelegramBadRequest(method=MagicMock(), message="chat not found"),
        None,
    ]))
    with patch.object(broadcast_sender, "_make_bot", return_value=bot):
        result = broadcast_sender.send_chunk("forward", 5, 7, [1, 2], FAST)
    assert result.sent == 1
    assert result.failures[0][0] == 1 and "chat not found" in result.failures[0][1]


def test_retry_after_waits_and_retries_the_same_user_once():
    bot = _bot(forward_message=AsyncMock(side_effect=[
        TelegramRetryAfter(method=MagicMock(), message="flood", retry_after=7),
        None,
    ]))
    slept = []
    with patch.object(broadcast_sender, "_make_bot", return_value=bot), \
         patch.object(broadcast_sender.asyncio, "sleep", new=AsyncMock(side_effect=slept.append)):
        result = broadcast_sender.send_chunk("forward", 5, 7, [1], FAST)
    assert result.sent == 1
    assert 7 in slept  # honoured Telegram's retry_after


def test_second_retry_after_for_the_same_user_gives_up():
    bot = _bot(forward_message=AsyncMock(side_effect=[
        TelegramRetryAfter(method=MagicMock(), message="flood", retry_after=1),
        TelegramRetryAfter(method=MagicMock(), message="flood", retry_after=1),
    ]))
    with patch.object(broadcast_sender, "_make_bot", return_value=bot), \
         patch.object(broadcast_sender.asyncio, "sleep", new=AsyncMock()):
        result = broadcast_sender.send_chunk("forward", 5, 7, [1], FAST)
    assert result.sent == 0 and result.failures[0][0] == 1


def test_the_bot_session_is_opened_once_and_closed():
    """50k messages must not mean 50k sessions — that is what bot/sender.py does."""
    bot = _bot()
    with patch.object(broadcast_sender, "_make_bot", return_value=bot) as factory:
        broadcast_sender.send_chunk("forward", 5, 7, [1, 2, 3], FAST)
    assert factory.call_count == 1
    bot.session.close.assert_awaited_once()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `DATABASE_URL="sqlite://:memory:" .venv/Scripts/python.exe -m pytest bot/tests/test_broadcast_sender.py -q`
Expected: FAIL — `No module named 'bot.broadcast_sender'`

- [ ] **Step 3: Write the sender**

`bot/broadcast_sender.py`:

```python
"""Sending one chunk of a broadcast.

Deliberately DB-free: it takes ids and returns what happened. The caller records
it. That keeps Telegram's failure modes in one readable place and lets the whole
thing be tested with a mock bot and no database."""

import asyncio
import time
from dataclasses import dataclass, field

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter

from bot.sender import _make_bot

_MIN_RATE = 5.0


@dataclass
class ChunkResult:
    sent: int = 0
    blocked: list[int] = field(default_factory=list)
    failures: list[tuple[int, str]] = field(default_factory=list)


async def _deliver(bot: Bot, mode: str, from_chat_id: int, message_id: int, chat_id: int) -> None:
    send = bot.copy_message if mode == "copy" else bot.forward_message
    await send(chat_id=chat_id, from_chat_id=from_chat_id, message_id=message_id)


async def _run(
    mode: str, from_chat_id: int, message_id: int, telegram_ids: list[int], rate: float
) -> ChunkResult:
    result = ChunkResult()
    bot = _make_bot()
    current_rate = max(rate, _MIN_RATE)
    try:
        for chat_id in telegram_ids:
            started = time.monotonic()
            retried = False
            while True:
                try:
                    await _deliver(bot, mode, from_chat_id, message_id, chat_id)
                    result.sent += 1
                except TelegramRetryAfter as exc:
                    # Telegram is telling us the exact wait. Honour it, slow the
                    # rest of this chunk down, and give the user one more try.
                    await asyncio.sleep(exc.retry_after)
                    current_rate = max(_MIN_RATE, current_rate / 2)
                    if not retried:
                        retried = True
                        continue
                    result.failures.append((chat_id, "flood: retry_after"))
                except TelegramForbiddenError:
                    result.blocked.append(chat_id)
                except TelegramBadRequest as exc:
                    result.failures.append((chat_id, str(exc)[:200]))
                except Exception as exc:  # noqa: BLE001 — one bad chat must not end the run
                    result.failures.append((chat_id, str(exc)[:200]))
                break
            # Pace to stay under Telegram's ~30 msg/s ceiling for the whole bot.
            spare = 1 / current_rate - (time.monotonic() - started)
            if spare > 0:
                await asyncio.sleep(spare)
    finally:
        await bot.session.close()
    return result


def send_chunk(
    mode: str, from_chat_id: int, message_id: int, telegram_ids: list[int], rate: float
) -> ChunkResult:
    """One Bot session for the whole chunk (bot/sender.py opens one per message,
    which is fine for a single send and ruinous for 50 000)."""
    return asyncio.run(_run(mode, from_chat_id, message_id, telegram_ids, rate))
```

- [ ] **Step 4: Run the tests**

Run: `DATABASE_URL="sqlite://:memory:" .venv/Scripts/python.exe -m pytest bot/tests/test_broadcast_sender.py -q`
Expected: PASS (7 passed)

- [ ] **Step 5: Commit**

```bash
git add bot/broadcast_sender.py bot/tests/test_broadcast_sender.py
git commit -m "feat(broadcast): chunk sender with one session, pacing and 429 backoff"
```

---

### Task 3: Chunk task

**Files:**
- Create: `apps/adminpanel/services/broadcast.py`
- Modify: `apps/adminpanel/tasks.py`
- Modify: `bot/sender.py` (progress xabarini tahrirlash)
- Test: `apps/adminpanel/tests/test_broadcast_task.py`

**Interfaces:**
- Consumes: `audience_chunk`, `send_chunk`, `Broadcast`, `BroadcastFailure`
- Produces:
  - `broadcast.start(*, admin_telegram_id, from_chat_id, message_id, mode, audience, book, progress_chat_id=None, progress_message_id=None) -> Broadcast`
  - `broadcast.progress_text(b: Broadcast) -> str`
  - `broadcast.set_status(broadcast_id: int, status: str) -> Broadcast | None`
  - `apps.adminpanel.tasks.run_broadcast(broadcast_id: int)` (celery)
  - `bot.sender.edit_text(chat_id: int, message_id: int, text: str, markup=None) -> None`

- [ ] **Step 1: Write the failing test**

`apps/adminpanel/tests/test_broadcast_task.py`:

```python
from unittest.mock import patch

import pytest

from apps.accounts.models import TelegramAccount, User
from apps.adminpanel.models import Broadcast, BroadcastFailure
from apps.adminpanel.services import broadcast as bc
from apps.adminpanel.tasks import run_broadcast
from apps.learning.models import LearningProfile
from bot.broadcast_sender import ChunkResult

pytestmark = pytest.mark.django_db


def _learner(tg_id):
    user = User.objects.create(first_name=f"U{tg_id}")
    LearningProfile.objects.create(user=user, onboarded=True)
    return TelegramAccount.objects.create(user=user, telegram_id=tg_id)


def _broadcast(**kwargs):
    return bc.start(
        admin_telegram_id=111, from_chat_id=111, message_id=9,
        mode="forward", audience="all", book=None, **kwargs
    )


@pytest.fixture(autouse=True)
def _no_telegram():
    """push_progress() is the only thing that talks to Telegram from here."""
    with patch.object(bc, "edit_text"):
        yield


def test_start_records_the_audience_size():
    _learner(1), _learner(2)
    b = _broadcast()
    assert b.status == Broadcast.Status.RUNNING and b.total == 2


def test_run_sends_a_chunk_advances_the_cursor_and_requeues(settings):
    settings.BROADCAST_CHUNK = 2
    accounts = [_learner(i) for i in range(1, 5)]
    b = _broadcast()
    with patch("apps.adminpanel.tasks.send_chunk", return_value=ChunkResult(sent=2)) as send, \
         patch("apps.adminpanel.tasks.run_broadcast.apply_async") as again:
        run_broadcast(b.id)
    assert send.call_args.args[3] == [1, 2]  # first two telegram ids
    b.refresh_from_db()
    assert b.sent == 2 and b.cursor_id == accounts[1].id
    again.assert_called_once()  # the chain continues itself


def test_run_marks_blockers_and_records_failures(settings):
    settings.BROADCAST_CHUNK = 10
    _learner(1), _learner(2), _learner(3)
    b = _broadcast()
    result = ChunkResult(sent=1, blocked=[2], failures=[(3, "chat not found")])
    with patch("apps.adminpanel.tasks.send_chunk", return_value=result), \
         patch("apps.adminpanel.tasks.run_broadcast.apply_async"):
        run_broadcast(b.id)
    b.refresh_from_db()
    assert (b.sent, b.blocked, b.failed) == (1, 1, 1)
    assert TelegramAccount.objects.get(telegram_id=2).blocked_bot is True
    assert BroadcastFailure.objects.get().telegram_id == 3


def test_run_finishes_when_the_audience_is_exhausted():
    _learner(1)
    b = _broadcast()
    with patch("apps.adminpanel.tasks.send_chunk", return_value=ChunkResult(sent=1)), \
         patch("apps.adminpanel.tasks.run_broadcast.apply_async"):
        run_broadcast(b.id)   # sends the only recipient
        run_broadcast(b.id)   # nothing left
    b.refresh_from_db()
    assert b.status == Broadcast.Status.DONE and b.finished_at is not None


def test_paused_and_cancelled_runs_send_nothing():
    _learner(1)
    for status in (Broadcast.Status.PAUSED, Broadcast.Status.CANCELLED):
        b = _broadcast()
        Broadcast.objects.filter(id=b.id).update(status=status)
        with patch("apps.adminpanel.tasks.send_chunk") as send:
            run_broadcast(b.id)
        send.assert_not_called()


def test_progress_text_shows_counters_and_a_share():
    _learner(1)
    b = _broadcast()
    Broadcast.objects.filter(id=b.id).update(total=100, sent=40, blocked=5, failed=5)
    b.refresh_from_db()
    text = bc.progress_text(b)
    assert "50" in text and "100" in text  # 50 handled of 100
```

- [ ] **Step 2: Run test to verify it fails**

Run: `DATABASE_URL="sqlite://:memory:" .venv/Scripts/python.exe -m pytest apps/adminpanel/tests/test_broadcast_task.py -q`
Expected: FAIL — `No module named 'apps.adminpanel.services.broadcast'`

- [ ] **Step 3: Add the message editor to the sender**

`bot/sender.py` — `send_exam_prompt` dan keyin:

```python
def edit_text(chat_id: int, message_id: int, text: str, markup=None) -> None:
    """Update a progress message in place. Best-effort: the admin may have deleted
    it, and Telegram rejects an edit that changes nothing."""

    async def _run() -> None:
        bot = _make_bot()
        try:
            await bot.edit_message_text(
                text=text, chat_id=chat_id, message_id=message_id, reply_markup=markup
            )
        except Exception:  # noqa: BLE001 — progress must never break a broadcast
            pass
        finally:
            await bot.session.close()

    asyncio.run(_run())
```

- [ ] **Step 4: Write the orchestration service**

`apps/adminpanel/services/broadcast.py`:

```python
"""Creating and describing a broadcast. The sending loop is in tasks.py."""

from django.conf import settings
from django.utils import timezone

from apps.adminpanel.models import Broadcast
from apps.adminpanel.services.audience import audience_count
from bot.sender import edit_text

_LABELS = {"all": "hamma", "active": "faollar", "book": "kitob bo'yicha"}


def start(
    *,
    admin_telegram_id: int,
    from_chat_id: int,
    message_id: int,
    mode: str,
    audience: str,
    book: int | None,
    progress_chat_id: int | None = None,
    progress_message_id: int | None = None,
) -> Broadcast:
    return Broadcast.objects.create(
        from_chat_id=from_chat_id,
        message_id=message_id,
        mode=mode,
        audience=audience,
        audience_book=book,
        total=audience_count(audience, book),
        created_by_telegram_id=admin_telegram_id,
        progress_chat_id=progress_chat_id,
        progress_message_id=progress_message_id,
    )


def eta_for(remaining: int) -> int:
    """Minutes left at the configured rate. Shared with the bot's confirmation
    prompt so the estimate an admin approves matches the one they then watch."""
    return round(max(0, remaining) / max(settings.BROADCAST_RATE, 1) / 60)


def eta_minutes(b: Broadcast) -> int:
    return eta_for(b.total - b.handled)


def progress_text(b: Broadcast) -> str:
    head = {
        Broadcast.Status.RUNNING: "📣 <b>Yuborilmoqda</b>",
        Broadcast.Status.PAUSED: "⏸ <b>To'xtatildi</b>",
        Broadcast.Status.DONE: "✅ <b>Yakunlandi</b>",
        Broadcast.Status.CANCELLED: "❌ <b>Bekor qilindi</b>",
    }[b.status]
    lines = [
        f"{head} · {_LABELS.get(b.audience, b.audience)}",
        f"{b.handled} / {b.total}",
        f"✅ {b.sent} · 🚫 {b.blocked} · ⚠️ {b.failed}",
    ]
    if b.status == Broadcast.Status.RUNNING:
        lines.append(f"~{eta_minutes(b)} daqiqa qoldi")
    return "\n".join(lines)


def set_status(broadcast_id: int, status: str) -> Broadcast | None:
    b = Broadcast.objects.filter(id=broadcast_id).first()
    if b is None:
        return None
    b.status = status
    if status in (Broadcast.Status.DONE, Broadcast.Status.CANCELLED):
        b.finished_at = timezone.now()
    b.save(update_fields=["status", "finished_at", "updated_at"])
    push_progress(b)
    return b


def push_progress(b: Broadcast) -> None:
    if b.progress_chat_id and b.progress_message_id:
        edit_text(b.progress_chat_id, b.progress_message_id, progress_text(b))
```

- [ ] **Step 5: Write the task**

`apps/adminpanel/tasks.py` — mavjud `rollup_daily_stats` dan keyin qo'shing (fayl boshiga importlar):

```python
from django.conf import settings
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from apps.accounts.models import TelegramAccount
from apps.adminpanel.models import Broadcast, BroadcastFailure
from apps.adminpanel.services import broadcast as bc
from apps.adminpanel.services.audience import audience_chunk
from bot.broadcast_sender import send_chunk


@shared_task
def run_broadcast(broadcast_id: int) -> None:
    """One chunk per task, then re-queue itself. Each run is ~20 s, so a deploy or
    a worker restart loses at most one chunk and the cursor picks it back up."""
    b = Broadcast.objects.filter(id=broadcast_id).first()
    if b is None or b.status != Broadcast.Status.RUNNING:
        return  # paused, cancelled or gone — stop the chain

    rows = audience_chunk(b.audience, b.audience_book, b.cursor_id, settings.BROADCAST_CHUNK)
    if not rows:
        b.status = Broadcast.Status.DONE
        b.finished_at = timezone.now()
        b.save(update_fields=["status", "finished_at", "updated_at"])
        bc.push_progress(b)
        return

    result = send_chunk(
        b.mode, b.from_chat_id, b.message_id, [tg for _id, tg in rows], settings.BROADCAST_RATE
    )

    with transaction.atomic():
        if result.blocked:
            TelegramAccount.objects.filter(telegram_id__in=result.blocked).update(blocked_bot=True)
        if result.failures:
            BroadcastFailure.objects.bulk_create([
                BroadcastFailure(broadcast=b, telegram_id=tg, reason=reason)
                for tg, reason in result.failures
            ])
        Broadcast.objects.filter(id=b.id).update(
            cursor_id=rows[-1][0],
            sent=F("sent") + result.sent,
            blocked=F("blocked") + len(result.blocked),
            failed=F("failed") + len(result.failures),
        )
    b.refresh_from_db()
    bc.push_progress(b)
    run_broadcast.apply_async((broadcast_id,))
```

- [ ] **Step 6: Run the tests**

Run: `DATABASE_URL="sqlite://:memory:" .venv/Scripts/python.exe -m pytest apps/adminpanel/tests/test_broadcast_task.py -q`
Expected: PASS (6 passed)

- [ ] **Step 7: Commit**

```bash
git add apps/adminpanel bot/sender.py
git commit -m "feat(broadcast): resumable chunk task with progress reporting"
```

---

### Task 4: Xatolarni qayta urinish

**Files:**
- Modify: `apps/adminpanel/tasks.py`
- Test: `apps/adminpanel/tests/test_broadcast_task.py` (qo'shimcha)

**Interfaces:**
- Produces: `apps.adminpanel.tasks.retry_failed_broadcast(broadcast_id: int)` (celery)

- [ ] **Step 1: Write the failing test**

`apps/adminpanel/tests/test_broadcast_task.py` oxiriga:

```python
def test_retry_resends_only_the_failures_and_clears_the_fixed_ones():
    _learner(1), _learner(2)
    b = _broadcast()
    BroadcastFailure.objects.create(broadcast=b, telegram_id=1, reason="network")
    BroadcastFailure.objects.create(broadcast=b, telegram_id=2, reason="network")
    from apps.adminpanel.tasks import retry_failed_broadcast

    result = ChunkResult(sent=1, failures=[(2, "still broken")])
    with patch("apps.adminpanel.tasks.send_chunk", return_value=result) as send:
        retry_failed_broadcast(b.id)
    assert send.call_args.args[3] == [1, 2]
    b.refresh_from_db()
    assert b.sent == 1 and b.failed == 1
    assert [f.telegram_id for f in b.failures.all()] == [2]  # 1 succeeded, row gone


def test_retry_on_a_broadcast_with_no_failures_does_nothing():
    _learner(1)
    b = _broadcast()
    from apps.adminpanel.tasks import retry_failed_broadcast

    with patch("apps.adminpanel.tasks.send_chunk") as send:
        retry_failed_broadcast(b.id)
    send.assert_not_called()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `DATABASE_URL="sqlite://:memory:" .venv/Scripts/python.exe -m pytest apps/adminpanel/tests/test_broadcast_task.py -q`
Expected: FAIL — `cannot import name 'retry_failed_broadcast'`

- [ ] **Step 3: Implement**

`apps/adminpanel/tasks.py` — `run_broadcast` dan keyin:

```python
@shared_task
def retry_failed_broadcast(broadcast_id: int) -> None:
    """Second pass over the failures. Most of them are transient (network, a
    momentary 429), so the ones that now succeed simply lose their row."""
    b = Broadcast.objects.filter(id=broadcast_id).first()
    if b is None:
        return
    targets = list(b.failures.values_list("telegram_id", flat=True))
    if not targets:
        return

    b.failures.all().delete()
    Broadcast.objects.filter(id=b.id).update(failed=0)
    result = send_chunk(
        b.mode, b.from_chat_id, b.message_id, targets, settings.BROADCAST_RATE
    )
    with transaction.atomic():
        if result.blocked:
            TelegramAccount.objects.filter(telegram_id__in=result.blocked).update(blocked_bot=True)
        if result.failures:
            BroadcastFailure.objects.bulk_create([
                BroadcastFailure(broadcast=b, telegram_id=tg, reason=reason)
                for tg, reason in result.failures
            ])
        Broadcast.objects.filter(id=b.id).update(
            sent=F("sent") + result.sent,
            blocked=F("blocked") + len(result.blocked),
            failed=len(result.failures),
        )
    b.refresh_from_db()
    bc.push_progress(b)
```

- [ ] **Step 4: Run the tests**

Run: `DATABASE_URL="sqlite://:memory:" .venv/Scripts/python.exe -m pytest apps/adminpanel/tests/test_broadcast_task.py -q`
Expected: PASS (8 passed)

- [ ] **Step 5: Commit**

```bash
git add apps/adminpanel
git commit -m "feat(broadcast): retry pass over recorded failures"
```

---

### Task 5: Bot oqimi

**Files:**
- Create: `bot/states/broadcast.py`
- Create: `bot/handlers/admin_broadcast.py`
- Modify: `bot/factory.py`, `bot/strings.py`
- Test: `bot/tests/test_handlers_broadcast.py`

**Interfaces:**
- Consumes: `bot.handlers.admin.IsAdmin`, `audience_count`, `broadcast.start`, `run_broadcast`
- Produces: forward → rejim → auditoriya → tasdiq → ishga tushirish; `bc:*` callbacklar

**Muhim detal:** forward/copy manbasi sifatida **adminning o'z chatidagi xabar** ishlatiladi (`from_chat_id = message.chat.id`, `message_id = message.message_id`). Telegram forwardni forward qilganda asl manba ko'rsatiladi, ya'ni `forward` rejimi kutilganidek ishlaydi va bizga asl kanal id'si kerak emas.

- [ ] **Step 1: Write the failing test**

`bot/tests/test_handlers_broadcast.py`:

```python
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from bot.handlers import admin_broadcast as ab

pytestmark = pytest.mark.asyncio


def _message(chat_id=111, message_id=9):
    message = AsyncMock()
    message.chat.id = chat_id
    message.message_id = message_id
    message.from_user.id = chat_id
    return message


async def test_forwarded_message_offers_mode_choice():
    state, message = AsyncMock(), _message()
    await ab.on_forward(message, state)
    data = state.update_data.await_args.kwargs
    # the source is the copy in the admin's own chat, not the original channel
    assert data["from_chat_id"] == 111 and data["message_id"] == 9
    markup = message.answer.await_args.kwargs["reply_markup"]
    buttons = [b.callback_data for row in markup.inline_keyboard for b in row]
    assert "bc:mode:forward" in buttons and "bc:mode:copy" in buttons


async def test_mode_choice_moves_on_to_audience():
    callback = AsyncMock()
    callback.data = "bc:mode:copy"
    state = AsyncMock()
    await ab.on_mode(callback, state)
    assert state.update_data.await_args.kwargs == {"mode": "copy"}
    assert "Kimga" in callback.message.edit_text.await_args.args[0]


@patch("bot.handlers.admin_broadcast.audience_count", return_value=1234)
async def test_audience_choice_asks_for_confirmation(mock_count):
    callback = AsyncMock()
    callback.data = "bc:aud:active"
    state = AsyncMock()
    state.get_data.return_value = {"mode": "copy", "from_chat_id": 111, "message_id": 9}
    await ab.on_audience(callback, state)
    assert "1234" in callback.message.edit_text.await_args.args[0]


@patch("bot.handlers.admin_broadcast.run_broadcast")
@patch("bot.handlers.admin_broadcast.start_broadcast")
async def test_confirm_starts_the_broadcast(mock_start, mock_task):
    # progress_text() reads the counters, so the stub needs them all
    mock_start.return_value = MagicMock(
        id=7, total=1234, status="running", handled=0, sent=0, blocked=0, failed=0
    )
    callback = AsyncMock()
    callback.data = "bc:go"
    callback.from_user.id = 111
    state = AsyncMock()
    state.get_data.return_value = {
        "mode": "copy", "audience": "active", "book": None,
        "from_chat_id": 111, "message_id": 9,
    }
    await ab.on_confirm(callback, state)
    assert mock_start.call_args.kwargs["mode"] == "copy"
    mock_task.delay.assert_called_once_with(7)
    state.clear.assert_awaited_once()


@patch("bot.handlers.admin_broadcast.set_status")
async def test_pause_button_sets_paused(mock_set):
    mock_set.return_value = MagicMock(id=7, status="paused")
    callback = AsyncMock()
    callback.data = "bc:pause:7"
    await ab.on_pause(callback)
    assert mock_set.call_args.args == (7, "paused")


@patch("bot.handlers.admin_broadcast.run_broadcast")
@patch("bot.handlers.admin_broadcast.set_status")
async def test_resume_button_restarts_the_chain(mock_set, mock_task):
    mock_set.return_value = MagicMock(id=7, status="running")
    callback = AsyncMock()
    callback.data = "bc:resume:7"
    await ab.on_resume(callback)
    assert mock_set.call_args.args == (7, "running")
    mock_task.delay.assert_called_once_with(7)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `DATABASE_URL="sqlite://:memory:" .venv/Scripts/python.exe -m pytest bot/tests/test_handlers_broadcast.py -q`
Expected: FAIL — `No module named 'bot.handlers.admin_broadcast'`

- [ ] **Step 3: Add the states and strings**

`bot/states/broadcast.py`:

```python
from aiogram.fsm.state import State, StatesGroup


class BroadcastStates(StatesGroup):
    mode = State()      # forward or copy
    audience = State()  # all / active / book
    confirm = State()   # last chance before 50k messages go out
```

`bot/strings.py` oxiriga:

```python
BC_ASK_MODE = (
    "📣 <b>Broadcast</b>\n\nBu xabarni qanday yuboraman?\n\n"
    "📤 <b>Forward</b> — manbasi ko'rinadi\n📋 <b>Copy</b> — manbasiz, toza xabar"
)
BC_ASK_AUDIENCE = "👥 Kimga yuboraman?"
BC_ASK_BOOK = "📚 Kitob raqamini yozing (masalan <code>1</code>):"
BC_CONFIRM = (
    "❗️ <b>{count}</b> ta foydalanuvchiga yuborilsinmi?\n"
    "Rejim: {mode} · Kimga: {audience}\n\n"
    "Taxminiy vaqt: ~{eta} daqiqa. Boshlangach to'xtatish mumkin."
)
BC_CANCELLED = "❌ Bekor qilindi."
BC_EMPTY = "Bu shartga mos foydalanuvchi topilmadi."
BC_STARTED = "🚀 Boshlandi. Progress shu xabarda yangilanib turadi."
```

- [ ] **Step 4: Write the handler**

`bot/handlers/admin_broadcast.py`:

```python
"""Broadcast flow. Only a FORWARDED message starts it — an admin's ordinary
messages to the bot must stay ordinary messages."""

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from asgiref.sync import sync_to_async

from apps.adminpanel.services.audience import audience_count
from apps.adminpanel.services.broadcast import eta_for, progress_text, set_status
from apps.adminpanel.services.broadcast import start as start_broadcast
from apps.adminpanel.tasks import run_broadcast
from bot import strings
from bot.handlers.admin import IsAdmin
from bot.states.broadcast import BroadcastStates

router = Router()
router.message.filter(IsAdmin(), F.chat.type == "private")
router.callback_query.filter(IsAdmin())

_MODE_LABEL = {"forward": "Forward", "copy": "Copy"}
_AUD_LABEL = {"all": "hamma", "active": "faollar", "book": "kitob bo'yicha"}


def _kb(rows: list[list[tuple[str, str]]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=text, callback_data=data) for text, data in row]
        for row in rows
    ])


def progress_kb(broadcast_id: int, status: str) -> InlineKeyboardMarkup:
    if status == "running":
        return _kb([[("⏸ To'xtatish", f"bc:pause:{broadcast_id}")]])
    if status == "paused":
        return _kb([[("▶️ Davom ettirish", f"bc:resume:{broadcast_id}")]])
    return _kb([])


@router.message(F.forward_origin)
async def on_forward(message: Message, state: FSMContext) -> None:
    # The source is the copy sitting in the admin's own chat: forwarding a forward
    # keeps the original attribution, so we never need the origin chat's id.
    await state.set_state(BroadcastStates.mode)
    await state.update_data(from_chat_id=message.chat.id, message_id=message.message_id)
    await message.answer(strings.BC_ASK_MODE, reply_markup=_kb([
        [("📤 Forward", "bc:mode:forward"), ("📋 Copy", "bc:mode:copy")],
        [("❌ Bekor", "bc:cancel")],
    ]))


@router.callback_query(F.data.startswith("bc:mode:"))
async def on_mode(callback: CallbackQuery, state: FSMContext) -> None:
    await state.update_data(mode=callback.data.split(":")[2])
    await state.set_state(BroadcastStates.audience)
    await callback.message.edit_text(strings.BC_ASK_AUDIENCE, reply_markup=_kb([
        [("👥 Hamma", "bc:aud:all"), ("✅ Faollar", "bc:aud:active")],
        [("📚 Kitob bo'yicha", "bc:aud:book")],
        [("❌ Bekor", "bc:cancel")],
    ]))
    await callback.answer()


@router.callback_query(F.data.startswith("bc:aud:"))
async def on_audience(callback: CallbackQuery, state: FSMContext) -> None:
    audience = callback.data.split(":")[2]
    if audience == "book":
        await state.update_data(audience="book")
        await callback.message.edit_text(strings.BC_ASK_BOOK)
        await callback.answer()
        return
    await _confirm(callback.message.edit_text, state, audience, None, _AUD_LABEL[audience])
    await callback.answer()


@router.message(BroadcastStates.audience, F.text.regexp(r"^\d+$"))
async def on_book_number(message: Message, state: FSMContext) -> None:
    book = int(message.text)
    await _confirm(message.answer, state, "book", book, f"Kitob {book}")


async def _confirm(render, state: FSMContext, audience: str, book: int | None, label: str) -> None:
    """`render` is whichever coroutine puts text on screen — edit_text from a
    callback, answer from a message. One place counts the audience and the ETA, so
    the number the admin approves is the number the chunk loop will walk."""
    count = await sync_to_async(audience_count)(audience, book)
    if not count:
        await render(strings.BC_EMPTY)
        await state.clear()
        return
    data = await state.get_data()
    await state.update_data(audience=audience, book=book)
    await state.set_state(BroadcastStates.confirm)
    await render(
        strings.BC_CONFIRM.format(
            count=count, mode=_MODE_LABEL.get(data.get("mode"), "?"),
            audience=label, eta=eta_for(count),
        ),
        reply_markup=_kb([[("✅ Ha, yubor", "bc:go"), ("❌ Bekor", "bc:cancel")]]),
    )


@router.callback_query(F.data == "bc:go")
async def on_confirm(callback: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    broadcast = await sync_to_async(start_broadcast)(
        admin_telegram_id=callback.from_user.id,
        from_chat_id=data["from_chat_id"],
        message_id=data["message_id"],
        mode=data["mode"],
        audience=data["audience"],
        book=data.get("book"),
        progress_chat_id=callback.message.chat.id,
        progress_message_id=callback.message.message_id,
    )
    await state.clear()
    text = await sync_to_async(progress_text)(broadcast)
    await callback.message.edit_text(text, reply_markup=progress_kb(broadcast.id, "running"))
    run_broadcast.delay(broadcast.id)
    await callback.answer(strings.BC_STARTED)


@router.callback_query(F.data == "bc:cancel")
async def on_cancel(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await callback.message.edit_text(strings.BC_CANCELLED)
    await callback.answer()


@router.callback_query(F.data.startswith("bc:pause:"))
async def on_pause(callback: CallbackQuery) -> None:
    broadcast = await sync_to_async(set_status)(int(callback.data.split(":")[2]), "paused")
    if broadcast is not None:
        await callback.message.edit_reply_markup(
            reply_markup=progress_kb(broadcast.id, "paused")
        )
    await callback.answer()


@router.callback_query(F.data.startswith("bc:resume:"))
async def on_resume(callback: CallbackQuery) -> None:
    broadcast = await sync_to_async(set_status)(int(callback.data.split(":")[2]), "running")
    if broadcast is not None:
        await callback.message.edit_reply_markup(
            reply_markup=progress_kb(broadcast.id, "running")
        )
        run_broadcast.delay(broadcast.id)
    await callback.answer()
```

- [ ] **Step 5: Register the router**

`bot/factory.py` — importga `admin_broadcast` qo'shing va `admin.router` dan keyin:

```python
    dp.include_router(admin_broadcast.router)
```

- [ ] **Step 6: Run the tests**

Run: `DATABASE_URL="sqlite://:memory:" .venv/Scripts/python.exe -m pytest bot/tests/test_handlers_broadcast.py -q`
Expected: PASS (6 passed)

- [ ] **Step 7: Full suite + lint**

Run:
```bash
DATABASE_URL="sqlite://:memory:" .venv/Scripts/python.exe -m pytest -q
.venv/Scripts/python.exe -m ruff check .
```
Expected: hammasi PASS, lint toza

- [ ] **Step 8: Commit**

```bash
git add bot apps
git commit -m "feat(broadcast): bot flow — forward, pick mode and audience, confirm, run"
```

---

### Task 6: Panelda kuzatish

**Files:**
- Modify: `apps/adminpanel/services/stats.py`, `apps/adminpanel/views.py`, `config/urls.py`
- Modify: `templates/admin/panel.html`
- Modify: `Readme.md`
- Test: `apps/adminpanel/tests/test_broadcasts_api.py`

**Interfaces:**
- Produces:
  - `stats.broadcast_list(limit: int = 20) -> list[dict]`
  - `GET /panel/api/broadcasts/`, `POST /panel/api/broadcasts/<int:broadcast_id>/` `{action: pause|resume|cancel|retry}`

- [ ] **Step 1: Write the failing test**

`apps/adminpanel/tests/test_broadcasts_api.py`:

```python
import json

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
    from unittest.mock import patch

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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `DATABASE_URL="sqlite://:memory:" .venv/Scripts/python.exe -m pytest apps/adminpanel/tests/test_broadcasts_api.py -q`
Expected: FAIL — 404

- [ ] **Step 3: Add the list to stats**

`apps/adminpanel/services/stats.py` oxiriga:

```python
def broadcast_list(limit: int = 20) -> list[dict]:
    from apps.adminpanel.models import Broadcast

    return [
        {
            "id": b.id,
            "mode": b.mode,
            "audience": b.audience if b.audience != "book" else f"book {b.audience_book}",
            "status": b.status,
            "total": b.total,
            "sent": b.sent,
            "blocked": b.blocked,
            "failed": b.failed,
            "at": timezone.localtime(b.created_at).strftime("%d.%m %H:%M"),
        }
        for b in Broadcast.objects.all()[:limit]
    ]
```

- [ ] **Step 4: Add the views + routes**

`apps/adminpanel/views.py` — importlarga:

```python
from apps.adminpanel.models import Broadcast
from apps.adminpanel.services import broadcast as bc
from apps.adminpanel.tasks import retry_failed_broadcast, run_broadcast
```

va view'lar:

```python
@csrf_exempt
@admin_required
def api_broadcasts(request, account):
    return JsonResponse({"results": stats.broadcast_list()})


@csrf_exempt
@admin_required
def api_broadcast_action(request, account, broadcast_id: int):
    """pause/resume/cancel/retry. Starting a new one is bot-only — the source
    message has to exist in Telegram."""
    try:
        payload = json.loads(request.body or b"{}")
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({"error": "bad json"}, status=400)
    action = payload.get("action")
    if action not in ("pause", "resume", "cancel", "retry"):
        return JsonResponse({"error": "unknown action"}, status=400)
    if not Broadcast.objects.filter(id=broadcast_id).exists():
        return JsonResponse({"error": "not found"}, status=404)
    if action == "retry":
        retry_failed_broadcast.delay(broadcast_id)
        return JsonResponse({"ok": True})
    status = {"pause": "paused", "resume": "running", "cancel": "cancelled"}[action]
    bc.set_status(broadcast_id, status)
    if action == "resume":
        run_broadcast.delay(broadcast_id)
    return JsonResponse({"ok": True})
```

`config/urls.py`:

```python
    path("panel/api/broadcasts/", adminpanel_views.api_broadcasts, name="panel_broadcasts"),
    path("panel/api/broadcasts/<int:broadcast_id>/", adminpanel_views.api_broadcast_action,
         name="panel_broadcast_action"),
```

- [ ] **Step 5: Add the panel tab**

`templates/admin/panel.html` — tab tugmalari qatoriga (`words` dan keyin):

```html
    <button data-tab="bc" class="js-tab shrink-0 rounded-xl px-3 py-1.5 text-[13px] font-semibold border border-line">📣 Broadcast</button>
```

`TABS` dan oldin funksiya:

```javascript
    const BC_STATUS = { running: "⏳ ketmoqda", paused: "⏸ to'xtatilgan",
                        done: "✅ tugadi", cancelled: "❌ bekor" };

    async function showBroadcasts() {
      loading();
      const d = await api("broadcasts/");
      setContent(`
        <p class="text-[12px] text-muted mb-2">Yangi broadcast botda boshlanadi: xabarni
          botga <b>forward</b> qiling.</p>
        <div class="space-y-2">${d.results.map((b) => `
          <div class="rounded-xl bg-card border border-line p-3">
            <div class="flex justify-between gap-2 text-sm">
              <span>${b.mode === "copy" ? "📋 Copy" : "📤 Forward"} · ${esc(b.audience)}</span>
              <span class="text-muted text-[12px]">${esc(BC_STATUS[b.status] || b.status)}</span>
            </div>
            <div class="fig text-[11px] text-muted">${esc(b.at)} · ${b.sent + b.blocked + b.failed} / ${b.total}
              · ✅ ${b.sent} · 🚫 ${b.blocked} · ⚠️ ${b.failed}</div>
            <div class="flex gap-2 mt-2">
              ${b.status === "running" ? `<button data-id="${b.id}" data-act="pause" class="js-bc flex-1 rounded-lg bg-card border border-line py-1.5 text-[12px]">⏸ To'xtatish</button>` : ""}
              ${b.status === "paused" ? `<button data-id="${b.id}" data-act="resume" class="js-bc flex-1 rounded-lg bg-card border border-line py-1.5 text-[12px]">▶️ Davom</button>` : ""}
              ${b.status === "paused" ? `<button data-id="${b.id}" data-act="cancel" class="js-bc flex-1 rounded-lg bg-rose-500/10 border border-rose-500/40 text-rose-400 py-1.5 text-[12px]">❌ Bekor</button>` : ""}
              ${b.failed ? `<button data-id="${b.id}" data-act="retry" class="js-bc flex-1 rounded-lg bg-card border border-line py-1.5 text-[12px]">🔁 Xatolarni qayta</button>` : ""}
            </div>
          </div>`).join("") || `<p class="text-sm text-muted text-center py-10">Hali broadcast bo'lmagan.</p>`}</div>`);
      contentEl.querySelectorAll(".js-bc").forEach((el) => el.addEventListener("click", async () => {
        await api(`broadcasts/${el.dataset.id}/`, {
          method: "POST", body: JSON.stringify({ action: el.dataset.act }),
        });
        showBroadcasts();
      }));
    }
```

va `TABS` ni yangilang:

```javascript
    const TABS = { dash: showDash, users: showUsers, groups: showGroups,
                   words: showWords, bc: showBroadcasts };
```

- [ ] **Step 6: Document it**

`Readme.md` — "Admin panel" bo'limi oxiriga:

```markdown
**Broadcast:** forward a message to the bot as an admin, pick Forward or Copy,
pick the audience, confirm the count. It runs in the background at
`BROADCAST_RATE` (25/s — Telegram caps a bot at ~30), survives deploys by
resuming from a cursor, and can be paused from the progress message or the
panel's Broadcast tab. Failed recipients are recorded and retryable.
```

- [ ] **Step 7: Run everything**

Run:
```bash
DATABASE_URL="sqlite://:memory:" .venv/Scripts/python.exe -m pytest -q
.venv/Scripts/python.exe -m ruff check .
python -c "import re,pathlib;p=pathlib.Path('templates/admin/panel.html');open('/tmp/panel.js','w',encoding='utf-8').write('\n'.join(re.findall(r'<script>(.*?)</script>',p.read_text(encoding='utf-8'),re.S)))"
node --check /tmp/panel.js
```
Expected: hammasi PASS, lint toza, JS xatosiz

- [ ] **Step 8: Commit**

```bash
git add apps templates config Readme.md
git commit -m "feat(broadcast): panel tab with live progress, pause/resume/retry"
```

---

## Deploy eslatmasi

Yangi env (ixtiyoriy, standartlari bor): `BROADCAST_RATE=25`, `BROADCAST_CHUNK=500`.
Migratsiya konteyner ishga tushganda avtomatik ketadi (`scripts/entrypoint.sh`).
Yangi celery task **beat jadvaliga qo'shilmaydi** — u faqat admin boshlaganda ishlaydi,
shuning uchun `setup_periodic_tasks` ni qayta ishga tushirish shart emas.
