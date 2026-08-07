import functools
import json

from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.csrf import csrf_exempt

from apps.accounts.services.adminauth import admin_from_request
from apps.adminpanel.services import actions, stats


def admin_required(view):
    """403 for anyone who is not in ADMIN_IDS. The resolved TelegramAccount is
    passed to the view so actions can record who did what."""

    @functools.wraps(view)
    def wrapper(request, *args, **kwargs):
        account = admin_from_request(request)
        if account is None:
            return JsonResponse({"error": "forbidden"}, status=403)
        return view(request, account, *args, **kwargs)

    return wrapper


@admin_required
def panel(request, account):
    """The admin SPA. Same page in the Telegram Mini App and in a browser — the
    difference is only which credential the fetches carry."""
    return render(request, "admin/panel.html", {"admin_name": account.user.full_name})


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
