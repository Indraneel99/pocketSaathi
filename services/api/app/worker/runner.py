"""In-process asyncio worker for background tasks (D012). State lives in Postgres, so a
killed process loses nothing: running tasks are requeued on the next start and their
handlers resume from the persisted steps."""

import asyncio
import contextlib
import json
import logging
import uuid
from typing import Any

from sqlalchemy import select

from app.activity import log_activity
from app.chat.service import add_message
from app.computer.provisioner import release_after_computer_task
from app.computer.status import publish_computer
from app.config import get_settings
from app.db import SessionLocal
from app.errors import user_message
from app.models import Chat, Computer, Task, TaskStep, User
from app.worker.base import KINDS, TaskCancelled, TaskFailed, TaskPaused, TaskRun, TaskStopped, publish_task

log = logging.getLogger(__name__)

POLL_SECONDS = 2.0
RESULT_CHARS = 4000


class Worker:
    def __init__(self, max_concurrent: int | None = None, poll_seconds: float = POLL_SECONDS):
        self.max_concurrent = max_concurrent or get_settings().worker_max_concurrent
        self.poll_seconds = poll_seconds
        self._running: dict[uuid.UUID, asyncio.Task[None]] = {}
        self._wake = asyncio.Event()
        self._loop_task: asyncio.Task[None] | None = None

    @property
    def kinds(self) -> list[str]:
        return list(KINDS)

    def wake(self) -> None:
        self._wake.set()

    def is_running(self, task_id: uuid.UUID) -> bool:
        return task_id in self._running

    def abort(self, task_id: uuid.UUID) -> None:
        """Cancel a running handler after the watchdog has already marked the row failed."""
        running = self._running.get(task_id)
        if running is not None:
            running.cancel()

    async def start(self, recover: bool = True) -> None:
        """recover=False for a second process (e.g. a dev script) next to the API: recovering
        would requeue tasks the API is still running."""
        if recover:
            await self.recover()
        self._loop_task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        """Stop without touching task rows, like a process exit: running tasks stay
        'running' and are requeued by recover() on the next start."""
        tasks = [t for t in (self._loop_task, *self._running.values()) if t is not None]
        for t in tasks:
            t.cancel()
        for t in tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await t
        self._running.clear()
        self._loop_task = None

    async def recover(self) -> int:
        """Requeue tasks a previous process left running."""
        if not self.kinds:
            return 0
        async with SessionLocal() as s:
            rows = (
                await s.scalars(select(Task).where(Task.status == "running", Task.kind.in_(self.kinds)))
            ).all()
            for t in rows:
                t.status = "queued"
                log_activity(s, t.user_id, "task.resumed_after_restart", {"steps": t.step_count}, t.id)
            await s.commit()
            if rows:
                log.info("Requeued %d tasks left running by a previous process", len(rows))
            return len(rows)

    async def _loop(self) -> None:
        while True:
            try:
                await self._fill()
            except Exception:
                log.exception("Worker iteration failed")
            self._wake.clear()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), self.poll_seconds)

    async def _fill(self) -> None:
        while len(self._running) < self.max_concurrent:
            task_id = await self._claim()
            if task_id is None:
                return
            self._running[task_id] = asyncio.create_task(self._execute(task_id))

    async def _claim(self) -> uuid.UUID | None:
        if not self.kinds:
            return None
        exclusive = [k for k, v in KINDS.items() if v.exclusive_per_user]
        async with SessionLocal() as s:
            busy = set(
                (
                    await s.scalars(
                        select(Task.user_id).where(Task.status == "running", Task.kind.in_(exclusive))
                    )
                ).all()
            )
            candidates = (
                await s.scalars(
                    select(Task)
                    .where(Task.status == "queued", Task.kind.in_(self.kinds))
                    .order_by(Task.created_at)
                    .limit(20)
                    .with_for_update(skip_locked=True)
                )
            ).all()
            for t in candidates:
                if KINDS[t.kind].exclusive_per_user and t.user_id in busy:
                    continue
                t.status = "running"
                log_activity(s, t.user_id, "task.running", {"steps_so_far": t.step_count}, t.id)
                await s.commit()
                await publish_task(s, t)
                return t.id
            return None

    async def _execute(self, task_id: uuid.UUID) -> None:
        try:
            async with SessionLocal() as s:
                task = await s.get(Task, task_id)
                assert task is not None
                user = await s.get(User, task.user_id)
                assert user is not None
                language = user.default_language
                steps = list(
                    (
                        await s.scalars(
                            select(TaskStep).where(TaskStep.task_id == task_id).order_by(TaskStep.index)
                        )
                    ).all()
                )
                run = TaskRun(s, task, user, steps)
                try:
                    result = await KINDS[task.kind].handler(run)
                except TaskPaused:
                    return
                except TaskCancelled:
                    await self._finish(run, "cancelled")
                    return
                except TaskStopped:
                    return
                except TaskFailed as e:
                    await self._finish(run, "failed", error=str(e))
                    return
                except asyncio.CancelledError:
                    raise
                except Exception:
                    log.exception("Task %s crashed", task_id)
                    await s.rollback()
                    await s.refresh(task)
                    await self._finish(run, "failed", error=user_message("internal", language))
                    return
                try:
                    await run.checkpoint()
                except TaskCancelled:
                    await self._finish(run, "cancelled")
                    return
                await self._finish(run, "done", result=result)
        finally:
            self._running.pop(task_id, None)
            self.wake()

    async def _finish(
        self, run: TaskRun, status: str, *, result: dict[str, Any] | None = None, error: str | None = None
    ) -> None:
        s, task = run.session, run.task
        await s.refresh(task)
        if task.status != "running":
            # Cancel already moved a running task to a finished status. The handler has
            # left the browser, so the computer can stop if nothing else needs it.
            if task.status in ("done", "failed", "cancelled"):
                await release_after_computer_task(s, task.user_id, task.kind, task.status)
            return
        task.status = status
        task.result = result
        task.error = error
        log_activity(s, task.user_id, f"task.{status}", {"error": error} if error else {}, task.id)
        await s.commit()
        await publish_task(s, task)
        await release_after_computer_task(s, task.user_id, task.kind, status)
        if status != "cancelled":
            await notify_chat(task)


async def notify_chat(task: Task) -> None:
    """Hand the outcome to the dispatcher so it replies in the chat in the user's words."""
    if task.chat_id is None:
        return
    from app.agent.turns import turns

    outcome = json.dumps(
        {
            "task_id": str(task.id),
            "kind": task.kind,
            "goal": task.goal,
            "status": task.status,
            "result": task.result,
            "error": task.error,
        },
        ensure_ascii=False,
        default=str,
    )
    if len(outcome) > RESULT_CHARS:
        outcome = outcome[:RESULT_CHARS] + "...(truncated)"
    async with SessionLocal() as s:
        chat = await s.get(Chat, task.chat_id)
        if chat is None:
            return
        await add_message(s, chat, "event", outcome, meta={"type": "task_finished", "task_id": str(task.id)})
    turns.schedule(task.chat_id, task.user_id)


async def requeue(
    task_id: uuid.UUID,
    *,
    from_statuses: tuple[str, ...],
    context: dict[str, Any] | None = None,
    release_computer: bool = False,
) -> bool:
    """Move a paused task back to the queue (after an approval, a reply or a take-over).
    release_computer also ends a take-over, in the same transaction, so the worker cannot
    pick the task up while the user still has control."""
    async with SessionLocal() as s:
        task = await s.get(Task, task_id, with_for_update=True)
        if task is None or task.status not in from_statuses:
            return False
        if context:
            task.context = {**(task.context or {}), **context}
        task.status = "queued"
        log_activity(s, task.user_id, "task.requeued", {"from": from_statuses}, task.id)
        computer = None
        if release_computer:
            computer = await s.scalar(select(Computer).where(Computer.user_id == task.user_id))
            if computer is not None and computer.user_control_since is not None:
                computer.user_control_since = None
                log_activity(s, task.user_id, "computer.release", {"by": "resume"}, task.id)
            else:
                computer = None
        await s.commit()
        await publish_task(s, task)
        if computer is not None:
            publish_computer(computer, task.user_id)
    worker.wake()
    return True


async def resume(task: Task, reply: str) -> bool:
    """Continue a task waiting for the user. For computer tasks this is also the hand-back
    after a take-over ('Done, continue')."""
    kind = KINDS.get(task.kind)
    return await requeue(
        task.id,
        from_statuses=("waiting_user",),
        context={"user_reply": reply},
        release_computer=kind is not None and kind.uses_computer,
    )


async def cancel(task_id: uuid.UUID, user_id: uuid.UUID) -> Task | None:
    async with SessionLocal() as s:
        task = await s.get(Task, task_id, with_for_update=True)
        if (
            task is None
            or task.user_id != user_id
            or task.status
            not in (
                "queued",
                "running",
                "waiting_approval",
                "waiting_user",
            )
        ):
            return None
        # A running handler is still inside the browser. It exits at the next step,
        # and _finish then stops the computer if nothing else needs it. A queued or
        # waiting task has no handler, so stop now.
        was_running = task.status == "running"
        task.status = "cancelled"
        log_activity(s, user_id, "task.cancel_requested", {}, task_id)
        await s.commit()
        await publish_task(s, task)
        if not was_running:
            await release_after_computer_task(s, user_id, task.kind, "cancelled")
        return task


worker = Worker()
