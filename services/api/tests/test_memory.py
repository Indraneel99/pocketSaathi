"""Memory extraction, secret scrubbing and dedupe."""

import uuid

import pytest
from sqlalchemy import select

from app.memory.extractor import save_fact
from app.memory.folders import seed_default_folders
from app.memory.secrets import looks_like_secret, scrub_secrets
from app.models import Memory, User
from app.tools.base import ToolContext
from app.tools.memory import memory_save


def _vec(seed: float) -> list[float]:
    v = [0.0] * 768
    v[0] = seed
    v[1] = (1.0 - seed * seed) ** 0.5
    return v


class FakeMemorySarvam:
    def __init__(self, vectors: dict[str, list[float]] | None = None):
        self.vectors = vectors or {}

    async def embed(self, texts, kind="document"):
        out = []
        for text in texts:
            out.append(self.vectors.get(text, _vec(1.0)))
        return out

    async def chat_json(self, messages, **kwargs):
        return {"facts": []}


@pytest.fixture
async def mem_user(db, monkeypatch):
    user = User(google_sub=f"test-{uuid.uuid4()}", email=f"{uuid.uuid4().hex[:10]}@example.com", name="Test")
    db.add(user)
    await db.flush()
    await seed_default_folders(db, user.id)
    await db.commit()
    fake = FakeMemorySarvam()
    monkeypatch.setattr("app.memory.extractor.get_sarvam", lambda: fake)
    return user, fake


def test_scrub_otp_and_card_but_keep_postal_pin():
    text = "OTP is 123456 and card 4111 1111 1111 1111, PIN code 500081"
    scrubbed = scrub_secrets(text)
    assert "123456" not in scrubbed
    assert "4111" not in scrubbed
    assert "500081" in scrubbed
    assert looks_like_secret("OTP is 123456")
    assert not looks_like_secret("PIN code is 500081")


async def test_pin_saved_once_and_repeat_does_not_duplicate(db, mem_user):
    user, fake = mem_user
    fact = "The user's postal PIN code is 500081."
    fake.vectors[fact] = _vec(1.0)
    first = await save_fact(db, user, content=fact, type_="profile", folder_name="Profile", source="chat")
    second = await save_fact(db, user, content=fact, type_="profile", folder_name="Profile", source="chat")
    assert first is not None and second is not None
    assert first.id == second.id
    rows = (
        await db.scalars(select(Memory).where(Memory.user_id == user.id, Memory.superseded_by.is_(None)))
    ).all()
    assert len(rows) == 1
    assert rows[0].content == fact
    folder_id = rows[0].folder_id
    from app.models import Folder

    folder = await db.get(Folder, folder_id)
    assert folder is not None and folder.name == "Profile"


async def test_preference_change_supersedes_old_memory(db, mem_user):
    user, fake = mem_user
    old = "The user prefers a window seat."
    new = "The user prefers an aisle seat."
    fake.vectors[old] = _vec(1.0)
    fake.vectors[new] = _vec(0.95)
    first = await save_fact(db, user, content=old, type_="preference", folder_name="Travel", source="chat")
    second = await save_fact(db, user, content=new, type_="preference", folder_name="Travel", source="chat")
    assert first is not None and second is not None
    await db.refresh(first)
    assert first.superseded_by == second.id
    active = (
        await db.scalars(select(Memory).where(Memory.user_id == user.id, Memory.superseded_by.is_(None)))
    ).all()
    assert [m.content for m in active] == [new]


async def test_secrets_are_not_stored(db, mem_user):
    user, _fake = mem_user
    assert (
        await save_fact(
            db,
            user,
            content="OTP is 654321",
            type_="profile",
            folder_name="Profile",
            source="chat",
        )
        is None
    )
    saved = await save_fact(
        db,
        user,
        content="The user's card number is 4111111111111111",
        type_="profile",
        folder_name="Profile",
        source="chat",
    )
    rows = (await db.scalars(select(Memory).where(Memory.user_id == user.id))).all()
    joined = " ".join(m.content for m in rows)
    assert "654321" not in joined
    assert "4111111111111111" not in joined
    if saved is not None:
        assert "4111111111111111" not in saved.content


async def test_memory_save_tool_stores_profile_fact(db, mem_user):
    user, fake = mem_user
    fact = "The user's postal PIN code is 500081."
    fake.vectors[fact] = _vec(1.0)
    ctx = ToolContext(db, user)
    result = await memory_save(ctx, {"fact": fact, "folder": "Profile"})
    assert result["saved"] is True
    rows = (await db.scalars(select(Memory).where(Memory.user_id == user.id))).all()
    assert len(rows) == 1
