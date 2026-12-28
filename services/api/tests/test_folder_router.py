"""Folder router: first-message filing, folder cap, topic-shift suggestions, manual move."""

import uuid

import pytest
from sqlalchemy import select

from app.chat.service import add_message
from app.events import bus
from app.memory.folders import MAX_FOLDERS, seed_default_folders
from app.memory.router import (
    RouteDecision,
    clean_title,
    file_chat,
    match_folder,
    prepare_chat,
    resolve_folder,
)
from app.models import Chat, Folder, Message, User
from app.sarvam import SarvamError


class FakeRouter:
    def __init__(self, payload):
        self.payload = payload
        self.calls: list[str] = []

    async def chat_json(self, messages, **kwargs):
        self.calls.append(kwargs.get("schema_name", ""))
        if isinstance(self.payload, Exception):
            raise self.payload
        if callable(self.payload):
            return self.payload(kwargs.get("schema_name"), messages)
        return self.payload


@pytest.fixture
async def routed(db):
    user = User(google_sub=f"test-{uuid.uuid4()}", email=f"{uuid.uuid4().hex[:10]}@example.com", name="Test")
    db.add(user)
    await db.flush()
    await seed_default_folders(db, user.id)
    chat = Chat(user_id=user.id, kind="user")
    db.add(chat)
    await db.commit()
    return user, chat


def test_clean_title_falls_back_and_trims():
    assert clean_title('  "Train to Bengaluru"  ', "ignored") == "Train to Bengaluru"
    assert clean_title("", "Find a train from Chennai") == "Find a train from Chennai"
    assert len(clean_title("x" * 200, "y")) == 80


async def test_first_message_files_chat_and_emits_event(db, routed, monkeypatch):
    user, chat = routed
    fake = FakeRouter(
        {
            "folder": "Travel",
            "is_new_folder": False,
            "new_folder_name": None,
            "chat_title": "Train to Bengaluru",
        }
    )
    monkeypatch.setattr("app.memory.router.get_sarvam", lambda: fake)
    await add_message(db, chat, "user", "Find a train to Bengaluru", language="en-IN")

    queue = bus.subscribe(user.id)
    try:
        await prepare_chat(db, user, chat)
        event = queue.get_nowait()
        assert event.type == "chat.filed"
        assert event.data["chat"]["title"] == "Train to Bengaluru"
    finally:
        bus.unsubscribe(user.id, queue)

    await db.refresh(chat)
    folder = await db.get(Folder, chat.folder_id)
    assert folder is not None and folder.name == "Travel"
    assert chat.title == "Train to Bengaluru"
    assert fake.calls == ["folder_route"]


async def test_second_message_does_not_refile(db, routed, monkeypatch):
    user, chat = routed
    fake = FakeRouter(
        {
            "folder": "Travel",
            "is_new_folder": False,
            "new_folder_name": None,
            "chat_title": "Train to Bengaluru",
        }
    )
    monkeypatch.setattr("app.memory.router.get_sarvam", lambda: fake)
    await add_message(db, chat, "user", "Find a train", language="en-IN")
    await prepare_chat(db, user, chat)
    await add_message(db, chat, "user", "Any cheaper ones?", language="en-IN")
    await prepare_chat(db, user, chat)
    assert fake.calls == ["folder_route"]


async def test_keeps_folder_the_user_already_chose(db, routed, monkeypatch):
    user, chat = routed
    jobs = await db.scalar(select(Folder).where(Folder.user_id == user.id, Folder.name == "Jobs"))
    chat.folder_id = jobs.id
    await db.commit()
    fake = FakeRouter(
        {
            "folder": "Travel",
            "is_new_folder": False,
            "new_folder_name": None,
            "chat_title": "Interview prep",
        }
    )
    monkeypatch.setattr("app.memory.router.get_sarvam", lambda: fake)
    await add_message(db, chat, "user", "Help me prepare for the interview", language="en-IN")
    await prepare_chat(db, user, chat)
    await db.refresh(chat)
    assert chat.folder_id == jobs.id
    assert chat.title == "Interview prep"


async def test_new_folder_respects_cap(db, routed):
    user, _chat = routed
    folders = list((await db.scalars(select(Folder).where(Folder.user_id == user.id))).all())
    while len(folders) < MAX_FOLDERS:
        extra = Folder(user_id=user.id, name=f"Extra{len(folders)}", icon="folder")
        db.add(extra)
        await db.flush()
        folders.append(extra)
    decision = RouteDecision("Wedding", True, "Wedding", "Wedding plans")
    chosen = await resolve_folder(db, user, folders, decision)
    assert chosen.name != "Wedding"
    assert chosen.name == "Personal"
    names = {f.name for f in (await db.scalars(select(Folder).where(Folder.user_id == user.id))).all()}
    assert "Wedding" not in names
    assert len(names) == MAX_FOLDERS


async def test_creates_new_folder_under_cap(db, routed):
    user, _chat = routed
    folders = list((await db.scalars(select(Folder).where(Folder.user_id == user.id))).all())
    decision = RouteDecision("Wedding", True, "Wedding", "Wedding plans")
    chosen = await resolve_folder(db, user, folders, decision)
    assert chosen.name == "Wedding"
    assert chosen.is_default is False


async def test_router_failure_falls_back_to_personal(db, routed, monkeypatch):
    user, chat = routed
    monkeypatch.setattr("app.memory.router.get_sarvam", lambda: FakeRouter(SarvamError("down")))
    await add_message(db, chat, "user", "hello there", language="en-IN")
    await file_chat(db, user, chat, "hello there", keep_folder=False)
    await db.refresh(chat)
    folder = await db.get(Folder, chat.folder_id)
    assert folder is not None and folder.name == "Personal"
    assert chat.title == "hello there"


async def test_topic_shift_suggests_without_moving(db, routed, monkeypatch):
    user, chat = routed
    travel = await db.scalar(select(Folder).where(Folder.user_id == user.id, Folder.name == "Travel"))
    chat.folder_id = travel.id
    chat.title = "Goa trip"
    await db.commit()

    def payload(schema_name, _messages):
        assert schema_name == "folder_topic_shift"
        return {"topic_changed": True, "suggested_folder": "Health"}

    monkeypatch.setattr("app.memory.router.get_sarvam", lambda: FakeRouter(payload))
    for i in range(4):
        await add_message(db, chat, "user", f"doctor visit {i}", language="en-IN")
    await prepare_chat(db, user, chat)

    await db.refresh(chat)
    assert chat.folder_id == travel.id
    cards = (
        await db.scalars(select(Message).where(Message.chat_id == chat.id, Message.role == "card"))
    ).all()
    assert len(cards) == 1
    assert cards[0].meta["type"] == "folder_move"
    assert cards[0].meta["suggested_folder_name"] == "Health"
    assert "Health" in (cards[0].content or "")


async def test_briefings_chat_is_not_routed(db, routed, monkeypatch):
    user, _chat = routed
    briefings = await db.scalar(select(Chat).where(Chat.user_id == user.id, Chat.kind == "briefings"))
    fake = FakeRouter(
        {"folder": "Travel", "is_new_folder": False, "new_folder_name": None, "chat_title": "X"}
    )
    monkeypatch.setattr("app.memory.router.get_sarvam", lambda: fake)
    await add_message(db, briefings, "user", "Brief me", language="en-IN")
    await prepare_chat(db, user, briefings)
    assert fake.calls == []


async def test_match_folder_is_case_insensitive(db, routed):
    user, _chat = routed
    folders = list((await db.scalars(select(Folder).where(Folder.user_id == user.id))).all())
    assert match_folder(folders, "travel").name == "Travel"
    assert match_folder(folders, "Nope") is None
