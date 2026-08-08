from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from bot.handlers import admin_broadcast as ab

pytestmark = pytest.mark.asyncio


def _message(chat_id=111, message_id=9):
    message = AsyncMock()
    message.chat.id = chat_id
    message.message_id = message_id
    message.from_user.id = chat_id
    return message


async def test_forwarded_message_offers_mode_choice():
    state, message = AsyncMock(), _message()
    await ab.on_forward(message, state)
    data = state.update_data.await_args.kwargs
    # the source is the copy in the admin's own chat, not the original channel
    assert data["from_chat_id"] == 111 and data["message_id"] == 9
    markup = message.answer.await_args.kwargs["reply_markup"]
    buttons = [b.callback_data for row in markup.inline_keyboard for b in row]
    assert "bc:mode:forward" in buttons and "bc:mode:copy" in buttons


async def test_mode_choice_moves_on_to_audience():
    callback = AsyncMock()
    callback.data = "bc:mode:copy"
    state = AsyncMock()
    await ab.on_mode(callback, state)
    assert state.update_data.await_args.kwargs == {"mode": "copy"}
    assert "Kimga" in callback.message.edit_text.await_args.args[0]


@patch("bot.handlers.admin_broadcast.audience_count", return_value=1234)
async def test_audience_choice_asks_for_confirmation(mock_count):
    callback = AsyncMock()
    callback.data = "bc:aud:active"
    state = AsyncMock()
    state.get_data.return_value = {"mode": "copy", "from_chat_id": 111, "message_id": 9}
    await ab.on_audience(callback, state)
    assert "1234" in callback.message.edit_text.await_args.args[0]


@patch("bot.handlers.admin_broadcast.audience_count", return_value=0)
async def test_empty_audience_stops_the_flow(mock_count):
    callback = AsyncMock()
    callback.data = "bc:aud:active"
    state = AsyncMock()
    state.get_data.return_value = {"mode": "copy"}
    await ab.on_audience(callback, state)
    state.clear.assert_awaited_once()


@patch("bot.handlers.admin_broadcast.run_broadcast")
@patch("bot.handlers.admin_broadcast.start_broadcast")
async def test_confirm_starts_the_broadcast(mock_start, mock_task):
    # progress_text() reads the counters, so the stub needs them all
    mock_start.return_value = MagicMock(
        id=7, total=1234, status="running", handled=0, sent=0, blocked=0, failed=0
    )
    callback = AsyncMock()
    callback.data = "bc:go"
    callback.from_user.id = 111
    state = AsyncMock()
    state.get_data.return_value = {
        "mode": "copy", "audience": "active", "book": None,
        "from_chat_id": 111, "message_id": 9,
    }
    await ab.on_confirm(callback, state)
    assert mock_start.call_args.kwargs["mode"] == "copy"
    mock_task.delay.assert_called_once_with(7)
    state.clear.assert_awaited_once()


@patch("bot.handlers.admin_broadcast.set_status")
async def test_pause_button_sets_paused(mock_set):
    mock_set.return_value = MagicMock(id=7, status="paused")
    callback = AsyncMock()
    callback.data = "bc:pause:7"
    await ab.on_pause(callback)
    assert mock_set.call_args.args == (7, "paused")


@patch("bot.handlers.admin_broadcast.run_broadcast")
@patch("bot.handlers.admin_broadcast.set_status")
async def test_resume_button_restarts_the_chain(mock_set, mock_task):
    mock_set.return_value = MagicMock(id=7, status="running")
    callback = AsyncMock()
    callback.data = "bc:resume:7"
    await ab.on_resume(callback)
    assert mock_set.call_args.args == (7, "running")
    mock_task.delay.assert_called_once_with(7)


@patch("bot.handlers.admin_broadcast.run_broadcast")
@patch("bot.handlers.admin_broadcast.start_broadcast")
async def test_double_tap_on_confirm_starts_nothing_twice(mock_start, mock_task):
    """The state is cleared on the first tap; a second one must not crash on the
    missing data, and must certainly not start a second 50k send."""
    callback = AsyncMock()
    callback.data = "bc:go"
    state = AsyncMock()
    state.get_data.return_value = {}  # already consumed
    await ab.on_confirm(callback, state)
    mock_start.assert_not_called()
    mock_task.delay.assert_not_called()
