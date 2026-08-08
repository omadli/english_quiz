"""Who may open /panel/. Admins come from settings.ADMIN_IDS (an .env list), not
from the database — there is no way to grant yourself admin through the app."""

from django.conf import settings

from apps.accounts.models import TelegramAccount
from apps.common.webapp_auth import parse_init_data


def is_admin(telegram_id: int | None) -> bool:
    return telegram_id is not None and telegram_id in set(settings.ADMIN_IDS)


def admin_from_request(request) -> tuple[TelegramAccount | None, str]:
    """`(account, via)` for the calling admin — `via` is "initdata", "session" or "".

    Two entry points, one rule: inside Telegram the Mini App sends signed
    initData; in a browser the session cookie from the existing 6-digit login is
    used. Both resolve to a telegram_id that must be in ADMIN_IDS.

    The caller needs to know WHICH credential was used: a session rides on a
    cookie the browser attaches to cross-site requests too, so writes authorised
    that way need a CSRF token. An initData HMAC is not sent automatically by
    anything, so it needs none."""
    data = parse_init_data(request.headers.get("X-Telegram-Init-Data", ""))
    telegram_id = data.user.id if data is not None else None
    via = "initdata" if telegram_id is not None else ""
    if telegram_id is None:
        user = getattr(request, "user", None)
        account = (
            getattr(user, "telegram", None) if getattr(user, "is_authenticated", False) else None
        )
        if account is not None:
            telegram_id, via = account.telegram_id, "session"
    if not is_admin(telegram_id):
        return None, ""
    account = TelegramAccount.objects.select_related("user").filter(telegram_id=telegram_id).first()
    return (account, via) if account is not None else (None, "")
