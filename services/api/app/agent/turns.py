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
from app.events import bus
from app.models import Chat, User
from app.sarvam import OutOfCreditsError, SarvamError
from app.schemas import TurnStatus

log = logging.getLogger(__name__)

TURN_TIMEOUT_SECONDS = 300

ERROR_REPLY = {
    "en-IN": "Sorry, something went wrong on my side. Please try again in a moment.",
    "hi-IN": "माफ़ कीजिए, मेरी तरफ़ से कुछ गड़बड़ हो गई। कृपया थोड़ी देर में फिर कोशिश करें।",
    "te-IN": "క్షమించండి, నా వైపు ఏదో పొరపాటు జరిగింది. కాసేపటి తర్వాత మళ్ళీ ప్రయత్నించండి.",
    "ta-IN": "மன்னிக்கவும், என் பக்கம் ஏதோ பிழை ஏற்பட்டது. சிறிது நேரம் கழித்து மீண்டும் முயற்சிக்கவும்.",
}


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
                kind = (
                    "out_of_credits"
                    if isinstance(error, OutOfCreditsError)
                    else ("model" if isinstance(error, SarvamError) else "internal")
                )
                await add_message(
                    session,
                    chat,
                    "assistant",
                    ERROR_REPLY.get(lang, ERROR_REPLY["en-IN"]),
                    language=lang,
                    meta={"error": kind},
                )
        except Exception:
            log.exception("Could not report the turn error to the user")


turns = TurnRunner()
