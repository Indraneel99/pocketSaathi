"""Fail tasks that stay 'running' without a persisted step for too long (F041)."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update

from app.activity import log_activity
from app.computer.provisioner import release_after_computer_task
from app.config import get_settings
from app.db import SessionLocal
from app.errors import user_message
from app.models import Task, User
from app.worker.base import publish_task
from app.worker.runner import notify_chat, worker

log = logging.getLogger(__name__)


async def fail_stuck_tasks(max_age: timedelta | None = None) -> int:
    """Mark running tasks whose updated_at is older than the stuck window as failed."""
    age = max_age or timedelta(minutes=max(1, get_settings().task_stuck_minutes))
    cutoff = datetime.now(UTC) - age
    failed = 0
    async with SessionLocal() as session:
        rows = (
            await session.scalars(select(Task).where(Task.status == "running", Task.updated_at < cutoff))
        ).all()
        ids = [row.id for row in rows]
    for task_id in ids:
        if await _fail_one(task_id, cutoff):
            failed += 1
    if failed:
        log.warning("Watchdog failed %d stuck task(s)", failed)
    return failed


async def _fail_one(task_id, cutoff: datetime) -> bool:
    async with SessionLocal() as session:
        task = await session.get(Task, task_id)
        if task is None or task.status != "running" or task.updated_at >= cutoff:
            return False
        user = await session.get(User, task.user_id)
        language = user.default_language if user else "en-IN"
        error = user_message("stuck", language)
        result = await session.execute(
            update(Task)
            .where(Task.id == task_id, Task.status == "running", Task.updated_at < cutoff)
            .values(status="failed", error=error)
            .returning(Task.id)
        )
        if result.scalar() is None:
            return False
        log_activity(session, task.user_id, "task.failed", {"error": error, "watchdog": True}, task_id)
        await session.commit()
        task = await session.get(Task, task_id)
        assert task is not None
        await publish_task(session, task)
        kind_name = task.kind
        owner = task.user_id
    worker.abort(task_id)
    async with SessionLocal() as session:
        await release_after_computer_task(session, owner, kind_name, "failed")
    await notify_chat(task)
    return True
