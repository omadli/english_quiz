import pytest

from apps.accounts.models import TelegramAccount, User

pytestmark = pytest.mark.django_db


def _admin(tg_id=111):
    user = User.objects.create(first_name="Admin")
    TelegramAccount.objects.create(user=user, telegram_id=tg_id)
    return user


def test_panel_shell_is_public_but_its_data_is_not(client, settings):
    """The shell has to load for a Telegram webview that cannot authenticate its
    first request; the numbers behind it stay locked."""
    settings.ADMIN_IDS = []
    assert client.get("/panel/").status_code == 200
    for path in ("overview/", "users/", "groups/", "words/", "broadcasts/"):
        assert client.get(f"/panel/api/{path}").status_code == 403


def test_panel_page_renders_for_admin(client, settings):
    settings.ADMIN_IDS = [111]
    client.force_login(_admin())
    resp = client.get("/panel/")
    assert resp.status_code == 200
    body = resp.content.decode()
    assert "/panel/api/" in body  # the SPA knows where its data is
    assert 'api("overview/")' in body
    assert "X-Telegram-Init-Data" in body  # ...and carries Mini App auth


def test_panel_page_wires_every_tab(client, settings):
    settings.ADMIN_IDS = [111]
    client.force_login(_admin())
    body = client.get("/panel/").content.decode()
    for marker in ('api("users/', 'api("groups/', 'api("words/',
                   "showUsers", "showUser", "runAction"):
        assert marker in body


def test_panel_page_loads_without_a_header_because_a_webview_cannot_send_one(client, settings):
    """Telegram puts initData in the URL FRAGMENT, which never reaches the server,
    and a page navigation carries no custom headers. Guarding the shell server-side
    made the Mini App button a guaranteed 403. The shell holds no data — every
    figure comes from the API, which stays guarded."""
    settings.ADMIN_IDS = [111]
    resp = client.get("/panel/")
    assert resp.status_code == 200
    assert "showBroadcasts" in resp.content.decode()
    # ...and the data behind it is still refused
    assert client.get("/panel/api/overview/").status_code == 403


def test_panel_uses_every_piece_of_the_learner_payload(client, settings):
    """The detail API returns activity, trend, error words and eleven settings —
    the first version of this page showed four numbers and three fields."""
    settings.ADMIN_IDS = [111]
    client.force_login(_admin())
    body = client.get("/panel/").content.decode()
    for marker in ("settingsForm", "activityStrip", "distribution", "study_weekdays",
                   "a-envoice", "a-uzvoice", "a-nudge", "a-speak", "error_words"):
        assert marker in body, marker


def test_panel_has_loading_skeletons_and_debounced_search(client, settings):
    settings.ADMIN_IDS = [111]
    client.force_login(_admin())
    body = client.get("/panel/").content.decode()
    assert "loadingCards" in body and 'class="sk"' in body
    assert "searchTimer" in body  # typing must not fire a request per keystroke
