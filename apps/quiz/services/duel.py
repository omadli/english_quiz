"""1v1 duels: create a frozen question set, join by token, record both scores.

The question dicts are stored as plain JSON (prompt/options/correct_option/
explanation) — the exact shape the bot's personal-quiz poll loop consumes —
so both players answer identical polls.
"""

from __future__ import annotations

import secrets

from apps.catalog.models import Book, Unit
from apps.learning.services.exam import build_questions
from apps.quiz.models import Duel
from apps.quiz.services.questions import sample_words

DUEL_COUNT = 10
DUEL_INTERVAL = 30


def _serialize(questions: list[dict]) -> list[dict]:
    return [
        {
            "prompt": q["prompt"],
            "options": q["options"],
            "correct_option": q["correct_option"],
            "explanation": q["explanation"],
        }
        for q in questions
    ]


def create_duel(telegram_id: int, name: str, book_id: int, count: int = DUEL_COUNT) -> Duel | None:
    # Fetch the Book instance (not just the id) so duel.book is cached on the
    # returned object — the async bot handler may not lazy-load relations.
    book = Book.objects.filter(pk=book_id).first()
    if book is None:
        return None
    unit_ids = list(Unit.objects.filter(book=book).values_list("pk", flat=True))
    words = sample_words(unit_ids, count)
    if len(words) < 4:  # distractors need company
        return None
    questions = build_questions(words)
    return Duel.objects.create(
        token=secrets.token_urlsafe(8)[:12],
        challenger_telegram_id=telegram_id,
        challenger_name=name[:128],
        book=book,
        questions=_serialize(questions),
        interval_seconds=DUEL_INTERVAL,
    )


def join_duel(token: str, telegram_id: int, name: str) -> tuple[Duel | None, str]:
    """Attach the opponent. Returns (duel, "") or (None | duel, error_code).

    Error codes: "missing", "own", "taken", "finished".
    """
    duel = Duel.objects.filter(token=token).select_related("book").first()
    if duel is None:
        return None, "missing"
    if duel.challenger_telegram_id == telegram_id:
        return duel, "own"
    if duel.status == Duel.Status.FINISHED:
        return duel, "finished"
    if duel.opponent_telegram_id and duel.opponent_telegram_id != telegram_id:
        return duel, "taken"
    duel.opponent_telegram_id = telegram_id
    duel.opponent_name = name[:128]
    duel.save(update_fields=["opponent_telegram_id", "opponent_name", "updated_at"])
    return duel, ""


def record_score(duel_id: int, telegram_id: int, score: int) -> Duel:
    """Store one player's score; the duel finishes when both are in."""
    duel = Duel.objects.select_related("book").get(pk=duel_id)
    if telegram_id == duel.challenger_telegram_id:
        duel.challenger_score = score
    elif telegram_id == duel.opponent_telegram_id:
        duel.opponent_score = score
    if duel.challenger_score is not None and duel.opponent_score is not None:
        duel.status = Duel.Status.FINISHED
    duel.save()
    return duel


def result_line(duel: Duel) -> str:
    """One-line outcome: winner name or a draw. Call only on a finished duel."""
    c, o = duel.challenger_score or 0, duel.opponent_score or 0
    if c == o:
        return f"🤝 Durrang: {c}:{o}"
    winner = duel.challenger_name if c > o else duel.opponent_name
    return f"🏆 G'olib: {winner} ({max(c, o)}:{min(c, o)})"
