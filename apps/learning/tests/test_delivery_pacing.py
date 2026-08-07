"""The pacing gate: two exams missed in a row stops new words until one is taken."""

import datetime
from unittest.mock import patch

import pytest

from apps.accounts.models import TelegramAccount, User
from apps.catalog.models import Book, Unit, Word
from apps.learning.models import DailySession, LearningProfile
from apps.learning.services import deliver as deliver_mod

pytestmark = pytest.mark.django_db


@pytest.fixture
def learner():
    user = User.objects.create(first_name="T")
    TelegramAccount.objects.create(user=user, telegram_id=555)
    book = Book.objects.create(number=1, title="B1", slug="b1")
    unit = Unit.objects.create(book=book, number=1)
    for i in range(1, 13):
        Word.objects.create(unit=unit, en=f"w{i}", uz=f"t{i}", order=i)
    LearningProfile.objects.create(
        user=user, onboarded=True, words_per_session=3,
        current_book=book, current_unit=unit, current_word_order=0,
    )
    return user


def _deliver(user, day):
    """run_delivery as if 'today' were `day` (the service derives it from the clock)."""
    with patch.object(deliver_mod, "_local_date", return_value=day), \
         patch.object(deliver_mod, "send_daily") as send, \
         patch.object(deliver_mod, "build_daily_audio", return_value=b"AUD"):
        session = deliver_mod.run_delivery(user.id)
    return session, send


def _words(session):
    return list(session.words.order_by("order").values_list("en", flat=True))


def test_two_missed_exams_pause_new_words_until_one_is_taken(learner):
    day1 = datetime.date(2026, 8, 1)
    day = lambda n: day1 + datetime.timedelta(days=n - 1)  # noqa: E731

    s1, _ = _deliver(learner, day(1))
    assert _words(s1) == ["w1", "w2", "w3"]
    s2, _ = _deliver(learner, day(2))
    assert _words(s2) == ["w4", "w5", "w6"]  # one miss is still fine — makeup window
    learner.learning_profile.refresh_from_db()
    assert learner.learning_profile.current_word_order == 6

    # Day 3: days 1 & 2 both unfinished -> paused, old words back, pointer frozen.
    s3, send3 = _deliver(learner, day(3))
    assert _words(s3) == ["w1", "w2", "w3"]  # oldest debt first
    assert "to'xtatildi" in send3.call_args.args[1]
    learner.learning_profile.refresh_from_db()
    assert learner.learning_profile.current_word_order == 6  # did NOT advance

    # Taking one exam clears the streak.
    s3.status = DailySession.Status.COMPLETED
    s3.save(update_fields=["status"])

    s4, send4 = _deliver(learner, day(4))
    assert _words(s4) == ["w7", "w8", "w9"]
    assert "to'xtatildi" not in send4.call_args.args[1]
    learner.learning_profile.refresh_from_db()
    assert learner.learning_profile.current_word_order == 9


def test_reopening_the_task_on_a_paused_day_keeps_the_explanation(learner):
    """'📅 Bugungi vazifa' must say WHY the words repeat, not silently re-list them."""
    day1 = datetime.date(2026, 8, 1)
    _deliver(learner, day1)
    _deliver(learner, day1 + datetime.timedelta(days=1))
    paused_day = day1 + datetime.timedelta(days=2)
    _deliver(learner, paused_day)

    with patch.object(deliver_mod, "_local_date", return_value=paused_day), \
         patch.object(deliver_mod, "build_daily_audio", return_value=b"AUD"):
        caption, _audio = deliver_mod.today_session_payload(learner.id)
    assert "to'xtatildi" in caption


def test_missed_day_still_counts_after_the_sweep_marks_it_missed(learner):
    """MISSED is not COMPLETED — a swept day must keep holding the gate shut."""
    day1 = datetime.date(2026, 8, 1)
    s1, _ = _deliver(learner, day1)
    s2, _ = _deliver(learner, day1 + datetime.timedelta(days=1))
    DailySession.objects.filter(id=s1.id).update(status=DailySession.Status.MISSED)

    s3, _ = _deliver(learner, day1 + datetime.timedelta(days=2))
    assert _words(s3) == ["w1", "w2", "w3"]
