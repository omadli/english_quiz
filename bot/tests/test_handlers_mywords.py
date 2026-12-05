from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from bot.handlers import mywords


def _command(args):
    return SimpleNamespace(args=args)


async def test_no_args_shows_usage():
    message = AsyncMock()
    await mywords.cmd_soz(message, command=_command(""), user=MagicMock())
    assert "/soz" in message.answer.call_args.args[0]


@patch("bot.handlers.mywords.add_words")
async def test_adds_word_with_translation(mock_add):
    mock_add.return_value = {"added": [SimpleNamespace(en="apple", uz="olma")], "pending": []}
    message = AsyncMock()
    await mywords.cmd_soz(message, command=_command("apple - olma"), user=MagicMock())
    assert mock_add.call_args.args[1] == [{"en": "apple ", "uz": "olma"}]
    sent = message.answer.call_args.args[0]
    assert "apple" in sent and "olma" in sent


@patch("bot.handlers.mywords.add_words")
async def test_pending_word_asks_for_translation(mock_add):
    mock_add.return_value = {
        "added": [SimpleNamespace(en="dragonfruit", uz="")], "pending": ["dragonfruit"],
    }
    message = AsyncMock()
    await mywords.cmd_soz(message, command=_command("dragonfruit"), user=MagicMock())
    sent = message.answer.call_args.args[0]
    assert "topilmadi" in sent
    assert "/soz dragonfruit" in sent


def test_markup_builds_mywords_deep_link(settings):
    settings.WEBAPP_URL = "https://example.com/webapp/"
    markup = mywords._mywords_markup()
    button = markup.inline_keyboard[0][0]
    assert button.web_app.url == "https://example.com/webapp/?view=mywords"


def test_markup_absent_without_webapp_url(settings):
    settings.WEBAPP_URL = ""
    assert mywords._mywords_markup() is None
