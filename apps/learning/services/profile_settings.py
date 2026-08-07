"""Learner-settings validation at the trust boundary.

Three callers now write these fields — the Mini App profile screen, a guardian
editing a ward, and an admin editing anyone — so the rules live here rather than
as a private helper inside one app's views module."""

import datetime

from apps.common.tts import EN_VOICES, UZ_VOICES


def _as_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _parse_hhmm(value):
    if not isinstance(value, str):
        return None
    try:
        return datetime.datetime.strptime(value.strip(), "%H:%M").time()
    except ValueError:
        return None


def clean_settings(payload: dict) -> dict:
    """Validate/coerce incoming settings — drop anything invalid."""
    updates = {}
    wps = _as_int(payload.get("words_per_session")) if "words_per_session" in payload else None
    if wps is not None and 1 <= wps <= 50:
        updates["words_per_session"] = wps
    rep = _as_int(payload.get("audio_repeat")) if "audio_repeat" in payload else None
    if rep is not None and 1 <= rep <= 5:
        updates["audio_repeat"] = rep
    if isinstance(payload.get("study_weekdays"), list):
        updates["study_weekdays"] = sorted(
            {d for d in payload["study_weekdays"] if isinstance(d, int) and 0 <= d <= 6}
        )
    for key in ("morning_time", "exam_time"):
        if key in payload:
            parsed = _parse_hhmm(payload[key])
            if parsed is not None:
                updates[key] = parsed
    for key in ("audio_enabled", "nudges_enabled", "speaking_enabled"):
        if key in payload:
            updates[key] = bool(payload[key])
    if payload.get("en_voice") in {v[0] for v in EN_VOICES}:
        updates["en_voice"] = payload["en_voice"]
    if payload.get("uz_voice") in {v[0] for v in UZ_VOICES}:
        updates["uz_voice"] = payload["uz_voice"]
    return updates
