import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import Base
from app.events import bus
from app.models import Approval, Chat, Message
from app.schemas import MessageCreated, MessageOut, message_out

DISPLAY_ROLES = ("user", "assistant", "card")


async def get_owned[M: Base](session: AsyncSession, model: type[M], id_: uuid.UUID, user_id: uuid.UUID) -> M:
    row = await session.get(model, id_)
    if row is None or getattr(row, "user_id", None) != user_id:
        raise HTTPException(404, f"{model.__name__} not found")
    return row


def is_displayable(m: Message) -> bool:
    return m.role == "card" or (m.role in ("user", "assistant") and bool((m.content or "").strip()))


async def to_out(session: AsyncSession, m: Message) -> MessageOut:
    approval = None
    if m.role == "card" and m.meta and m.meta.get("approval_id"):
        approval = await session.get(Approval, uuid.UUID(m.meta["approval_id"]))
    return message_out(m, approval)


async def add_message(
    session: AsyncSession,
    chat: Chat,
    role: str,
    content: str | None = None,
    *,
    language: str | None = None,
    tool_calls: list[dict[str, Any]] | None = None,
    tool_call_id: str | None = None,
    meta: dict[str, Any] | None = None,
    audio_path: str | None = None,
    message_id: uuid.UUID | None = None,
) -> Message:
    """Persist a message, bump the chat, commit, and push it to the UI if it is user-visible."""
    m = Message(
        id=message_id or uuid.uuid4(),
        chat_id=chat.id,
        role=role,
        content=content,
        language=language,
        tool_calls=tool_calls,
        tool_call_id=tool_call_id,
        meta=meta,
        audio_path=audio_path,
        # Set client-side: server now() is the transaction start, which can tie within a turn.
        created_at=datetime.now(UTC),
    )
    session.add(m)
    await session.execute(update(Chat).where(Chat.id == chat.id).values(updated_at=func.now()))
    await session.commit()
    await session.refresh(m)
    if is_displayable(m):
        bus.publish(chat.user_id, "message.created", MessageCreated(message=await to_out(session, m)))
    if m.role == "assistant" and is_displayable(m):
        from app.voice.speak import maybe_speak_reply

        await maybe_speak_reply(session, chat, m)
    return m


async def display_messages(session: AsyncSession, chat_id: uuid.UUID, limit: int = 200) -> list[MessageOut]:
    rows = (
        await session.scalars(
            select(Message)
            .where(Message.chat_id == chat_id, Message.role.in_(DISPLAY_ROLES))
            .order_by(Message.created_at.desc())
            .limit(limit)
        )
    ).all()
    return [await to_out(session, m) for m in reversed(rows) if is_displayable(m)]
