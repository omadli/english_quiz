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
