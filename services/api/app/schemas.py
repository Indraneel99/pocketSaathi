"""API and realtime event payloads. Mirrored in apps/web/src/lib/api.ts; keep both in sync."""

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from app.models import Approval, Chat, Folder, Message


class _Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class FolderOut(_Out):
    id: uuid.UUID
    name: str
    icon: str | None
    is_default: bool
    chat_count: int = 0


class ChatOut(_Out):
    id: uuid.UUID
    folder_id: uuid.UUID | None
    title: str | None
    kind: str
    created_at: datetime
    updated_at: datetime


class ApprovalOut(_Out):
    id: uuid.UUID
    chat_id: uuid.UUID | None
    task_id: uuid.UUID | None
    tool: str
    args: dict[str, Any]
    summary_localized: str | None
    preview: dict[str, Any] | None
    status: str
    decision: str | None
    result: Any | None
    created_at: datetime
    resolved_at: datetime | None


TaskStatus = Literal["queued", "running", "waiting_approval", "waiting_user", "done", "failed", "cancelled"]


class TaskOut(_Out):
    id: uuid.UUID
    chat_id: uuid.UUID | None
    kind: str
    goal: str
    status: TaskStatus
    result: Any | None
    error: str | None
    step_count: int
    question: dict[str, Any] | None = None
    created_at: datetime
    updated_at: datetime


class TaskStepOut(_Out):
    id: uuid.UUID
    task_id: uuid.UUID
    index: int
    action: Any | None
    outcome: Any | None
    screenshot_path: str | None
    created_at: datetime


class ActivityOut(_Out):
    id: uuid.UUID
    task_id: uuid.UUID | None
    event: str
    details: dict[str, Any] | None
    created_at: datetime


class TaskDetailOut(TaskOut):
    steps: list[TaskStepOut] = []
    activity: list[ActivityOut] = []


MessageRole = Literal["user", "assistant", "card"]


class MessageOut(_Out):
    id: uuid.UUID
    chat_id: uuid.UUID
    role: MessageRole
    content: str | None
    language: str | None
    meta: dict[str, Any] | None
    created_at: datetime
    approval: ApprovalOut | None = None


def folder_out(folder: Folder, chat_count: int = 0) -> FolderOut:
    out = FolderOut.model_validate(folder)
    out.chat_count = chat_count
    return out


def chat_out(chat: Chat) -> ChatOut:
    return ChatOut.model_validate(chat)


def message_out(message: Message, approval: Approval | None = None) -> MessageOut:
    out = MessageOut.model_validate(message)
    if approval is not None:
        out.approval = ApprovalOut.model_validate(approval)
    return out


# --- WebSocket events (server -> client) ---

EventType = Literal[
    "message.created",
    "turn.status",
    "chat.updated",
    "chat.filed",
    "approval.requested",
    "approval.resolved",
    "task.updated",
    "task.step",
    "onboarding.progress",
    "message.audio_ready",
    "suggestion.created",
    "computer.status",
    "memory.updated",
]


class MessageCreated(BaseModel):
    message: MessageOut


class TurnStatus(BaseModel):
    chat_id: uuid.UUID
    running: bool


class ChatUpdated(BaseModel):
    chat: ChatOut


class ApprovalEvent(BaseModel):
    approval: ApprovalOut


class TaskEvent(BaseModel):
    task: TaskOut


class TaskStepEvent(BaseModel):
    step: TaskStepOut


class ComputerOut(BaseModel):
    status: str
    vnc_url: str | None
    last_error: str | None
    # The user has taken over the live view; the agent sends no input until they hand back.
    user_control: bool = False


class Event(BaseModel):
    type: EventType
    data: dict[str, Any]
