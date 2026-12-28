import os
import subprocess
import sys
import uuid
from pathlib import Path

from sqlalchemy.engine import make_url

from app.config import get_settings

# Tests commit real rows. On the dev database a running `make api` worker would claim the
# tests' queued browser tasks and start real computers for throwaway users, so tests get
# their own database (created once by `make test-db`). This must run before app.db creates
# the engine.
_dev_url = make_url(get_settings().database_url)
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL") or _dev_url.set(
    database=f"{_dev_url.database}_test"
).render_as_string(hide_password=False)
os.environ["DATABASE_URL"] = TEST_DATABASE_URL
get_settings.cache_clear()

import pytest  # noqa: E402
from sqlalchemy.exc import OperationalError  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from app.agent import policy_gate  # noqa: E402
from app.db import engine as app_engine  # noqa: E402
from app.models import Chat, User  # noqa: E402
from app.tools import REGISTRY  # noqa: E402
from app.tools.base import Risk, Tool, obj  # noqa: E402
from tests.helpers import Recorder, no_preview  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _migrated_test_database():
    """Bring the test database to the latest migration (it inherits DATABASE_URL)."""
    done = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        text=True,
    )
    if done.returncode != 0 and "does not exist" in done.stderr:
        pytest.exit(f"Test database missing ({make_url(TEST_DATABASE_URL).database}): run `make test-db`")
    # Any other failure (e.g. Postgres down) is left to the `db` fixture, which skips.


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
