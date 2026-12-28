"""Task kinds and the context a task handler runs with (ARCHITECTURE section 7).

A handler is called with a TaskRun and may be called again for the same task after a
restart, an approval or a user reply. It must resume from `run.steps` (already persisted)
instead of starting over.
"""

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.activity import log_activity
from app.agent import policy_gate
from app.chat.service import add_message
from app.events import bus
from app.models import Approval, Chat, Message, Task, TaskStep, User
from app.schemas import TaskEvent, TaskOut, TaskStepEvent, TaskStepOut
from app.tools.base import ToolContext

ACTIVE = ("queued", "running", "waiting_approval", "waiting_user")
FINISHED = ("done", "failed", "cancelled")


class TaskPaused(Exception):
    """The task is waiting for an approval or the user; the worker stops running it."""


class TaskCancelled(Exception):
    pass


class TaskFailed(Exception):
    """Ends the task as failed; the message is shown to the dispatcher."""


class TaskStopped(Exception):
    """The row is no longer running (watchdog or another process already finished it)."""


Handler = Callable[["TaskRun"], Awaitable[dict[str, Any]]]


@dataclass(frozen=True)
class TaskKind:
    name: str
    handler: Handler
    # Only one running task of this kind per user (one computer per user).
    exclusive_per_user: bool = False
    # Drives the user's computer: resuming it hands control back after a take-over.
    uses_computer: bool = False


KINDS: dict[str, TaskKind] = {}


def register_kind(kind: TaskKind) -> TaskKind:
    KINDS[kind.name] = kind
    return kind


async def publish_task(session: AsyncSession, task: Task) -> None:
    # updated_at is set by the database on UPDATE, so it is expired after every commit.
    await session.refresh(task)
    bus.publish(task.user_id, "task.updated", TaskEvent(task=TaskOut.model_validate(task)))


async def create_task(
    session: AsyncSession,
    user_id: uuid.UUID,
    kind: str,
    goal: str,
    *,
    chat_id: uuid.UUID | None = None,
    context: dict[str, Any] | None = None,
) -> Task:
    if kind not in KINDS:
        raise ValueError(f"Unknown task kind {kind}")
    task = Task(
        user_id=user_id, chat_id=chat_id, kind=kind, goal=goal, status="queued", context=context or {}
    )
    session.add(task)
    await session.flush()
    log_activity(session, user_id, "task.created", {"kind": kind, "goal": goal}, task.id)
    await session.commit()
    await publish_task(session, task)
    from app.worker.runner import worker

    worker.wake()
    return task


async def _chat_language(session: AsyncSession, chat_id: uuid.UUID, default: str) -> str:
    lang = await session.scalar(
        select(Message.language)
        .where(Message.chat_id == chat_id, Message.role == "user", Message.language.is_not(None))
        .order_by(Message.created_at.desc())
        .limit(1)
    )
    return lang or default


class TaskRun:
    def __init__(self, session: AsyncSession, task: Task, user: User, steps: list[TaskStep]):
        self.session = session
        self.task = task
        self.user = user
        self.steps = steps

    @property
    def context(self) -> dict[str, Any]:
        return self.task.context or {}

    def _set_context(self, **values: Any) -> None:
        # Reassign so SQLAlchemy notices the JSONB change.
        self.task.context = {**self.context, **values}

    async def checkpoint(self) -> None:
        """Raise TaskCancelled if the user cancelled since the last check."""
        await self.session.refresh(self.task, ["status"])
        if self.task.status == "cancelled":
            raise TaskCancelled()
        if self.task.status != "running":
            raise TaskStopped()

    async def step(
        self,
        action: dict[str, Any],
        outcome: dict[str, Any] | None = None,
        *,
        observation: dict[str, Any] | None = None,
        screenshot_path: str | None = None,
    ) -> TaskStep:
        """Persist one step (before the next starts) and push it to the UI."""
        await self.checkpoint()
        row = TaskStep(
            task_id=self.task.id,
            index=len(self.steps),
            action=action,
            outcome=outcome,
            observation=observation,
            screenshot_path=screenshot_path,
        )
        self.session.add(row)
        self.task.step_count = len(self.steps) + 1
        await self.session.commit()
        await self.session.refresh(row)
        self.steps.append(row)
        bus.publish(self.user.id, "task.step", TaskStepEvent(step=TaskStepOut.model_validate(row)))
        await publish_task(self.session, self.task)
        return row

    async def language(self) -> str:
        if self.task.chat_id is None:
            return self.user.default_language
        return await _chat_language(self.session, self.task.chat_id, self.user.default_language)

    async def gate(
        self, tool: str, args: dict[str, Any], *, domain: str | None = None, browser: Any = None
    ) -> policy_gate.GateResult:
        """Run a tool through the policy gate with this task's grants. If it needs approval,
        the task pauses (waiting_approval) and resumes once the user decides; call
        resolved_approval() on resume to get the outcome."""
        ctx = ToolContext(
            self.session,
            self.user,
            chat_id=self.task.chat_id,
            task_id=self.task.id,
            language=await self.language(),
            browser=browser,
        )
        result = await policy_gate.execute(ctx, tool, args, domain=domain)
        if result.status != "pending_approval":
            return result
        assert result.approval is not None
        if self.task.chat_id is not None:
            chat = await self.session.get(Chat, self.task.chat_id)
            if chat is not None:
                await add_message(
                    self.session,
                    chat,
                    "card",
                    language=ctx.language,
                    meta={
                        "type": "approval",
                        "approval_id": str(result.approval.id),
                        "task_id": str(self.task.id),
                    },
                )
        self._set_context(pending_approval_id=str(result.approval.id))
        await self._pause("waiting_approval", {"approval_id": str(result.approval.id), "tool": tool})
        raise TaskPaused()

    async def resolved_approval(self) -> Approval | None:
        """The approval this task paused for, once resolved (consumed on read)."""
        approval_id = self.context.get("pending_approval_id")
        if not approval_id:
            return None
        approval = await self.session.get(Approval, uuid.UUID(approval_id))
        if approval is None or approval.status == "pending":
            return None
        self._set_context(pending_approval_id=None)
        await self.session.commit()
        return approval

    async def ask_user(self, text: str, *, kind: str = "question") -> None:
        """Pause (waiting_user) with a question or an access request shown in the chat."""
        language = await self.language()
        if self.task.chat_id is not None:
            chat = await self.session.get(Chat, self.task.chat_id)
            if chat is not None:
                meta = {"type": "access" if kind != "question" else "task_question", "kind": kind}
                await add_message(
                    self.session,
                    chat,
                    "card",
                    text,
                    language=language,
                    meta={**meta, "task_id": str(self.task.id)},
                )
        self._set_context(question={"kind": kind, "text": text})
        await self._pause("waiting_user", {"kind": kind, "text": text})
        raise TaskPaused()

    async def take_user_reply(self) -> str | None:
        reply = self.context.get("user_reply")
        if reply is not None:
            self._set_context(user_reply=None, question=None)
            await self.session.commit()
        return reply

    async def _pause(self, status: str, details: dict[str, Any]) -> None:
        await self.checkpoint()
        self.task.status = status
        log_activity(self.session, self.user.id, f"task.{status}", details, self.task.id)
        await self.session.commit()
        await publish_task(self.session, self.task)
