"""The computer starts on demand and stops when nothing needs it (D041)."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, select

from app.computer import provisioner
from app.db import SessionLocal
from app.models import Computer, Task, User
from app.worker import base
from app.worker.base import TaskKind, TaskRun, register_kind


async def _noop(run: TaskRun) -> dict:
    return {}


@pytest.fixture
def computer_kind():
    register_kind(TaskKind("t_box", _noop, uses_computer=True))
    yield
    base.KINDS.pop("t_box", None)


@pytest.fixture
async def owner(db, computer_kind):
    async with SessionLocal() as s:
        user = User(google_sub=f"test-{uuid.uuid4()}", email=f"{uuid.uuid4().hex[:10]}@example.com")
        s.add(user)
        await s.flush()
        s.add(
            Computer(
                user_id=user.id,
                container_name=f"pocketsaathi-computer-{user.id.hex[:12]}",
                volume_name=f"pocketsaathi-profile-{user.id.hex[:12]}",
                status="ready",
                last_active_at=datetime.now(UTC),
            )
        )
        await s.commit()
        user_id = user.id
    yield user_id
    async with SessionLocal() as s:
        await s.execute(delete(User).where(User.id == user_id))
        await s.commit()


@pytest.fixture
def fake_stop(monkeypatch):
    stopped: list[uuid.UUID] = []

    async def _stop(session, row: Computer) -> None:
        row.status = "stopped"
        stopped.append(row.user_id)
        await session.commit()

    monkeypatch.setattr(provisioner, "stop_computer", _stop)
    return stopped


async def test_release_stops_an_idle_computer(owner, fake_stop):
    async with SessionLocal() as s:
        await provisioner.release_computer_if_idle(s, owner)
    assert fake_stop == [owner]


async def test_release_keeps_the_computer_while_the_user_is_in_control(owner, fake_stop):
    async with SessionLocal() as s:
        row = await s.scalar(select(Computer).where(Computer.user_id == owner))
        assert row is not None
        row.user_control_since = datetime.now(UTC)
        await s.commit()
        await provisioner.release_computer_if_idle(s, owner)
    assert fake_stop == []


async def test_release_keeps_the_computer_for_a_waiting_task(owner, fake_stop):
    async with SessionLocal() as s:
        s.add(Task(user_id=owner, kind="t_box", goal="sign in", status="waiting_user"))
        await s.commit()
        await provisioner.release_computer_if_idle(s, owner)
    assert fake_stop == []


async def test_reaper_stops_an_idle_computer(owner, fake_stop):
    async with SessionLocal() as s:
        row = await s.scalar(select(Computer).where(Computer.user_id == owner))
        assert row is not None
        row.last_active_at = datetime.now(UTC) - timedelta(minutes=31)
        await s.commit()
    await provisioner.reap_idle_once()
    assert owner in fake_stop


async def test_reaper_leaves_a_running_task_and_a_taken_over_computer(owner, fake_stop):
    stale = datetime.now(UTC) - timedelta(minutes=31)
    async with SessionLocal() as s:
        row = await s.scalar(select(Computer).where(Computer.user_id == owner))
        assert row is not None
        row.last_active_at = stale
        s.add(Task(user_id=owner, kind="t_box", goal="still going", status="running"))
        await s.commit()
    await provisioner.reap_idle_once()
    assert owner not in fake_stop

    async with SessionLocal() as s:
        task = await s.scalar(select(Task).where(Task.user_id == owner))
        assert task is not None
        task.status = "done"
        row = await s.scalar(select(Computer).where(Computer.user_id == owner))
        assert row is not None
        row.user_control_since = datetime.now(UTC)
        await s.commit()
    await provisioner.reap_idle_once()
    assert owner not in fake_stop


async def test_reaper_stops_a_task_that_has_been_waiting(owner, fake_stop):
    async with SessionLocal() as s:
        row = await s.scalar(select(Computer).where(Computer.user_id == owner))
        assert row is not None
        row.last_active_at = datetime.now(UTC) - timedelta(minutes=31)
        s.add(Task(user_id=owner, kind="t_box", goal="login", status="waiting_user"))
        await s.commit()
    await provisioner.reap_idle_once()
    assert owner in fake_stop
