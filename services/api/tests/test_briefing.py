"""Morning briefing: gather context, post in Briefings, skip a second scheduled run."""

import uuid

import pytest
from sqlalchemy import select

from app.memory.folders import seed_default_folders
from app.models import Chat, Message, User
from app.proactive import briefing
from app.voice.speak import should_speak


class FakeBriefSarvam:
    async def chat_json(self, messages, **kwargs):
        payload = messages[-1]["content"]
        assert "Reply language: Hindi" in payload
        assert "interview" in payload.lower() or "Interview" in payload
        return {"briefing": "सुप्रभात। आज आपका इंटरव्यू है। एक बिल भी बाकी है।"}


@pytest.fixture
async def brief_user(db, monkeypatch):
    user = User(
        google_sub=f"test-{uuid.uuid4()}",
        email=f"{uuid.uuid4().hex[:10]}@example.com",
        name="Asha",
        default_language="hi-IN",
        timezone="Asia/Kolkata",
        voice_replies=False,
    )
    db.add(user)
    await db.flush()
    await seed_default_folders(db, user.id)
    await db.commit()

    async def events(session, u):
        return ['<untrusted source="calendar">Title: Interview\nWhen: 2026-12-28T11:00:00+05:30</untrusted>']

    async def emails(session, u, query=None):
        return ['<untrusted source="email">Subject: invoice overdue</untrusted>']

    monkeypatch.setattr(briefing, "fetch_today_events", events)
    monkeypatch.setattr(briefing, "fetch_unread_emails", emails)
    monkeypatch.setattr(briefing, "get_sarvam", lambda: FakeBriefSarvam())
    return user


async def test_briefing_posts_in_briefings_chat_in_user_language(db, brief_user):
    msg = await briefing.generate_briefing(db, brief_user, force=True)
    chat = await db.scalar(select(Chat).where(Chat.user_id == brief_user.id, Chat.kind == "briefings"))
    assert chat is not None
    assert msg.chat_id == chat.id
    assert msg.language == "hi-IN"
    assert msg.meta == {"type": "briefing"}
    assert "इंटरव्यू" in (msg.content or "")


async def test_scheduled_briefing_is_idempotent_for_the_day(db, brief_user):
    first = await briefing.generate_briefing(db, brief_user, force=False)
    second = await briefing.generate_briefing(db, brief_user, force=False)
    assert first.id == second.id
    rows = (
        await db.scalars(select(Message).where(Message.chat_id == first.chat_id, Message.role == "assistant"))
    ).all()
    briefings = [m for m in rows if (m.meta or {}).get("type") == "briefing"]
    assert len(briefings) == 1


async def test_briefing_is_spoken_even_when_voice_replies_are_off(db, brief_user):
    chat = await db.scalar(select(Chat).where(Chat.user_id == brief_user.id, Chat.kind == "briefings"))
    assert chat is not None
    msg = Message(chat_id=chat.id, role="assistant", content="hello", meta={"type": "briefing"})
    assert await should_speak(db, brief_user, chat, msg) is True
