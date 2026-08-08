from unittest.mock import AsyncMock, MagicMock, patch

from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter

from bot import broadcast_sender

FAST = 10_000.0  # rate high enough that pacing never sleeps in tests


def _bot(**kwargs):
    bot = AsyncMock()
    bot.session.close = AsyncMock()
    for name, value in kwargs.items():
        setattr(bot, name, value)
    return bot


def test_forward_sends_one_message_per_recipient():
    bot = _bot()
    with patch.object(broadcast_sender, "_make_bot", return_value=bot):
        result = broadcast_sender.send_chunk("forward", 5, 7, [1, 2, 3], FAST)
    assert result.sent == 3 and result.blocked == [] and result.failures == []
    assert bot.forward_message.await_count == 3
    assert bot.copy_message.await_count == 0
    chat_ids = [c.kwargs["chat_id"] for c in bot.forward_message.await_args_list]
    assert chat_ids == [1, 2, 3]


def test_copy_uses_copy_message():
    bot = _bot()
    with patch.object(broadcast_sender, "_make_bot", return_value=bot):
        result = broadcast_sender.send_chunk("copy", 5, 7, [1], FAST)
    assert result.sent == 1
    assert bot.copy_message.await_count == 1 and bot.forward_message.await_count == 0


def test_blocked_users_are_reported_not_failed():
    bot = _bot(forward_message=AsyncMock(side_effect=[
        None,
        TelegramForbiddenError(method=MagicMock(), message="bot was blocked by the user"),
        None,
    ]))
    with patch.object(broadcast_sender, "_make_bot", return_value=bot):
        result = broadcast_sender.send_chunk("forward", 5, 7, [1, 2, 3], FAST)
    assert result.sent == 2 and result.blocked == [2] and result.failures == []


def test_bad_request_becomes_a_failure_and_the_run_continues():
    bot = _bot(forward_message=AsyncMock(side_effect=[
        TelegramBadRequest(method=MagicMock(), message="chat not found"),
        None,
    ]))
    with patch.object(broadcast_sender, "_make_bot", return_value=bot):
        result = broadcast_sender.send_chunk("forward", 5, 7, [1, 2], FAST)
    assert result.sent == 1
    assert result.failures[0][0] == 1 and "chat not found" in result.failures[0][1]


def test_retry_after_waits_and_retries_the_same_user_once():
    bot = _bot(forward_message=AsyncMock(side_effect=[
        TelegramRetryAfter(method=MagicMock(), message="flood", retry_after=7),
        None,
    ]))
    slept = []
    with patch.object(broadcast_sender, "_make_bot", return_value=bot), \
         patch.object(broadcast_sender.asyncio, "sleep", new=AsyncMock(side_effect=slept.append)):
        result = broadcast_sender.send_chunk("forward", 5, 7, [1], FAST)
    assert result.sent == 1
    assert 7 in slept  # honoured Telegram's retry_after


def test_second_retry_after_for_the_same_user_gives_up():
    bot = _bot(forward_message=AsyncMock(side_effect=[
        TelegramRetryAfter(method=MagicMock(), message="flood", retry_after=1),
        TelegramRetryAfter(method=MagicMock(), message="flood", retry_after=1),
    ]))
    with patch.object(broadcast_sender, "_make_bot", return_value=bot), \
         patch.object(broadcast_sender.asyncio, "sleep", new=AsyncMock()):
        result = broadcast_sender.send_chunk("forward", 5, 7, [1], FAST)
    assert result.sent == 0 and result.failures[0][0] == 1


def test_the_bot_session_is_opened_once_and_closed():
    """50k messages must not mean 50k sessions — that is what bot/sender.py does."""
    bot = _bot()
    with patch.object(broadcast_sender, "_make_bot", return_value=bot) as factory:
        broadcast_sender.send_chunk("forward", 5, 7, [1, 2, 3], FAST)
    assert factory.call_count == 1
    bot.session.close.assert_awaited_once()
