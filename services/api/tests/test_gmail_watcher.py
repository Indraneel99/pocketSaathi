"""Gmail watcher: history poll, Jobs suggestion, accept/dismiss."""

import uuid
from datetime import UTC, datetime

import httpx
import pytest
from sqlalchemy import delete, select

from app.db import SessionLocal
from app.main import app
from app.memory.folders import seed_default_folders
from app.memory.indexer import InboxEmail
from app.models import EmailIndex, Folder, Suggestion, User
from app.proactive import gmail_watcher
from app.security import SESSION_COOKIE, sign_session

INVITE = InboxEmail(
    id="m-invite",
    thread_id="t-invite",
    sender="Razorpay Recruiting <jobs.test@example.com>",
    subject="pocketSaathi test: interview invite",
    snippet="Interview for the backend engineer role on 30 December at 11:00 IST.",
    received_at=datetime(2026, 12, 28, tzinfo=UTC),
)


class FakeWatchSarvam:
    async def chat_json(self, messages, **kwargs):
        return {
            "emails": [
                {
                    "id": "m-invite",
                    "folder": "Jobs",
                    "summary": "Interview invite from Razorpay for 30 December.",
                    "importance": "high",
                    "suggested_action": "Add the interview to the calendar and draft a reply.",
                    "summary_localized": "Razorpay interview invite. Add it to the calendar?",
                }
            ]
        }

    async def embed(self, texts, kind="document"):
        return [[1.0] + [0.0] * 767 for _ in texts]


@pytest.fixture
async def watcher_user(db, monkeypatch):
    user = User(
        google_sub=f"test-{uuid.uuid4()}",
        email=f"{uuid.uuid4().hex[:10]}@example.com",
        name="Test",
        gmail_history_id="100",
        default_language="en-IN",
    )
    db.add(user)
    await db.flush()
    await seed_default_folders(db, user.id)
    await db.commit()

    async def fake_gmail(session, u):
        return object()

    async def fake_history(svc, start):
        return ["m-invite"], "200"

    async def fake_fetch(svc, ids):
        return [INVITE] if "m-invite" in ids else []

    monkeypatch.setattr(gmail_watcher, "_gmail", fake_gmail)
    monkeypatch.setattr(gmail_watcher, "list_new_message_ids", fake_history)
    monkeypatch.setattr(gmail_watcher, "fetch_messages", fake_fetch)
    monkeypatch.setattr(gmail_watcher, "get_sarvam", lambda: FakeWatchSarvam())
    return user


async def test_interview_invite_creates_jobs_suggestion(db, watcher_user):
    created = await gmail_watcher.poll_user(db, watcher_user)
    assert len(created) == 1
    suggestion = created[0]
    jobs = await db.scalar(select(Folder).where(Folder.user_id == watcher_user.id, Folder.name == "Jobs"))
    assert jobs is not None
    assert suggestion.folder_id == jobs.id
    assert suggestion.status == "pending"
    assert "interview" in suggestion.summary_localized.lower()
    assert suggestion.action["gmail_message_id"] == "m-invite"
    indexed = await db.scalar(
        select(EmailIndex).where(
            EmailIndex.user_id == watcher_user.id, EmailIndex.gmail_message_id == "m-invite"
        )
    )
    assert indexed is not None and indexed.importance == "high"
    await db.refresh(watcher_user)
    assert watcher_user.gmail_history_id == "200"


async def test_second_poll_does_not_duplicate_suggestion(db, watcher_user):
    first = await gmail_watcher.poll_user(db, watcher_user)
    second = await gmail_watcher.poll_user(db, watcher_user)
    assert len(first) == 1
    assert second == []
    n = len((await db.scalars(select(Suggestion).where(Suggestion.user_id == watcher_user.id))).all())
    assert n == 1


async def test_low_importance_mail_is_indexed_without_suggestion(db, watcher_user, monkeypatch):
    class Low(FakeWatchSarvam):
        async def chat_json(self, messages, **kwargs):
            data = await super().chat_json(messages, **kwargs)
            data["emails"][0]["importance"] = "low"
            data["emails"][0]["folder"] = "Personal"
            return data

    monkeypatch.setattr(gmail_watcher, "get_sarvam", lambda: Low())
    created = await gmail_watcher.poll_user(db, watcher_user)
    assert created == []
    indexed = await db.scalar(
        select(EmailIndex).where(
            EmailIndex.user_id == watcher_user.id, EmailIndex.gmail_message_id == "m-invite"
        )
    )
    assert indexed is not None


@pytest.fixture
async def suggest_client(db):
    async with SessionLocal() as s:
        user = User(google_sub=f"test-{uuid.uuid4()}", email=f"{uuid.uuid4().hex[:10]}@example.com")
        s.add(user)
        await s.flush()
        await seed_default_folders(s, user.id)
        folder = await s.scalar(select(Folder).where(Folder.user_id == user.id, Folder.name == "Jobs"))
        suggestion = Suggestion(
            user_id=user.id,
            folder_id=folder.id if folder else None,
            summary_localized="Interview invite from Razorpay. Add to calendar?",
            action={"intent": "Add the interview to the calendar and draft a reply."},
            status="pending",
        )
        s.add(suggestion)
        await s.commit()
        sid = suggestion.id
        uid = user.id
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        cookies={SESSION_COOKIE: sign_session(uid)},
    ) as c:
        yield c, sid
    async with SessionLocal() as s:
        await s.execute(delete(User).where(User.id == uid))
        await s.commit()


async def test_dismiss_suggestion(suggest_client):
    c, sid = suggest_client
    listed = (await c.get("/api/suggestions")).json()
    assert any(row["id"] == str(sid) for row in listed)
    r = await c.post(f"/api/suggestions/{sid}", json={"decision": "dismiss"})
    assert r.status_code == 200
    assert r.json()["status"] == "dismissed"
    pending = (await c.get("/api/suggestions")).json()
    assert all(row["id"] != str(sid) for row in pending)


async def test_accept_suggestion_starts_a_chat_turn(suggest_client, monkeypatch):
    scheduled: list[tuple] = []
    monkeypatch.setattr(
        "app.proactive.routes.turns.schedule", lambda chat_id, user_id: scheduled.append((chat_id, user_id))
    )
    c, sid = suggest_client
    r = await c.post(f"/api/suggestions/{sid}", json={"decision": "accept"})
    assert r.status_code == 200
    assert r.json()["status"] == "accepted"
    assert r.json()["chat_id"]
    assert len(scheduled) == 1
    chats = (await c.get("/api/chats")).json()
    assert any("Interview invite" in (ch.get("title") or "") for ch in chats)
    assert any(ch["id"] == r.json()["chat_id"] for ch in chats)
