"""Broadcast flow. Only a FORWARDED message starts it — an admin's ordinary
messages to the bot must stay ordinary messages."""

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from asgiref.sync import sync_to_async

from apps.adminpanel.services.audience import audience_count
from apps.adminpanel.services.broadcast import eta_for, progress_text, set_status
from apps.adminpanel.services.broadcast import start as start_broadcast
from apps.adminpanel.tasks import run_broadcast
from bot import strings
from bot.handlers.admin import IsAdmin
from bot.sender import broadcast_progress_markup as progress_kb
from bot.states.broadcast import BroadcastStates

router = Router()
router.message.filter(IsAdmin(), F.chat.type == "private")
router.callback_query.filter(IsAdmin())

_MODE_LABEL = {"forward": "Forward", "copy": "Copy"}
_AUD_LABEL = {"all": "hamma", "active": "faollar", "book": "kitob bo'yicha"}


def _kb(rows: list[list[tuple[str, str]]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=text, callback_data=data) for text, data in row]
        for row in rows
    ])


@router.message(F.forward_origin)
async def on_forward(message: Message, state: FSMContext) -> None:
    # The source is the copy sitting in the admin's own chat: forwarding a forward
    # keeps the original attribution, so we never need the origin chat's id.
    await state.set_state(BroadcastStates.mode)
    await state.update_data(from_chat_id=message.chat.id, message_id=message.message_id)
    await message.answer(strings.BC_ASK_MODE, reply_markup=_kb([
        [("📤 Forward", "bc:mode:forward"), ("📋 Copy", "bc:mode:copy")],
        [("❌ Bekor", "bc:cancel")],
    ]))


@router.callback_query(F.data.startswith("bc:mode:"))
async def on_mode(callback: CallbackQuery, state: FSMContext) -> None:
    await state.update_data(mode=callback.data.split(":")[2])
    await state.set_state(BroadcastStates.audience)
    await callback.message.edit_text(strings.BC_ASK_AUDIENCE, reply_markup=_kb([
        [("👥 Hamma", "bc:aud:all"), ("✅ Faollar", "bc:aud:active")],
        [("📚 Kitob bo'yicha", "bc:aud:book")],
        [("❌ Bekor", "bc:cancel")],
    ]))
    await callback.answer()


@router.callback_query(F.data.startswith("bc:aud:"))
async def on_audience(callback: CallbackQuery, state: FSMContext) -> None:
    audience = callback.data.split(":")[2]
    if audience == "book":
        await state.update_data(audience="book")
        await callback.message.edit_text(strings.BC_ASK_BOOK)
        await callback.answer()
        return
    await _confirm(callback.message.edit_text, state, audience, None, _AUD_LABEL[audience])
    await callback.answer()


@router.message(BroadcastStates.audience, F.text.regexp(r"^\d+$"))
async def on_book_number(message: Message, state: FSMContext) -> None:
    book = int(message.text)
    await _confirm(message.answer, state, "book", book, f"Kitob {book}")


async def _confirm(render, state: FSMContext, audience: str, book: int | None, label: str) -> None:
    """`render` is whichever coroutine puts text on screen — edit_text from a
    callback, answer from a message. One place counts the audience and the ETA, so
    the number the admin approves is the number the chunk loop will walk."""
    count = await sync_to_async(audience_count)(audience, book)
    if not count:
        await render(strings.BC_EMPTY)
        await state.clear()
        return
    data = await state.get_data()
    await state.update_data(audience=audience, book=book)
    await state.set_state(BroadcastStates.confirm)
    await render(
        strings.BC_CONFIRM.format(
            count=count, mode=_MODE_LABEL.get(data.get("mode"), "?"),
            audience=label, eta=eta_for(count),
        ),
        reply_markup=_kb([[("✅ Ha, yubor", "bc:go"), ("❌ Bekor", "bc:cancel")]]),
    )


@router.callback_query(F.data == "bc:go")
async def on_confirm(callback: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    if "from_chat_id" not in data:
        # Second tap on the same button: the first one consumed the state. Without
        # this it would either crash or start a second send to everyone.
        await callback.answer()
        return
    broadcast = await sync_to_async(start_broadcast)(
        admin_telegram_id=callback.from_user.id,
        from_chat_id=data["from_chat_id"],
        message_id=data["message_id"],
        mode=data["mode"],
        audience=data["audience"],
        book=data.get("book"),
        progress_chat_id=callback.message.chat.id,
        progress_message_id=callback.message.message_id,
    )
    await state.clear()
    text = await sync_to_async(progress_text)(broadcast)
    await callback.message.edit_text(text, reply_markup=progress_kb(broadcast.id, "running"))
    run_broadcast.delay(broadcast.id)
    await callback.answer(strings.BC_STARTED)


@router.callback_query(F.data == "bc:cancel")
async def on_cancel(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await callback.message.edit_text(strings.BC_CANCELLED)
    await callback.answer()


@router.callback_query(F.data.startswith("bc:pause:"))
async def on_pause(callback: CallbackQuery) -> None:
    broadcast = await sync_to_async(set_status)(int(callback.data.split(":")[2]), "paused")
    if broadcast is not None:
        await callback.message.edit_reply_markup(reply_markup=progress_kb(broadcast.id, "paused"))
    await callback.answer()


@router.callback_query(F.data.startswith("bc:resume:"))
async def on_resume(callback: CallbackQuery) -> None:
    broadcast = await sync_to_async(set_status)(int(callback.data.split(":")[2]), "running")
    if broadcast is not None:
        await callback.message.edit_reply_markup(reply_markup=progress_kb(broadcast.id, "running"))
        run_broadcast.delay(broadcast.id)
    await callback.answer()
