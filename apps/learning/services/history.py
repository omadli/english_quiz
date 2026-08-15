"""Exam history — every attempt, what it asked, and where it went wrong.

All of it is derived from `ExamQuestion` rows that are written anyway; the Mini
App exam adds `section`/`answer_text`/`duration_ms` per answer. Older bot-poll
rows have none of those, so they render as one unlabelled section with no times —
the history has to show them, not hide them.
"""

from zoneinfo import ZoneInfo

from django.conf import settings
from django.db.models import Count, F, Max, Q, Sum
from django.utils import timezone

from apps.catalog.models import Word
from apps.learning.models import DailySession, ExamQuestion, WordProgress

SECTION_LABEL = {
    "quiz": "Test",
    "writing": "Yozish",
    "listening": "Tinglash",
    "speaking": "Gapirish",
    "": "Test",  # bot-poll rows, written before sections existed
}
_ORDER = ["quiz", "writing", "listening", "speaking", ""]


def _tz(user) -> ZoneInfo:
    profile = getattr(user, "learning_profile", None)
    return ZoneInfo(profile.timezone if profile else "Asia/Tashkent")


def _local_time(dt, tz: ZoneInfo) -> str | None:
    return dt.astimezone(tz).strftime("%H:%M") if dt else None


def _sections(rows: list[dict]) -> list[dict]:
    """Per-section correct/total/time, in exam order — 'listeningdan ko'p xatomi,
    writingdanmi?' is the whole point of keeping `section`."""
    by_kind = {r["section"] or "": r for r in rows}
    out = []
    for kind in _ORDER:
        r = by_kind.get(kind)
        if not r:
            continue
        out.append({
            "kind": kind,
            "label": SECTION_LABEL.get(kind, kind),
            "correct": r["correct"],
            "total": r["total"],
            "wrong": r["total"] - r["correct"],
            "ms": r["ms"] or 0,
        })
    return out


def _summary(session: DailySession, rows: list[dict], tz: ZoneInfo) -> dict:
    total = sum(r["total"] for r in rows)
    correct = sum(r["correct"] for r in rows)
    return {
        "session_id": session.id,
        "date": session.date.isoformat(),
        "time": _local_time(session.completed_at, tz),
        "book": session.unit.book.number if session.unit_id else None,
        "unit": session.unit.number if session.unit_id else None,
        "score": correct,
        "total": total,
        "pct": round(correct / total * 100) if total else 0,
        "passed": session.passed,
        "late": session.completed_late,
        "ms": sum(r["ms"] or 0 for r in rows),
        "sections": _sections(rows),
    }


def _grouped(session_ids) -> dict[int, list[dict]]:
    rows = (
        ExamQuestion.objects.filter(daily_session_id__in=session_ids, is_correct__isnull=False)
        .values("daily_session_id", "section")
        .annotate(
            total=Count("id"),
            correct=Count("id", filter=Q(is_correct=True)),
            ms=Sum("duration_ms"),
        )
    )
    out: dict[int, list[dict]] = {}
    for r in rows:
        out.setdefault(r["daily_session_id"], []).append(r)
    return out


def exam_history(user, limit: int = 30) -> list[dict]:
    """One row per answered exam, newest first.

    A day whose polls all expired unanswered has nothing to show word by word, so
    it isn't listed here — the dashboard's activity strip is where a missed or
    part-done day shows up."""
    sessions = list(
        DailySession.objects.filter(user=user, questions__is_correct__isnull=False)
        .select_related("unit__book")
        .distinct()
        .order_by("-date")[:limit]
    )
    if not sessions:
        return []
    grouped = _grouped([s.id for s in sessions])
    tz = _tz(user)  # resolved once, not per row
    return [_summary(s, grouped.get(s.id, []), tz) for s in sessions]


def exam_detail(user, session_id: int) -> dict | None:
    """One exam, word by word: which section asked it, what the learner answered,
    how long they took."""
    session = (
        DailySession.objects.filter(user=user, id=session_id)
        .select_related("unit__book")
        .first()
    )
    if session is None:
        return None
    questions = list(
        ExamQuestion.objects.filter(daily_session=session, is_correct__isnull=False)
        .select_related("word")
        .order_by("id")
    )
    if not questions:
        return None

    words: dict[int, dict] = {}
    sections: dict[str, dict] = {}  # rolled up from the rows in hand, not a second query
    for q in questions:
        kind = q.section or ""
        entry = words.setdefault(q.word_id, {
            "en": q.word.en, "uz": q.word.uz, "ms": 0, "wrong": 0, "answers": [],
        })
        entry["answers"].append({
            "kind": kind,
            "label": SECTION_LABEL.get(kind, kind),
            "correct": bool(q.is_correct),
            "answer": q.answer_text,
            "ms": q.duration_ms or 0,
        })
        entry["ms"] += q.duration_ms or 0
        entry["wrong"] += 0 if q.is_correct else 1
        s = sections.setdefault(kind, {"section": kind, "total": 0, "correct": 0, "ms": 0})
        s["total"] += 1
        s["correct"] += 1 if q.is_correct else 0
        s["ms"] += q.duration_ms or 0

    # Wrong words first — that's what the learner opened this screen for.
    ordered = sorted(words.values(), key=lambda w: (-w["wrong"], w["en"]))
    return {**_summary(session, list(sections.values()), _tz(user)), "words": ordered}


def review_words(user, limit: int = 40) -> list[tuple[Word, int, bool]]:
    """What Takrorlash offers: (word, times missed, is_due).

    Two sources, because the exam now covers only the day's own words:
    1. words missed in an exam — `wrong` counts the EXAMS they were missed in, not
       the questions (one word can be missed in quiz AND writing on the same day);
    2. SRS-due words, capped by `EXAM_REVIEW_CAP` — this is the only path back for
       words of a day the learner never submitted (`decay._resurrect_words` sets
       `next_review=today` for them), plus normal spaced repetition.

    ponytail: a missed word stays listed even after later correct answers — the
    count and the ordering carry the signal. Filter on last-answer-wrong if the
    list ever gets unwieldy."""
    rows = list(
        ExamQuestion.objects.filter(daily_session__user=user, is_correct=False)
        .values("word_id")
        .annotate(wrong=Count("daily_session", distinct=True), last=Max("answered_at"))
        # nulls_last: bot-poll rows can have no answered_at, and Postgres would
        # otherwise sort those undated words to the top.
        .order_by("-wrong", F("last").desc(nulls_last=True))[:limit]
    )
    missed_ids = [r["word_id"] for r in rows]
    today = timezone.now().astimezone(_tz(user)).date()  # the learner's day, not the server's
    due = list(
        Word.objects.filter(progress__user=user, progress__next_review__lte=today)
        .exclude(progress__status=WordProgress.Status.NEW)
        .exclude(pk__in=missed_ids)
        .distinct()
        .order_by("progress__next_review")[: settings.EXAM_REVIEW_CAP]
    )
    words = {w.id: w for w in Word.objects.filter(id__in=missed_ids)}
    out = [(words[r["word_id"]], r["wrong"], False) for r in rows if r["word_id"] in words]
    return out + [(w, 0, True) for w in due]
