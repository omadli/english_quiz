import pytest
from django.utils import timezone

from apps.accounts.models import TelegramAccount, User
from apps.adminpanel.services.stats import user_list
from apps.catalog.models import Book, Unit
from apps.learning.models import DailySession, LearningProfile

pytestmark = pytest.mark.django_db


@pytest.fixture
def units():
    book = Book.objects.create(number=1, title="B1", slug="b1")
    return book, Unit.objects.create(book=book, number=3)


def _learner(tg_id, name, username="", book=None, unit=None, **kw):
    user = User.objects.create(first_name=name)
    TelegramAccount.objects.create(
        user=user, telegram_id=tg_id, username=username, blocked_bot=kw.pop("blocked", False)
    )
    LearningProfile.objects.create(
        user=user, onboarded=True, current_book=book, current_unit=unit, **kw
    )
    return user


def test_user_list_returns_position_and_pagination(units):
    book, unit = units
    _learner(1, "Ali", "ali", book, unit)
    _learner(2, "Vali", "vali", book, unit)
    data = user_list()
    assert data["total"] == 2 and data["pages"] == 1
    row = next(r for r in data["results"] if r["telegram_id"] == 1)
    assert row["name"] == "Ali" and row["book"] == 1 and row["unit"] == 3


def test_user_list_searches_name_username_and_id(units):
    book, unit = units
    # Deliberately distinct: search is a substring match, so "ali" would also hit
    # "Vali" — that is correct behaviour, just useless for asserting on.
    _learner(1, "Ali", "ali_uz", book, unit)
    _learner(2, "Bobur", "bobur_uz", book, unit)
    assert user_list(q="ali")["total"] == 1
    assert user_list(q="bobur_uz")["total"] == 1
    assert user_list(q="2")["total"] == 1  # telegram_id
    assert user_list(q="zzz")["total"] == 0


def test_user_list_filters_by_status(units):
    book, unit = units
    _learner(1, "Active", book=book, unit=unit)
    _learner(2, "Blocked", book=book, unit=unit, blocked=True)
    _learner(3, "Off", book=book, unit=unit, is_active=False)
    paused = _learner(4, "Paused", book=book, unit=unit)
    DailySession.objects.create(
        user=paused, date=timezone.localdate(), status=DailySession.Status.DELIVERED, repeat=True
    )
    assert user_list(status="active")["total"] == 2  # 1 va 4: bloklanmagan + is_active
    assert user_list(status="blocked")["total"] == 1
    assert user_list(status="inactive")["total"] == 1
    assert user_list(status="paused")["total"] == 1


def test_user_list_filters_by_book(units):
    book, unit = units
    other = Book.objects.create(number=2, title="B2", slug="b2")
    _learner(1, "A", book=book, unit=unit)
    _learner(2, "B", book=other, unit=None)
    assert user_list(book=1)["total"] == 1
