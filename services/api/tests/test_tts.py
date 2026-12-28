"""Chunking, WAV concat, and when assistant replies get spoken audio."""

import asyncio
import io
import uuid
import wave
from pathlib import Path

import httpx
import pytest
from sqlalchemy import delete, select

from app.chat.service import add_message
from app.db import SessionLocal
from app.main import app
from app.memory.folders import seed_default_folders
from app.models import Chat, Message, User
from app.security import SESSION_COOKIE, sign_session
from app.voice.speak import chunk_text, concat_wavs, maybe_speak_reply, speech_text


def _wav(frames: bytes = b"\x00\x00" * 8, rate: int = 22050) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as dest:
        dest.setnchannels(1)
        dest.setsampwidth(2)
        dest.setframerate(rate)
        dest.writeframes(frames)
    return buf.getvalue()


def test_speech_text_strips_markdown():
    assert speech_text("**Hello** [there](https://example.com)") == "Hello there"


def test_chunk_text_splits_long_replies_under_the_api_limit():
    sentence = "This is a sentence about the calendar. "
    text = sentence * 120
    chunks = chunk_text(text)
    assert len(chunks) > 1
    assert all(len(c) <= 2400 for c in chunks)
    assert "".join(chunks).replace(" ", "") == speech_text(text).replace(" ", "")


def test_concat_wavs_joins_pcm():
    joined = concat_wavs([_wav(b"\x01\x00" * 4), _wav(b"\x02\x00" * 4)])
    with wave.open(io.BytesIO(joined), "rb") as src:
        assert src.getnframes() == 8
        assert src.readframes(8) == b"\x01\x00" * 4 + b"\x02\x00" * 4


@pytest.fixture
async def client(db):
    async with SessionLocal() as s:
        user = User(google_sub=f"test-{uuid.uuid4()}", email=f"{uuid.uuid4().hex[:10]}@example.com")
        s.add(user)
        await s.flush()
        await seed_default_folders(s, user.id)
        await s.commit()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        cookies={SESSION_COOKIE: sign_session(user.id)},
    ) as c:
        yield c, user
    async with SessionLocal() as s:
        await s.execute(delete(User).where(User.id == user.id))
        await s.commit()


@pytest.fixture
def live_speak(monkeypatch, tmp_path):
    """Undo the autouse TTS stub and fake Bulbul with a tiny WAV."""
    calls: list[tuple[str, str]] = []

    class Fake:
        async def tts(self, text, language_code, speaker=None):
            calls.append((text, language_code))
            return _wav()

    monkeypatch.setattr("app.voice.speak.maybe_speak_reply", maybe_speak_reply)
    monkeypatch.setattr("app.voice.speak.get_sarvam", lambda: Fake())

    class Settings:
        media_path = tmp_path

    monkeypatch.setattr("app.voice.speak.get_settings", lambda: Settings())
    monkeypatch.setattr("app.chat.routes.get_settings", lambda: Settings())
    return calls, tmp_path


async def test_voice_replies_on_attaches_audio(client, live_speak):
    c, user = client
    calls, media = live_speak
    async with SessionLocal() as s:
        row = await s.get(User, user.id)
        assert row is not None
        row.voice_replies = True
        await s.commit()
        chat = Chat(user_id=user.id, title="tts")
        s.add(chat)
        await s.commit()
        await s.refresh(chat)
        await add_message(s, chat, "user", "hello", language="en-IN")
        msg = await add_message(s, chat, "assistant", "Hi, how can I help?", language="en-IN")
        await s.refresh(msg)
        assert msg.audio_path
        message_id = msg.id
        chat_id = chat.id

    assert calls == [("Hi, how can I help?", "en-IN")]
    audio = await c.get(f"/api/messages/{message_id}/audio")
    assert audio.status_code == 200
    assert audio.content[:4] == b"RIFF"
    saved = await asyncio.to_thread(lambda: list(Path(media).rglob("*.wav")))
    assert len(saved) == 1

    msgs = (await c.get(f"/api/chats/{chat_id}/messages")).json()
    assert msgs[-1]["audio_url"] == f"/api/messages/{message_id}/audio"


async def test_text_message_without_voice_replies_is_silent(client, live_speak):
    _c, user = client
    calls, _media = live_speak
    async with SessionLocal() as s:
        chat = Chat(user_id=user.id, title="silent")
        s.add(chat)
        await s.commit()
        await s.refresh(chat)
        await add_message(s, chat, "user", "hello", language="en-IN")
        msg = await add_message(s, chat, "assistant", "Hi.", language="en-IN")
        await s.refresh(msg)
        assert msg.audio_path is None
    assert calls == []


async def test_voice_note_gets_a_spoken_reply_even_if_preference_is_off(client, live_speak):
    _c, user = client
    calls, _media = live_speak
    async with SessionLocal() as s:
        chat = Chat(user_id=user.id, title="voice-in")
        s.add(chat)
        await s.commit()
        await s.refresh(chat)
        await add_message(s, chat, "user", "नमस्ते", language="hi-IN", meta={"source": "voice"})
        msg = await add_message(s, chat, "assistant", "नमस्ते, मैं मदद कर सकता हूँ।", language="hi-IN")
        await s.refresh(msg)
        assert msg.audio_path
    assert calls == [("नमस्ते, मैं मदद कर सकता हूँ।", "hi-IN")]


async def test_tts_failure_does_not_drop_the_text_reply(client, monkeypatch, tmp_path):
    _c, user = client

    class Boom:
        async def tts(self, text, language_code, speaker=None):
            raise RuntimeError("tts down")

    monkeypatch.setattr("app.voice.speak.maybe_speak_reply", maybe_speak_reply)
    monkeypatch.setattr("app.voice.speak.get_sarvam", lambda: Boom())

    class Settings:
        media_path = tmp_path

    monkeypatch.setattr("app.voice.speak.get_settings", lambda: Settings())

    async with SessionLocal() as s:
        row = await s.get(User, user.id)
        assert row is not None
        row.voice_replies = True
        await s.commit()
        chat = Chat(user_id=user.id, title="fail")
        s.add(chat)
        await s.commit()
        await s.refresh(chat)
        msg = await add_message(s, chat, "assistant", "Still here.", language="en-IN")
        stored = await s.scalar(select(Message).where(Message.id == msg.id))
        assert stored is not None
        assert stored.content == "Still here."
        assert stored.audio_path is None


async def test_long_reply_is_chunked(client, live_speak):
    _c, user = client
    calls, _media = live_speak
    long = ("Please check the calendar for tomorrow morning. " * 80).strip()
    async with SessionLocal() as s:
        row = await s.get(User, user.id)
        assert row is not None
        row.voice_replies = True
        await s.commit()
        chat = Chat(user_id=user.id, title="long")
        s.add(chat)
        await s.commit()
        await s.refresh(chat)
        msg = await add_message(s, chat, "assistant", long, language="en-IN")
        await s.refresh(msg)
        assert msg.audio_path
    assert len(calls) > 1
    assert all(len(text) <= 2400 for text, _lang in calls)
