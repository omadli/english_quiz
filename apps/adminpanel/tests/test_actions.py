import datetime

import pytest
from django.utils import timezone

from apps.accounts.models import TelegramAccount, User
from apps.adminpanel.models import AdminAction
from apps.adminpanel.services.actions import apply_action
from apps.catalog.models import Book, Unit
from apps.learning.models import DailySession, LearningProfile

pytestmark = pytest.mark.django_db


@pytest.fixture
def learner():
    user = User.objects.create(first_name="Ali")
    TelegramAccount.objects.create(user=user, telegram_id=1)
    book = Book.objects.create(number=1, title="B1", slug="b1")
    Unit.objects.create(book=book, number=1)
    Unit.objects.create(book=book, number=5)
    LearningProfile.objects.create(user=user, onboarded=True)
    return user


def test_settings_action_saves_validated_fields(learner):
    result = apply_action(
        111, learner.id, "settings", {"words_per_session": 15, "exam_time": "21:30"}
    )
    assert result["ok"] is True
    learner.learning_profile.refresh_from_db()
    assert learner.learning_profile.words_per_session == 15
    assert learner.learning_profile.exam_time.strftime("%H:%M") == "21:30"


def test_settings_action_drops_invalid_values(learner):
    apply_action(111, learner.id, "settings", {"words_per_session": 9999})
    learner.learning_profile.refresh_from_db()
    assert learner.learning_profile.words_per_session == 10  # unchanged default


def test_position_action_moves_the_learner(learner):
    result = apply_action(111, learner.id, "position", {"book": 1, "unit": 5})
    assert result["ok"] is True
    profile = learner.learning_profile
    profile.refresh_from_db()
    assert profile.current_unit.number == 5 and profile.current_word_order == 0


def test_position_action_rejects_unknown_unit(learner):
    assert "error" in apply_action(111, learner.id, "position", {"book": 9, "unit": 9})


def test_waive_action_clears_the_backlog(learner):
    today = timezone.localdate()
    for i in (1, 2):
        DailySession.objects.create(
            user=learner, date=today - datetime.timedelta(days=i),
            status=DailySession.Status.DELIVERED, exam_stage=2,
        )
    result = apply_action(111, learner.id, "waive", {})
    assert result["waived"] == 2
    assert DailySession.objects.filter(user=learner, waived=True).count() == 2


def test_waive_action_leaves_today_alone(learner):
    """Today's exam is not owed yet — excusing it in advance hands out a free day."""
    DailySession.objects.create(
        user=learner, date=timezone.localdate(), status=DailySession.Status.DELIVERED
    )
    assert apply_action(111, learner.id, "waive", {})["waived"] == 0


def test_activate_and_deactivate(learner):
    apply_action(111, learner.id, "deactivate", {})
    learner.learning_profile.refresh_from_db()
    assert learner.learning_profile.is_active is False
    apply_action(111, learner.id, "activate", {})
    learner.learning_profile.refresh_from_db()
    assert learner.learning_profile.is_active is True


def test_delete_action_removes_the_user(learner):
    assert apply_action(111, learner.id, "delete", {})["ok"] is True
    assert not User.objects.filter(id=learner.id).exists()


def test_unknown_action_is_rejected(learner):
    assert "error" in apply_action(111, learner.id, "nuke", {})


def test_every_action_is_audited(learner):
    apply_action(111, learner.id, "deactivate", {})
    entry = AdminAction.objects.get()
    assert entry.admin_telegram_id == 111 and entry.action == "deactivate"
    assert entry.target_user_id == learner.id


def test_action_endpoint_requires_admin(client, settings, learner):
    settings.ADMIN_IDS = []
    resp = client.post(
        f"/panel/api/users/{learner.id}/",
        data='{"action": "delete"}', content_type="application/json",
    )
    assert resp.status_code == 403
    assert User.objects.filter(id=learner.id).exists()


def test_admins_cannot_be_deactivated_or_deleted(learner, settings):
    """An ADMIN_IDS account is off limits to every admin, including itself —
    admin membership is an .env decision, not a button in a 50k-row list."""
    settings.ADMIN_IDS = [1]  # the fixture learner's telegram_id
    assert apply_action(1, learner.id, "delete", {})["error"] == "admin protected"
    # ...and by a different admin too
    assert apply_action(999, learner.id, "delete", {})["error"] == "admin protected"
    assert apply_action(1, learner.id, "deactivate", {})["error"] == "admin protected"
    assert User.objects.filter(id=learner.id).exists()
    # non-destructive actions still work on an admin's own row
    assert apply_action(1, learner.id, "settings", {"words_per_session": 12})["ok"] is True
