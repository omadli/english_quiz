import functools
import json

from django.http import JsonResponse
from django.middleware.csrf import CsrfViewMiddleware
from django.shortcuts import render
from django.views.decorators.csrf import csrf_exempt, ensure_csrf_cookie
from django.views.decorators.http import require_GET

from apps.accounts.services.adminauth import admin_from_request
from apps.adminpanel.models import Broadcast
from apps.adminpanel.services import actions, stats
from apps.adminpanel.services import broadcast as bc
from apps.adminpanel.tasks import retry_failed_broadcast, run_broadcast

_SAFE_METHODS = ("GET", "HEAD", "OPTIONS")


def _csrf_ok(request) -> bool:
    """Run Django's CSRF check by hand. The views are csrf_exempt because the Mini
    App authenticates with an initData HMAC and carries no cookie — but a session
    cookie IS attached to cross-site requests, so a write authorised that way must
    still prove the request came from our own page."""
    return CsrfViewMiddleware(lambda r: None).process_view(request, None, (), {}) is None


def admin_required(view):
    """403 for anyone who is not in ADMIN_IDS. The resolved TelegramAccount is
    passed to the view so actions can record who did what."""

    @functools.wraps(view)
    def wrapper(request, *args, **kwargs):
        account, via = admin_from_request(request)
        if account is None:
            return JsonResponse({"error": "forbidden"}, status=403)
        if via == "session" and request.method not in _SAFE_METHODS and not _csrf_ok(request):
            return JsonResponse({"error": "csrf"}, status=403)
        return view(request, account, *args, **kwargs)

    return wrapper


@require_GET  # a page, not an endpoint — keeps admin_required's write path API-only
@ensure_csrf_cookie  # the SPA reads this cookie back as the X-CSRFToken header
def panel(request):
    """The admin SPA shell — deliberately NOT admin_required.

    Telegram hands initData to the page in the URL *fragment*, which browsers
    never send to a server, and a page navigation carries no custom headers. So
    the Mini App's very first request cannot prove who it is: guarding the shell
    made the panel button a guaranteed 403 inside Telegram.

    Nothing sensitive lives in this HTML. Every figure arrives through
    /panel/api/*, which checks ADMIN_IDS on each call, and the page shows a
    refusal when those come back 403."""
    account, _via = admin_from_request(request)
    return render(
        request, "admin/panel.html", {"admin_name": account.user.full_name if account else ""}
    )


def _int_or_none(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


@csrf_exempt  # auth is the initData HMAC or the session, not a CSRF token
@admin_required
def api_overview(request, account):
    return JsonResponse(stats.overview())


@csrf_exempt
@admin_required
def api_user_detail(request, account, user_id: int):
    if request.method == "POST":
        try:
            payload = json.loads(request.body or b"{}")
        except (json.JSONDecodeError, UnicodeDecodeError):
            return JsonResponse({"error": "bad json"}, status=400)
        if not isinstance(payload, dict):
            return JsonResponse({"error": "bad payload"}, status=400)
        result = actions.apply_action(
            account.telegram_id, user_id, payload.get("action", ""), payload.get("payload", {})
        )
        return JsonResponse(result, status=400 if "error" in result else 200)
    data = stats.user_detail(user_id)
    if data is None:
        return JsonResponse({"error": "not found"}, status=404)
    return JsonResponse(data)


@csrf_exempt
@admin_required
def api_users(request, account):
    return JsonResponse(
        stats.user_list(
            q=request.GET.get("q", ""),
            status=request.GET.get("status", "all"),
            book=_int_or_none(request.GET.get("book")),
            page=_int_or_none(request.GET.get("page")) or 1,
        )
    )


@csrf_exempt
@admin_required
def api_groups(request, account):
    return JsonResponse(stats.group_quizzes(page=_int_or_none(request.GET.get("page")) or 1))


@csrf_exempt
@admin_required
def api_words(request, account):
    return JsonResponse(stats.word_stats())


@csrf_exempt
@admin_required
def api_broadcasts(request, account):
    return JsonResponse({"results": stats.broadcast_list()})


@csrf_exempt
@admin_required
def api_broadcast_action(request, account, broadcast_id: int):
    """pause/resume/cancel/retry. Starting a new one is bot-only — the source
    message has to exist in Telegram."""
    try:
        payload = json.loads(request.body or b"{}")
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({"error": "bad json"}, status=400)
    action = payload.get("action")
    if action not in ("pause", "resume", "cancel", "retry"):
        return JsonResponse({"error": "unknown action"}, status=400)
    if not Broadcast.objects.filter(id=broadcast_id).exists():
        return JsonResponse({"error": "not found"}, status=404)
    if action == "retry":
        retry_failed_broadcast.delay(broadcast_id)
        return JsonResponse({"ok": True})
    status = {"pause": "paused", "resume": "running", "cancel": "cancelled"}[action]
    bc.set_status(broadcast_id, status)
    if action == "resume":
        run_broadcast.delay(broadcast_id)
    return JsonResponse({"ok": True})
