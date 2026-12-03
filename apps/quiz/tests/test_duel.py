import pytest

from apps.catalog.models import Book, Unit, Word
from apps.quiz.models import Duel
from apps.quiz.services.duel import create_duel, join_duel, record_score, result_line

pytestmark = pytest.mark.django_db


def _seed(word_count=6):
    book = Book.objects.create(number=1, title="B1", slug="b1")
    unit = Unit.objects.create(book=book, number=1)
    for i in range(1, word_count + 1):
        Word.objects.create(unit=unit, en=f"w{i}", uz=f"u{i}", order=i)
    return book


def test_create_freezes_a_full_question_set():
    book = _seed()
    duel = create_duel(42, "Alice", book.pk)
    assert duel.status == Duel.Status.OPEN
    assert duel.token
    assert len(duel.questions) == 6  # whole pool when smaller than DUEL_COUNT
    q = duel.questions[0]
    assert set(q) == {"prompt", "options", "correct_option", "explanation"}
    assert q["options"][q["correct_option"]] in {f"u{i}" for i in range(1, 7)} | {
        f"w{i}" for i in range(1, 7)
    }


def test_relations_are_cached_for_async_handlers(django_assert_num_queries):
    """The bot handler reads duel.book in async context, where a lazy FK load
    raises — every service return must carry the relation pre-cached."""
    book = _seed()
    duel = create_duel(42, "Alice", book.pk)
    with django_assert_num_queries(0):
        assert duel.book.title == "B1"
    join_duel(duel.token, 77, "Bob")
    duel = record_score(duel.pk, 42, 5)
    with django_assert_num_queries(0):
        assert duel.book.title == "B1"


def test_create_needs_at_least_four_words():
    book = _seed(word_count=3)
    assert create_duel(42, "Alice", book.pk) is None


def test_join_paths():
    book = _seed()
    duel = create_duel(42, "Alice", book.pk)

    missing, err = join_duel("nope", 77, "Bob")
    assert (missing, err) == (None, "missing")

    _, err = join_duel(duel.token, 42, "Alice")
    assert err == "own"

    joined, err = join_duel(duel.token, 77, "Bob")
    assert err == ""
    assert joined.opponent_telegram_id == 77

    _, err = join_duel(duel.token, 99, "Eve")
    assert err == "taken"

    _, err = join_duel(duel.token, 77, "Bob")  # the opponent may re-enter
    assert err == ""


def test_record_score_finishes_when_both_played():
    book = _seed()
    duel = create_duel(42, "Alice", book.pk)
    join_duel(duel.token, 77, "Bob")

    duel = record_score(duel.pk, 42, 5)
    assert duel.status == Duel.Status.OPEN

    duel = record_score(duel.pk, 77, 3)
    assert duel.status == Duel.Status.FINISHED
    assert (duel.challenger_score, duel.opponent_score) == (5, 3)
    assert "Alice" in result_line(duel)


def test_result_line_draw():
    book = _seed()
    duel = create_duel(42, "Alice", book.pk)
    join_duel(duel.token, 77, "Bob")
    record_score(duel.pk, 42, 4)
    duel = record_score(duel.pk, 77, 4)
    assert "Durrang" in result_line(duel)


def test_finished_duel_rejects_new_joiners():
    book = _seed()
    duel = create_duel(42, "Alice", book.pk)
    join_duel(duel.token, 77, "Bob")
    record_score(duel.pk, 42, 1)
    record_score(duel.pk, 77, 2)
    _, err = join_duel(duel.token, 99, "Eve")
    assert err == "finished"
