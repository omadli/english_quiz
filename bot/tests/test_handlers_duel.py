from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from bot.handlers import duel as duel_handler


def _duel(**over):
    base = dict(
        pk=1, token="tok123", status="open",
        challenger_telegram_id=42, challenger_name="Alice", challenger_score=None,
        opponent_telegram_id=None, opponent_name="", opponent_score=None,
        book=SimpleNamespace(title="B1"),
        questions=[{"prompt": "p", "options": ["a", "b"], "correct_option": 0,
                    "explanation": "e"}],
        interval_seconds=30,
    )
    base.update(over)
    return SimpleNamespace(**base)


def test_duel_link_needs_username(settings):
    settings.BOT_USERNAME = ""
    assert duel_handler._duel_link("tok") is None
    settings.BOT_USERNAME = "netrivabot"
    assert duel_handler._duel_link("tok") == "https://t.me/netrivabot?start=dtok"


@patch("bot.handlers.duel._active_books")
async def test_cmd_duel_shows_books(mock_books):
    mock_books.return_value = [SimpleNamespace(pk=1, title="B1")]
    message = AsyncMock()
    await duel_handler.cmd_duel(message)
    markup = message.answer.call_args.kwargs["reply_markup"]
    assert markup.inline_keyboard[0][0].callback_data == "duel:book:1"


@patch("bot.handlers.duel.create_duel", return_value=None)
async def test_duel_book_alerts_when_no_words(mock_create):
    callback = AsyncMock()
    callback.data = "duel:book:1"
    callback.from_user = MagicMock(id=42, full_name="Alice")
    await duel_handler.duel_book(callback)
    assert callback.answer.call_args.kwargs.get("show_alert") is True


@patch("bot.handlers.duel.join_duel")
async def test_deep_link_missing_duel(mock_join):
    mock_join.return_value = (None, "missing")
    message = AsyncMock()
    message.from_user = MagicMock(id=77, full_name="Bob")
    await duel_handler.handle_duel_start(message, "nope")
    assert "topilmadi" in message.answer.call_args.args[0]


@patch("bot.handlers.duel._play_and_record")
@patch("bot.handlers.duel.join_duel")
async def test_deep_link_join_notifies_challenger_and_plays(mock_join, mock_play):
    d = _duel(opponent_telegram_id=77, opponent_name="Bob")
    mock_join.return_value = (d, "")
    message = AsyncMock()
    message.from_user = MagicMock(id=77, full_name="Bob")
    message.chat = MagicMock(id=77)
    await duel_handler.handle_duel_start(message, "tok123")
    message.bot.send_message.assert_awaited()  # challenger got the "joined" ping
    assert message.bot.send_message.call_args.args[0] == 42
    mock_play.assert_awaited()


@patch("bot.handlers.duel._play_and_record")
@patch("bot.handlers.duel.join_duel")
async def test_own_link_replays_only_when_unscored(mock_join, mock_play):
    mock_join.return_value = (_duel(), "own")
    message = AsyncMock()
    message.from_user = MagicMock(id=42, full_name="Alice")
    message.chat = MagicMock(id=42)
    await duel_handler.handle_duel_start(message, "tok123")
    mock_play.assert_awaited()

    mock_play.reset_mock()
    mock_join.return_value = (_duel(challenger_score=5), "own")
    await duel_handler.handle_duel_start(message, "tok123")
    mock_play.assert_not_awaited()


@patch("bot.handlers.duel.record_score")
@patch("bot.handlers.duel._play")
async def test_finished_duel_announces_both_players(mock_play_fn, mock_record):
    mock_play_fn.return_value = 3
    finished = _duel(
        status="finished", challenger_score=5,
        opponent_telegram_id=77, opponent_name="Bob", opponent_score=3,
    )
    finished.status = duel_handler.Duel.Status.FINISHED
    mock_record.return_value = finished
    bot = AsyncMock()
    await duel_handler._play_and_record(bot, 77, 77, _duel(opponent_telegram_id=77))
    sent_to = [c.args[0] for c in bot.send_message.call_args_list]
    assert 42 in sent_to and 77 in sent_to
