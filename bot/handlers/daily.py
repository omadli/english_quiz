from aiogram import F, Router
from aiogram.types import Message
from asgiref.sync import sync_to_async

from apps.accounts.models import User
from apps.learning.models import LearningProfile
from apps.learning.services.deliver import (
    _webapp_today_url,
    today_session_payload,
)
from apps.learning.services.exam_app import open_exam_sessions
from apps.learning.services.exam_deliver import exam_webapp_url, run_exam
from bot import strings
from bot.sender import _send_daily, exam_webapp_markup

router = Router()


@router.message(F.text == strings.MENU_TODAY)
async def menu_today(message: Message, user: User) -> None:
    """Re-send today's morning task (word list + one combined audio) on demand."""
    note = await message.answer(strings.TODAY_PREPARING)
    result = await sync_to_async(today_session_payload)(user.id)
    try:
        await note.delete()
    except Exception:
        pass
    if result is None:
        await message.answer(strings.TODAY_NONE)
        return
    caption, audio = result
    await _send_daily(message.bot, message.chat.id, caption, audio, _webapp_today_url())


def _has_open_exam(user_id: int) -> bool:
    profile = LearningProfile.objects.select_related("user").filter(user_id=user_id).first()
    return bool(profile and open_exam_sessions(profile))


@router.message(F.text == strings.MENU_EXAM)
async def menu_exam(message: Message, user: User) -> None:
    """Opens the exam that COUNTS — the same sectioned Mini App exam the evening
    prompt opens. It used to run a separate practice quiz that never finalized the
    day, so a learner could 'take the exam' and still be counted as skipping it
    (which now also holds back their next unit). Practice lives under 🧠 Test."""
    url = exam_webapp_url()
    if url is None:  # no Mini App configured → the poll exam, which also finalizes
        if await sync_to_async(run_exam)(user.id) is None:
            await message.answer(strings.EXAM_NONE_OPEN)
        return
    if not await sync_to_async(_has_open_exam)(user.id):
        await message.answer(strings.EXAM_NONE_OPEN)
        return
    await message.answer(strings.EXAM_PROMPT, reply_markup=exam_webapp_markup(url))
