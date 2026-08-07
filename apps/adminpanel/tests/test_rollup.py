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
    assert stat.passed == 1  # 8/10 passes, 2/10 does not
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
