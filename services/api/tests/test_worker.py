"""Background worker against the real database (committed rows, cleaned up afterwards)."""

import asyncio
import uuid

import httpx
import pytest
from sqlalchemy import delete, select

from app.agent import turns as turns_module
from app.db import SessionLocal
from app.main import app
from app.models import ActivityLog, Chat, Message, Task, TaskStep, User
from app.security import SESSION_COOKIE, sign_session
from app.tools.base import Risk
from app.worker import base, runner
from app.worker.base import TaskKind, TaskRun, create_task, register_kind
from tests.helpers import Recorder

STEPS = 6


async def _counting(run: TaskRun) -> dict:
    """Records STEPS steps, resuming from whatever is already persisted."""
    for i in range(len(run.steps), STEPS):
        await asyncio.sleep(run.context.get("delay", 0.05))
        await run.step({"type": "count", "i": i}, {"ok": True})
    return {"counted": len(run.steps)}


async def _needs_approval(run: TaskRun) -> dict:
    approval = await run.resolved_approval()
    if approval is None:
        await run.step({"type": "prepare"})
        await run.gate("t_task_ext", {"x": "submit"})
    return {"approval": approval.status, "result": approval.result}


async def _asks(run: TaskRun) -> dict:
    reply = await run.take_user_reply()
    if reply is None:
        await run.ask_user("Which date?", kind="question")
    return {"reply": reply}


async def _boom(run: TaskRun) -> dict:
    raise RuntimeError("bug")


@pytest.fixture(autouse=True)
def kinds():
    for k in [
        TaskKind("t_count", _counting),
        TaskKind("t_exclusive", _counting, exclusive_per_user=True),
        TaskKind("t_approval", _needs_approval),
        TaskKind("t_ask", _asks),
        TaskKind("t_boom", _boom),
    ]:
        register_kind(k)
    yield
    for name in ["t_count", "t_exclusive", "t_approval", "t_ask", "t_boom"]:
        base.KINDS.pop(name, None)


@pytest.fixture
async def env(db, monkeypatch):  # db: skips when Postgres is down
    scheduled: list[uuid.UUID] = []
    monkeypatch.setattr(turns_module.turns, "schedule", lambda chat_id, user_id: scheduled.append(chat_id))
    async with SessionLocal() as s:
        user = User(google_sub=f"test-{uuid.uuid4()}", email=f"{uuid.uuid4().hex[:10]}@example.com")
        s.add(user)
        await s.flush()
        chat = Chat(user_id=user.id, title="t")
        s.add(chat)
        await s.commit()
    w = runner.Worker(max_concurrent=3, poll_seconds=0.05)
    yield user, chat, w, scheduled
    await w.stop()
    async with SessionLocal() as s:
        await s.execute(delete(User).where(User.id == user.id))
        await s.commit()


def _client(user) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        cookies={SESSION_COOKIE: sign_session(user.id)},
    )


async def _new(user, chat, kind, **context) -> uuid.UUID:
    async with SessionLocal() as s:
        return (await create_task(s, user.id, kind, "goal", chat_id=chat.id, context=context)).id


async def _wait_status(task_id, statuses, within: float = 5.0) -> Task:
    deadline = asyncio.get_running_loop().time() + within
    while True:
        async with SessionLocal() as s:
            t = await s.get(Task, task_id)
            if t.status in statuses:
                return t
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError(f"task stuck in {t.status}")
        await asyncio.sleep(0.05)


async def _steps(task_id) -> list[int]:
    async with SessionLocal() as s:
        return list((await s.scalars(select(TaskStep.index).where(TaskStep.task_id == task_id))).all())


async def _wait_steps(task_id, n: int) -> None:
    for _ in range(200):
        if len(await _steps(task_id)) >= n:
            return
        await asyncio.sleep(0.02)
    raise AssertionError(f"fewer than {n} steps")


async def test_task_runs_to_done_and_reports_to_chat(env):
    user, chat, w, scheduled = env
    await w.start()
    tid = await _new(user, chat, "t_count")
    t = await _wait_status(tid, ("done",))
    assert t.result == {"counted": STEPS} and t.step_count == STEPS
    assert sorted(await _steps(tid)) == list(range(STEPS))
    async with SessionLocal() as s:
        event = await s.scalar(select(Message).where(Message.chat_id == chat.id, Message.role == "event"))
        assert '"status": "done"' in event.content
        log = (await s.scalars(select(ActivityLog.event).where(ActivityLog.task_id == tid))).all()
    assert scheduled == [chat.id]
    assert {"task.created", "task.running", "task.done"} <= set(log)


async def test_kill_and_restart_resumes_from_persisted_steps(env):
    user, chat, w, _ = env
    await w.start()
    tid = await _new(user, chat, "t_count", delay=0.15)
    await _wait_steps(tid, 2)
    await w.stop()  # like killing the process: the row stays 'running'
    async with SessionLocal() as s:
        assert (await s.get(Task, tid)).status == "running"
    done_before = len(await _steps(tid))
    assert 2 <= done_before < STEPS

    w2 = runner.Worker(max_concurrent=3, poll_seconds=0.05)
    try:
        await w2.start()
        t = await _wait_status(tid, ("done",))
    finally:
        await w2.stop()
    assert sorted(await _steps(tid)) == list(range(STEPS))  # no step repeated or lost
    assert t.result == {"counted": STEPS}


async def test_cancel_stops_within_one_step(env):
    user, chat, w, scheduled = env
    await w.start()
    tid = await _new(user, chat, "t_count", delay=0.2)
    await _wait_steps(tid, 1)
    r = await _client(user).post(f"/api/tasks/{tid}/cancel")
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    at_cancel = len(await _steps(tid))
    await asyncio.sleep(0.8)
    assert len(await _steps(tid)) <= at_cancel + 1
    assert (await _wait_status(tid, ("cancelled",))).status == "cancelled"
    assert not w.is_running(tid)
    assert scheduled == []  # the user cancelled; no chat follow-up
    assert (await _client(user).post(f"/api/tasks/{tid}/cancel")).status_code == 409


async def test_exclusive_kind_runs_one_at_a_time_per_user(env):
    user, chat, w, _ = env
    await w.start()
    a = await _new(user, chat, "t_exclusive", delay=0.05)
    b = await _new(user, chat, "t_exclusive", delay=0.05)
    seen_both_running = False
    for _ in range(100):
        async with SessionLocal() as s:
            statuses = [(await s.get(Task, a)).status, (await s.get(Task, b)).status]
        seen_both_running |= statuses == ["running", "running"]
        if statuses == ["done", "done"]:
            break
        await asyncio.sleep(0.03)
    assert statuses == ["done", "done"] and not seen_both_running


async def test_approval_pauses_and_resumes_task(env, fake_tools):
    user, chat, w, _ = env
    rec = fake_tools("t_task_ext", Risk.EXTERNAL, Recorder({"submitted": True}))
    await w.start()
    tid = await _new(user, chat, "t_approval")
    await _wait_status(tid, ("waiting_approval",))
    assert rec.calls == []
    async with SessionLocal() as s:
        card = await s.scalar(select(Message).where(Message.chat_id == chat.id, Message.role == "card"))
        approval_id = card.meta["approval_id"]
        assert card.meta["task_id"] == str(tid)

    async with _client(user) as c:
        r = await c.post(f"/api/approvals/{approval_id}", json={"decision": "allow_once"})
        assert r.status_code == 200 and r.json()["status"] == "executed"
        t = await _wait_status(tid, ("done",))
        assert t.result == {"approval": "executed", "result": {"submitted": True}}
        assert rec.calls == [{"x": "submit"}]

        detail = (await c.get(f"/api/tasks/{tid}")).json()
        events = [a["event"] for a in detail["activity"]]
        assert "gate.approval_requested" in events and "task.waiting_approval" in events
        decision = next(a for a in detail["activity"] if a["event"] == "gate.decision")
        assert decision["details"]["decided_by"] == user.email and decision["created_at"]
        assert [s["action"]["type"] for s in detail["steps"]] == ["prepare"]


async def test_waiting_user_resumes_with_reply(env):
    user, chat, w, _ = env
    await w.start()
    tid = await _new(user, chat, "t_ask")
    await _wait_status(tid, ("waiting_user",))
    async with _client(user) as c:
        r = await c.post(f"/api/tasks/{tid}/resume", json={"reply": "Friday"})
        assert r.status_code == 200
        t = await _wait_status(tid, ("done",))
        assert t.result == {"reply": "Friday"}
        assert (await c.post(f"/api/tasks/{tid}/resume", json={})).status_code == 409
        tasks = (await c.get(f"/api/tasks?chat_id={chat.id}")).json()
        assert [x["id"] for x in tasks] == [str(tid)]


async def test_crashing_handler_fails_task_and_reports(env):
    user, chat, w, scheduled = env
    await w.start()
    tid = await _new(user, chat, "t_boom")
    t = await _wait_status(tid, ("failed",))
    assert t.error == "Sorry, something went wrong on my side. Please try again in a moment."
    assert "RuntimeError" not in (t.error or "")
    assert scheduled == [chat.id]


async def test_unknown_kinds_are_left_alone(env):
    user, chat, w, _ = env
    async with SessionLocal() as s:
        task = Task(user_id=user.id, chat_id=chat.id, kind="not_registered", goal="g", status="queued")
        s.add(task)
        await s.commit()
        tid = task.id
    await w.start()
    await asyncio.sleep(0.3)
    async with SessionLocal() as s:
        assert (await s.get(Task, tid)).status == "queued"
