"""Sectioned Mini App exam (Quiz → Writing → Listening → Speaking).

The server grades: the client submits the answer TEXT it chose/typed/said, never
"correct/wrong", so it can't be faked. Grading reuses SM-2 (`grade_answer`, once
per word) and `finalize_exam` so streaks/dashboards/reports/leaderboard stay
consistent with the bot-poll exam.
"""

import datetime
import random
from zoneinfo import ZoneInfo

from django.conf import settings
from django.utils import timezone

from apps.catalog.models import Word
from apps.learning.models import DailySession, ExamQuestion
from apps.learning.services.exam import _distractors, select_exam_words
from apps.learning.services.progress import mark_learned
from apps.learning.services.report import finalize_exam
from apps.learning.services.srs import grade_answer

_PUNCT = str.maketrans("", "", ".,;:!?\"'`()[]{}—–-/\\")
# section name -> (ExamQuestion type for the record, the Word field that is the answer)
_KIND_TYPE = {
    "quiz": ExamQuestion.QType.EN_UZ,
    "listening": ExamQuestion.QType.EN_UZ,
    "writing": ExamQuestion.QType.UZ_EN,
    "speaking": ExamQuestion.QType.UZ_EN,
}
_ANSWER_FIELD = {"quiz": "uz", "listening": "uz", "writing": "en", "speaking": "en"}


def _norm(s: str) -> str:
    return " ".join((s or "").lower().translate(_PUNCT).split())


def _mcq(word: Word, field: str) -> list[str]:
    opts = [getattr(word, field), *_distractors(word, field, 3)]
    random.shuffle(opts)
    return opts


def open_exam_sessions(profile) -> list[tuple[str, DailySession]]:
    """(kind, session) for today's exam plus yesterday's makeup — both only if
    still unfinished. Yesterday's is the missed-exam second chance: submitting it
    marks that day COMPLETED, so the streak heals (finalize keys off session.date).

    Shared by the Mini App API and the bot's exam button so both agree on what
    "you have an exam waiting" means."""
    today = timezone.now().astimezone(ZoneInfo(profile.timezone)).date()
    yesterday = today - datetime.timedelta(days=1)
    by_date = {
        s.date: s
        for s in DailySession.objects.filter(
            user=profile.user, date__in=[today, yesterday]
        ).exclude(status=DailySession.Status.COMPLETED)
    }
    out = []
    if today in by_date:
        out.append(("today", by_date[today]))
    if yesterday in by_date:
        out.append(("makeup", by_date[yesterday]))
    return out


def build_exam(session: DailySession, profile) -> dict:
    """The sectioned exam payload for the Mini App (no correct answers leaked).

    Sizes scale to the day's words: quiz covers EVERY word, writing and listening
    each cover half (rounded DOWN — an 11-question day beats a 13-question one).
    So 10 words → 10 + 5 + 5 = 20 questions, 5 words → 5 + 2 + 2 = 9.
    Speaking is opt-in and adds a fourth half on top: 10 words → 25, not 20."""
    words = select_exam_words(session)
    if not words:
        return {"sections": []}
    half = max(1, len(words) // 2)

    def sample(n: int) -> list[Word]:
        return random.sample(words, min(n, len(words)))

    quiz_words = list(words)
    random.shuffle(quiz_words)  # don't quiz in delivery order

    sections = [
        {"kind": "quiz", "questions": [
            {"word_id": w.id, "en": w.en, "pos": w.part_of_speech,
             "ipa": w.pronunciation, "options": _mcq(w, "uz")}
            for w in quiz_words
        ]},
        {"kind": "writing", "questions": [
            {"word_id": w.id, "uz": w.uz, "definition": w.hint_definition,
             "len": len(w.en), "first": w.en[:1]}
            for w in sample(half)
        ]},
        {"kind": "listening", "questions": [
            {"word_id": w.id, "en": w.en, "options": _mcq(w, "uz")}
            for w in sample(half)
        ]},
    ]
    if profile and profile.speaking_enabled:
        sections.append({"kind": "speaking", "questions": [
            {"word_id": w.id, "en": w.en, "uz": w.uz, "ipa": w.pronunciation}
            for w in sample(half)
        ]})
    return {"sections": sections}


def _result(session: DailySession) -> dict:
    """`passed` drives the pacing gate — the app must show it, or a learner whose
    words repeat tomorrow has no idea why."""
    return {
        "score": session.score or 0,
        "total": session.total or 0,
        "passed": session.passed,
        "pass_pct": round(settings.EXAM_PASS_RATIO * 100),
    }


def _ms(value) -> int | None:
    """Per-question time comes from the client — clamp it (0…1h) so a wrong clock
    or a hand-crafted request can't poison the history stats."""
    try:
        return min(max(int(value), 0), 3_600_000)
    except (TypeError, ValueError):
        return None


def _check(word: Word, kind: str, answer: str) -> bool:
    target = _norm(getattr(word, _ANSWER_FIELD[kind]))
    got = _norm(answer)
    if not target:
        return False
    if kind == "speaking":  # ASR is fuzzy — accept if the word is heard within the phrase
        return target in got or got in target
    return got == target


def submit_exam(session: DailySession, answers: list[dict]) -> dict:
    """Grade the Mini App exam server-side, apply SM-2 per word, finalize the session."""
    if session.status == DailySession.Status.COMPLETED:
        return {**_result(session), "already": True}

    words = {w.id: w for w in Word.objects.filter(id__in={a.get("word_id") for a in answers})}
    per_word: dict[int, list[bool]] = {}
    for a in answers:
        word = words.get(a.get("word_id"))
        kind = a.get("kind")
        if word is None or kind not in _ANSWER_FIELD:
            continue
        given = str(a.get("answer", ""))
        correct = _check(word, kind, given)
        ExamQuestion.objects.update_or_create(
            poll_id=f"app:{session.id}:{kind}:{word.id}",
            defaults={
                "daily_session": session, "word": word, "question_type": _KIND_TYPE[kind],
                "options": [], "correct_option": 0, "chosen_option": 0 if correct else 1,
                "is_correct": correct, "answered_at": timezone.now(),
                "section": kind, "answer_text": given[:200], "duration_ms": _ms(a.get("ms")),
            },
        )
        per_word.setdefault(word.id, []).append(correct)

    for wid, results in per_word.items():  # SM-2 once per word (correct iff right in every section)
        grade_answer(session.user, words[wid], all(results))

    # Completing the exam marks today's words 'learned' (same as the bot quiz),
    # so an early daytime attempt lifts the task to 'learned' status.
    mark_learned(session.user, list(per_word.keys()))

    # Count the ROWS, not the posted answers: a client that posts the same
    # (word, section) twice writes one row (poll_id is unique), and an inflated
    # total would make the report's score disagree with the history screen.
    session.total = ExamQuestion.objects.filter(daily_session=session).count()
    session.save(update_fields=["total", "updated_at"])
    finalize_exam(session)  # recomputes score from is_correct + COMPLETED + report + streak
    session.refresh_from_db()
    return _result(session)
