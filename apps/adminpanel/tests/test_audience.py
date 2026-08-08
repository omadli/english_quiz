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
    _learner(3, active=False)  # inactive still counts as "hamma"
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
