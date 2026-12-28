"""Voice-note upload: STT transcript stored, audio served only to the owner."""

import asyncio
import uuid
from pathlib import Path

import httpx
import pytest
from sqlalchemy import delete

from app.agent import turns as turns_module
from app.chat import routes as chat_routes
from app.db import SessionLocal
from app.main import app
from app.memory.folders import seed_default_folders
from app.models import User
from app.sarvam.client import Transcript
from app.security import SESSION_COOKIE, sign_session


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
def fake_stt(monkeypatch, tmp_path):
    class Fake:
        async def stt(self, audio, filename="audio.webm", language_code="unknown"):
            assert language_code == "unknown"
            assert audio
            return Transcript(text="कल मेरा schedule क्या है?", language_code="hi-IN")

    monkeypatch.setattr(chat_routes, "get_sarvam", lambda: Fake())
    monkeypatch.setattr(turns_module.turns, "schedule", lambda *_a, **_k: None)

    class Settings:
        media_path = tmp_path

    monkeypatch.setattr(chat_routes, "get_settings", lambda: Settings())
    return tmp_path


async def test_voice_note_is_transcribed_and_audio_is_private(client, fake_stt):
    c, _user = client
    chat = (await c.post("/api/chats", json={"title": "Voice"})).json()
    files = {"audio": ("voice.webm", b"fake-webm-bytes", "audio/webm")}
    r = await c.post(f"/api/chats/{chat['id']}/voice", files=files)
    assert r.status_code == 201
    body = r.json()
    assert body["role"] == "user"
    assert body["content"] == "कल मेरा schedule क्या है?"
    assert body["language"] == "hi-IN"
    assert body["audio_url"] == f"/api/messages/{body['id']}/audio"
    assert body["meta"]["source"] == "voice"

    audio = await c.get(body["audio_url"])
    assert audio.status_code == 200
    assert audio.content == b"fake-webm-bytes"
    saved = await asyncio.to_thread(lambda: list(Path(fake_stt).rglob("*.webm")))
    assert len(saved) == 1

    msgs = (await c.get(f"/api/chats/{chat['id']}/messages")).json()
    assert msgs[-1]["audio_url"] == body["audio_url"]


async def test_empty_voice_note_is_rejected(client, fake_stt):
    c, _user = client
    chat = (await c.post("/api/chats", json={"title": "Voice"})).json()
    r = await c.post(
        f"/api/chats/{chat['id']}/voice",
        files={"audio": ("voice.webm", b"", "audio/webm")},
    )
    assert r.status_code == 400
