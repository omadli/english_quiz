"""Personal dictionary: add/lookup/remove words, payloads for the Mini App games.

The payload mirrors catalog's `_word_payload` shape so the SPA's `gameMenu`
(and `wordCard`) take these words unchanged. `id` is the linked catalog word's
id when there is one (image/audio routes keep working) and the string "u<pk>"
otherwise — the client falls back to browser TTS for those.
"""

from __future__ import annotations

from apps.catalog.models import Word
from apps.mywords.models import UserText, UserWord

MAX_EN_LEN = 100
MAX_UZ_LEN = 255


def lookup_catalog(en: str) -> Word | None:
    return (
        Word.objects.filter(en__iexact=en.strip())
        .select_related("unit__book")
        .order_by("unit__book__number", "unit__number", "order")
        .first()
    )


def normalize_en(en: str) -> str:
    return " ".join(en.strip().lower().split())[:MAX_EN_LEN]


def add_words(user, items: list[dict], source_text: UserText | None = None) -> dict:
    """Add words to the user's dictionary; returns {"added": [UserWord], "pending": [en]}.

    Catalog fields are copied on first create only; a `uz` the user typed wins
    over the catalog translation. Duplicates (same `en`) are returned untouched
    unless the item supplies a `uz` for a still-pending entry.
    """
    added: list[UserWord] = []
    pending: list[str] = []
    for item in items:
        en = normalize_en(str(item.get("en", "")))
        if not en:
            continue
        uz = str(item.get("uz", "") or "").strip()[:MAX_UZ_LEN]
        existing = UserWord.objects.filter(user=user, en=en).first()
        if existing is not None:
            if uz and not existing.uz:
                existing.uz = uz
                existing.save(update_fields=["uz", "updated_at"])
            added.append(existing)
            if not existing.uz:
                pending.append(en)
            continue
        catalog = lookup_catalog(en)
        word = UserWord.objects.create(
            user=user,
            en=en,
            uz=uz or (catalog.uz if catalog else ""),
            part_of_speech=catalog.part_of_speech if catalog else "",
            definition=catalog.definition if catalog else "",
            example=catalog.example if catalog else "",
            catalog_word=catalog,
            source_text=source_text,
        )
        added.append(word)
        if not word.uz:
            pending.append(en)
    return {"added": added, "pending": pending}


def set_translation(user, word_id: int, uz: str) -> UserWord | None:
    word = UserWord.objects.filter(user=user, pk=word_id).first()
    if word is None:
        return None
    word.uz = uz.strip()[:MAX_UZ_LEN]
    word.save(update_fields=["uz", "updated_at"])
    return word


def remove_words(user, ids: list[int]) -> int:
    deleted, _ = UserWord.objects.filter(user=user, pk__in=ids).delete()
    return deleted


def word_payload(word: UserWord) -> dict:
    catalog = word.catalog_word
    return {
        "id": catalog.id if catalog else f"u{word.pk}",
        "my_id": word.pk,
        "en": word.en,
        "uz": word.uz,
        "part_of_speech": word.part_of_speech,
        "pronunciation": catalog.pronunciation if catalog else "",
        "definition": word.definition,
        "example": word.example,
        "image": catalog.image.url if catalog and catalog.image else None,
        "pending": not word.uz,
    }


def my_words_payload(user) -> list[dict]:
    words = UserWord.objects.filter(user=user).select_related("catalog_word")
    return [word_payload(w) for w in words]
