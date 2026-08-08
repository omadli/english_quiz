from unittest.mock import patch

import pytest

from apps.accounts.models import TelegramAccount, User
from apps.adminpanel.models import Broadcast, BroadcastFailure
from apps.adminpanel.services import broadcast as bc
from apps.adminpanel.tasks import run_broadcast
from apps.learning.models import LearningProfile
from bot.broadcast_sender import ChunkResult

pytestmark = pytest.mark.django_db


def _learner(tg_id):
    user = User.objects.create(first_name=f"U{tg_id}")
    LearningProfile.objects.create(user=user, onboarded=True)
    return TelegramAccount.objects.create(user=user, telegram_id=tg_id)


def _broadcast(**kwargs):
    return bc.start(
        admin_telegram_id=111, from_chat_id=111, message_id=9,
        mode="forward", audience="all", book=None, **kwargs
    )


@pytest.fixture(autouse=True)
def _no_telegram():
    """push_progress() is the only thing that talks to Telegram from here."""
    with patch.object(bc, "edit_text"):
        yield


def test_start_records_the_audience_size():
    _learner(1), _learner(2)
    b = _broadcast()
    assert b.status == Broadcast.Status.RUNNING and b.total == 2


def test_run_sends_a_chunk_advances_the_cursor_and_requeues(settings):
    settings.BROADCAST_CHUNK = 2
    accounts = [_learner(i) for i in range(1, 5)]
    b = _broadcast()
    with patch("apps.adminpanel.tasks.send_chunk", return_value=ChunkResult(sent=2)) as send, \
         patch("apps.adminpanel.tasks.run_broadcast.apply_async") as again:
        run_broadcast(b.id)
    assert send.call_args.args[3] == [1, 2]  # first two telegram ids
    b.refresh_from_db()
    assert b.sent == 2 and b.cursor_id == accounts[1].id
    again.assert_called_once()  # the chain continues itself


def test_run_marks_blockers_and_records_failures(settings):
    settings.BROADCAST_CHUNK = 10
    _learner(1), _learner(2), _learner(3)
    b = _broadcast()
    result = ChunkResult(sent=1, blocked=[2], failures=[(3, "chat not found")])
    with patch("apps.adminpanel.tasks.send_chunk", return_value=result), \
         patch("apps.adminpanel.tasks.run_broadcast.apply_async"):
        run_broadcast(b.id)
    b.refresh_from_db()
    assert (b.sent, b.blocked, b.failed) == (1, 1, 1)
    assert TelegramAccount.objects.get(telegram_id=2).blocked_bot is True
    assert BroadcastFailure.objects.get().telegram_id == 3


def test_run_finishes_when_the_audience_is_exhausted():
    _learner(1)
    b = _broadcast()
    with patch("apps.adminpanel.tasks.send_chunk", return_value=ChunkResult(sent=1)), \
         patch("apps.adminpanel.tasks.run_broadcast.apply_async"):
        run_broadcast(b.id)  # sends the only recipient
        run_broadcast(b.id)  # nothing left
    b.refresh_from_db()
    assert b.status == Broadcast.Status.DONE and b.finished_at is not None


def test_paused_and_cancelled_runs_send_nothing():
    _learner(1)
    for status in (Broadcast.Status.PAUSED, Broadcast.Status.CANCELLED):
        b = _broadcast()
        Broadcast.objects.filter(id=b.id).update(status=status)
        with patch("apps.adminpanel.tasks.send_chunk") as send:
            run_broadcast(b.id)
        send.assert_not_called()


def test_progress_text_shows_counters_and_a_share():
    _learner(1)
    b = _broadcast()
    Broadcast.objects.filter(id=b.id).update(total=100, sent=40, blocked=5, failed=5)
    b.refresh_from_db()
    text = bc.progress_text(b)
    assert "50" in text and "100" in text  # 50 handled of 100


def test_retry_resends_only_the_failures_and_clears_the_fixed_ones():
    _learner(1), _learner(2)
    b = _broadcast()
    BroadcastFailure.objects.create(broadcast=b, telegram_id=1, reason="network")
    BroadcastFailure.objects.create(broadcast=b, telegram_id=2, reason="network")
    from apps.adminpanel.tasks import retry_failed_broadcast

    result = ChunkResult(sent=1, failures=[(2, "still broken")])
    with patch("apps.adminpanel.tasks.send_chunk", return_value=result) as send:
        retry_failed_broadcast(b.id)
    assert send.call_args.args[3] == [1, 2]
    b.refresh_from_db()
    assert b.sent == 1 and b.failed == 1
    assert [f.telegram_id for f in b.failures.all()] == [2]  # 1 succeeded, row gone


def test_retry_on_a_broadcast_with_no_failures_does_nothing():
    _learner(1)
    b = _broadcast()
    from apps.adminpanel.tasks import retry_failed_broadcast

    with patch("apps.adminpanel.tasks.send_chunk") as send:
        retry_failed_broadcast(b.id)
    send.assert_not_called()


def test_progress_keeps_the_pause_button():
    """editMessageText without a markup DROPS the keyboard — the first progress
    update would leave the admin with no way to stop a 50k send."""
    b = _broadcast()
    Broadcast.objects.filter(id=b.id).update(progress_chat_id=111, progress_message_id=5)
    b.refresh_from_db()
    with patch.object(bc, "edit_text") as edit:
        bc.push_progress(b)
    markup = edit.call_args.args[3]
    assert markup is not None
    assert markup.inline_keyboard[0][0].callback_data == f"bc:pause:{b.id}"


def test_a_crashed_chunk_pauses_instead_of_pretending_to_run(settings):
    """If a chunk raises, the chain stops. Leaving the row 'running' would show a
    broadcast that is silently dead and offers no resume button."""
    settings.BROADCAST_CHUNK = 10
    _learner(1)
    b = _broadcast()
    with patch("apps.adminpanel.tasks.send_chunk", side_effect=RuntimeError("redis gone")), \
         patch("apps.adminpanel.tasks.run_broadcast.apply_async") as again, \
         pytest.raises(RuntimeError):
        run_broadcast(b.id)  # re-raised on purpose: the traceback belongs in the logs
    b.refresh_from_db()
    assert b.status == Broadcast.Status.PAUSED  # ...but the row is safe to resume
    again.assert_not_called()
