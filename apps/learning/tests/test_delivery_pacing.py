"""The pacing gate: two exams failed/skipped in a row stop new words until one is passed."""

import datetime
from unittest.mock import patch

import pytest
from django.utils import timezone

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


def _offer(session):
    """What the evening dispatcher does: the exam was actually put in front of them."""
    DailySession.objects.filter(id=session.id).update(exam_stage=2)


def _submit(session, score, total=3):
    """What finalize_exam does — COMPLETED whatever the score."""
    DailySession.objects.filter(id=session.id).update(
        status=DailySession.Status.COMPLETED, score=score, total=total,
        completed_at=timezone.now(),
    )


def _skipped(user, day):
    """A delivered day whose exam was offered and then ignored."""
    session, _ = _deliver(user, day)
    _offer(session)
    return session


def _words(session):
    return list(session.words.order_by("order").values_list("en", flat=True))


def _day(n):
    return datetime.date(2026, 8, 1) + datetime.timedelta(days=n - 1)


OWED = {"w1", "w2", "w3", "w4", "w5", "w6"}  # what days 1-2 deliver at 3 words/day


def _is_debt(session):
    """Owed words, not new ones. Which slice of the backlog rotates by day."""
    got = _words(session)
    return len(got) == 3 and set(got) <= OWED


def test_two_skipped_exams_pause_new_words_until_one_is_passed(learner):
    assert _words(_skipped(learner, _day(1))) == ["w1", "w2", "w3"]
    assert _words(_skipped(learner, _day(2))) == ["w4", "w5", "w6"]  # one miss = makeup window
    learner.learning_profile.refresh_from_db()
    assert learner.learning_profile.current_word_order == 6

    # Day 3: days 1 & 2 both owed -> paused, old words back, pointer frozen.
    s3, send3 = _deliver(learner, _day(3))
    assert _is_debt(s3)
    assert "to'xtatildi" in send3.call_args.args[1]
    learner.learning_profile.refresh_from_db()
    assert learner.learning_profile.current_word_order == 6  # did NOT advance

    _submit(s3, score=3)  # passed

    s4, send4 = _deliver(learner, _day(4))
    assert _words(s4) == ["w7", "w8", "w9"]
    assert "to'xtatildi" not in send4.call_args.args[1]
    learner.learning_profile.refresh_from_db()
    assert learner.learning_profile.current_word_order == 9


def test_submitting_without_passing_does_not_unlock(learner):
    """Tapping through wrong answers finalizes the day — it must not open the next unit."""
    _skipped(learner, _day(1))
    _skipped(learner, _day(2))
    s3, _ = _deliver(learner, _day(3))
    _offer(s3)
    _submit(s3, score=1)  # 1/3 = 33% < EXAM_PASS_RATIO

    s4, send4 = _deliver(learner, _day(4))
    assert _is_debt(s4)  # still owed
    assert "to'xtatildi" in send4.call_args.args[1]
    learner.learning_profile.refresh_from_db()
    assert learner.learning_profile.current_word_order == 6


def test_days_whose_exam_was_never_offered_are_not_held_against_the_learner(learner):
    """Celery down / prompt never sent: the learner didn't skip anything."""
    _deliver(learner, _day(1))  # delivered, but no exam_stage and no exam_sent_at
    _deliver(learner, _day(2))

    s3, send3 = _deliver(learner, _day(3))
    assert _words(s3) == ["w7", "w8", "w9"]
    assert "to'xtatildi" not in send3.call_args.args[1]


def test_poll_exam_auto_finalized_at_zero_still_counts_as_missed(learner):
    """No Mini App: run_exam sets EXAM_SENT and finalize_due_exams closes the day at
    score 0 even if every poll was ignored. That must not read as 'done'."""
    for n in (1, 2):
        session, _ = _deliver(learner, _day(n))
        DailySession.objects.filter(id=session.id).update(
            status=DailySession.Status.COMPLETED, score=0, total=6,
            exam_sent_at=timezone.now(),
        )

    s3, _ = _deliver(learner, _day(3))
    assert _is_debt(s3)


def test_stuck_learner_cycles_through_the_whole_backlog(learner):
    """Two missed days owe 6 words but only 3 fit in a session. Re-sending the same
    3 every morning would leave the other 3 never re-taught — the window rotates
    until the whole backlog has come back round."""
    _skipped(learner, _day(1))
    _skipped(learner, _day(2))
    seen = set()
    for n in range(3, 9):  # bounded: assert it converges, not that N days suffice
        session, _ = _deliver(learner, _day(n))
        assert _is_debt(session)
        seen |= set(_words(session))
        _offer(session)  # still ignored -> stays paused
        if seen == OWED:
            break
    assert seen == OWED


def test_the_paused_days_exam_is_built_from_the_owed_words(learner):
    """End to end: pausing is only useful if the exam that day actually tests the
    backlog — the gate and the exam builder must agree on the session's words."""
    from apps.learning.services.exam_app import build_exam

    _skipped(learner, _day(1))
    _skipped(learner, _day(2))
    session, _ = _deliver(learner, _day(3))

    assert _is_debt(session)  # the session holds backlog words, not new ones
    owed_ids = set(session.words.values_list("id", flat=True))
    payload = build_exam(session, learner.learning_profile)
    asked = {q["word_id"] for s in payload["sections"] for q in s["questions"]}
    assert asked and asked <= owed_ids


def test_reopening_the_task_on_a_paused_day_keeps_the_explanation(learner):
    """'📅 Bugungi vazifa' must say WHY the words repeat, not silently re-list them."""
    _skipped(learner, _day(1))
    _skipped(learner, _day(2))
    _deliver(learner, _day(3))

    with patch.object(deliver_mod, "_local_date", return_value=_day(3)), \
         patch.object(deliver_mod, "build_daily_audio", return_value=b"AUD"):
        caption, _audio = deliver_mod.today_session_payload(learner.id)
    assert "to'xtatildi" in caption


def test_the_repeat_label_does_not_flip_off_mid_day(learner):
    """Passing yesterday's makeup at noon lifts the pause for TOMORROW — today's
    words are still the backlog, so the app must keep saying so."""
    _skipped(learner, _day(1))
    s2 = _skipped(learner, _day(2))
    s3, _ = _deliver(learner, _day(3))
    assert deliver_mod.is_repeat_day(s3)

    _submit(s2, score=3)  # makeup passed later the same day -> debt run shrinks
    assert deliver_mod._debt_sessions(learner.id, _day(3)) == []
    assert deliver_mod.is_repeat_day(s3)  # ...but today's words did not change


def test_missed_day_still_counts_after_the_sweep_marks_it_missed(learner):
    """MISSED is not passed — a swept day must keep holding the gate shut."""
    s1 = _skipped(learner, _day(1))
    _skipped(learner, _day(2))
    DailySession.objects.filter(id=s1.id).update(status=DailySession.Status.MISSED)

    s3, _ = _deliver(learner, _day(3))
    assert _is_debt(s3)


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
