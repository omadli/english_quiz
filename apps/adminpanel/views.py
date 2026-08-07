import functools

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt

from apps.accounts.services.adminauth import admin_from_request
from apps.adminpanel.services import stats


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
