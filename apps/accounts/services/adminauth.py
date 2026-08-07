"""Who may open /panel/. Admins come from settings.ADMIN_IDS (an .env list), not
from the database — there is no way to grant yourself admin through the app."""

from django.conf import settings

from apps.accounts.models import TelegramAccount
from apps.common.webapp_auth import parse_init_data


def is_admin(telegram_id: int | None) -> bool:
    return telegram_id is not None and telegram_id in set(settings.ADMIN_IDS)


def admin_from_request(request) -> TelegramAccount | None:
    """The calling admin, or None. Two entry points, one rule: inside Telegram the
    Mini App sends signed initData; in a browser the session cookie from the
    existing 6-digit login is used. Both resolve to a telegram_id that must be
    in ADMIN_IDS."""
    data = parse_init_data(request.headers.get("X-Telegram-Init-Data", ""))
    telegram_id = data.user.id if data is not None else None
    if telegram_id is None:
        user = getattr(request, "user", None)
        account = (
            getattr(user, "telegram", None) if getattr(user, "is_authenticated", False) else None
        )
        telegram_id = account.telegram_id if account is not None else None
    if not is_admin(telegram_id):
        return None
    return TelegramAccount.objects.select_related("user").filter(telegram_id=telegram_id).first()
