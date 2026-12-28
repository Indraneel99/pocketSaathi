"""User-facing error mapping (F041)."""

import asyncio
import uuid

import pytest
from sqlalchemy import delete, select

from app.agent.turns import TurnRunner
from app.auth.google import GoogleReconnectRequired, GoogleTimeoutError
from app.chat.service import add_message
from app.db import SessionLocal
from app.errors import classify, describe, user_message
from app.memory.folders import seed_default_folders
from app.models import Chat, Message, User
from app.sarvam import OutOfCreditsError, RateLimitedError, SarvamAuthError, SarvamError
from app.sarvam.client import SARVAM_CALL_TIMEOUT, _with_retries
from app.tools.google_api import execute


def test_classify_known_failures():
    assert classify(OutOfCreditsError("credits", 402)) == "out_of_credits"
    assert classify(SarvamAuthError("bad key", 403)) == "bad_key"
    assert classify(RateLimitedError("slow down", 429)) == "rate_limited"
    assert classify(SarvamError("Sarvam request timed out", 504)) == "timeout"
    assert classify(TimeoutError()) == "timeout"
    assert classify(GoogleReconnectRequired()) == "google_reconnect"
    assert classify(GoogleTimeoutError()) == "timeout"
    assert classify(RuntimeError("boom")) == "internal"


def test_messages_exist_for_every_language():
    for kind in (
        "out_of_credits",
        "bad_key",
        "rate_limited",
        "timeout",
        "google_reconnect",
        "computer",
        "model",
        "internal",
        "stuck",
    ):
        for lang in ("en-IN", "hi-IN", "te-IN", "ta-IN"):
            text = user_message(kind, lang)  # type: ignore[arg-type]
            assert text
            assert "Internal error" not in text
            assert "API error" not in text


def test_describe_includes_recovery():
    kind, text, recovery = describe(GoogleReconnectRequired(), "en-IN")
    assert kind == "google_reconnect"
    assert recovery == "google"
    assert "Reconnect Google" in text
    kind, text, recovery = describe(SarvamAuthError("nope", 403), "hi-IN")
    assert kind == "bad_key" and recovery == "retry"
    assert "Sarvam" in text


async def test_turn_runner_reports_localized_sarvam_auth_error(db, monkeypatch):
    user = User(
        google_sub=f"test-{uuid.uuid4()}",
        email=f"{uuid.uuid4().hex[:10]}@example.com",
        default_language="hi-IN",
    )
    async with SessionLocal() as s:
        s.add(user)
        await s.flush()
        await seed_default_folders(s, user.id)
        chat = Chat(user_id=user.id, title="t")
        s.add(chat)
        await s.commit()
        chat_id, user_id = chat.id, user.id

    async def boom(_chat_id: uuid.UUID) -> None:
        raise SarvamAuthError("Sarvam API error 403: invalid key", 403)

    runner = TurnRunner(run=boom)
    runner.schedule(chat_id, user_id)
    await runner.wait(chat_id)

    async with SessionLocal() as s:
        msg = await s.scalar(select(Message).where(Message.chat_id == chat_id, Message.role == "assistant"))
        assert msg is not None
        assert msg.meta == {"error": "bad_key", "recovery": "retry"}
        assert msg.content == user_message("bad_key", "hi-IN")
        assert "403" not in (msg.content or "")
        await s.execute(delete(User).where(User.id == user_id))
        await s.commit()


async def test_sarvam_call_times_out(monkeypatch):
    monkeypatch.setattr("app.sarvam.client.SARVAM_CALL_TIMEOUT", 0.05)

    async def hang() -> str:
        await asyncio.sleep(1)
        return "late"

    with pytest.raises(SarvamError, match="timed out"):
        await _with_retries(hang, attempts=1)
    assert SARVAM_CALL_TIMEOUT == 60.0


async def test_google_execute_times_out(monkeypatch):
    monkeypatch.setattr("app.tools.google_api.GOOGLE_TIMEOUT_SECONDS", 0.05)

    class Slow:
        def execute(self) -> dict:
            import time

            time.sleep(1)
            return {}

    with pytest.raises(GoogleTimeoutError):
        await execute(Slow())


async def test_add_message_keeps_error_meta(db, user_chat):
    _, chat = user_chat
    msg = await add_message(
        db, chat, "assistant", user_message("google_reconnect", "en-IN"), meta={"error": "google_reconnect"}
    )
    assert msg.meta["error"] == "google_reconnect"
