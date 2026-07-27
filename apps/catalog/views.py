import datetime
import json
import logging

from django.db.models import Count, Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from apps.accounts.models import TelegramAccount
from apps.catalog.models import Book, Unit, Word
from apps.common.tts import EN_VOICES, UZ_VOICES
from apps.common.webapp_auth import parse_init_data
from apps.learning.models import DailySession, LearnedWord, LearningProfile
from apps.learning.services.dashboard import build_dashboard
from apps.relations.services.guardian import ward_profile
from apps.relations.services.reports import guardian_wards

logger = logging.getLogger(__name__)


def _word_payload(w: Word, with_context: bool = False) -> dict:
    data = {
        "id": w.id,
        "en": w.en,
        "uz": w.uz,
        "part_of_speech": w.part_of_speech,
        "pronunciation": w.pronunciation,
        "definition": w.definition,
        "example": w.example,
        "image": w.image.url if w.image else None,
    }
    if with_context:
        data["book"] = w.unit.book.number
        data["unit"] = w.unit.number
    return data


def webapp_index(request):
    """The Telegram Mini App page (word browser). Data loads from the JSON
    endpoints below; the page itself is a self-contained template."""
    return render(request, "webapp/index.html")


def api_books(request):
    books = [
        {
            "id": b.id,
            "number": b.number,
            "title": b.title,
            "word_count": b.word_count,
            "pdf": b.pdf.url if b.pdf else None,
            "cover": b.cover.url if b.cover else None,
        }
        for b in Book.objects.filter(is_active=True).order_by("number")
    ]
    return JsonResponse({"books": books})


def api_units(request, book_id: int):
    units = list(
        Unit.objects.filter(book_id=book_id)
        .order_by("number")
        .values("id", "number", "title", "word_count")
    )
    # When the caller is authenticated (Telegram initData), attach per-unit
    # learned counts so the Mini App can draw the progress path.
    profile = _profile_from_request(request)
    if profile is not None:
        counts = dict(
            LearnedWord.objects.filter(user=profile.user, word__unit__book_id=book_id)
            .values("word__unit_id")
            .annotate(c=Count("id"))
            .values_list("word__unit_id", "c")
        )
        for u in units:
            u["learned"] = counts.get(u["id"], 0)
    return JsonResponse({"units": units})


def api_words(request, unit_id: int):
    words = Word.objects.filter(unit_id=unit_id).select_related("unit").order_by("order")
    return JsonResponse({"words": [_word_payload(w) for w in words]})


def api_voice_sample(request):
    """Return a short MP3 sample of a TTS voice so users can preview it before choosing."""
    from apps.learning.services.audio import voice_sample

    voice = request.GET.get("voice", "")
    lang = request.GET.get("lang", "en")
    valid = {v[0] for v in EN_VOICES} | {v[0] for v in UZ_VOICES}
    if voice not in valid or lang not in ("en", "uz"):
        return JsonResponse({"error": "bad voice"}, status=400)
    data = voice_sample(voice, lang)
    if not data:
        return JsonResponse({"error": "unavailable"}, status=503)
    resp = HttpResponse(data, content_type="audio/mpeg")
    resp["Cache-Control"] = "public, max-age=86400"
    return resp


def api_word_audio(request, word_id: int):
    """Real TTS pronunciation of one word — for the Mini App listening section
    (browser speechSynthesis is unreliable in the Telegram in-app browser).
    Public like voice-sample: a word's pronunciation isn't sensitive."""
    from apps.learning.services.audio import word_audio

    voice = request.GET.get("voice") or "en-US-AriaNeural"
    if voice not in {v[0] for v in EN_VOICES}:
        return JsonResponse({"error": "bad voice"}, status=400)
    word = Word.objects.filter(id=word_id).first()
    if word is None:
        return JsonResponse({"error": "not found"}, status=404)
    data = word_audio(word, voice)
    if not data:
        return JsonResponse({"error": "unavailable"}, status=503)
    resp = HttpResponse(data, content_type="audio/mpeg")
    resp["Cache-Control"] = "public, max-age=604800"
    return resp


def api_search(request):
    query = (request.GET.get("q") or "").strip()
    if len(query) < 2:
        return JsonResponse({"words": []})
    words = (
        Word.objects.filter(Q(en__icontains=query) | Q(uz__icontains=query))
        .select_related("unit", "unit__book")
        .order_by("en")[:50]
    )
    return JsonResponse({"words": [_word_payload(w, with_context=True) for w in words]})


# ---- Mini App settings (Telegram initData-authenticated) --------------------


def _profile_from_request(request) -> LearningProfile | None:
    """Resolve the caller's LearningProfile from a validated Telegram initData header."""
    data = parse_init_data(request.headers.get("X-Telegram-Init-Data", ""))
    if data is None:
        return None
    account = (
        TelegramAccount.objects.select_related("user").filter(telegram_id=data.user.id).first()
    )
    if account is None:
        return None
    profile, _ = LearningProfile.objects.get_or_create(user=account.user)
    return profile


def _profile_payload(profile: LearningProfile) -> dict:
    return {
        "words_per_session": profile.words_per_session,
        "study_weekdays": profile.study_weekdays,
        "morning_time": profile.morning_time.strftime("%H:%M"),
        "exam_time": profile.exam_time.strftime("%H:%M"),
        "audio_enabled": profile.audio_enabled,
        "audio_repeat": profile.audio_repeat,
        "nudges_enabled": profile.nudges_enabled,
        "speaking_enabled": profile.speaking_enabled,
        "en_voice": profile.en_voice,
        "uz_voice": profile.uz_voice,
        "en_voices": EN_VOICES,
        "uz_voices": UZ_VOICES,
        "learned_words": LearnedWord.objects.filter(user=profile.user).count(),
    }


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


def _clean_settings(payload: dict) -> dict:
    """Validate/coerce incoming settings at the trust boundary — drop anything invalid."""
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


@csrf_exempt  # auth is the initData HMAC, not a session cookie
def api_profile(request):
    profile = _profile_from_request(request)
    if profile is None:
        return JsonResponse({"error": "unauthorized"}, status=401)
    if request.method == "POST":
        try:
            payload = json.loads(request.body or b"{}")
        except (json.JSONDecodeError, UnicodeDecodeError):
            return JsonResponse({"error": "bad json"}, status=400)
        updates = _clean_settings(payload if isinstance(payload, dict) else {})
        if updates:
            for key, value in updates.items():
                setattr(profile, key, value)
            profile.save(update_fields=[*updates.keys(), "updated_at"])
    return JsonResponse(_profile_payload(profile))


@csrf_exempt  # auth is the initData HMAC, not a session cookie
def api_today(request):
    """Today's daily-session words for the caller (the morning task), replayable in-app."""
    profile = _profile_from_request(request)
    if profile is None:
        return JsonResponse({"error": "unauthorized"}, status=401)
    from zoneinfo import ZoneInfo

    today = timezone.now().astimezone(ZoneInfo(profile.timezone)).date()
    session = DailySession.objects.filter(user=profile.user, date=today).first()
    if session is None:
        return JsonResponse({"words": [], "status": "none"})
    words = [
        sw.word for sw in session.session_words.select_related("word__unit__book").order_by("order")
    ]
    return JsonResponse(
        {
            "status": session.status,
            "date": today.isoformat(),
            "words": [_word_payload(w, with_context=True) for w in words],
        }
    )


@csrf_exempt  # auth is the initData HMAC, not a session cookie
def api_dashboard(request):
    """The caller's own stats dashboard."""
    profile = _profile_from_request(request)
    if profile is None:
        return JsonResponse({"error": "unauthorized"}, status=401)
    return JsonResponse(build_dashboard(profile.user))


@csrf_exempt  # auth is the initData HMAC, not a session cookie
def api_ward_dashboard(request, learner_id: int):
    """One ward's dashboard — only for the ward's active guardian."""
    caller = _profile_from_request(request)
    if caller is None:
        return JsonResponse({"error": "unauthorized"}, status=401)
    profile = ward_profile(caller.user, learner_id)
    if profile is None:
        return JsonResponse({"error": "forbidden"}, status=403)
    return JsonResponse(build_dashboard(profile.user))


@csrf_exempt  # auth is the initData HMAC, not a session cookie
def api_wards(request):
    """The caller's active wards (guardian view)."""
    profile = _profile_from_request(request)
    if profile is None:
        return JsonResponse({"error": "unauthorized"}, status=401)
    wards = guardian_wards(profile.user)
    return JsonResponse({"wards": [{"id": w.id, "name": w.full_name or str(w.pk)} for w in wards]})


@csrf_exempt  # auth is the initData HMAC, not a session cookie
def api_ward_settings(request, learner_id: int):
    """GET/POST one ward's settings — only for the ward's active guardian."""
    caller = _profile_from_request(request)
    if caller is None:
        return JsonResponse({"error": "unauthorized"}, status=401)
    profile = ward_profile(caller.user, learner_id)
    if profile is None:
        return JsonResponse({"error": "forbidden"}, status=403)
    if request.method == "POST":
        try:
            payload = json.loads(request.body or b"{}")
        except (json.JSONDecodeError, UnicodeDecodeError):
            return JsonResponse({"error": "bad json"}, status=400)
        updates = _clean_settings(payload if isinstance(payload, dict) else {})
        if updates:
            for key, value in updates.items():
                setattr(profile, key, value)
            profile.save(update_fields=[*updates.keys(), "updated_at"])
    return JsonResponse(_profile_payload(profile))


def _local_today(profile):
    from zoneinfo import ZoneInfo

    return timezone.now().astimezone(ZoneInfo(profile.timezone)).date()


def _exam_sessions(profile):
    """(kind, session) for today's exam plus yesterday's makeup — both only if
    still unfinished. Yesterday's is the missed-exam second chance: submitting it
    marks that day COMPLETED, so the streak heals (finalize keys off session.date)."""
    today = _local_today(profile)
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


@csrf_exempt  # auth is the initData HMAC, not a session cookie
def api_exam(request):
    """Sectioned exams for the Mini App: today's + yesterday's makeup if unfinished."""
    profile = _profile_from_request(request)
    if profile is None:
        return JsonResponse({"error": "unauthorized"}, status=401)
    from apps.learning.services.exam_app import build_exam

    exams = []
    for kind, session in _exam_sessions(profile):
        payload = build_exam(session, profile)
        if payload["sections"]:
            exams.append({
                "session_id": session.id,
                "kind": kind,
                "date": session.date.isoformat(),
                "sections": payload["sections"],
            })
    return JsonResponse({"exams": exams})


@csrf_exempt  # auth is the initData HMAC, not a session cookie
def api_submit_exam(request):
    """Grade a Mini App exam server-side (SM-2 + finalize). `session_id` must be
    the caller's own today-or-yesterday, still-unfinished session."""
    profile = _profile_from_request(request)
    if profile is None:
        return JsonResponse({"error": "unauthorized"}, status=401)
    try:
        payload = json.loads(request.body or b"{}")
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({"error": "bad json"}, status=400)
    answers = payload.get("answers") if isinstance(payload, dict) else None
    if not isinstance(answers, list):
        return JsonResponse({"error": "bad answers"}, status=400)
    today = _local_today(profile)
    session = (
        DailySession.objects.filter(
            id=payload.get("session_id"),
            user=profile.user,
            date__in=[today, today - datetime.timedelta(days=1)],
        )
        .exclude(status=DailySession.Status.COMPLETED)
        .first()
    )
    if session is None:
        return JsonResponse({"error": "no session"}, status=400)
    from apps.learning.services.exam_app import submit_exam

    is_late = session.date < today  # a makeup: submitted after its own day
    if is_late:  # set before submit so the report (sent inside finalize) can show it
        session.completed_late = True
        session.save(update_fields=["completed_late", "updated_at"])
    result = submit_exam(session, answers)
    result["late"] = is_late
    return JsonResponse(result)


@csrf_exempt  # auth is the initData HMAC, not a session cookie
def api_testout_units(request):
    """Units the learner can test out of (at/after their current position)."""
    profile = _profile_from_request(request)
    if profile is None:
        return JsonResponse({"error": "unauthorized"}, status=401)
    from apps.learning.services.testout import selectable_targets

    units = [
        {"id": u.id, "book": u.book.number, "unit": u.number,
         "title": u.title, "word_count": u.word_count}
        for u in selectable_targets(profile)
    ]
    return JsonResponse({"units": units})


@csrf_exempt  # auth is the initData HMAC, not a session cookie
def api_testout(request):
    """Build a test-out quiz for the contiguous range [current .. target_unit_id]."""
    profile = _profile_from_request(request)
    if profile is None:
        return JsonResponse({"error": "unauthorized"}, status=401)
    raw = request.GET.get("target_unit_id")
    target_id = int(raw) if raw and raw.isdigit() else None
    from apps.learning.services.testout import build_testout

    result = build_testout(profile, target_id)
    if not result["units"]:
        return JsonResponse({"error": "bad target"}, status=400)
    return JsonResponse(result)


@csrf_exempt  # auth is the initData HMAC, not a session cookie
@require_POST
def api_testout_submit(request):
    """Grade a test-out server-side, advance the pointer, mark passed units learned."""
    profile = _profile_from_request(request)
    if profile is None:
        return JsonResponse({"error": "unauthorized"}, status=401)
    try:
        payload = json.loads(request.body or b"{}")
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({"error": "bad json"}, status=400)
    answers = payload.get("answers") if isinstance(payload, dict) else None
    if not isinstance(answers, list):
        return JsonResponse({"error": "bad answers"}, status=400)
    from apps.learning.services.testout import submit_testout

    return JsonResponse(submit_testout(profile, answers))


@csrf_exempt  # auth is the initData HMAC, not a session cookie
@require_POST  # sending a DM is a side effect — never on GET
def api_send_pdf(request, book_id: int):
    """DM the book's PDF to the caller via the bot — the Mini App's PDF button.
    Reuses the bot's file_id cache, so only the very first send uploads bytes."""
    from apps.learning.services.book_pdf import get_sendable_book, save_file_id
    from bot.sender import send_document

    profile = _profile_from_request(request)
    if profile is None:
        return JsonResponse({"error": "unauthorized"}, status=401)
    doc = get_sendable_book(book_id)
    if doc is None:
        return JsonResponse({"error": "not found"}, status=404)
    filename, payload = doc
    try:
        file_id = send_document(profile.user.telegram.telegram_id, payload, filename)
    except Exception as exc:  # blocked bot, Telegram outage — the page still offers download
        logger.warning("failed to DM book pdf %s: %s", book_id, exc)
        return JsonResponse({"ok": False}, status=502)
    if not isinstance(payload, str):  # first upload — cache the file_id for next time
        save_file_id(book_id, file_id)
    return JsonResponse({"ok": True})


@csrf_exempt  # auth is the initData HMAC, not a session cookie
def api_learned(request):
    """GET → the user's learned word ids (read-only). Learned state is earned by
    completing tests (marked bot-side), not toggled manually — there is no POST."""
    profile = _profile_from_request(request)
    if profile is None:
        return JsonResponse({"error": "unauthorized"}, status=401)
    ids = list(LearnedWord.objects.filter(user=profile.user).values_list("word_id", flat=True))
    return JsonResponse({"ids": ids})
