"""Speak assistant replies with bulbul:v4-flash (F029).

REST TTS accepts at most 2,500 characters, so long replies are split and the WAV
chunks are concatenated. Failures never fail the chat turn: the text reply is already stored.
"""

from __future__ import annotations

import asyncio
import io
import logging
import re
import uuid
import wave
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.events import bus
from app.models import Chat, Message, User
from app.sarvam import SarvamError, get_sarvam, normalize_language
from app.schemas import MessageAudioReady

log = logging.getLogger(__name__)

# Stay under the REST 2,500-character cap so a trailing space never trips a 400.
TTS_MAX_CHARS = 2400
_SENTENCE_END = re.compile(r"(?<=[.!?।॥\n])\s+")
_MD_LINK = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_MD_MARKS = re.compile(r"[*_`#]+")
_MULTI_SPACE = re.compile(r"[ \t]+")


def speech_text(text: str) -> str:
    """Strip markdown so the voice does not read asterisks and hashes."""
    cleaned = _MD_LINK.sub(r"\1", text or "")
    cleaned = _MD_MARKS.sub("", cleaned)
    cleaned = _MULTI_SPACE.sub(" ", cleaned)
    return cleaned.strip()


def chunk_text(text: str, limit: int = TTS_MAX_CHARS) -> list[str]:
    spoken = speech_text(text)
    if not spoken:
        return []
    if len(spoken) <= limit:
        return [spoken]
    chunks: list[str] = []
    buf = ""
    for part in _SENTENCE_END.split(spoken):
        piece = part.strip()
        if not piece:
            continue
        if len(piece) > limit:
            if buf:
                chunks.append(buf)
                buf = ""
            for i in range(0, len(piece), limit):
                chunks.append(piece[i : i + limit])
            continue
        candidate = f"{buf} {piece}".strip() if buf else piece
        if len(candidate) <= limit:
            buf = candidate
        else:
            chunks.append(buf)
            buf = piece
    if buf:
        chunks.append(buf)
    return chunks


def concat_wavs(parts: list[bytes]) -> bytes:
    if not parts:
        raise ValueError("no audio chunks")
    if len(parts) == 1:
        return parts[0]
    frames: list[bytes] = []
    params: tuple[int, int, int, int, str, str] | None = None
    for blob in parts:
        with wave.open(io.BytesIO(blob), "rb") as src:
            current = src.getparams()
            key = (
                current.nchannels,
                current.sampwidth,
                current.framerate,
                current.nframes,
                current.comptype,
                current.compname,
            )
            if params is None:
                params = key
            elif key[:3] != params[:3] or key[4:] != params[4:]:
                raise ValueError("TTS chunks have different WAV formats")
            frames.append(src.readframes(src.getnframes()))
    assert params is not None
    out = io.BytesIO()
    with wave.open(out, "wb") as dest:
        dest.setnchannels(params[0])
        dest.setsampwidth(params[1])
        dest.setframerate(params[2])
        dest.writeframes(b"".join(frames))
    return out.getvalue()


async def last_user_was_voice(session: AsyncSession, chat_id: uuid.UUID) -> bool:
    row = await session.scalar(
        select(Message)
        .where(Message.chat_id == chat_id, Message.role == "user")
        .order_by(Message.created_at.desc())
        .limit(1)
    )
    return bool(row and (row.meta or {}).get("source") == "voice")


async def should_speak(session: AsyncSession, user: User, chat: Chat, message: Message | None = None) -> bool:
    # Morning briefings are always spoken (F032), even if voice replies are off.
    if message is not None and (message.meta or {}).get("type") == "briefing":
        return True
    if chat.kind == "briefings":
        return True
    if user.voice_replies:
        return True
    return await last_user_was_voice(session, chat.id)


async def synthesize(text: str, language: str) -> bytes:
    chunks = chunk_text(text)
    if not chunks:
        raise SarvamError("Nothing to speak")
    sarvam = get_sarvam()
    parts: list[bytes] = []
    for chunk in chunks:
        parts.append(await sarvam.tts(chunk, language))
    return concat_wavs(parts)


async def maybe_speak_reply(session: AsyncSession, chat: Chat, message: Message) -> None:
    """Attach TTS audio to a displayable assistant message when the user wants speech."""
    if message.role != "assistant" or not (message.content or "").strip() or message.audio_path:
        return
    user = await session.get(User, chat.user_id)
    if user is None:
        return
    try:
        if not await should_speak(session, user, chat, message):
            return
        language = normalize_language(message.language, user.default_language)
        audio = await synthesize(message.content or "", language)
        folder = get_settings().media_path / "tts" / str(user.id)
        path = folder / f"{message.id}.wav"

        def _store() -> None:
            folder.mkdir(parents=True, exist_ok=True)
            path.write_bytes(audio)

        await asyncio.to_thread(_store)
        message.audio_path = str(path)
        await session.commit()
        await session.refresh(message)
        bus.publish(
            chat.user_id,
            "message.audio_ready",
            MessageAudioReady(
                message_id=message.id,
                chat_id=chat.id,
                audio_url=f"/api/messages/{message.id}/audio",
            ),
        )
    except Exception:
        log.exception("TTS failed for message %s", message.id)


def tts_path_for(user_id: uuid.UUID, message_id: uuid.UUID) -> Path:
    return get_settings().media_path / "tts" / str(user_id) / f"{message_id}.wav"
