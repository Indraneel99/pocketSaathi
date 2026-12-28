"""Retrieve memories for a dispatcher or browser-agent call.

Budget is about 20 items: Profile facts first, then the current folder by recency,
then vector search across other folders and the email index. Superseded memories
are never returned.
"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.memory.router import list_folders, match_folder
from app.models import Chat, EmailIndex, Folder, Memory, User
from app.sarvam import SarvamError, get_sarvam

log = logging.getLogger(__name__)

BUDGET = 20
PROFILE_CAP = 8
FOLDER_RECENT = 6
SEARCH_K = 8


def _active():
    return Memory.superseded_by.is_(None)


async def _profile_folder(session: AsyncSession, user_id: uuid.UUID) -> Folder | None:
    folders = await list_folders(session, user_id)
    return match_folder(folders, "Profile")


async def profile_facts(session: AsyncSession, user_id: uuid.UUID) -> list[Memory]:
    folder = await _profile_folder(session, user_id)
    if folder is None:
        return []
    return list(
        (
            await session.scalars(
                select(Memory)
                .where(Memory.user_id == user_id, Memory.folder_id == folder.id, _active())
                .order_by(Memory.updated_at.desc())
                .limit(PROFILE_CAP)
            )
        ).all()
    )


async def folder_recent(session: AsyncSession, user_id: uuid.UUID, folder_id: uuid.UUID) -> list[Memory]:
    return list(
        (
            await session.scalars(
                select(Memory)
                .where(Memory.user_id == user_id, Memory.folder_id == folder_id, _active())
                .order_by(Memory.updated_at.desc())
                .limit(FOLDER_RECENT)
            )
        ).all()
    )


async def vector_search(
    session: AsyncSession,
    user_id: uuid.UUID,
    query_vec: list[float],
    *,
    exclude_ids: set[uuid.UUID],
    folder_id: uuid.UUID | None = None,
    limit: int = SEARCH_K,
) -> list[Memory]:
    stmt = select(Memory).where(
        Memory.user_id == user_id,
        _active(),
        Memory.embedding.is_not(None),
    )
    if folder_id is not None:
        stmt = stmt.where(Memory.folder_id == folder_id)
    if exclude_ids:
        stmt = stmt.where(Memory.id.not_in(exclude_ids))
    stmt = stmt.order_by(Memory.embedding.max_inner_product(query_vec)).limit(limit)
    return list((await session.scalars(stmt)).all())


async def email_search(
    session: AsyncSession, user_id: uuid.UUID, query_vec: list[float], limit: int = 4
) -> list[EmailIndex]:
    stmt = (
        select(EmailIndex)
        .where(EmailIndex.user_id == user_id, EmailIndex.embedding.is_not(None))
        .order_by(EmailIndex.embedding.max_inner_product(query_vec))
        .limit(limit)
    )
    return list((await session.scalars(stmt)).all())


def format_memory(memory: Memory, folder_name: str | None = None) -> str:
    prefix = f"[{folder_name}] " if folder_name else ""
    return f"{prefix}{memory.content}"


async def retrieve(
    session: AsyncSession,
    user: User,
    chat: Chat | None,
    query: str,
    *,
    folder_name: str | None = None,
) -> list[str]:
    folders = {f.id: f.name for f in await list_folders(session, user.id)}
    chosen: list[Memory] = []
    seen: set[uuid.UUID] = set()

    def take(rows: list[Memory]) -> None:
        for row in rows:
            if row.id in seen or len(chosen) >= BUDGET:
                continue
            seen.add(row.id)
            chosen.append(row)

    take(await profile_facts(session, user.id))

    folder_id = chat.folder_id if chat is not None else None
    if folder_name:
        named = match_folder(await list_folders(session, user.id), folder_name)
        if named is not None:
            folder_id = named.id
    if folder_id is not None:
        take(await folder_recent(session, user.id, folder_id))

    query_vec: list[float] | None = None
    if query.strip():
        try:
            [query_vec] = await get_sarvam().embed([query], kind="query")
        except SarvamError as e:
            log.warning("Memory query embed failed: %s", e)

    if query_vec is not None:
        take(await vector_search(session, user.id, query_vec, exclude_ids=seen))

    lines = [format_memory(m, folders.get(m.folder_id) if m.folder_id else None) for m in chosen]

    if query_vec is not None and len(lines) < BUDGET:
        for email in await email_search(session, user.id, query_vec, limit=BUDGET - len(lines)):
            summary = (email.summary or email.subject or "").strip()
            if summary:
                lines.append(f"[email] {summary}")
            if len(lines) >= BUDGET:
                break
    return lines[:BUDGET]


async def search_memories(
    session: AsyncSession, user: User, query: str, folder_name: str | None = None
) -> list[str]:
    return await retrieve(session, user, None, query, folder_name=folder_name)
