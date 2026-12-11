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
from apps.catalog.models import Book, ShadowClip, Unit, Word
from apps.common.tts import DEFAULT_VOICE, EN_VOICES, UZ_VOICES
from apps.common.webapp_auth import parse_init_data
from apps.learning.models import DailySession, LearnedWord, LearningProfile
from apps.learning.services.dashboard import build_dashboard
from apps.learning.services.profile_settings import clean_settings
from apps.relations.services.guardian import ward_profile
from apps.relations.services.reports import guardian_wards
from bot.services.users import get_or_create_user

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


def api_practice_words(request):
    """A random word sample across several units — the practice games' word pool.

    `?units=3,4,5`. Sampled server-side and capped: picking 30 units would
    otherwise ship ~900 full word payloads to play a 10-question game."""
    from apps.quiz.services.questions import sample_words

    ids = [int(p) for p in request.GET.get("units", "").split(",") if p.strip().isdigit()][:100]
    if not ids:
        return JsonResponse({"error": "no units"}, status=400)
    raw = request.GET.get("limit") or ""
    limit = min(max(int(raw) if raw.isdigit() else 60, 4), 200)
    words = sample_words(ids, limit)
    return JsonResponse({"words": [_word_payload(w, with_context=True) for w in words]})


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
    `lang=uz` reads the translation in the learner's Uzbek voice.
    Public like voice-sample: a word's pronunciation isn't sensitive."""
    from apps.learning.services.audio import word_audio

    lang = request.GET.get("lang") or "en"
    if lang not in ("en", "uz"):
        return JsonResponse({"error": "bad lang"}, status=400)
    voice = request.GET.get("voice") or DEFAULT_VOICE[lang]
    if voice not in {v[0] for v in (EN_VOICES if lang == "en" else UZ_VOICES)}:
        return JsonResponse({"error": "bad voice"}, status=400)
    word = Word.objects.filter(id=word_id).first()
    if word is None:
        return JsonResponse({"error": "not found"}, status=404)
    data = word_audio(word, voice, lang)
    if not data:
        return JsonResponse({"error": "unavailable"}, status=503)
    resp = HttpResponse(data, content_type="audio/mpeg")
    resp["Cache-Control"] = "public, max-age=604800"
    return resp


def api_shadow_clips(request):
    """Shadowing Pro clip library — public, like books: the games tab works
    without auth. The video plays via YouTube's embedded player."""
    clips = [
        {
            "id": c.id,
            "title": c.title,
            "speaker": c.speaker,
            "category": c.category,
            "level": c.level,
            "youtube_id": c.youtube_id,
            "start_sec": c.start_sec,
            "end_sec": c.end_sec,
            "transcript": c.transcript,
        }
        for c in ShadowClip.objects.filter(is_active=True)
    ]
    return JsonResponse({"clips": clips})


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
    """Resolve the caller's LearningProfile from a validated Telegram initData header.

    A valid signature is cryptographic proof the request comes from our bot's
    Mini App, so an unseen telegram_id is REGISTERED on the spot rather than
    rejected — users who opened the app before ever sending /start used to get
    a blanket 401 on every personal tab.
    """
    data = parse_init_data(request.headers.get("X-Telegram-Init-Data", ""))
    if data is None:
        return None
    account = (
        TelegramAccount.objects.select_related("user").filter(telegram_id=data.user.id).first()
    )
    if account is None:
        tg_user = data.user
        _, profile, _ = get_or_create_user(
            tg_user.id,
            tg_user.username or "",
            tg_user.first_name or "",
            tg_user.last_name or "",
            tg_user.language_code or "",
        )
        return profile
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
        updates = clean_settings(payload if isinstance(payload, dict) else {})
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
    from apps.learning.services.deliver import is_repeat_day

    return JsonResponse(
        {
            "status": session.status,
            # Completed != done: a below-the-bar score repeats tomorrow (pacing gate).
            "passed": session.passed,
            # These are re-delivered backlog words, not today's fresh batch — the app
            # must say so or the learner has no idea why they repeat.
            "paused": is_repeat_day(session),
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
        updates = clean_settings(payload if isinstance(payload, dict) else {})
        if updates:
            for key, value in updates.items():
                setattr(profile, key, value)
            profile.save(update_fields=[*updates.keys(), "updated_at"])
    return JsonResponse(_profile_payload(profile))


def _local_today(profile):
    from zoneinfo import ZoneInfo

    return timezone.now().astimezone(ZoneInfo(profile.timezone)).date()


@csrf_exempt  # auth is the initData HMAC, not a session cookie
def api_exam(request):
    """Sectioned exams for the Mini App: today's + yesterday's makeup if unfinished."""
    profile = _profile_from_request(request)
    if profile is None:
        return JsonResponse({"error": "unauthorized"}, status=401)
    from apps.learning.services.exam_app import build_exam, open_exam_sessions

    exams = []
    for kind, session in open_exam_sessions(profile):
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
def api_history(request):
    """Past exams: the list, or one exam's word-by-word detail with `?session_id=`."""
    profile = _profile_from_request(request)
    if profile is None:
        return JsonResponse({"error": "unauthorized"}, status=401)
    from apps.learning.services.history import exam_detail, exam_history

    session_id = request.GET.get("session_id") or ""
    if session_id.isdigit():
        detail = exam_detail(profile.user, int(session_id))
        if detail is None:
            return JsonResponse({"error": "not found"}, status=404)
        return JsonResponse(detail)
    return JsonResponse({"items": exam_history(profile.user)})


@csrf_exempt  # auth is the initData HMAC, not a session cookie
def api_review(request):
    """The Takrorlash list: words missed in exams + words due for review (which is
    how an unsubmitted day's words come back). Same word shape the word browser
    uses, so the practice games take it unchanged."""
    profile = _profile_from_request(request)
    if profile is None:
        return JsonResponse({"error": "unauthorized"}, status=401)
    from apps.learning.services.history import review_words

    words = [
        {**_word_payload(word, with_context=True), "wrong": wrong, "due": due}
        for word, wrong, due in review_words(profile.user)
    ]
    return JsonResponse({"words": words})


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
