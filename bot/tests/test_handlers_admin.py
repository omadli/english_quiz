from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from bot.handlers import admin

pytestmark = pytest.mark.asyncio

OVERVIEW = {
    "today": {"new_users": 3, "active": 12, "delivered": 12, "completed": 9, "passed": 7},
    "totals": {"users": 100, "onboarded": 90, "active": 80, "paused": 4, "blocked": 5},
    "trend": [],
}


@patch("bot.handlers.admin.panel_url", return_value="https://x/panel/")
@patch("bot.handlers.admin.overview", return_value=OVERVIEW)
async def test_admin_shows_stats_and_panel_button(mock_overview, mock_url):
    message = AsyncMock()
    await admin.cmd_admin(message, user=MagicMock(id=1))
    text = message.answer.call_args.args[0]
    assert "100" in text and "4" in text  # totals reach the admin
    markup = message.answer.call_args.kwargs["reply_markup"]
    assert markup.inline_keyboard[0][0].web_app.url == "https://x/panel/"


@patch("bot.handlers.admin.panel_url", return_value=None)
@patch("bot.handlers.admin.overview", return_value=OVERVIEW)
async def test_admin_works_without_webapp_url(mock_overview, mock_url):
    message = AsyncMock()
    await admin.cmd_admin(message, user=MagicMock(id=1))
    assert message.answer.call_args.kwargs.get("reply_markup") is None


def test_is_admin_filter_blocks_everyone_else(settings):
    settings.ADMIN_IDS = [111]
    event = MagicMock()
    event.from_user.id = 222
    assert admin.IsAdmin()._allowed(event) is False
    event.from_user.id = 111
    assert admin.IsAdmin()._allowed(event) is True


def test_panel_url_is_derived_from_the_webapp_url(settings):
    settings.WEBAPP_URL = "https://english.omadli.uz/webapp/"
    assert admin.panel_url() == "https://english.omadli.uz/panel/"
    settings.WEBAPP_URL = ""
    assert admin.panel_url() is None


def test_stats_is_an_alias_of_admin():
    commands = {
        c
        for handler in admin.router.message.handlers
        for f in handler.filters
        for c in getattr(f.callback, "commands", ())
    }
    assert {"admin", "stats"} <= commands
