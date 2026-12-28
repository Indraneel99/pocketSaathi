"""Settings wipe: DELETE /api/me/data removes the account and signs the user out."""

import uuid

import httpx
import pytest
from sqlalchemy import delete, select

from app.db import SessionLocal
from app.main import app
from app.memory.folders import seed_default_folders
from app.models import Chat, Folder, User
from app.security import SESSION_COOKIE, sign_session


@pytest.fixture
async def wipe_client(db):
    async with SessionLocal() as s:
        user = User(
            google_sub=f"test-{uuid.uuid4()}",
            email=f"{uuid.uuid4().hex[:10]}@example.com",
            onboarded=True,
        )
        s.add(user)
        await s.flush()
        await seed_default_folders(s, user.id)
        await s.commit()
        uid = user.id
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        cookies={SESSION_COOKIE: sign_session(uid)},
    ) as c:
        yield c, uid
    async with SessionLocal() as s:
        await s.execute(delete(User).where(User.id == uid))
        await s.commit()


async def test_delete_me_data_requires_auth(db):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        r = await c.delete("/api/me/data")
    assert r.status_code == 401


async def test_delete_me_data_wipes_account_and_clears_session(wipe_client):
    c, uid = wipe_client
    r = await c.delete("/api/me/data")
    assert r.status_code == 200
    assert r.json() == {"deleted": True}
    assert "ps_session" in r.headers.get("set-cookie", "").lower() or SESSION_COOKIE in r.headers.get(
        "set-cookie", ""
    )
    me = await c.get("/api/me")
    assert me.status_code == 401
    async with SessionLocal() as s:
        assert await s.get(User, uid) is None
        folders = (await s.scalars(select(Folder).where(Folder.user_id == uid))).all()
        chats = (await s.scalars(select(Chat).where(Chat.user_id == uid))).all()
        assert folders == []
        assert chats == []
