from aiogram import Router
from aiogram.filters import BaseFilter, Command
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    TelegramObject,
    WebAppInfo,
)
from asgiref.sync import sync_to_async
from django.conf import settings

from apps.accounts.models import User
from apps.accounts.services.adminauth import is_admin
from apps.adminpanel.services.stats import overview
from apps.adminpanel.tasks import send_db_backup
from bot import strings

router = Router()


class IsAdmin(BaseFilter):
    """Admin-only router. Non-admins get no reply at all — the command's existence
    is not advertised."""

    def _allowed(self, event: TelegramObject) -> bool:
        user = getattr(event, "from_user", None)
        return user is not None and is_admin(user.id)

    async def __call__(self, event: TelegramObject) -> bool:
        return self._allowed(event)


router.message.filter(IsAdmin())


def panel_url() -> str | None:
    """The panel lives next to the Mini App, not under it — /webapp/ is the
    learner page, /panel/ is this one."""
    base = settings.WEBAPP_URL
    if not base:
        return None
    return base.split("/webapp")[0].rstrip("/") + "/panel/"


@router.message(Command("admin", "stats"))
async def cmd_admin(message: Message, user: User) -> None:
    """/stats is the same screen under the name people reach for."""
    data = await sync_to_async(overview)()
    text = strings.ADMIN_STATS.format(
        today_new=data["today"]["new_users"],
        today_active=data["today"]["active"],
        today_completed=data["today"]["completed"],
        today_passed=data["today"]["passed"],
        users=data["totals"]["users"],
        active=data["totals"]["active"],
        paused=data["totals"]["paused"],
        blocked=data["totals"]["blocked"],
    )
    url = panel_url()
    markup = None
    if url:
        markup = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="📊 Panel", web_app=WebAppInfo(url=url))
        ]])
    await message.answer(text, reply_markup=markup)


@router.message(Command("backup"))
async def cmd_backup(message: Message) -> None:
    """On-demand copy of the 02:00 job. The worker does the dump — pg_dump on a
    big database would otherwise stall the bot."""
    await sync_to_async(send_db_backup.delay)()
    await message.answer(strings.BACKUP_QUEUED)
