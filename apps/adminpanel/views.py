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


@csrf_exempt  # auth is the initData HMAC or the session, not a CSRF token
@admin_required
def api_overview(request, account):
    return JsonResponse(stats.overview())
