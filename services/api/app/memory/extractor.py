"""Extract durable English facts and store them without duplicates or secrets."""

from __future__ import annotations

import logging
import re
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.events import bus
from app.memory.folders import FOLDER_DESCRIPTIONS
from app.memory.router import list_folders, match_folder
from app.memory.secrets import looks_like_secret, scrub_secrets
from app.models import Chat, Memory, Message, User
from app.sarvam import SarvamError, get_sarvam
from app.schemas import MemoryUpdated

log = logging.getLogger(__name__)

PROMPTS = Path(__file__).resolve().parent.parent / "prompts"
MEMORY_TYPES = ("profile", "preference", "event", "task_outcome", "contact")
DEDUPE_THRESHOLD = 0.9
FALLBACK_FOLDER = "Personal"
TRANSCRIPT_LIMIT = 12

EXTRACT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "facts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "content": {"type": "string"},
                    "type": {"type": "string", "enum": list(MEMORY_TYPES)},
                    "folder": {"type": "string"},
                },
                "required": ["content", "type", "folder"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["facts"],
    "additionalProperties": False,
}


def normalize_fact(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


async def active_memories(session: AsyncSession, user_id: uuid.UUID, folder_id: uuid.UUID) -> list[Memory]:
    return list(
        (
            await session.scalars(
                select(Memory).where(
                    Memory.user_id == user_id,
                    Memory.folder_id == folder_id,
                    Memory.superseded_by.is_(None),
                )
            )
        ).all()
    )


async def nearest_duplicate(
    session: AsyncSession, user_id: uuid.UUID, folder_id: uuid.UUID, content: str
) -> tuple[Memory | None, float]:
    existing = await active_memories(session, user_id, folder_id)
    if not existing:
        return None, 0.0
    vectors = await get_sarvam().embed([content, *[m.content for m in existing]], kind="similarity")
    query, rest = vectors[0], vectors[1:]
    best: Memory | None = None
    best_score = 0.0
    for memory, vector in zip(existing, rest, strict=True):
        score = cosine(query, vector)
        if score > best_score:
            best, best_score = memory, score
    return best, best_score


def publish_memory(user_id: uuid.UUID, memory: Memory, action: str) -> None:
    bus.publish(
        user_id,
        "memory.updated",
        MemoryUpdated(
            id=str(memory.id),
            folder_id=str(memory.folder_id) if memory.folder_id else None,
            content=memory.content,
            action=action,
        ),
    )


async def update_fact(session: AsyncSession, user: User, memory: Memory, content: str) -> Memory | None:
    """Replace an active fact's text, re-embed it, and keep secrets out."""
    if memory.user_id != user.id or memory.superseded_by is not None:
        return None
    cleaned = scrub_secrets(content)
    if not cleaned or looks_like_secret(content) or looks_like_secret(cleaned):
        return None
    memory.content = cleaned
    try:
        [memory.embedding] = await get_sarvam().embed([cleaned], kind="document")
    except SarvamError as e:
        log.warning("Could not re-embed edited memory %s: %s", memory.id, e)
        memory.embedding = None
    await session.commit()
    await session.refresh(memory)
    publish_memory(user.id, memory, "edited")
    return memory


async def forget_fact(session: AsyncSession, user: User, memory: Memory) -> bool:
    """Hard-delete an active fact and any older facts it superseded."""
    if memory.user_id != user.id or memory.superseded_by is not None:
        return False
    to_delete = {memory.id}
    changed = True
    while changed:
        changed = False
        older = (
            await session.scalars(
                select(Memory.id).where(
                    Memory.user_id == user.id,
                    Memory.superseded_by.in_(to_delete),
                )
            )
        ).all()
        for older_id in older:
            if older_id not in to_delete:
                to_delete.add(older_id)
                changed = True
    folder_id = memory.folder_id
    content = memory.content
    memory_id = memory.id
    # Null the self-FK first so Postgres can delete the chain in one statement.
    for row in (await session.scalars(select(Memory).where(Memory.id.in_(to_delete)))).all():
        row.superseded_by = None
    await session.flush()
    await session.execute(delete(Memory).where(Memory.id.in_(to_delete), Memory.user_id == user.id))
    await session.commit()
    bus.publish(
        user.id,
        "memory.updated",
        MemoryUpdated(
            id=str(memory_id),
            folder_id=str(folder_id) if folder_id else None,
            content=content,
            action="forgotten",
        ),
    )
    return True


async def save_fact(
    session: AsyncSession,
    user: User,
    *,
    content: str,
    type_: str,
    folder_name: str,
    source: str,
    source_ref: str | None = None,
) -> Memory | None:
    """Scrub, dedupe and store one fact. Returns the active memory, or None if skipped."""
    cleaned = scrub_secrets(content)
    if not cleaned or looks_like_secret(content) or looks_like_secret(cleaned):
        return None
    kind = type_ if type_ in MEMORY_TYPES else "profile"
    folders = await list_folders(session, user.id)
    folder = match_folder(folders, folder_name) or match_folder(folders, FALLBACK_FOLDER)
    if folder is None:
        return None

    try:
        duplicate, score = await nearest_duplicate(session, user.id, folder.id, cleaned)
    except SarvamError as e:
        log.warning("Memory embed failed, storing without dedupe: %s", e)
        duplicate, score = None, 0.0

    if duplicate is not None and score >= DEDUPE_THRESHOLD:
        if normalize_fact(duplicate.content) == normalize_fact(cleaned):
            return duplicate
        # Same topic, new value: keep the new fact and mark the old one superseded.
        memory = await _insert(session, user, folder.id, cleaned, kind, source, source_ref)
        duplicate.superseded_by = memory.id
        await session.commit()
        await session.refresh(memory)
        publish_memory(user.id, memory, "superseded")
        return memory

    memory = await _insert(session, user, folder.id, cleaned, kind, source, source_ref)
    await session.commit()
    await session.refresh(memory)
    publish_memory(user.id, memory, "saved")
    return memory


async def _insert(
    session: AsyncSession,
    user: User,
    folder_id: uuid.UUID,
    content: str,
    type_: str,
    source: str,
    source_ref: str | None,
) -> Memory:
    embedding = None
    try:
        [embedding] = await get_sarvam().embed([content], kind="document")
    except SarvamError as e:
        log.warning("Could not embed memory for storage: %s", e)
    memory = Memory(
        user_id=user.id,
        folder_id=folder_id,
        content=content,
        type=type_,
        source=source,
        source_ref=source_ref,
        embedding=embedding,
    )
    session.add(memory)
    await session.flush()
    return memory


async def extract_facts(transcript: str, folder_names: list[str]) -> list[dict[str, str]]:
    prompt = (PROMPTS / "memory_extractor.md").read_text()
    folders = "\n".join(
        f"- {name}: {FOLDER_DESCRIPTIONS.get(name, 'user-created folder')}" for name in folder_names
    )
    data = await get_sarvam().chat_json(
        [
            {"role": "system", "content": prompt},
            {"role": "user", "content": f"Folders:\n{folders}\n\nTranscript:\n{transcript}"},
        ],
        schema_name="memory_extract",
        schema=EXTRACT_SCHEMA,
        reasoning=False,
        max_tokens=800,
    )
    facts = data.get("facts") or []
    return [f for f in facts if isinstance(f, dict) and f.get("content")]


async def _transcript(session: AsyncSession, chat_id: uuid.UUID) -> str:
    rows = (
        await session.scalars(
            select(Message)
            .where(Message.chat_id == chat_id, Message.role.in_(("user", "assistant", "event")))
            .order_by(Message.created_at.desc())
            .limit(TRANSCRIPT_LIMIT)
        )
    ).all()
    lines = []
    for row in reversed(rows):
        text = (row.content or "").strip()
        if text:
            lines.append(f"{row.role}: {text}")
    return "\n".join(lines)


async def extract_after_turn(session: AsyncSession, user: User, chat: Chat) -> list[Memory]:
    if chat.kind != "user":
        return []
    transcript = await _transcript(session, chat.id)
    if not transcript:
        return []
    folders = await list_folders(session, user.id)
    try:
        facts = await extract_facts(transcript, [f.name for f in folders])
    except (SarvamError, KeyError, TypeError, ValueError) as e:
        log.warning("Memory extraction failed for chat %s: %s", chat.id, e)
        return []
    saved: list[Memory] = []
    default_folder = "Profile"
    if chat.folder_id:
        current = next((f for f in folders if f.id == chat.folder_id), None)
        if current is not None:
            default_folder = current.name
    for fact in facts:
        memory = await save_fact(
            session,
            user,
            content=str(fact.get("content") or ""),
            type_=str(fact.get("type") or "profile"),
            folder_name=str(fact.get("folder") or default_folder),
            source="chat",
            source_ref=str(chat.id),
        )
        if memory is not None:
            saved.append(memory)
    return saved
