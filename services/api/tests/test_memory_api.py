"""Memory list, edit and forget endpoints, and retrieval after those changes."""

import uuid

import httpx
import pytest
from sqlalchemy import delete, select

from app.db import SessionLocal
from app.main import app
from app.memory.folders import seed_default_folders
from app.memory.retrieve import retrieve
from app.models import Chat, Folder, Memory, User
from app.security import SESSION_COOKIE, sign_session


def _unit(i: int) -> list[float]:
    v = [0.0] * 768
    v[i] = 1.0
    return v


@pytest.fixture
async def client(db):
    async with SessionLocal() as s:
        user = User(google_sub=f"test-{uuid.uuid4()}", email=f"{uuid.uuid4().hex[:10]}@example.com")
        s.add(user)
        await s.flush()
        await seed_default_folders(s, user.id)
        folders = {
            f.name: f for f in (await s.scalars(select(Folder).where(Folder.user_id == user.id))).all()
        }
        travel = Memory(
            user_id=user.id,
            folder_id=folders["Travel"].id,
            content="The user prefers AC 3-tier on trains.",
            type="preference",
            source="chat",
            embedding=_unit(1),
        )
        profile = Memory(
            user_id=user.id,
            folder_id=folders["Profile"].id,
            content="The user lives at 12 MG Road, Hyderabad.",
            type="profile",
            source="onboarding",
            embedding=_unit(0),
        )
        s.add_all([travel, profile])
        await s.commit()
        travel_id, profile_id = travel.id, profile.id
        travel_folder_id = folders["Travel"].id
        profile_folder_id = folders["Profile"].id
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        cookies={SESSION_COOKIE: sign_session(user.id)},
    ) as c:
        yield c, user, travel_id, profile_id, travel_folder_id, profile_folder_id
    async with SessionLocal() as s:
        await s.execute(delete(User).where(User.id == user.id))
        await s.commit()


async def test_list_edit_and_forget_memories(client):
    c, user, travel_id, _profile_id, travel_folder_id, profile_folder_id = client

    listed = (await c.get(f"/api/folders/{travel_folder_id}/memories")).json()
    assert len(listed) == 1
    assert listed[0]["content"] == "The user prefers AC 3-tier on trains."
    assert listed[0]["source"] == "chat"
    assert listed[0]["created_at"]

    edited = await c.patch(
        f"/api/memories/{travel_id}",
        json={"content": "The user prefers AC 2-tier on trains."},
    )
    assert edited.status_code == 200
    assert edited.json()["content"] == "The user prefers AC 2-tier on trains."

    listed = (await c.get(f"/api/folders/{travel_folder_id}/memories")).json()
    assert [m["content"] for m in listed] == ["The user prefers AC 2-tier on trains."]

    async with SessionLocal() as s:
        owner = await s.get(User, user.id)
        chat = Chat(user_id=user.id, folder_id=travel_folder_id, title="Train", kind="user")
        s.add(chat)
        await s.commit()
        facts = await retrieve(s, owner, chat, "book a train")
        joined = " ".join(facts)
        assert "AC 2-tier" in joined
        assert "AC 3-tier" not in joined

    forgotten = await c.delete(f"/api/memories/{travel_id}")
    assert forgotten.status_code == 200
    assert forgotten.json()["forgotten"] is True
    assert (await c.get(f"/api/folders/{travel_folder_id}/memories")).json() == []

    async with SessionLocal() as s:
        owner = await s.get(User, user.id)
        chat = await s.scalar(select(Chat).where(Chat.user_id == user.id, Chat.kind == "user"))
        facts = await retrieve(s, owner, chat, "book a train")
        assert "AC 2-tier" not in " ".join(facts)
        leftover = (await s.scalars(select(Memory).where(Memory.id == travel_id))).all()
        assert leftover == []

    profile = (await c.get(f"/api/folders/{profile_folder_id}/memories")).json()
    assert any("12 MG Road" in m["content"] for m in profile)


async def test_edit_rejects_secrets_and_other_users(client):
    c, _user, travel_id, _profile_id, travel_folder_id, _profile_folder_id = client
    bad = await c.patch(f"/api/memories/{travel_id}", json={"content": "OTP is 654321"})
    assert bad.status_code == 400
    listed = (await c.get(f"/api/folders/{travel_folder_id}/memories")).json()
    assert listed[0]["content"] == "The user prefers AC 3-tier on trains."

    async with SessionLocal() as s:
        other = User(google_sub=f"test-{uuid.uuid4()}", email=f"{uuid.uuid4().hex[:10]}@example.com")
        s.add(other)
        await s.commit()
        other_id = other.id
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        cookies={SESSION_COOKIE: sign_session(other_id)},
    ) as other_client:
        assert (await other_client.get(f"/api/folders/{travel_folder_id}/memories")).status_code == 404
        assert (
            await other_client.patch(f"/api/memories/{travel_id}", json={"content": "x"})
        ).status_code == 404
        assert (await other_client.delete(f"/api/memories/{travel_id}")).status_code == 404
    async with SessionLocal() as s:
        await s.execute(delete(User).where(User.id == other_id))
        await s.commit()


async def test_forget_also_removes_superseded_predecessors(client):
    c, user, travel_id, _profile_id, travel_folder_id, _ = client
    async with SessionLocal() as s:
        old = Memory(
            user_id=user.id,
            folder_id=travel_folder_id,
            content="The user prefers a window seat.",
            type="preference",
            source="chat",
            embedding=_unit(2),
            superseded_by=travel_id,
        )
        s.add(old)
        await s.commit()
        old_id = old.id

    assert (await c.delete(f"/api/memories/{travel_id}")).status_code == 200
    async with SessionLocal() as s:
        remaining = (
            await s.scalars(
                select(Memory).where(Memory.user_id == user.id, Memory.folder_id == travel_folder_id)
            )
        ).all()
        assert remaining == []
        assert await s.get(Memory, old_id) is None
