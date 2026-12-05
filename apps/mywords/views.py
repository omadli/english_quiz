"""Mini App JSON API for the personal dictionary and pasted texts.

Auth is the Telegram initData HMAC (same pattern as apps/catalog/views.py);
every endpoint answers 401 without it. Responses always return the canonical
server state so the client never guesses what stuck.
"""

import json

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt

from apps.catalog.views import _profile_from_request
from apps.mywords.models import UserText, UserWord
from apps.mywords.services.dictionary import (
    add_words,
    my_words_payload,
    remove_words,
    set_translation,
)

MAX_TEXT_LEN = 20_000
MAX_ADD_BATCH = 100


def _json_body(request) -> dict | None:
    try:
        payload = json.loads(request.body or b"{}")
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def _words_response(user) -> JsonResponse:
    words = my_words_payload(user)
    return JsonResponse(
        {"words": words, "pending_count": sum(1 for w in words if w["pending"])}
    )


@csrf_exempt  # auth is the initData HMAC, not a session cookie
def api_mywords(request):
    profile = _profile_from_request(request)
    if profile is None:
        return JsonResponse({"error": "unauthorized"}, status=401)
    user = profile.user
    if request.method == "POST":
        payload = _json_body(request)
        if payload is None:
            return JsonResponse({"error": "bad json"}, status=400)
        if isinstance(payload.get("add"), list):
            add_words(user, payload["add"][:MAX_ADD_BATCH])
        set_uz = payload.get("set_uz")
        if isinstance(set_uz, dict):
            try:
                set_translation(user, int(set_uz.get("id", 0)), str(set_uz.get("uz", "")))
            except (TypeError, ValueError):
                pass
        if isinstance(payload.get("delete"), list):
            ids = [i for i in payload["delete"] if isinstance(i, int)]
            remove_words(user, ids)
    return _words_response(user)


@csrf_exempt  # auth is the initData HMAC, not a session cookie
def api_mytexts(request):
    profile = _profile_from_request(request)
    if profile is None:
        return JsonResponse({"error": "unauthorized"}, status=401)
    user = profile.user
    if request.method == "POST":
        payload = _json_body(request)
        if payload is None:
            return JsonResponse({"error": "bad json"}, status=400)
        content = str(payload.get("content", "") or "").strip()[:MAX_TEXT_LEN]
        if content:
            title = " ".join(content.split())[:60] or "Matn"
            text = UserText.objects.create(user=user, title=title, content=content)
            return JsonResponse({"id": text.id})
        delete_id = payload.get("delete")
        if isinstance(delete_id, int):
            UserText.objects.filter(user=user, pk=delete_id).delete()
    text_id = request.GET.get("id")
    if text_id and text_id.isdigit():
        text = UserText.objects.filter(user=user, pk=int(text_id)).first()
        if text is None:
            return JsonResponse({"error": "not found"}, status=404)
        known = list(UserWord.objects.filter(user=user).values_list("en", flat=True))
        return JsonResponse(
            {"id": text.id, "title": text.title, "content": text.content, "known": known}
        )
    texts = [
        {
            "id": t.id,
            "title": t.title,
            "created_at": t.created_at.strftime("%Y-%m-%d"),
            "word_count": t.words.count(),
        }
        for t in UserText.objects.filter(user=user).prefetch_related("words")
    ]
    return JsonResponse({"texts": texts})


@csrf_exempt  # auth is the initData HMAC, not a session cookie
def api_mark_text(request):
    """Add the words the learner highlighted in a text to their dictionary."""
    profile = _profile_from_request(request)
    if profile is None:
        return JsonResponse({"error": "unauthorized"}, status=401)
    if request.method != "POST":
        return JsonResponse({"error": "post only"}, status=405)
    payload = _json_body(request)
    if payload is None:
        return JsonResponse({"error": "bad json"}, status=400)
    user = profile.user
    text = None
    text_id = payload.get("text_id")
    if isinstance(text_id, int):
        text = UserText.objects.filter(user=user, pk=text_id).first()
    words = payload.get("words")
    if not isinstance(words, list):
        return JsonResponse({"error": "no words"}, status=400)
    items = [{"en": w} for w in words[:MAX_ADD_BATCH] if isinstance(w, str)]
    result = add_words(user, items, source_text=text)
    return JsonResponse(
        {"added": len(result["added"]), "pending": result["pending"]}
    )
