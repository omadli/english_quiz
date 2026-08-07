from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from asgiref.sync import sync_to_async
from django.db import connections

from apps.accounts.models import TelegramAccount, User
from apps.catalog.models import Book, Unit, Word
from apps.learning.models import DailySession, LearningProfile, SessionWord
from apps.learning.services.deliver import today_session_words
from bot.handlers import daily

pytestmark = pytest.mark.asyncio


@patch("bot.handlers.daily._send_daily", new_callable=AsyncMock)
@patch("bot.handlers.daily.today_session_payload")
async def test_menu_today_sends_session(mock_payload, mock_send):
    mock_payload.return_value = ("caption list", b"AUD")
    message = AsyncMock()
    message.chat.id = 555
    await daily.menu_today(message, user=MagicMock(id=1))
    mock_send.assert_awaited_once()


@patch("bot.handlers.daily.today_session_payload", return_value=None)
async def test_menu_today_no_session_says_none(mock_items):
    message = AsyncMock()
    await daily.menu_today(message, user=MagicMock(id=1))
    said = [c.args[0] for c in message.answer.await_args_list if c.args]
    assert daily.strings.TODAY_NONE in said


@patch("bot.handlers.daily._has_open_exam", return_value=True)
@patch("bot.handlers.daily.exam_webapp_url", return_value="https://x/webapp/?view=exam")
async def test_menu_exam_opens_the_exam_that_counts(mock_url, mock_open):
    """Not a practice quiz — the Mini App exam, the only one that finalizes the day."""
    message = AsyncMock()
    message.chat.id = 555
    await daily.menu_exam(message, user=MagicMock(id=1))
    markup = message.answer.call_args.kwargs["reply_markup"]
    assert "view=exam" in markup.inline_keyboard[0][0].web_app.url


@patch("bot.handlers.daily._has_open_exam", return_value=False)
@patch("bot.handlers.daily.exam_webapp_url", return_value="https://x/webapp/?view=exam")
async def test_menu_exam_says_none_when_nothing_is_open(mock_url, mock_open):
    message = AsyncMock()
    await daily.menu_exam(message, user=MagicMock(id=1))
    assert daily.strings.EXAM_NONE_OPEN in message.answer.call_args.args


@patch("bot.handlers.daily.run_exam", return_value=MagicMock())
@patch("bot.handlers.daily.exam_webapp_url", return_value=None)
async def test_menu_exam_falls_back_to_the_poll_exam(mock_url, mock_run):
    """Without a Mini App the counting exam is the poll one — still not a practice quiz."""
    message = AsyncMock()
    await daily.menu_exam(message, user=MagicMock(id=7))
    mock_run.assert_called_once_with(7)
    message.answer.assert_not_awaited()


@pytest.mark.django_db(transaction=True)
@pytest.mark.asyncio
async def test_today_session_words_ordered():
    def _setup() -> int:
        user = User.objects.create(first_name="Ali")
        TelegramAccount.objects.create(user=user, telegram_id=555111)
        LearningProfile.objects.create(user=user)  # default tz
        book = Book.objects.create(number=1, title="B1", slug="b1-today")
        unit = Unit.objects.create(book=book, number=1)
        w1 = Word.objects.create(unit=unit, en="a", uz="a", order=1)
        w2 = Word.objects.create(unit=unit, en="b", uz="b", order=2)
        from zoneinfo import ZoneInfo

        from django.utils import timezone
        today = timezone.now().astimezone(ZoneInfo("Asia/Tashkent")).date()
        session = DailySession.objects.create(user=user, date=today)
        SessionWord.objects.create(daily_session=session, word=w2, order=2)
        SessionWord.objects.create(daily_session=session, word=w1, order=1)
        return user.id

    try:
        user_id = await sync_to_async(_setup)()
        words = await sync_to_async(today_session_words)(user_id)
        assert [w.en for w in words] == ["a", "b"]  # ordered by SessionWord.order
    finally:
        await sync_to_async(connections.close_all)()
