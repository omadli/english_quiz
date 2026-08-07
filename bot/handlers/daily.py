from zoneinfo import ZoneInfo

from aiogram import F, Router
from aiogram.types import Message
from asgiref.sync import sync_to_async
from django.conf import settings
from django.utils import timezone

from apps.accounts.models import User
from apps.learning.models import DailySession, LearningProfile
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


def _closed_exam_message(user_id: int) -> str:
    """Why there's no exam to take. A failed day has no retake — its words come
    back tomorrow — so it must NOT be reported as 'topshirilgan'."""
    profile = LearningProfile.objects.select_related("user").filter(user_id=user_id).first()
    if profile is None:
        return strings.EXAM_NONE_OPEN
    today = timezone.now().astimezone(ZoneInfo(profile.timezone)).date()
    session = DailySession.objects.filter(user=profile.user, date=today).first()
    if session is None:
        return strings.EXAM_NONE_OPEN
    if session.passed:
        return strings.EXAM_ALREADY_PASSED
    return strings.EXAM_FAILED_TODAY.format(pct=round(settings.EXAM_PASS_RATIO * 100))


@router.message(F.text == strings.MENU_EXAM)
async def menu_exam(message: Message, user: User) -> None:
    """Opens the exam that COUNTS — the same sectioned Mini App exam the evening
    prompt opens. It used to run a separate practice quiz that never finalized the
    day, so a learner could 'take the exam' and still be counted as skipping it
    (which now also holds back their next unit). Practice lives under 🧠 Test."""
    url = exam_webapp_url()
    if url is None:  # no Mini App configured → the poll exam, which also finalizes
        if await sync_to_async(run_exam)(user.id) is None:
            await message.answer(await sync_to_async(_closed_exam_message)(user.id))
        return
    if not await sync_to_async(_has_open_exam)(user.id):
        await message.answer(await sync_to_async(_closed_exam_message)(user.id))
        return
    await message.answer(strings.EXAM_PROMPT, reply_markup=exam_webapp_markup(url))
