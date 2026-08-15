import datetime

import pytest
from django.utils import timezone

from apps.accounts.models import User
from apps.catalog.models import Book, Unit, Word
from apps.learning.models import DailySession, SessionWord, WordProgress
from apps.learning.services.exam import build_questions, select_exam_words

pytestmark = pytest.mark.django_db


@pytest.fixture
def book_words():
    book = Book.objects.create(number=1, title="B1", slug="b1")
    unit = Unit.objects.create(book=book, number=1)
    words = [
        Word.objects.create(unit=unit, en=f"w{i}", uz=f"uz{i}", definition=f"def {i}",
                            part_of_speech="n.", order=i)
        for i in range(1, 7)
    ]
    return book, unit, words


def test_build_questions_round_robin_types(book_words):
    _, _, words = book_words
    qs = build_questions(words[:3])
    assert [q["question_type"] for q in qs] == ["en_uz", "uz_en", "def_word"]


def test_build_questions_options_have_correct_and_are_distinct(book_words):
    _, _, words = book_words
    qs = build_questions(words[:4])
    for q in qs:
        assert len(q["options"]) == 4
        assert len(set(q["options"])) == 4  # distinct
        assert q["options"][q["correct_option"]] is not None
        # correct value is at the correct_option index
        assert 0 <= q["correct_option"] < 4


def test_en_uz_correct_option_is_the_uz_translation(book_words):
    _, _, words = book_words
    q = build_questions([words[0]])[0]  # index 0 → en_uz
    assert q["question_type"] == "en_uz"
    assert q["options"][q["correct_option"]] == words[0].uz


def test_build_questions_respects_type_filter(book_words):
    from apps.learning.services.exam import build_questions
    _, _, words = book_words
    qs = build_questions(words[:4], types=["en_uz"])
    assert {q["question_type"] for q in qs} == {"en_uz"}


def test_select_exam_words_is_only_the_days_words(book_words):
    """SRS-due words must NOT be folded in — that doubled the daily exam."""
    _, unit, words = book_words
    user = User.objects.create(first_name="T")
    session = DailySession.objects.create(user=user, date=timezone.now().date())
    for i, w in enumerate(words[:2], start=1):  # day words: w1, w2
        SessionWord.objects.create(daily_session=session, word=w, order=i)
    WordProgress.objects.create(  # a due review word — no longer pulled into the exam
        user=user, word=words[4], status=WordProgress.Status.LEARNING,
        next_review=timezone.now().date() - datetime.timedelta(days=1),
    )
    assert [w.en for w in select_exam_words(session)] == ["w1", "w2"]


def test_def_word_prompt_does_not_spell_the_answer(book_words):
    _, _, words = book_words
    word = words[0]
    word.definition = f"A {word.en} is what {word.en}s do."
    word.save(update_fields=["definition"])
    q = build_questions([word], types=["def_word"])[0]
    assert word.en not in q["prompt"] and "…" in q["prompt"]


def test_hint_definition_masks_derived_forms_but_not_lookalikes(book_words):
    _, unit, _ = book_words
    agree = Word.objects.create(
        unit=unit, en="agree", uz="rozi", order=20,
        definition="If you agree, you reach an agreement by agreeing — not aggressively.",
    )
    hint = agree.hint_definition
    assert "agree" not in hint and "agreement" not in hint and "agreeing" not in hint
    assert "aggressively" in hint  # a different word that merely starts alike survives

    be = Word.objects.create(
        unit=unit, en="be", uz="bo'lmoq", order=21,
        definition="To be before the others; being first.",
    )
    # short words take inflections only ("being"), never any word that merely
    # starts with them — otherwise "be" would swallow "before"
    assert "before" in be.hint_definition and "being" not in be.hint_definition
