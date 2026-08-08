"""Who a broadcast goes to. One definition, used by both the confirmation count
and the chunk fetch — if they could drift, the admin would approve one number and
a different set of people would receive it."""

from django.db.models import QuerySet

from apps.accounts.models import TelegramAccount

ALL = "all"
ACTIVE = "active"
BOOK = "book"


def audience_qs(audience: str, book: int | None = None) -> QuerySet[TelegramAccount]:
    """Unknown audience -> empty, never everyone: a typo must not become a send."""
    qs = TelegramAccount.objects.filter(blocked_bot=False)
    if audience == ALL:
        return qs
    if audience in (ACTIVE, BOOK):
        qs = qs.filter(
            user__learning_profile__is_active=True, user__learning_profile__onboarded=True
        )
        if audience == BOOK:
            return qs.filter(user__learning_profile__current_book__number=book)
        return qs
    return TelegramAccount.objects.none()


def audience_count(audience: str, book: int | None = None) -> int:
    return audience_qs(audience, book).count()


def audience_chunk(
    audience: str, book: int | None, after_id: int, limit: int
) -> list[tuple[int, int]]:
    """`[(account_id, telegram_id)]` after the cursor, oldest id first."""
    return list(
        audience_qs(audience, book)
        .filter(id__gt=after_id)
        .order_by("id")
        .values_list("id", "telegram_id")[:limit]
    )
