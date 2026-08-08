"""Admin writes. Every one of them lands in AdminAction — a panel that can delete
a learner needs a record of who did it."""

from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.services.adminauth import is_admin
from apps.adminpanel.models import AdminAction
from apps.catalog.models import Unit
from apps.learning.models import DailySession, LearningProfile
from apps.learning.services.profile_settings import clean_settings

ACTIONS = ("settings", "position", "waive", "activate", "deactivate", "delete")
# No ADMIN_IDS account can be switched off or removed through the panel — not by
# itself, not by another admin. Admin membership is an .env decision, so undoing
# it belongs there (or in Django admin), not behind a button one tap away from a
# list of 50k rows.
PROTECTED = ("deactivate", "delete")


def _audit(admin_telegram_id: int, action: str, user: User | None, payload: dict) -> None:
    AdminAction.objects.create(
        admin_telegram_id=admin_telegram_id, action=action, target_user=user, payload=payload
    )


def apply_action(admin_telegram_id: int, user_id: int, action: str, payload: dict) -> dict:
    if action not in ACTIONS:
        return {"error": "unknown action"}
    profile = (
        LearningProfile.objects.select_related("user", "user__telegram")
        .filter(user_id=user_id)
        .first()
    )
    if profile is None:
        return {"error": "not found"}
    user = profile.user
    target_account = getattr(user, "telegram", None)
    if action in PROTECTED and is_admin(getattr(target_account, "telegram_id", None)):
        return {"error": "admin protected"}

    if action == "settings":
        updates = clean_settings(payload if isinstance(payload, dict) else {})
        if updates:
            for key, value in updates.items():
                setattr(profile, key, value)
            profile.save(update_fields=[*updates.keys(), "updated_at"])
        _audit(admin_telegram_id, action, user, {k: str(v) for k, v in updates.items()})
        return {"ok": True, "updated": sorted(updates)}

    if action == "position":
        unit = (
            Unit.objects.select_related("book")
            .filter(book__number=payload.get("book"), number=payload.get("unit"))
            .first()
        )
        if unit is None:
            return {"error": "unknown unit"}
        profile.current_book = unit.book
        profile.current_unit = unit
        profile.current_word_order = 0  # start of that unit
        profile.save(
            update_fields=["current_book", "current_unit", "current_word_order", "updated_at"]
        )
        _audit(admin_telegram_id, action, user, {"book": unit.book.number, "unit": unit.number})
        return {"ok": True}

    if action == "waive":
        # Past days only — today's exam is not owed yet, excusing it in advance
        # would hand out a free day rather than clear a backlog.
        owed = DailySession.objects.filter(
            user=user, waived=False, date__lt=timezone.localdate()
        ).exclude(status=DailySession.Status.COMPLETED)
        count = owed.update(waived=True)
        _audit(admin_telegram_id, action, user, {"sessions": count})
        return {"ok": True, "waived": count}

    if action in ("activate", "deactivate"):
        profile.is_active = action == "activate"
        profile.save(update_fields=["is_active", "updated_at"])
        _audit(admin_telegram_id, action, user, {})
        return {"ok": True}

    # delete
    with transaction.atomic():
        _audit(admin_telegram_id, action, None, {"user_id": user_id, "name": user.full_name})
        user.delete()
    return {"ok": True}
