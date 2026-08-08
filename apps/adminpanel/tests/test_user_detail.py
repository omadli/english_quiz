import pytest
from django.utils import timezone

from apps.accounts.models import TelegramAccount, User
from apps.adminpanel.services.stats import user_detail
from apps.catalog.models import Book, Unit, Word
from apps.learning.models import DailySession, LearningProfile, SessionWord

pytestmark = pytest.mark.django_db


def test_user_detail_returns_profile_position_sessions_and_words():
    user = User.objects.create(first_name="Ali")
    TelegramAccount.objects.create(user=user, telegram_id=1, username="ali")
    book = Book.objects.create(number=1, title="B1", slug="b1")
    unit = Unit.objects.create(book=book, number=2)
    word = Word.objects.create(unit=unit, en="apple", uz="olma", order=1)
    LearningProfile.objects.create(
        user=user, onboarded=True, current_book=book, current_unit=unit, words_per_session=7
    )
    session = DailySession.objects.create(
        user=user, date=timezone.localdate(), status=DailySession.Status.COMPLETED,
        score=9, total=10,
    )
    SessionWord.objects.create(daily_session=session, word=word, order=1)

    data = user_detail(user.id)
    assert data["name"] == "Ali" and data["username"] == "ali"
    assert data["settings"]["words_per_session"] == 7
    assert data["position"] == {"book": 1, "unit": 2}
    assert data["sessions"][0]["score"] == 9 and data["sessions"][0]["passed"] is True
    assert data["today_words"] == ["apple"]
    assert "dashboard" in data


def test_user_detail_returns_none_for_unknown_user():
    assert user_detail(999999) is None


def test_user_detail_dashboard_keys_the_panel_renders():
    """The SPA reads these by name — a rename here shows up as 'undefined' in the UI."""
    user = User.objects.create(first_name="Ali")
    TelegramAccount.objects.create(user=user, telegram_id=1)
    LearningProfile.objects.create(user=user, onboarded=True)
    dash = user_detail(user.id)["dashboard"]
    assert {"learned", "total", "streak", "accuracy", "missed_days"} <= set(dash)
    assert "pct" in dash["accuracy"] and "count" in dash["missed_days"]


def test_user_detail_ships_the_voice_catalogue_for_the_settings_form():
    """The panel edits every setting the learner has, so it needs the same voice
    options the learner's own screen offers."""
    user = User.objects.create(first_name="Ali")
    TelegramAccount.objects.create(user=user, telegram_id=1)
    LearningProfile.objects.create(user=user, onboarded=True)
    voices = user_detail(user.id)["voices"]
    assert any(v[0] == "en-US-AriaNeural" for v in voices["en"])
    assert any(v[0].startswith("uz-UZ") for v in voices["uz"])
