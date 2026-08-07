from unittest.mock import patch

import pytest

from apps.catalog.models import Book, Unit, Word

pytestmark = pytest.mark.django_db


@pytest.fixture
def word():
    book = Book.objects.create(number=1, title="B1", slug="b1")
    unit = Unit.objects.create(book=book, number=1)
    return Word.objects.create(unit=unit, en="apple", uz="olma", order=1)


def test_word_audio_uses_the_requested_voice(client, word):
    """The Mini App sends the voice from settings — it must reach the synthesizer,
    else every clip comes back in the server default."""
    with patch("apps.learning.services.audio.word_audio", return_value=b"MP3") as synth:
        r = client.get(f"/webapp/api/word-audio/{word.id}/?voice=en-GB-RyanNeural")
    assert r.status_code == 200
    assert r.content == b"MP3"
    assert synth.call_args.args[1] == "en-GB-RyanNeural"


def test_word_audio_rejects_unknown_voice(client, word):
    assert client.get(f"/webapp/api/word-audio/{word.id}/?voice=nope").status_code == 400
    # an EN voice is not valid for the Uzbek translation
    bad = client.get(f"/webapp/api/word-audio/{word.id}/?lang=uz&voice=en-US-AriaNeural")
    assert bad.status_code == 400
    assert client.get(f"/webapp/api/word-audio/{word.id}/?lang=xx").status_code == 400


def test_word_audio_speaks_the_uzbek_translation(client, word):
    """Tapping the translation reads it in the learner's Uzbek voice."""
    with patch("apps.learning.services.audio.word_audio", return_value=b"UZ") as synth:
        r = client.get(f"/webapp/api/word-audio/{word.id}/?lang=uz&voice=uz-UZ-SardorNeural")
    assert r.status_code == 200 and r.content == b"UZ"
    assert synth.call_args.args[1:] == ("uz-UZ-SardorNeural", "uz")
