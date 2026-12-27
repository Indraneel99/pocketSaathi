import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import current_user
from app.chat.service import get_owned
from app.computer.browser import screenshot_file
from app.db import get_session
from app.models import ActivityLog, Chat, Task, TaskStep, User
from app.schemas import ActivityOut, TaskDetailOut, TaskOut, TaskStepOut
from app.worker import runner

router = APIRouter(prefix="/api", tags=["tasks"])


class ResumeIn(BaseModel):
    reply: str | None = Field(default=None, max_length=4000)


async def _detail(session: AsyncSession, task: Task) -> TaskDetailOut:
    steps = (
        await session.scalars(select(TaskStep).where(TaskStep.task_id == task.id).order_by(TaskStep.index))
    ).all()
    activity = (
        await session.scalars(
            select(ActivityLog).where(ActivityLog.task_id == task.id).order_by(ActivityLog.created_at)
        )
    ).all()
    out = TaskDetailOut.model_validate(task)
    out.steps = [TaskStepOut.model_validate(s) for s in steps]
    out.activity = [ActivityOut.model_validate(a) for a in activity]
    return out


@router.get("/tasks", response_model=list[TaskOut])
async def list_tasks(
    chat_id: uuid.UUID | None = None,
    active: bool = False,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
) -> list[TaskOut]:
    q = select(Task).where(Task.user_id == user.id)
    if chat_id is not None:
        await get_owned(session, Chat, chat_id, user.id)
        q = q.where(Task.chat_id == chat_id)
    if active:
        q = q.where(Task.status.in_(("queued", "running", "waiting_approval", "waiting_user")))
    rows = (await session.scalars(q.order_by(Task.created_at.desc()).limit(100))).all()
    return [TaskOut.model_validate(t) for t in rows]


@router.get("/tasks/{task_id}", response_model=TaskDetailOut)
async def get_task(
    task_id: uuid.UUID, user: User = Depends(current_user), session: AsyncSession = Depends(get_session)
) -> TaskDetailOut:
    return await _detail(session, await get_owned(session, Task, task_id, user.id))


@router.get("/tasks/{task_id}/screenshots/{name}")
async def task_screenshot(
    task_id: uuid.UUID,
    name: str,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
) -> FileResponse:
    await get_owned(session, Task, task_id, user.id)
    try:
        path, _ = screenshot_file(task_id, name)
    except ValueError as e:
        raise HTTPException(404, "Not found") from e
    if not path.is_file():
        raise HTTPException(404, "Not found")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


@router.post("/tasks/{task_id}/cancel", response_model=TaskOut)
async def cancel_task(
    task_id: uuid.UUID, user: User = Depends(current_user), session: AsyncSession = Depends(get_session)
) -> TaskOut:
    task = await get_owned(session, Task, task_id, user.id)
    cancelled = await runner.cancel(task.id, user.id)
    if cancelled is None:
        raise HTTPException(409, f"Task is already {task.status}")
    return TaskOut.model_validate(cancelled)


@router.post("/tasks/{task_id}/resume", response_model=TaskOut)
async def resume_task(
    task_id: uuid.UUID,
    body: ResumeIn,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
) -> TaskOut:
    """Continue a task waiting for the user (after a reply or a take-over)."""
    task = await get_owned(session, Task, task_id, user.id)
    context = {"user_reply": body.reply} if body.reply is not None else {"user_reply": ""}
    if not await runner.requeue(task.id, from_statuses=("waiting_user",), context=context):
        raise HTTPException(409, f"Task is {task.status}, not waiting for you")
    await session.refresh(task)
    return TaskOut.model_validate(task)


@router.get("/activity", response_model=list[ActivityOut])
async def activity(
    task_id: uuid.UUID | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
) -> list[ActivityOut]:
    q = select(ActivityLog).where(ActivityLog.user_id == user.id)
    if task_id is not None:
        q = q.where(ActivityLog.task_id == task_id)
    rows = (await session.scalars(q.order_by(ActivityLog.created_at.desc()).limit(limit))).all()
    return [ActivityOut.model_validate(a) for a in rows]
