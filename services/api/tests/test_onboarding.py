"""Onboarding indexer: email filing, facts, greeting, historyId, idempotency."""

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from app.memory.folders import seed_default_folders
from app.memory.indexer import CalendarItem, InboxEmail, run_onboarding
from app.models import Chat, EmailIndex, Folder, Memory, Message, User


def _vec(seed: float) -> list[float]:
    v = [0.0] * 768
    v[0] = seed
    v[1] = (1.0 - seed * seed) ** 0.5
    return v


EMAILS = [
    InboxEmail(
        id="m-jobs",
        thread_id="t-jobs",
        sender="Razorpay Recruiting <jobs.test@example.com>",
        subject="pocketSaathi test: interview invite",
        snippet="Interview for the backend engineer role on 30 December at 11:00 IST.",
        received_at=datetime(2026, 12, 27, tzinfo=UTC),
    ),
    InboxEmail(
        id="m-travel",
        thread_id="t-travel",
        sender="IRCTC <travel.test@example.com>",
        subject="pocketSaathi test: train booking Chennai to Bengaluru",
        snippet="Train 12658 confirmed, AC 3-tier.",
        received_at=datetime(2026, 12, 26, tzinfo=UTC),
    ),
    InboxEmail(
        id="m-bill",
        thread_id="t-bill",
        sender="Accounts <billing.test@example.com>",
        subject="pocketSaathi test: invoice overdue",
        snippet="Invoice #4471 for Rs 2,350 is overdue. OTP is 123456.",
        received_at=datetime(2026, 12, 25, tzinfo=UTC),
    ),
]

EVENTS = [
    CalendarItem(
        title="pocketSaathi test: demo sync",
        start="2026-12-29T16:00:00+05:30",
        location="",
        details="Title: pocketSaathi test: demo sync\nWhen: 2026-12-29T16:00:00+05:30",
    )
]


class FakeOnboardSarvam:
    async def chat_json(self, messages, **kwargs):
        name = kwargs.get("schema_name")
        if name == "email_triage":
            user = messages[-1]["content"]
            emails = []
            if "m-jobs" in user:
                emails.append(
                    {
                        "id": "m-jobs",
                        "folder": "Jobs",
                        "summary": "Interview invite from Razorpay for 30 December.",
                        "importance": "high",
                    }
                )
            if "m-travel" in user:
                emails.append(
                    {
                        "id": "m-travel",
                        "folder": "Travel",
                        "summary": "Train 12658 from Chennai to Bengaluru is confirmed.",
                        "importance": "high",
                    }
                )
            if "m-bill" in user:
                emails.append(
                    {
                        "id": "m-bill",
                        "folder": "Finance",
                        "summary": "Invoice 4471 is overdue. OTP is 123456.",
                        "importance": "high",
                    }
                )
            return {"emails": emails}
        if name == "onboarding_facts":
            return {
                "facts": [
                    {
                        "content": "The user has a Razorpay backend interview on 30 December.",
                        "type": "event",
                        "folder": "Jobs",
                    },
                    {
                        "content": "The user has a confirmed train from Chennai to Bengaluru.",
                        "type": "event",
                        "folder": "Travel",
                    },
                ]
            }
        if name == "onboarding_greeting":
            return {
                "greeting": (
                    "Hi Test. You have a Razorpay interview on 30 December and a demo sync "
                    "on 29 December. Ask me anything."
                )
            }
        return {"facts": []}

    async def embed(self, texts, kind="document"):
        return [_vec(0.2 + 0.1 * i) for i, _ in enumerate(texts)]


@pytest.fixture
async def onboard_user(db, monkeypatch):
    user = User(
        google_sub=f"test-{uuid.uuid4()}",
        email=f"{uuid.uuid4().hex[:10]}@example.com",
        name="Test User",
        default_language="en-IN",
        timezone="Asia/Kolkata",
    )
    db.add(user)
    await db.flush()
    await seed_default_folders(db, user.id)
    await db.commit()

    async def fake_inbox(session, user, **kwargs):
        return EMAILS, "hist-99"

    async def fake_calendar(session, user, **kwargs):
        return EVENTS

    monkeypatch.setattr("app.memory.indexer.fetch_inbox", fake_inbox)
    monkeypatch.setattr("app.memory.indexer.fetch_calendar", fake_calendar)
    monkeypatch.setattr("app.memory.indexer.get_sarvam", lambda: FakeOnboardSarvam())
    monkeypatch.setattr("app.memory.extractor.get_sarvam", lambda: FakeOnboardSarvam())
    return user


async def test_onboarding_files_emails_extracts_facts_and_greets(db, onboard_user):
    user = onboard_user
    result = await run_onboarding(db, user)
    assert result["skipped"] is False
    assert result["emails_indexed"] == 3
    assert "interview" in result["greeting"].lower()
    assert "demo sync" in result["greeting"].lower()

    await db.refresh(user)
    assert user.gmail_history_id == "hist-99"

    rows = (await db.scalars(select(EmailIndex).where(EmailIndex.user_id == user.id))).all()
    by_id = {r.gmail_message_id: r for r in rows}
    folders = {
        f.id: f.name for f in (await db.scalars(select(Folder).where(Folder.user_id == user.id))).all()
    }
    assert folders[by_id["m-jobs"].folder_id] == "Jobs"
    assert folders[by_id["m-travel"].folder_id] == "Travel"
    assert folders[by_id["m-bill"].folder_id] == "Finance"
    assert "123456" not in (by_id["m-bill"].summary or "")
    assert by_id["m-jobs"].embedding is not None

    memories = (
        await db.scalars(select(Memory).where(Memory.user_id == user.id, Memory.superseded_by.is_(None)))
    ).all()
    texts = " ".join(m.content for m in memories)
    assert "Test User" in texts
    assert "Razorpay" in texts

    chat = await db.scalar(select(Chat).where(Chat.user_id == user.id, Chat.kind == "briefings"))
    assert chat is not None
    greeting = await db.scalar(select(Message).where(Message.chat_id == chat.id, Message.role == "assistant"))
    assert greeting is not None
    assert greeting.meta and greeting.meta.get("type") == "onboarding_greeting"


async def test_onboarding_is_idempotent(db, onboard_user):
    user = onboard_user
    first = await run_onboarding(db, user)
    second = await run_onboarding(db, user)
    assert first["skipped"] is False
    assert second["skipped"] is True
    n = len((await db.scalars(select(EmailIndex).where(EmailIndex.user_id == user.id))).all())
    assert n == 3


async def test_onboarding_progress_steps_are_kept(db, onboard_user):
    from app.memory.indexer import current_progress_steps

    user = onboard_user
    await run_onboarding(db, user)
    steps = current_progress_steps(user.id)
    assert steps["inbox"].status == "done"
    assert steps["calendar"].status == "done"
    assert steps["memory"].status == "done"
    assert steps["greeting"].status == "done"
    assert steps["done"].status == "done"


async def test_onboarding_status_requires_auth(db):
    import httpx

    from app.main import app

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        res = await c.get("/api/onboarding")
    assert res.status_code == 401


async def test_relocalize_greeting_uses_new_language(db, onboard_user):
    from app.memory.indexer import greeting_message, relocalize_greeting

    user = onboard_user
    await run_onboarding(db, user)
    user.default_language = "hi-IN"
    await db.commit()
    text = await relocalize_greeting(db, user)
    assert text
    _chat, message = await greeting_message(db, user.id)
    assert message is not None
    assert message.language == "hi-IN"
    assert message.content == text
