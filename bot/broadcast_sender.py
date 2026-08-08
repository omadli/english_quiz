"""Sending one chunk of a broadcast.

Deliberately DB-free: it takes ids and returns what happened. The caller records
it. That keeps Telegram's failure modes in one readable place and lets the whole
thing be tested with a mock bot and no database."""

import asyncio
import time
from dataclasses import dataclass, field

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter

from bot.sender import _make_bot

_MIN_RATE = 5.0


@dataclass
class ChunkResult:
    sent: int = 0
    blocked: list[int] = field(default_factory=list)
    failures: list[tuple[int, str]] = field(default_factory=list)


async def _deliver(bot: Bot, mode: str, from_chat_id: int, message_id: int, chat_id: int) -> None:
    send = bot.copy_message if mode == "copy" else bot.forward_message
    await send(chat_id=chat_id, from_chat_id=from_chat_id, message_id=message_id)


async def _run(
    mode: str, from_chat_id: int, message_id: int, telegram_ids: list[int], rate: float
) -> ChunkResult:
    result = ChunkResult()
    bot = _make_bot()
    current_rate = max(rate, _MIN_RATE)
    try:
        for chat_id in telegram_ids:
            started = time.monotonic()
            retried = False
            while True:
                try:
                    await _deliver(bot, mode, from_chat_id, message_id, chat_id)
                    result.sent += 1
                except TelegramRetryAfter as exc:
                    # Telegram is telling us the exact wait. Honour it, slow the
                    # rest of this chunk down, and give the user one more try.
                    await asyncio.sleep(exc.retry_after)
                    current_rate = max(_MIN_RATE, current_rate / 2)
                    if not retried:
                        retried = True
                        continue
                    result.failures.append((chat_id, "flood: retry_after"))
                except TelegramForbiddenError:
                    result.blocked.append(chat_id)
                except TelegramBadRequest as exc:
                    result.failures.append((chat_id, str(exc)[:200]))
                except Exception as exc:  # noqa: BLE001 — one bad chat must not end the run
                    result.failures.append((chat_id, str(exc)[:200]))
                break
            # Pace to stay under Telegram's ~30 msg/s ceiling for the whole bot.
            spare = 1 / current_rate - (time.monotonic() - started)
            if spare > 0:
                await asyncio.sleep(spare)
    finally:
        await bot.session.close()
    return result


def send_chunk(
    mode: str, from_chat_id: int, message_id: int, telegram_ids: list[int], rate: float
) -> ChunkResult:
    """One Bot session for the whole chunk (bot/sender.py opens one per message,
    which is fine for a single send and ruinous for 50 000)."""
    return asyncio.run(_run(mode, from_chat_id, message_id, telegram_ids, rate))
