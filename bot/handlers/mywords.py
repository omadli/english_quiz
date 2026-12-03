"""Quick add to the personal dictionary: /soz apple - olma.

The full experience (texts, marking, games) lives in the Mini App's Lug'atim
tab; this command is just the fast path from chat.
"""

from aiogram import Router
from aiogram.filters import Command, CommandObject
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message, WebAppInfo
from asgiref.sync import sync_to_async
from django.conf import settings

from apps.accounts.models import User
from apps.mywords.services.dictionary import add_words

router = Router()

USAGE = (
    "So'z qo'shish: <code>/soz apple</code> yoki <code>/soz apple - olma</code>\n"
    "Tarjima bermasangiz, bazadan qidiramiz."
)


def _mywords_markup() -> InlineKeyboardMarkup | None:
    base = settings.WEBAPP_URL
    if not base:
        return None
    url = base.rstrip("/") + "/?view=mywords"
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="📒 Lug'atim", web_app=WebAppInfo(url=url))
    ]])


@router.message(Command("soz"))
async def cmd_soz(message: Message, command: CommandObject, user: User) -> None:
    args = (command.args or "").strip()
    if not args:
        await message.answer(USAGE)
        return
    en, _, uz = args.partition("-")
    result = await sync_to_async(add_words)(user, [{"en": en, "uz": uz.strip()}])
    if not result["added"]:
        await message.answer(USAGE)
        return
    word = result["added"][0]
    if word.uz:
        text = f"✅ Lug'atingizga qo'shildi: <b>{word.en}</b> — {word.uz}"
    else:
        text = (
            f"➕ <b>{word.en}</b> qo'shildi, lekin tarjimasi bazada topilmadi.\n"
            f"Tarjimasini yozing: <code>/soz {word.en} - tarjimasi</code>"
        )
    await message.answer(text, reply_markup=_mywords_markup())
