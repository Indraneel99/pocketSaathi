"""Stuck-task watchdog (F041)."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, update

from app.agent import turns as turns_module
from app.db import SessionLocal
from app.errors import user_message
from app.models import Chat, Task, User
from app.worker import base, runner
from app.worker.base import TaskKind, TaskRun, create_task, register_kind
from app.worker.watchdog import fail_stuck_tasks


async def _hang(run: TaskRun) -> dict:
    await asyncio.sleep(30)
    return {"ok": True}


@pytest.fixture(autouse=True)
def kinds():
    register_kind(TaskKind("t_hang", _hang))
    yield
    base.KINDS.pop("t_hang", None)


@pytest.fixture
async def env(db, monkeypatch):
    scheduled: list[uuid.UUID] = []
    monkeypatch.setattr(turns_module.turns, "schedule", lambda chat_id, user_id: scheduled.append(chat_id))
    async with SessionLocal() as s:
        user = User(google_sub=f"test-{uuid.uuid4()}", email=f"{uuid.uuid4().hex[:10]}@example.com")
        s.add(user)
        await s.flush()
        chat = Chat(user_id=user.id, title="t")
        s.add(chat)
        await s.commit()
    w = runner.Worker(max_concurrent=1, poll_seconds=0.05)
    yield user, chat, w, scheduled
    await w.stop()
    async with SessionLocal() as s:
        await s.execute(delete(User).where(User.id == user.id))
        await s.commit()


async def test_watchdog_fails_stuck_running_task(env):
    user, chat, w, scheduled = env
    await w.start()
    async with SessionLocal() as s:
        task = await create_task(s, user.id, "t_hang", "goal", chat_id=chat.id)
        tid = task.id
    for _ in range(50):
        async with SessionLocal() as s:
            row = await s.get(Task, tid)
            if row and row.status == "running":
                break
        await asyncio.sleep(0.05)
    else:
        raise AssertionError("task never started")

    stale = datetime.now(UTC) - timedelta(minutes=20)
    async with SessionLocal() as s:
        await s.execute(update(Task).where(Task.id == tid).values(updated_at=stale))
        await s.commit()

    failed = await fail_stuck_tasks(max_age=timedelta(minutes=8))
    assert failed == 1
    async with SessionLocal() as s:
        row = await s.get(Task, tid)
        assert row is not None
        assert row.status == "failed"
        assert row.error == user_message("stuck", "en-IN")
    assert scheduled == [chat.id]


async def test_watchdog_leaves_waiting_user_alone(env):
    user, chat, _, _ = env
    async with SessionLocal() as s:
        task = await create_task(s, user.id, "t_hang", "goal", chat_id=chat.id)
        task.status = "waiting_user"
        await s.commit()
        tid = task.id
        await s.execute(
            update(Task).where(Task.id == tid).values(updated_at=datetime.now(UTC) - timedelta(hours=2))
        )
        await s.commit()
    assert await fail_stuck_tasks(max_age=timedelta(minutes=1)) == 0
    async with SessionLocal() as s:
        assert (await s.get(Task, tid)).status == "waiting_user"
