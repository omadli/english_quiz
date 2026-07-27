import datetime
from unittest.mock import patch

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
        w, _ = Word.objects.get_or_create(
            unit=unit, en=f"w{i}", defaults={"uz": f"u{i}", "order": i}
        )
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
    done.refresh_from_db()
    already.refresh_from_db()
    assert done.status == DailySession.Status.COMPLETED
    assert already.status == DailySession.Status.MISSED


def test_known_words_are_not_downgraded():
    user = _user()
    _session(user, timezone.localdate() - datetime.timedelta(days=2))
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


def test_sweep_task_sends_one_message_per_user():
    user = _user()
    _session(user, timezone.localdate() - datetime.timedelta(days=2))
    from apps.learning.tasks import sweep_missed_sessions
    with patch("apps.learning.tasks.send_text") as send:
        sweep_missed_sessions()
    send.assert_called_once()
    assert send.call_args.args[0] == 42
