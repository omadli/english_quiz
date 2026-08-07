from __future__ import annotations

import logging
from io import BytesIO
from pathlib import Path

from django.conf import settings
from pydub import AudioSegment

from apps.catalog.models import Word
from apps.common.tts import get_tts_provider

logger = logging.getLogger(__name__)

_GAP_WORD_MS = 700   # silence between two words
_GAP_EN_UZ_MS = 300  # silence between the EN block and its UZ translation


def _seg_path(word: Word, lang: str, voice: str) -> Path:
    # ponytail: one file per (lang, voice, word) — a word played in 3 voices is stored
    # 3 times (~25KB each). Only words actually delivered/tapped are ever written, and
    # the daily-audio builder shares these exact files, so this stays small in practice.
    # If it ever doesn't: a cron deleting files untouched for N days, no code changes.
    return Path(settings.MEDIA_ROOT) / "audio" / "seg" / lang / voice / f"{word.id}.mp3"


def _tts_bytes(text: str, lang: str, voice: str) -> tuple[bytes | None, bool]:
    """(audio, in_the_requested_voice). On provider failure EN degrades to gTTS —
    a DIFFERENT voice, so the caller must not cache it: one transient edge-tts
    error would otherwise pin that word to the gTTS voice forever, and the user
    hears their chosen voice everywhere except the words that happened to fail."""
    try:
        return get_tts_provider().synthesize(text, lang=lang, voice=voice), True
    except Exception as exc:  # noqa: BLE001 — degrade, never crash the delivery
        logger.warning("tts failed lang=%s voice=%s: %s", lang, voice, exc)
        if lang == "en":
            from apps.common.tts import GTTSProvider

            try:
                return GTTSProvider().synthesize(text, lang="en"), False
            except Exception as exc2:  # noqa: BLE001
                logger.warning("gTTS fallback failed: %s", exc2)
        return None, False


def _cache(path: Path, data: bytes, exact: bool) -> None:
    if not exact:
        return  # wrong voice — serve it once, never keep it
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def _segment(word: Word, lang: str, voice: str, text: str) -> AudioSegment | None:
    path = _seg_path(word, lang, voice)
    if path.exists():
        return AudioSegment.from_file(path)
    data, exact = _tts_bytes(text, lang, voice)
    if data is None:
        return None
    _cache(path, data, exact)
    return AudioSegment.from_file(BytesIO(data), format="mp3")


_SAMPLE_TEXT = {
    "en": "Hello! This is a sample of this voice.",
    "uz": "Salom! Bu — shu ovozning namunasi.",
}


def voice_sample(voice: str, lang: str) -> bytes | None:
    """A short cached sample clip for a voice, so users can hear it before choosing."""
    path = Path(settings.MEDIA_ROOT) / "audio" / "samples" / f"{lang}_{voice}.mp3"
    if path.exists():
        return path.read_bytes()
    data, exact = _tts_bytes(_SAMPLE_TEXT.get(lang, _SAMPLE_TEXT["en"]), lang, voice)
    if data is None:
        return None
    _cache(path, data, exact)
    return data


def word_audio(word: Word, voice: str, lang: str = "en") -> bytes | None:
    """Cached single-word clip for the Mini App (EN pronunciation or the UZ
    translation). Reuses the per-word seg cache, so it warms the same files the
    daily-audio builder uses."""
    path = _seg_path(word, lang, voice)
    if path.exists():
        return path.read_bytes()
    text = word.uz if lang == "uz" else word.en
    if not text:
        return None
    data, exact = _tts_bytes(text, lang, voice)
    if data is None:
        return None
    _cache(path, data, exact)
    return data


def _export(combined: AudioSegment) -> bytes:
    buf = BytesIO()
    combined.export(buf, format="mp3")
    return buf.getvalue()


def build_daily_audio(words: list[Word], en_voice: str, uz_voice: str, repeat: int) -> bytes:
    """One MP3 for the day: per word `EN×repeat` (+300ms) `UZ`, words joined by 700ms."""
    segs: list[AudioSegment] = []
    for word in words:
        en = _segment(word, "en", en_voice, word.en)
        if en is None:
            continue
        piece = en * max(1, repeat)
        uz = _segment(word, "uz", uz_voice, word.uz)
        if uz is not None:
            piece = piece + AudioSegment.silent(duration=_GAP_EN_UZ_MS) + uz
        segs.append(piece)
    if not segs:
        return _export(AudioSegment.silent(duration=100))
    combined = segs[0]
    for piece in segs[1:]:
        combined = combined + AudioSegment.silent(duration=_GAP_WORD_MS) + piece
    return _export(combined)
