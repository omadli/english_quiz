from celery import shared_task
from django.conf import settings
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from apps.accounts.models import TelegramAccount
from apps.adminpanel.models import Broadcast, BroadcastFailure
from apps.adminpanel.services import broadcast as bc
from apps.adminpanel.services.audience import audience_chunk
from apps.adminpanel.services.rollup import rollup_day, yesterday
from bot.broadcast_sender import send_chunk


@shared_task
def rollup_daily_stats() -> None:
    rollup_day(yesterday())


@shared_task
def run_broadcast(broadcast_id: int) -> None:
    """One chunk per task, then re-queue itself. Each run is ~20 s, so a deploy or
    a worker restart loses at most one chunk and the cursor picks it back up."""
    b = Broadcast.objects.filter(id=broadcast_id).first()
    if b is None or b.status != Broadcast.Status.RUNNING:
        return  # paused, cancelled or gone — stop the chain

    rows = audience_chunk(b.audience, b.audience_book, b.cursor_id, settings.BROADCAST_CHUNK)
    if not rows:
        b.status = Broadcast.Status.DONE
        b.finished_at = timezone.now()
        b.save(update_fields=["status", "finished_at", "updated_at"])
        bc.push_progress(b)
        return

    try:
        result = send_chunk(
            b.mode, b.from_chat_id, b.message_id, [tg for _id, tg in rows], settings.BROADCAST_RATE
        )
    except Exception:  # noqa: BLE001 — pause instead of dying "running" and silent
        # The chain stops here either way; leaving the row RUNNING would show a
        # broadcast that looks alive, offers no resume button, and never moves.
        b.status = Broadcast.Status.PAUSED
        b.save(update_fields=["status", "updated_at"])
        bc.push_progress(b)
        raise

    with transaction.atomic():
        if result.blocked:
            TelegramAccount.objects.filter(telegram_id__in=result.blocked).update(blocked_bot=True)
        if result.failures:
            BroadcastFailure.objects.bulk_create([
                BroadcastFailure(broadcast=b, telegram_id=tg, reason=reason)
                for tg, reason in result.failures
            ])
        Broadcast.objects.filter(id=b.id).update(
            cursor_id=rows[-1][0],
            sent=F("sent") + result.sent,
            blocked=F("blocked") + len(result.blocked),
            failed=F("failed") + len(result.failures),
        )
    b.refresh_from_db()
    bc.push_progress(b)
    run_broadcast.apply_async((broadcast_id,))


@shared_task
def retry_failed_broadcast(broadcast_id: int) -> None:
    """Second pass over the failures. Most of them are transient (network, a
    momentary 429), so the ones that now succeed simply lose their row."""
    b = Broadcast.objects.filter(id=broadcast_id).first()
    if b is None:
        return
    targets = list(b.failures.values_list("telegram_id", flat=True))
    if not targets:
        return

    b.failures.all().delete()
    Broadcast.objects.filter(id=b.id).update(failed=0)
    result = send_chunk(b.mode, b.from_chat_id, b.message_id, targets, settings.BROADCAST_RATE)
    with transaction.atomic():
        if result.blocked:
            TelegramAccount.objects.filter(telegram_id__in=result.blocked).update(blocked_bot=True)
        if result.failures:
            BroadcastFailure.objects.bulk_create([
                BroadcastFailure(broadcast=b, telegram_id=tg, reason=reason)
                for tg, reason in result.failures
            ])
        Broadcast.objects.filter(id=b.id).update(
            sent=F("sent") + result.sent,
            blocked=F("blocked") + len(result.blocked),
            failed=len(result.failures),
        )
    b.refresh_from_db()
    bc.push_progress(b)
