import html

from aiogram.exceptions import TelegramForbiddenError
from django.conf import settings as dj_settings
from django.utils import timezone

from apps.learning.models import DailySession, LearningProfile, SessionWord, WordProgress
from apps.learning.services.audio import build_daily_audio
from apps.learning.services.delivery import advance_position, next_words
from bot.sender import send_daily


def _local_date(profile: LearningProfile):
    from zoneinfo import ZoneInfo

    return timezone.now().astimezone(ZoneInfo(profile.timezone)).date()


def _word_list_caption(words) -> str:
    """The morning message body: a numbered list of `word [IPA] — translation`."""
    lines = ["📅 <b>Bugungi so'zlar</b>", ""]
    for i, w in enumerate(words, 1):
        ipa = f" <i>{html.escape(w.pronunciation)}</i>" if w.pronunciation else ""
        lines.append(f"{i}. <b>{html.escape(w.en)}</b>{ipa} — {html.escape(w.uz)}")
    lines.append("")
    lines.append("🔊 Audio: inglizcha talaffuz + o'zbekcha tarjima")
    return "\n".join(lines)


DEBT_LIMIT = 2  # failed/skipped exams in a row → no new words until one is passed
_DEBT_SCAN = 10  # how far back to look; we only need to know if the run reaches the limit
_DEBT_CAPTION = (
    "⏸ <b>Yangi so'zlar to'xtatildi</b>\n"
    "Topshirilmagan (yoki o'talmagan) imtihonlar bor. Yangi unitga o'tish uchun "
    "quyidagi so'zlardan imtihonda kamida <b>{pct}%</b> to'plang 👇\n\n"
)


def _pause_header() -> str:
    return _DEBT_CAPTION.format(pct=round(dj_settings.EXAM_PASS_RATIO * 100))


def _offered(session: DailySession) -> bool:
    """Was the exam actually put in front of the learner? `exam_stage >= 2` is the
    Mini App start-gate prompt, `exam_sent_at` the poll exam. A day the dispatcher
    never reached (celery down, bot blocked) is nobody's fault — it must not be
    held against them."""
    return session.exam_stage >= 2 or session.exam_sent_at is not None


def _debt_sessions(user_id: int, date) -> list[DailySession]:
    """The run of most-recent past days still owed — newest first, stopping at the
    first PASSED day, so clearing the bar once ends the streak (counting every
    unpassed day instead would lock the learner out forever, since the sweep
    leaves old days MISSED permanently). Days with no words, or whose exam was
    never offered, are skipped without breaking the run."""
    out = []
    for session in DailySession.objects.filter(user_id=user_id, date__lt=date).order_by("-date")[
        :_DEBT_SCAN
    ]:
        if session.passed:
            break
        if _offered(session) and session.words.exists():
            out.append(session)
    return out


def _debt_words(sessions: list[DailySession], limit: int, date) -> list:
    """One session's worth of the words still owed, oldest missed day first.

    The window ROTATES by day: two missed days at 10 words/day owe 20, and a
    learner who stays stuck would otherwise be re-taught the same first 10 every
    morning while the rest were never re-delivered at all. Stepping the start by
    `limit` each day walks the whole backlog and wraps."""
    pool, seen = [], set()
    for session in reversed(sessions):
        for sw in session.session_words.select_related("word__unit__book").order_by("order"):
            if sw.word_id not in seen:
                seen.add(sw.word_id)
                pool.append(sw.word)
    if len(pool) <= limit:
        return pool
    start = (date.toordinal() * limit) % len(pool)
    return [pool[(start + i) % len(pool)] for i in range(limit)]


def is_repeat_day(session: DailySession) -> bool:
    """Are today's words ones the learner already had — i.e. was delivery paused?

    Read off the session itself, NOT by recomputing the debt run: passing
    yesterday's makeup at noon lifts the pause for TOMORROW, but today's words
    are still the backlog and the pointer is still frozen. Recomputing would flip
    the banner off mid-day and label old words as a fresh batch."""
    ids = set(session.words.values_list("id", flat=True))
    if not ids:
        return False
    seen = SessionWord.objects.filter(
        daily_session__user_id=session.user_id,
        daily_session__date__lt=session.date,
        word_id__in=ids,
    ).values_list("word_id", flat=True)
    return ids <= set(seen)


def _webapp_today_url() -> str | None:
    base = dj_settings.WEBAPP_URL
    if not base:
        return None
    return f"{base}{'&' if '?' in base else '?'}view=today"


def run_delivery(user_id: int) -> DailySession | None:
    profile = (
        LearningProfile.objects.select_related("user", "current_unit__book")
        .filter(user_id=user_id, is_active=True, onboarded=True)
        .first()
    )
    if profile is None:
        return None
    account = getattr(profile.user, "telegram", None)
    if account is None or account.blocked_bot:
        return None

    date = _local_date(profile)
    session, _created = DailySession.objects.get_or_create(
        user_id=user_id,
        date=date,
        defaults={"book": profile.current_book, "unit": profile.current_unit},
    )
    if session.status == DailySession.Status.DELIVERED:
        return None

    # Missed the exam DEBT_LIMIT days running? Re-deliver those words instead of new
    # ones and freeze the position — the learner catches up before moving on.
    debt = _debt_sessions(user_id, date)
    paused = len(debt) >= DEBT_LIMIT
    words = (
        _debt_words(debt, profile.words_per_session, date)
        if paused
        else next_words(profile, profile.words_per_session)
    )
    if not words:
        # Course finished — nothing left to deliver; leave the session pending.
        return None

    for order, word in enumerate(words, start=1):
        SessionWord.objects.get_or_create(
            daily_session=session, word=word, defaults={"order": order}
        )
        WordProgress.objects.get_or_create(user_id=user_id, word=word)

    audio = (
        build_daily_audio(words, profile.en_voice, profile.uz_voice, profile.audio_repeat)
        if profile.audio_enabled
        else None
    )
    caption = _word_list_caption(words)
    if paused:
        caption = _pause_header() + caption
    try:
        send_daily(account.telegram_id, caption, audio, _webapp_today_url())
    except TelegramForbiddenError:
        account.blocked_bot = True
        account.save(update_fields=["blocked_bot", "updated_at"])
        return None

    if not paused:
        advance_position(profile, words[-1])
    session.status = DailySession.Status.DELIVERED
    session.delivered_at = timezone.now()
    session.save(update_fields=["status", "delivered_at", "updated_at"])
    return session


def _today_session(user_id: int):
    profile = LearningProfile.objects.select_related("user").filter(user_id=user_id).first()
    if profile is None:
        return None, None
    date = _local_date(profile)
    return profile, DailySession.objects.filter(user_id=user_id, date=date).first()


def today_session_words(user_id: int) -> list:
    """Today's daily-session words (ordered), or [] if there's no session yet."""
    _profile, session = _today_session(user_id)
    if session is None:
        return []
    return [
        sw.word
        for sw in session.session_words.select_related("word__unit__book").order_by("order")
    ]


def today_session_payload(user_id: int):
    """Rebuild today's (caption, audio) so 'Bugungi vazifa' can re-send the morning task."""
    profile, session = _today_session(user_id)
    if session is None:
        return None
    words = [
        sw.word
        for sw in session.session_words.select_related("word__unit__book").order_by("order")
    ]
    if not words:
        return None
    audio = (
        build_daily_audio(words, profile.en_voice, profile.uz_voice, profile.audio_repeat)
        if profile.audio_enabled
        else None
    )
    caption = _word_list_caption(words)
    # Same header the morning delivery used — otherwise re-opening the task on a
    # paused day just shows yesterday's words with no explanation.
    if is_repeat_day(session):
        caption = _pause_header() + caption
    return caption, audio
