"""Every panel aggregate lives here; views only do auth + JSON.

Trends read DailyStat (nightly rollup). Only "today" and the current totals are
computed live — those are small, indexed counts."""

import datetime

from django.conf import settings
from django.db.models import Count, F, Q
from django.utils import timezone

from apps.accounts.models import TelegramAccount, User
from apps.adminpanel.models import AdminAction, DailyStat
from apps.common.tts import EN_VOICES, UZ_VOICES
from apps.learning.models import DailySession, LearningProfile
from apps.quiz.models import GroupQuizParticipant, GroupQuizSession

_PENDING = DailySession.Status.PENDING
_COMPLETED = DailySession.Status.COMPLETED
PAGE_SIZE = 50


def _passed_q(qs):
    return qs.filter(
        status=_COMPLETED, total__gt=0, score__gte=F("total") * settings.EXAM_PASS_RATIO
    )


def overview(days: int = 30) -> dict:
    today = timezone.localdate()
    engaged = DailySession.objects.filter(date=today).exclude(status=_PENDING)
    profiles = LearningProfile.objects.filter(onboarded=True)
    trend = [
        {
            "date": s.date.isoformat(),
            "new_users": s.new_users,
            "active_users": s.active_users,
            "passed": s.passed,
            "accuracy": round(s.correct / s.answers * 100) if s.answers else 0,
        }
        for s in DailyStat.objects.filter(
            date__gte=today - datetime.timedelta(days=days)
        ).order_by("date")
    ]
    return {
        "today": {
            "new_users": User.objects.filter(date_joined__date=today).count(),
            "active": engaged.values("user").distinct().count(),
            "delivered": engaged.filter(delivered_at__isnull=False).count(),
            "completed": engaged.filter(status=_COMPLETED).count(),
            "passed": _passed_q(engaged).count(),
        },
        "totals": {
            "users": User.objects.count(),
            "onboarded": profiles.count(),
            "active": profiles.filter(is_active=True, user__telegram__blocked_bot=False).count(),
            "paused": DailySession.objects.filter(date=today, repeat=True).count(),
            "blocked": TelegramAccount.objects.filter(blocked_bot=True).count(),
        },
        "trend": trend,
        "recent_actions": recent_actions(),
    }


def recent_actions(limit: int = 10) -> list[dict]:
    """The audit trail, surfaced. Writes were already recorded; without this they
    were only visible by opening Django admin, which defeats the point."""
    return [
        {
            # localtime(): stored UTC would show an admin in Tashkent times 5h off
            "at": timezone.localtime(a.created_at).strftime("%d.%m %H:%M"),
            "admin": a.admin_telegram_id,
            "action": a.action,
            # deleted users leave no FK — the name was copied into the payload
            "target": (
                a.target_user.full_name if a.target_user else (a.payload or {}).get("name", "")
            ),
        }
        for a in AdminAction.objects.select_related("target_user")[:limit]
    ]


def user_list(q: str = "", status: str = "all", book: int | None = None, page: int = 1) -> dict:
    """Server-side search + filter + pagination. At 50k learners the panel must
    never pull the whole table."""
    qs = LearningProfile.objects.select_related(
        "user", "user__telegram", "current_book", "current_unit"
    )
    q = (q or "").strip()
    if q:
        cond = (
            Q(user__first_name__icontains=q)
            | Q(user__last_name__icontains=q)
            | Q(user__telegram__username__icontains=q)
        )
        if q.isdigit():
            cond |= Q(user__telegram__telegram_id=int(q))
        qs = qs.filter(cond)
    if status == "active":
        qs = qs.filter(is_active=True, user__telegram__blocked_bot=False)
    elif status == "blocked":
        qs = qs.filter(user__telegram__blocked_bot=True)
    elif status == "inactive":
        qs = qs.filter(is_active=False)
    elif status == "paused":
        qs = qs.filter(
            user__daily_sessions__date=timezone.localdate(),
            user__daily_sessions__repeat=True,
        )
    if book is not None:
        qs = qs.filter(current_book__number=book)

    total = qs.count()
    page = max(1, page)
    start = (page - 1) * PAGE_SIZE
    rows = [
        {
            "id": p.user_id,
            "name": p.user.full_name,
            "username": getattr(p.user.telegram, "username", ""),
            "telegram_id": getattr(p.user.telegram, "telegram_id", None),
            "blocked": getattr(p.user.telegram, "blocked_bot", False),
            "is_active": p.is_active,
            "onboarded": p.onboarded,
            "book": p.current_book.number if p.current_book else None,
            "unit": p.current_unit.number if p.current_unit else None,
            "words_per_session": p.words_per_session,
            "joined": timezone.localtime(p.user.date_joined).date().isoformat(),
        }
        for p in qs.order_by("-user__date_joined")[start:start + PAGE_SIZE]
    ]
    return {
        "results": rows,
        "total": total,
        "page": page,
        "pages": max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE),
    }


def user_detail(user_id: int) -> dict | None:
    """Everything the panel shows on one learner. Reuses build_dashboard so the
    admin sees exactly the charts the learner sees."""
    from apps.learning.services.dashboard import build_dashboard

    profile = (
        LearningProfile.objects.select_related(
            "user", "user__telegram", "current_book", "current_unit"
        )
        .filter(user_id=user_id)
        .first()
    )
    if profile is None:
        return None
    user = profile.user
    account = getattr(user, "telegram", None)
    today = timezone.localdate()
    sessions = [
        {
            "date": s.date.isoformat(),
            "status": s.status,
            "score": s.score,
            "total": s.total,
            "passed": s.passed,
            "repeat": s.repeat,
            "waived": s.waived,
        }
        for s in DailySession.objects.filter(user=user).order_by("-date")[:10]
    ]
    today_session = DailySession.objects.filter(user=user, date=today).first()
    today_words = (
        list(today_session.words.order_by("order").values_list("en", flat=True))
        if today_session
        else []
    )
    return {
        "id": user.id,
        "name": user.full_name,
        "username": getattr(account, "username", ""),
        "telegram_id": getattr(account, "telegram_id", None),
        "blocked": getattr(account, "blocked_bot", False),
        "joined": timezone.localtime(user.date_joined).date().isoformat(),
        "position": {
            "book": profile.current_book.number if profile.current_book else None,
            "unit": profile.current_unit.number if profile.current_unit else None,
        },
        "settings": {
            "words_per_session": profile.words_per_session,
            "study_weekdays": profile.study_weekdays,
            "morning_time": profile.morning_time.strftime("%H:%M"),
            "exam_time": profile.exam_time.strftime("%H:%M"),
            "audio_enabled": profile.audio_enabled,
            "audio_repeat": profile.audio_repeat,
            "en_voice": profile.en_voice,
            "uz_voice": profile.uz_voice,
            "nudges_enabled": profile.nudges_enabled,
            "speaking_enabled": profile.speaking_enabled,
            "is_active": profile.is_active,
        },
        # the panel edits every setting, so it needs the same catalogue the
        # learner's own settings screen uses
        "voices": {"en": EN_VOICES, "uz": UZ_VOICES},
        "sessions": sessions,
        "today_words": today_words,
        "dashboard": build_dashboard(user),
    }


def group_quizzes(page: int = 1) -> dict:
    qs = GroupQuizSession.objects.select_related("book").annotate(n=Count("participants"))
    total = qs.count()
    page = max(1, page)
    start = (page - 1) * PAGE_SIZE
    page_sessions = list(qs.order_by("-created_at")[start:start + PAGE_SIZE])
    # One query for every top scorer on the page, not one per session.
    top_by_session: dict[int, str] = {}
    for p in GroupQuizParticipant.objects.filter(session__in=page_sessions).order_by(
        "session_id", "-correct_count", "total_time"
    ):
        top_by_session.setdefault(p.session_id, p.full_name)
    rows = []
    for session in page_sessions:
        top = top_by_session.get(session.id, "")
        rows.append({
            "id": session.id,
            "chat_id": session.chat_id,
            "book": session.book.number if session.book else None,
            "status": session.status,
            "questions": session.question_count,
            "participants": session.n,
            "top": top,
            "created": session.created_at.date().isoformat(),
        })
    return {
        "results": rows, "total": total, "page": page,
        "pages": max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE),
    }


def word_stats(days: int = 14) -> dict:
    """`days` bounds the scan: unbounded, "hardest words" groups over every answer
    ever recorded (~18M rows/year at 50k learners) on each page load.
    ponytail: a window is enough for "what are people getting wrong lately"; if it
    ever needs the full history, roll word counters up nightly like DailyStat."""
    from apps.learning.models import ExamQuestion

    since = timezone.localdate() - datetime.timedelta(days=days)
    hardest = [
        {"en": r["word__en"], "uz": r["word__uz"], "wrong": r["wrong"]}
        for r in ExamQuestion.objects.filter(is_correct=False, daily_session__date__gte=since)
        .values("word__en", "word__uz")
        .annotate(wrong=Count("id"))
        .order_by("-wrong")[:20]
    ]
    by_unit = [
        {"book": r["current_book__number"], "unit": r["current_unit__number"], "learners": r["n"]}
        for r in LearningProfile.objects.filter(current_unit__isnull=False)
        .values("current_book__number", "current_unit__number")
        .annotate(n=Count("id"))
        .order_by("current_book__number", "current_unit__number")
    ]
    return {"hardest": hardest, "by_unit": by_unit}


def broadcast_list(limit: int = 20) -> list[dict]:
    from apps.adminpanel.models import Broadcast

    return [
        {
            "id": b.id,
            "mode": b.mode,
            "audience": b.audience if b.audience != "book" else f"book {b.audience_book}",
            "status": b.status,
            "total": b.total,
            "sent": b.sent,
            "blocked": b.blocked,
            "failed": b.failed,
            "at": timezone.localtime(b.created_at).strftime("%d.%m %H:%M"),
        }
        for b in Broadcast.objects.all()[:limit]
    ]
