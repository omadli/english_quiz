"""Creating and describing a broadcast. The sending loop is in tasks.py."""

from django.conf import settings
from django.utils import timezone

from apps.adminpanel.models import Broadcast
from apps.adminpanel.services.audience import audience_count
from bot.sender import broadcast_progress_markup, edit_text

_LABELS = {"all": "hamma", "active": "faollar", "book": "kitob bo'yicha"}


def start(
    *,
    admin_telegram_id: int,
    from_chat_id: int,
    message_id: int,
    mode: str,
    audience: str,
    book: int | None,
    progress_chat_id: int | None = None,
    progress_message_id: int | None = None,
) -> Broadcast:
    return Broadcast.objects.create(
        from_chat_id=from_chat_id,
        message_id=message_id,
        mode=mode,
        audience=audience,
        audience_book=book,
        total=audience_count(audience, book),
        created_by_telegram_id=admin_telegram_id,
        progress_chat_id=progress_chat_id,
        progress_message_id=progress_message_id,
    )


def eta_for(remaining: int) -> int:
    """Minutes left at the configured rate. Shared with the bot's confirmation
    prompt so the estimate an admin approves matches the one they then watch."""
    return round(max(0, remaining) / max(settings.BROADCAST_RATE, 1) / 60)


def eta_minutes(b: Broadcast) -> int:
    return eta_for(b.total - b.handled)


def progress_text(b: Broadcast) -> str:
    head = {
        Broadcast.Status.RUNNING: "📣 <b>Yuborilmoqda</b>",
        Broadcast.Status.PAUSED: "⏸ <b>To'xtatildi</b>",
        Broadcast.Status.DONE: "✅ <b>Yakunlandi</b>",
        Broadcast.Status.CANCELLED: "❌ <b>Bekor qilindi</b>",
    }[b.status]
    lines = [
        f"{head} · {_LABELS.get(b.audience, b.audience)}",
        f"{b.handled} / {b.total}",
        f"✅ {b.sent} · 🚫 {b.blocked} · ⚠️ {b.failed}",
    ]
    if b.status == Broadcast.Status.RUNNING:
        lines.append(f"~{eta_minutes(b)} daqiqa qoldi")
    return "\n".join(lines)


def set_status(broadcast_id: int, status: str) -> Broadcast | None:
    b = Broadcast.objects.filter(id=broadcast_id).first()
    if b is None:
        return None
    b.status = status
    if status in (Broadcast.Status.DONE, Broadcast.Status.CANCELLED):
        b.finished_at = timezone.now()
    b.save(update_fields=["status", "finished_at", "updated_at"])
    push_progress(b)
    return b


def push_progress(b: Broadcast) -> None:
    """Always re-send the keyboard: an edit without one removes it, and the pause
    button has to survive every progress update."""
    if b.progress_chat_id and b.progress_message_id:
        edit_text(
            b.progress_chat_id,
            b.progress_message_id,
            progress_text(b),
            broadcast_progress_markup(b.id, b.status),
        )
