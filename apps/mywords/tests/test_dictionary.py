import pytest

from apps.accounts.models import User
from apps.catalog.models import Book, Unit, Word
from apps.mywords.models import UserText, UserWord
from apps.mywords.services.dictionary import (
    add_words,
    lookup_catalog,
    my_words_payload,
    remove_words,
    set_translation,
)

pytestmark = pytest.mark.django_db


def _user(name="Learner"):
    return User.objects.create(first_name=name)


def _catalog_word(en="apple", uz="olma", **extra):
    book, _ = Book.objects.get_or_create(number=1, defaults={"title": "B1", "slug": "b1"})
    unit, _ = Unit.objects.get_or_create(book=book, number=1)
    defaults = {"uz": uz, "part_of_speech": "n.", "definition": "a fruit", "example": "An apple."}
    defaults.update(extra)
    return Word.objects.get_or_create(unit=unit, en=en, defaults=defaults)[0]


def test_lookup_catalog_is_case_insensitive():
    word = _catalog_word("Apple")
    assert lookup_catalog("  apple ") == word


def test_add_copies_catalog_fields_and_links_the_row():
    catalog = _catalog_word()
    user = _user()
    result = add_words(user, [{"en": "APPLE"}])
    assert result["pending"] == []
    word = result["added"][0]
    assert word.en == "apple"
    assert word.uz == "olma"
    assert word.part_of_speech == "n."
    assert word.catalog_word == catalog


def test_user_translation_wins_over_catalog():
    _catalog_word()
    word = add_words(_user(), [{"en": "apple", "uz": "mening olmam"}])["added"][0]
    assert word.uz == "mening olmam"


def test_unknown_word_without_uz_is_pending():
    result = add_words(_user(), [{"en": "dragonfruit"}])
    assert result["pending"] == ["dragonfruit"]
    assert result["added"][0].uz == ""


def test_duplicate_add_returns_existing_and_can_fill_pending_uz():
    user = _user()
    add_words(user, [{"en": "dragonfruit"}])
    result = add_words(user, [{"en": "dragonfruit", "uz": "ajdar mevasi"}])
    assert UserWord.objects.filter(user=user).count() == 1
    assert result["added"][0].uz == "ajdar mevasi"
    assert result["pending"] == []


def test_blank_and_overlong_entries_are_normalized():
    user = _user()
    result = add_words(user, [{"en": "   "}, {"en": "  Hello   World  "}])
    assert [w.en for w in result["added"]] == ["hello world"]


def test_set_translation_only_touches_own_words():
    user, other = _user(), _user("Other")
    word = add_words(user, [{"en": "dragonfruit"}])["added"][0]
    assert set_translation(other, word.pk, "x") is None
    assert set_translation(user, word.pk, " ajdar ").uz == "ajdar"


def test_remove_words_only_deletes_own():
    user, other = _user(), _user("Other")
    mine = add_words(user, [{"en": "one"}])["added"][0]
    theirs = add_words(other, [{"en": "one"}])["added"][0]
    assert remove_words(user, [mine.pk, theirs.pk]) == 1
    assert UserWord.objects.filter(pk=theirs.pk).exists()


def test_payload_uses_catalog_id_when_linked_and_u_prefix_otherwise():
    _catalog_word()
    user = _user()
    add_words(user, [{"en": "apple"}, {"en": "dragonfruit", "uz": "ajdar mevasi"}])
    payloads = {p["en"]: p for p in my_words_payload(user)}
    assert isinstance(payloads["apple"]["id"], int)
    assert str(payloads["dragonfruit"]["id"]).startswith("u")
    assert payloads["apple"]["pending"] is False
    assert payloads["dragonfruit"]["my_id"]


def test_source_text_is_recorded_and_survives_text_deletion():
    user = _user()
    text = UserText.objects.create(user=user, title="T", content="dragonfruit is rare")
    word = add_words(user, [{"en": "dragonfruit"}], source_text=text)["added"][0]
    assert word.source_text == text
    text.delete()
    word.refresh_from_db()
    assert word.source_text is None
