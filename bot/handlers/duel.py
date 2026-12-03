"""1v1 duel: /duel → pick a book → play, share the deep link, compare scores.

Both players answer the SAME frozen polls (apps/quiz/services/duel.py); the
poll loop itself is quiz_practice's — a duel is a personal quiz whose result
lands in the Duel row instead of the learned-words marker.
"""

import logging

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from asgiref.sync import sync_to_async
from django.conf import settings as dj_settings

from apps.quiz.models import Duel
from apps.quiz.services.duel import create_duel, join_duel, record_score, result_line
from bot import strings
from bot.handlers.quiz_practice import _run_personal_loop
from bot.handlers.words import _active_books
from bot.quiz_control import clear_control, new_control

logger = logging.getLogger(__name__)
router = Router()


def _books_keyboard(books: list) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text=b.title, callback_data=f"duel:book:{b.pk}")] for b in books
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _duel_link(token: str) -> str | None:
    if not dj_settings.BOT_USERNAME:
        return None
    return f"https://t.me/{dj_settings.BOT_USERNAME}?start=d{token}"


def _share_markup(token: str) -> InlineKeyboardMarkup | None:
    link = _duel_link(token)
    if link is None:
        return None
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=strings.BTN_DUEL_ACCEPT, url=link)
    ]])


async def _send_share_card(bot: Bot, chat_id: int, duel: Duel) -> None:
    link = _duel_link(duel.token)
    book = duel.book.title if duel.book else ""
    await bot.send_message(
        chat_id,
        strings.DUEL_SHARE.format(
            name=duel.challenger_name, book=book,
            count=len(duel.questions), link=link or "",
        ),
        reply_markup=_share_markup(duel.token),
    )


async def _play(bot: Bot, chat_id: int, duel: Duel) -> int | None:
    control = new_control(chat_id)
    try:
        return await _run_personal_loop(
            bot, chat_id, duel.questions, duel.interval_seconds, control
        )
    finally:
        clear_control(chat_id)


async def _play_and_record(bot: Bot, chat_id: int, telegram_id: int, duel: Duel) -> None:
    score = await _play(bot, chat_id, duel)
    if score is None:  # stopped or paused out — nothing recorded
        await bot.send_message(chat_id, strings.DUEL_ABANDONED)
        return
    await bot.send_message(
        chat_id, strings.DUEL_YOUR_SCORE.format(score=score, total=len(duel.questions))
    )
    duel = await sync_to_async(record_score)(duel.pk, telegram_id, score)
    if duel.status == Duel.Status.FINISHED:
        text = strings.DUEL_RESULT.format(
            challenger=duel.challenger_name, c_score=duel.challenger_score,
            opponent=duel.opponent_name, o_score=duel.opponent_score,
            outcome=result_line(duel),
        )
        for tg_id in (duel.challenger_telegram_id, duel.opponent_telegram_id):
            try:
                await bot.send_message(tg_id, text)
            except Exception:  # best-effort — a player may have blocked the bot
                pass
    else:
        await _send_share_card(bot, chat_id, duel)
        await bot.send_message(chat_id, strings.DUEL_WAIT_OPPONENT)


@router.message(Command("duel"))
async def cmd_duel(message: Message) -> None:
    books = await sync_to_async(_active_books)()
    if not books:
        await message.answer(strings.QUIZ_NO_WORDS)
        return
    await message.answer(strings.DUEL_PICK_BOOK, reply_markup=_books_keyboard(books))


@router.callback_query(F.data.startswith("duel:book:"))
async def duel_book(callback: CallbackQuery) -> None:
    book_id = int(callback.data.split(":")[2])
    name = callback.from_user.full_name or str(callback.from_user.id)
    duel = await sync_to_async(create_duel)(callback.from_user.id, name, book_id)
    if duel is None:
        await callback.answer(strings.DUEL_NO_WORDS, show_alert=True)
        return
    await callback.answer()
    try:
        await callback.message.delete()
    except Exception:
        pass
    book = duel.book.title if duel.book else ""
    await callback.message.answer(
        strings.DUEL_CREATED.format(book=book, count=len(duel.questions))
    )
    await _play_and_record(callback.bot, callback.message.chat.id, callback.from_user.id, duel)


async def handle_duel_start(message: Message, token: str) -> None:
    """Deep-link entry (/start d<token>) — routed here from the start handler."""
    tg = message.from_user
    name = tg.full_name or str(tg.id)
    duel, error = await sync_to_async(join_duel)(token, tg.id, name)
    if error == "missing":
        await message.answer(strings.DUEL_NOT_FOUND)
        return
    if error == "finished":
        await message.answer(strings.DUEL_FINISHED_INFO.format(outcome=result_line(duel)))
        return
    if error == "taken":
        await message.answer(strings.DUEL_TAKEN)
        return
    if error == "own":
        if duel.challenger_score is None:  # never finished their own run — replay
            await _play_and_record(message.bot, message.chat.id, tg.id, duel)
        else:
            await message.answer(strings.DUEL_OWN_DONE)
        return
    try:
        await message.bot.send_message(
            duel.challenger_telegram_id, strings.DUEL_JOINED.format(name=name)
        )
    except Exception:  # best-effort
        pass
    await _play_and_record(message.bot, message.chat.id, tg.id, duel)
