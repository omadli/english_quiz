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
    GroupQuizParticipant.objects.create(
        session=session, telegram_id=1, full_name="A", correct_count=4
    )
    GroupQuizParticipant.objects.create(
        session=session, telegram_id=2, full_name="B", correct_count=2
    )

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
    # Relative, not a fixed date: word_stats() only looks at a recent window, so a
    # hard-coded day would quietly fall out of it and fail this test weeks later.
    from django.utils import timezone

    session = DailySession.objects.create(user=user, date=timezone.localdate())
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


def test_word_stats_only_counts_the_recent_window():
    """Unbounded, this groups over every answer ever recorded — the panel would
    scan millions of rows on each load."""
    from django.utils import timezone

    user = User.objects.create(first_name="U")
    book = Book.objects.create(number=1, title="B1", slug="b1")
    unit = Unit.objects.create(book=book, number=1)
    word = Word.objects.create(unit=unit, en="stale", uz="eski", order=1)
    old = DailySession.objects.create(
        user=user, date=timezone.localdate() - datetime.timedelta(days=90)
    )
    ExamQuestion.objects.create(
        daily_session=old, word=word, question_type="en_uz", poll_id="old",
        options=[], correct_option=0, is_correct=False,
    )
    assert word_stats()["hardest"] == []
    assert word_stats(days=180)["hardest"][0]["en"] == "stale"


def test_group_quizzes_does_not_query_per_row(django_assert_max_num_queries):
    """The top-scorer lookup used to run one query per session — 50 extra queries
    on every page of the groups tab."""
    book = Book.objects.create(number=1, title="B1", slug="b1")
    for i in range(10):
        session = GroupQuizSession.objects.create(
            chat_id=-100 - i, book=book, unit_ids=[1], question_count=5,
            status=GroupQuizSession.Status.FINISHED,
        )
        GroupQuizParticipant.objects.create(
            session=session, telegram_id=i, full_name=f"P{i}", correct_count=i
        )
    with django_assert_max_num_queries(4):
        data = group_quizzes()
    assert data["total"] == 10
    assert all(row["top"] for row in data["results"])
