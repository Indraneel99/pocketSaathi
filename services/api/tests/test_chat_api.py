"""REST + event flow against the real database (committed rows, cleaned up afterwards)."""

import asyncio
import uuid

import httpx
import pytest
from sqlalchemy import delete

from app.agent import turns as turns_module
from app.chat import routes as chat_routes
from app.chat.service import add_message
from app.db import SessionLocal
from app.events import bus
from app.main import app
from app.memory.folders import seed_default_folders
from app.models import Chat, User
from app.security import SESSION_COOKIE, sign_session


@pytest.fixture
async def client(db):  # db: skips when Postgres is down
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


async def _fake_turn(chat_id: uuid.UUID) -> None:
    await asyncio.sleep(0.2)
    async with SessionLocal() as s:
        chat = await s.get(Chat, chat_id)
        await add_message(s, chat, "assistant", "pong", language="en-IN")


async def test_send_returns_immediately_and_reply_arrives_as_event(client, monkeypatch):
    c, user = client
    monkeypatch.setattr(turns_module.turns, "_run_turn", _fake_turn)

    async def lang(text, fallback):
        return "en-IN"

    monkeypatch.setattr(chat_routes, "detect_language", lang)

    folders = (await c.get("/api/folders")).json()
    assert {f["name"] for f in folders} >= {"Profile", "Jobs", "Travel"}
    personal = next(f for f in folders if f["name"] == "Personal")
    assert personal["chat_count"] == 1  # Briefings

    chat = (await c.post("/api/chats", json={"folder_id": personal["id"]})).json()
    queue = bus.subscribe(user.id)
    try:
        r = await c.post(f"/api/chats/{chat['id']}/messages", json={"content": "ping"})
        assert r.status_code == 201
        assert r.json()["role"] == "user" and r.json()["language"] == "en-IN"
        assert turns_module.turns.is_running(uuid.UUID(chat["id"]))

        events = []
        while not any(
            e.type == "message.created" and e.data["message"]["role"] == "assistant" for e in events
        ):
            events.append(await asyncio.wait_for(queue.get(), 5))
        types = [e.type for e in events]
        assert types[0] == "message.created" and "turn.status" in types
        await turns_module.turns.wait(uuid.UUID(chat["id"]))
    finally:
        bus.unsubscribe(user.id, queue)

    msgs = (await c.get(f"/api/chats/{chat['id']}/messages")).json()
    assert [(m["role"], m["content"]) for m in msgs] == [("user", "ping"), ("assistant", "pong")]


async def test_chat_crud_and_ownership(client):
    c, user = client
    folders = (await c.get("/api/folders")).json()
    jobs = next(f for f in folders if f["name"] == "Jobs")
    travel = next(f for f in folders if f["name"] == "Travel")
    chat = (await c.post("/api/chats", json={"folder_id": jobs["id"], "title": "Resume"})).json()

    queue = bus.subscribe(user.id)
    try:
        moved = (await c.patch(f"/api/chats/{chat['id']}", json={"folder_id": travel["id"]})).json()
        assert moved["folder_id"] == travel["id"]
        types = []
        while "chat.filed" not in types:
            event = await asyncio.wait_for(queue.get(), 2)
            types.append(event.type)
            if event.type == "chat.filed":
                assert event.data["chat"]["folder_id"] == travel["id"]
    finally:
        bus.unsubscribe(user.id, queue)
    persisted = (await c.get(f"/api/chats/{chat['id']}")).json()
    assert persisted["folder_id"] == travel["id"]
    assert [x["id"] for x in (await c.get(f"/api/folders/{travel['id']}/chats")).json()] == [chat["id"]]

    assert (await c.get(f"/api/chats/{uuid.uuid4()}")).status_code == 404
    assert (await c.post("/api/folders", json={"name": "Jobs"})).status_code == 409
    assert (await c.post("/api/folders", json={"name": "Wedding"})).status_code == 201

    anon = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
    async with anon:
        assert (await anon.get("/api/chats")).status_code == 401
