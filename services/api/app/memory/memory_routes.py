"""List, edit and forget stored memories."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import current_user
from app.chat.service import get_owned
from app.db import get_session
from app.memory.extractor import forget_fact, update_fact
from app.models import Folder, Memory, User
from app.schemas import MemoryOut, memory_out

router = APIRouter(prefix="/api", tags=["memories"])


class MemoryPatch(BaseModel):
    content: str = Field(min_length=1, max_length=2000)


@router.get("/folders/{folder_id}/memories", response_model=list[MemoryOut])
async def folder_memories(
    folder_id: uuid.UUID,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
) -> list[MemoryOut]:
    await get_owned(session, Folder, folder_id, user.id)
    rows = (
        await session.scalars(
            select(Memory)
            .where(
                Memory.user_id == user.id,
                Memory.folder_id == folder_id,
                Memory.superseded_by.is_(None),
            )
            .order_by(Memory.updated_at.desc())
        )
    ).all()
    return [memory_out(row) for row in rows]


@router.patch("/memories/{memory_id}", response_model=MemoryOut)
async def edit_memory(
    memory_id: uuid.UUID,
    body: MemoryPatch,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
) -> MemoryOut:
    memory = await get_owned(session, Memory, memory_id, user.id)
    updated = await update_fact(session, user, memory, body.content)
    if updated is None:
        raise HTTPException(400, "That memory cannot be saved")
    return memory_out(updated)


@router.delete("/memories/{memory_id}")
async def delete_memory(
    memory_id: uuid.UUID,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
) -> dict[str, str | bool]:
    memory = await get_owned(session, Memory, memory_id, user.id)
    if not await forget_fact(session, user, memory):
        raise HTTPException(404, "Memory not found")
    return {"id": str(memory_id), "forgotten": True}
