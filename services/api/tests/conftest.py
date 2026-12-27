import uuid

import pytest
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.agent import policy_gate
from app.config import get_settings
from app.db import engine as app_engine
from app.models import Chat, User
from app.tools import REGISTRY
from app.tools.base import Risk, Tool, obj
from tests.helpers import Recorder, no_preview


@pytest.fixture(autouse=True)
async def _dispose_app_engine():
    """pytest-asyncio gives each test its own loop; pooled asyncpg connections can't cross loops."""
    yield
    await app_engine.dispose()


@pytest.fixture
async def db():
    """Session inside an outer transaction that is rolled back; commits become savepoints."""
    engine = create_async_engine(get_settings().database_url)
    try:
        async with engine.connect() as conn:
            await conn.exec_driver_sql("SELECT 1 FROM users LIMIT 1")
    except (OSError, OperationalError) as e:
        await engine.dispose()
        pytest.skip(f"database not available: {e}")
    async with engine.connect() as conn:
        trans = await conn.begin()
        session = async_sessionmaker(
            bind=conn, expire_on_commit=False, join_transaction_mode="create_savepoint"
        )()
        try:
            yield session
        finally:
            await session.close()
            await trans.rollback()
    await engine.dispose()


@pytest.fixture
def fake_tools():
    """Temporarily register tools whose handlers record calls."""
    added: list[str] = []

    def add(name: str, risk: Risk, handler: Recorder) -> Recorder:
        REGISTRY[name] = Tool(name, "test", obj({"x": {"type": "string"}}), risk, handler, no_preview)
        added.append(name)
        return handler

    yield add
    for name in added:
        REGISTRY.pop(name, None)


@pytest.fixture(autouse=True)
def _fixed_approval_summary(monkeypatch):
    async def summary(tool, args, preview, language):
        return f"Run {tool.name}"

    monkeypatch.setattr(policy_gate, "_summary", summary)


@pytest.fixture
async def user_chat(db):
    user = User(google_sub=f"test-{uuid.uuid4()}", email=f"{uuid.uuid4().hex[:10]}@example.com", name="Test")
    db.add(user)
    await db.flush()
    chat = Chat(user_id=user.id, title="test")
    db.add(chat)
    await db.commit()
    return user, chat
