"""Memory retrieval: profile facts, current folder, vector search, superseded excluded."""

import uuid

import pytest
from sqlalchemy import select

from app.memory.folders import seed_default_folders
from app.memory.retrieve import retrieve
from app.models import Chat, Folder, Memory, User


def _unit(i: int) -> list[float]:
    v = [0.0] * 768
    v[i] = 1.0
    return v


class FakeEmbed:
    def __init__(self, vector: list[float]):
        self.vector = vector

    async def embed(self, texts, kind="query"):
        return [self.vector for _ in texts]


@pytest.fixture
async def stored(db, monkeypatch):
    user = User(google_sub=f"test-{uuid.uuid4()}", email=f"{uuid.uuid4().hex[:10]}@example.com", name="Test")
    db.add(user)
    await db.flush()
    await seed_default_folders(db, user.id)
    folders = {f.name: f for f in (await db.scalars(select(Folder).where(Folder.user_id == user.id))).all()}
    db.add_all(
        [
            Memory(
                user_id=user.id,
                folder_id=folders["Profile"].id,
                content="The user lives at 12 MG Road, Hyderabad.",
                type="profile",
                source="test",
                embedding=_unit(0),
            ),
            Memory(
                user_id=user.id,
                folder_id=folders["Travel"].id,
                content="The user prefers AC 3-tier on trains.",
                type="preference",
                source="test",
                embedding=_unit(1),
            ),
            Memory(
                user_id=user.id,
                folder_id=folders["Jobs"].id,
                content="The user applied to a backend role at Razorpay.",
                type="event",
                source="test",
                embedding=_unit(2),
            ),
        ]
    )
    travel_chat = Chat(user_id=user.id, folder_id=folders["Travel"].id, title="Train", kind="user")
    jobs_chat = Chat(user_id=user.id, folder_id=folders["Jobs"].id, title="Apply", kind="user")
    db.add_all([travel_chat, jobs_chat])
    await db.commit()
    monkeypatch.setattr("app.memory.retrieve.get_sarvam", lambda: FakeEmbed(_unit(1)))
    return user, folders, travel_chat, jobs_chat


async def test_travel_chat_retrieves_train_preference(db, stored):
    user, _folders, travel_chat, _jobs = stored
    facts = await retrieve(db, user, travel_chat, "book a train to Bengaluru")
    joined = " ".join(facts)
    assert "AC 3-tier" in joined
    assert "12 MG Road" in joined  # Profile facts are always included


async def test_jobs_task_retrieves_profile_address(db, stored, monkeypatch):
    user, _folders, _travel, jobs_chat = stored
    monkeypatch.setattr("app.memory.retrieve.get_sarvam", lambda: FakeEmbed(_unit(0)))
    facts = await retrieve(db, user, jobs_chat, "fill the job application form")
    assert any("12 MG Road" in f for f in facts)


async def test_superseded_memories_are_excluded(db, stored):
    user, folders, travel_chat, _jobs = stored
    old = await db.scalar(
        select(Memory).where(Memory.user_id == user.id, Memory.content.contains("AC 3-tier"))
    )
    new = Memory(
        user_id=user.id,
        folder_id=folders["Travel"].id,
        content="The user prefers AC 2-tier on trains.",
        type="preference",
        source="test",
        embedding=_unit(1),
    )
    db.add(new)
    await db.flush()
    old.superseded_by = new.id
    await db.commit()
    facts = await retrieve(db, user, travel_chat, "train class")
    joined = " ".join(facts)
    assert "AC 2-tier" in joined
    assert "AC 3-tier" not in joined
