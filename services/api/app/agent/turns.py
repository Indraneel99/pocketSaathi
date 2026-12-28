"""Runs dispatcher turns in the background, at most one per chat at a time.

A message that arrives while a turn is running marks the chat dirty; the runner then
does one more turn so the new message is answered.
"""

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable

from app.agent.dispatcher import run_turn
from app.chat.service import add_message
from app.db import SessionLocal
from app.errors import describe
from app.events import bus
from app.models import Chat, User
from app.schemas import TurnStatus

log = logging.getLogger(__name__)

TURN_TIMEOUT_SECONDS = 300


class TurnRunner:
    def __init__(self, run: Callable[[uuid.UUID], Awaitable[None]] | None = None) -> None:
        self._run_turn = run
        self._running: dict[uuid.UUID, asyncio.Task[None]] = {}
        self._dirty: set[uuid.UUID] = set()

    def is_running(self, chat_id: uuid.UUID) -> bool:
        return chat_id in self._running

    def schedule(self, chat_id: uuid.UUID, user_id: uuid.UUID) -> None:
        if chat_id in self._running:
            self._dirty.add(chat_id)
            return
        self._running[chat_id] = asyncio.create_task(self._drive(chat_id, user_id))

    async def wait(self, chat_id: uuid.UUID) -> None:
        while (task := self._running.get(chat_id)) is not None:
            await asyncio.shield(task)

    async def _drive(self, chat_id: uuid.UUID, user_id: uuid.UUID) -> None:
        bus.publish(user_id, "turn.status", TurnStatus(chat_id=chat_id, running=True))
        try:
            while True:
                self._dirty.discard(chat_id)
                try:
                    await asyncio.wait_for(self._call(chat_id), TURN_TIMEOUT_SECONDS)
                except Exception as e:
                    log.exception("Dispatcher turn failed for chat %s", chat_id)
                    await self._report_error(chat_id, e)
                if chat_id not in self._dirty:
                    break
        finally:
            self._running.pop(chat_id, None)
            bus.publish(user_id, "turn.status", TurnStatus(chat_id=chat_id, running=False))

    async def _call(self, chat_id: uuid.UUID) -> None:
        await (self._run_turn or run_turn)(chat_id)

    async def _report_error(self, chat_id: uuid.UUID, error: Exception) -> None:
        try:
            async with SessionLocal() as session:
                chat = await session.get(Chat, chat_id)
                if chat is None:
                    return
                user = await session.get(User, chat.user_id)
                lang = user.default_language if user else "en-IN"
                kind, text, recovery = describe(error, lang)
                await add_message(
                    session,
                    chat,
                    "assistant",
                    text,
                    language=lang,
                    meta={"error": kind, "recovery": recovery},
                )
        except Exception:
            log.exception("Could not report the turn error to the user")


turns = TurnRunner()
