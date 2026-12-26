"""Integration test against the real database (skipped if Postgres is not reachable)."""

import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import get_settings
from app.memory.folders import DEFAULT_FOLDERS, seed_default_folders
from app.models import EMBEDDING_DIM, Folder, Memory, User


@pytest.fixture
async def session():
    engine = create_async_engine(get_settings().database_url)
    try:
        async with engine.connect() as conn:
            await conn.exec_driver_sql("SELECT 1 FROM users LIMIT 1")
    except (OSError, OperationalError) as e:
        await engine.dispose()
        pytest.skip(f"database not available: {e}")
    async with engine.connect() as conn:
        trans = await conn.begin()
        s = async_sessionmaker(bind=conn, expire_on_commit=False)()
        try:
            yield s
        finally:
            await s.close()
            await trans.rollback()
    await engine.dispose()


def _unit(i: int) -> list[float]:
    v = [0.0] * EMBEDDING_DIM
    v[i] = 1.0
    return v


async def test_seed_folders_idempotent_and_vector_search(session):
    user = User(google_sub=f"test-{uuid.uuid4()}", email=f"{uuid.uuid4()}@example.com")
    session.add(user)
    await session.flush()

    await seed_default_folders(session, user.id)
    await seed_default_folders(session, user.id)
    names = (await session.scalars(select(Folder.name).where(Folder.user_id == user.id))).all()
    assert sorted(names) == sorted(n for n, _ in DEFAULT_FOLDERS)

    for i, text in enumerate(["prefers AC 3-tier", "lives in Hyderabad", "applied to Razorpay"]):
        session.add(
            Memory(user_id=user.id, content=text, type="preference", source="test", embedding=_unit(i))
        )
    await session.flush()

    nearest = await session.scalar(
        select(Memory.content)
        .where(Memory.user_id == user.id)
        .order_by(Memory.embedding.max_inner_product(_unit(1)))
        .limit(1)
    )
    assert nearest == "lives in Hyderabad"
