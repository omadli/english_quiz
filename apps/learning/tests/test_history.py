import datetime

import pytest
from django.utils import timezone

from apps.accounts.models import User
from apps.catalog.models import Book, Unit, Word
from apps.learning.models import DailySession, LearningProfile, SessionWord
from apps.learning.services import exam_app
from apps.learning.services.history import exam_detail, exam_history, review_words

pytestmark = pytest.mark.django_db


def _exam_taken():
    """One learner who took one exam: 'word1' right everywhere, 'word2' wrong in writing."""
    user = User.objects.create(first_name="Kid")  # no TelegramAccount → finalize skips send
    LearningProfile.objects.create(user=user)
    book = Book.objects.create(number=1, title="B1", slug="b1")
    unit = Unit.objects.create(book=book, number=3)
    words = [
        Word.objects.create(unit=unit, en=f"word{i}", uz=f"soz{i}", order=i) for i in range(1, 3)
    ]
    session = DailySession.objects.create(
        user=user, date=timezone.localdate(), unit=unit,
        status=DailySession.Status.DELIVERED,
    )
    for i, w in enumerate(words, 1):
        SessionWord.objects.create(daily_session=session, word=w, order=i)
    exam_app.submit_exam(session, [
        {"word_id": words[0].id, "kind": "quiz", "answer": "soz1", "ms": 1500},
        {"word_id": words[0].id, "kind": "writing", "answer": "word1", "ms": 4000},
        {"word_id": words[1].id, "kind": "quiz", "answer": "soz2", "ms": 900},
        {"word_id": words[1].id, "kind": "writing", "answer": "wrng", "ms": 99_999_999},
    ])
    return user, session, words


def test_submit_records_section_answer_and_clamped_time():
    _user, session, words = _exam_taken()
    q = session.questions.get(word=words[1], section="writing")
    assert q.is_correct is False
    assert q.answer_text == "wrng"          # what the learner actually typed
    assert q.duration_ms == 3_600_000       # clamped: client-supplied value


def test_exam_history_row_has_score_and_per_section_breakdown():
    user, session, _words = _exam_taken()
    (row,) = exam_history(user)
    assert row["session_id"] == session.id
    assert (row["score"], row["total"], row["pct"]) == (3, 4, 75)
    assert row["unit"] == 3 and row["book"] == 1
    assert {s["kind"]: (s["correct"], s["total"]) for s in row["sections"]} == {
        "quiz": (2, 2), "writing": (1, 2),
    }


def test_exam_detail_lists_words_wrong_first_with_answers():
    user, session, words = _exam_taken()
    detail = exam_detail(user, session.id)
    assert [w["en"] for w in detail["words"]] == ["word2", "word1"]  # wrong first
    wrong = detail["words"][0]
    assert wrong["wrong"] == 1
    assert {a["kind"]: a["correct"] for a in wrong["answers"]} == {"quiz": True, "writing": False}
    assert wrong["ms"] == 900 + 3_600_000


def test_duplicate_answers_do_not_inflate_the_score_total():
    """The same (word, section) posted twice is one row — the history total and the
    session total the bot report prints must not drift apart."""
    _user, session, words = _exam_taken()
    session.refresh_from_db()
    from apps.learning.services.history import exam_history

    assert exam_history(session.user)[0]["total"] == session.total == 4

    session.status = DailySession.Status.DELIVERED  # reopen and resubmit the same answers
    session.save(update_fields=["status"])
    exam_app.submit_exam(session, [
        {"word_id": words[0].id, "kind": "quiz", "answer": "soz1"},
        {"word_id": words[0].id, "kind": "quiz", "answer": "soz1"},
    ])
    session.refresh_from_db()
    assert exam_history(session.user)[0]["total"] == session.total == 4


def test_list_and_detail_agree_on_the_section_breakdown():
    """The list rolls sections up in SQL, the detail does it in Python — two paths,
    one set of numbers, or the two screens contradict each other."""
    user, session, _words = _exam_taken()
    assert exam_history(user)[0]["sections"] == exam_detail(user, session.id)["sections"]


def test_exam_detail_rejects_another_users_session():
    _user, session, _words = _exam_taken()
    stranger = User.objects.create(first_name="Nosy")
    assert exam_detail(stranger, session.id) is None


def test_review_lists_missed_words_and_counts_exams_not_questions():
    user, session, words = _exam_taken()
    # the same word missed twice in ONE exam is one exam's mistake, not two
    session.questions.filter(word=words[1]).update(is_correct=False)
    assert [(w.en, n, due) for w, n, due in review_words(user)] == [("word2", 1, False)]


def test_review_brings_back_words_of_a_day_that_was_never_submitted():
    """`decay._resurrect_words` sets next_review on a MISSED day's words; the exam
    no longer covers them, so Takrorlash is their only way back."""
    user, _session, words = _exam_taken()
    from apps.learning.models import WordProgress

    orphan = Word.objects.create(unit=words[0].unit, en="orphan", uz="yetim", order=9)
    WordProgress.objects.create(
        user=user, word=orphan, status=WordProgress.Status.LEARNING,
        next_review=timezone.localdate() - datetime.timedelta(days=1),
    )
    rows = review_words(user)
    assert ("orphan", 0, True) in [(w.en, n, due) for w, n, due in rows]
    assert rows[0][0].en == "word2"  # mistakes stay on top


def test_review_due_words_are_capped_by_the_setting(settings):
    user, _session, words = _exam_taken()
    from apps.learning.models import WordProgress

    settings.EXAM_REVIEW_CAP = 2
    for i in range(5):
        w = Word.objects.create(unit=words[0].unit, en=f"due{i}", uz=f"nav{i}", order=20 + i)
        WordProgress.objects.create(
            user=user, word=w, status=WordProgress.Status.LEARNING,
            next_review=timezone.localdate(),
        )
    assert sum(1 for _w, _n, due in review_words(user) if due) == 2
