import datetime
from zoneinfo import ZoneInfo

from django.utils import timezone

from apps.learning.models import DailySession, LearningProfile, WordProgress

STALE_AFTER_DAYS = 2  # makeup covers today & today-1; older unfinished days are unrecoverable

_OPEN = [
    DailySession.Status.PENDING,
    DailySession.Status.DELIVERED,
    DailySession.Status.EXAM_SENT,
]


def _local_today(profile: LearningProfile) -> datetime.date:
    return timezone.now().astimezone(ZoneInfo(profile.timezone)).date()


def _resurrect_words(user_id: int, session: DailySession, today: datetime.date) -> None:
    """Push a missed session's not-yet-known words back into SRS review so they
    resurface in Takrorlash (`history.review_words` reads `next_review`) instead of
    being orphaned behind the learning pointer. The exam itself only covers the
    day's own words, so this list is their only way back."""
    word_ids = list(session.words.values_list("id", flat=True))
    if not word_ids:
        return
    WordProgress.objects.filter(user_id=user_id, word_id__in=word_ids).exclude(
        status=WordProgress.Status.KNOWN
    ).update(status=WordProgress.Status.LEARNING, next_review=today)


def abandon_stale_sessions() -> list[tuple[int, int]]:
    """Close every unfinished session older than the makeup window as MISSED and
    resurrect its words. Returns [(telegram_id, missed_count)] for un-blocked users."""
    notify: list[tuple[int, int]] = []
    profiles = LearningProfile.objects.filter(
        is_active=True, onboarded=True
    ).select_related("user__telegram")
    for profile in profiles.iterator():
        today = _local_today(profile)
        cutoff = today - datetime.timedelta(days=STALE_AFTER_DAYS)
        stale = list(
            DailySession.objects.filter(
                user_id=profile.user_id, date__lte=cutoff, status__in=_OPEN
            )
        )
        if not stale:
            continue
        for session in stale:
            _resurrect_words(profile.user_id, session, today)
            session.status = DailySession.Status.MISSED
            session.save(update_fields=["status", "updated_at"])
        account = getattr(profile.user, "telegram", None)
        if account is not None and not account.blocked_bot:
            notify.append((account.telegram_id, len(stale)))
    return notify
