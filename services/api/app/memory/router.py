"""File chats into memory folders and suggest a move when the topic changes.

Routing runs at the start of a dispatcher turn (D028) so POST /messages stays
non-blocking. The first user message of a user chat is classified with
sarvam-105b (reasoning off). Later messages get a cheap topic-shift check every
N user messages; a change is suggested, never applied automatically.
"""

from __future__ import annotations

import logging
import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.chat.service import add_message
from app.events import bus
from app.memory.folders import FOLDER_DESCRIPTIONS, MAX_FOLDERS
from app.models import Chat, Folder, Message, User
from app.sarvam import SarvamError, get_sarvam
from app.schemas import ChatFiled, ChatUpdated, chat_out

log = logging.getLogger(__name__)

PROMPTS = Path(__file__).resolve().parent.parent / "prompts"
TOPIC_SHIFT_EVERY = 4
FALLBACK_FOLDER = "Personal"
TITLE_MAX = 80
NEW_FOLDER_MAX = 32

ROUTE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "folder": {"type": "string"},
        "is_new_folder": {"type": "boolean"},
        "new_folder_name": {"type": ["string", "null"]},
        "chat_title": {"type": "string"},
    },
    "required": ["folder", "is_new_folder", "new_folder_name", "chat_title"],
    "additionalProperties": False,
}

TOPIC_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "topic_changed": {"type": "boolean"},
        "suggested_folder": {"type": ["string", "null"]},
    },
    "required": ["topic_changed", "suggested_folder"],
    "additionalProperties": False,
}

MOVE_SUGGESTION = {
    "en-IN": "This chat looks like it belongs in {folder}. Move it there?",
    "hi-IN": "यह चैट {folder} में ज़्यादा सही लगती है। वहाँ ले जाएँ?",
    "te-IN": "ఈ చాట్ {folder} ఫోల్డర్‌కి సరిపోతుంది. అక్కడికి మార్చాలా?",
    "ta-IN": "இந்த அரட்டை {folder} கோப்புறைக்கு பொருந்தும். அங்கே நகர்த்தவா?",
}


@dataclass(frozen=True)
class RouteDecision:
    folder: str
    is_new_folder: bool
    new_folder_name: str | None
    chat_title: str


def folder_lines(folders: list[Folder]) -> str:
    lines = []
    for f in folders:
        desc = FOLDER_DESCRIPTIONS.get(f.name, "user-created folder")
        lines.append(f"- {f.name}: {desc}")
    return "\n".join(lines)


def clean_title(raw: str, fallback: str) -> str:
    title = re.sub(r"\s+", " ", (raw or "").strip().strip("\"'"))
    if not title:
        title = re.sub(r"\s+", " ", fallback.strip())[:TITLE_MAX] or "New chat"
    return title[:TITLE_MAX]


def clean_folder_name(raw: str | None) -> str | None:
    if not raw:
        return None
    name = re.sub(r"\s+", " ", raw.strip())[:NEW_FOLDER_MAX]
    return name or None


def match_folder(folders: list[Folder], name: str | None) -> Folder | None:
    if not name:
        return None
    needle = name.strip().lower()
    for f in folders:
        if f.name.lower() == needle:
            return f
    return None


async def list_folders(session: AsyncSession, user_id: uuid.UUID) -> list[Folder]:
    return list(
        (
            await session.scalars(select(Folder).where(Folder.user_id == user_id).order_by(Folder.created_at))
        ).all()
    )


async def user_messages(session: AsyncSession, chat_id: uuid.UUID) -> list[Message]:
    return list(
        (
            await session.scalars(
                select(Message)
                .where(Message.chat_id == chat_id, Message.role == "user")
                .order_by(Message.created_at)
            )
        ).all()
    )


async def latest_message(session: AsyncSession, chat_id: uuid.UUID) -> Message | None:
    return await session.scalar(
        select(Message).where(Message.chat_id == chat_id).order_by(Message.created_at.desc()).limit(1)
    )


def publish_filed(user_id: uuid.UUID, chat: Chat) -> None:
    out = chat_out(chat)
    bus.publish(user_id, "chat.filed", ChatFiled(chat=out))
    bus.publish(user_id, "chat.updated", ChatUpdated(chat=out))


async def classify_first_message(folders: list[Folder], text: str) -> RouteDecision:
    """Ask sarvam-105b which folder a first message belongs in."""
    prompt = (PROMPTS / "folder_router.md").read_text()
    user = f"Folders:\n{folder_lines(folders)}\n\nFirst message:\n{text}"
    data = await get_sarvam().chat_json(
        [{"role": "system", "content": prompt}, {"role": "user", "content": user}],
        schema_name="folder_route",
        schema=ROUTE_SCHEMA,
        reasoning=False,
        max_tokens=400,
    )
    return RouteDecision(
        folder=str(data.get("folder") or FALLBACK_FOLDER),
        is_new_folder=bool(data.get("is_new_folder")),
        new_folder_name=clean_folder_name(data.get("new_folder_name")),
        chat_title=str(data.get("chat_title") or ""),
    )


async def classify_topic_shift(folders: list[Folder], current: Folder, recent: list[str]) -> str | None:
    """Return a suggested folder name if the topic clearly changed, else None."""
    prompt = (PROMPTS / "folder_topic_shift.md").read_text()
    body = (
        f"Current folder: {current.name}\n"
        f"Folders:\n{folder_lines(folders)}\n\n"
        "Latest user messages:\n" + "\n".join(f"- {m}" for m in recent)
    )
    data = await get_sarvam().chat_json(
        [{"role": "system", "content": prompt}, {"role": "user", "content": body}],
        schema_name="folder_topic_shift",
        schema=TOPIC_SCHEMA,
        reasoning=False,
        max_tokens=200,
    )
    if not data.get("topic_changed"):
        return None
    suggested = match_folder(folders, data.get("suggested_folder"))
    if suggested is None or suggested.id == current.id:
        return None
    return suggested.name


async def resolve_folder(
    session: AsyncSession, user: User, folders: list[Folder], decision: RouteDecision
) -> Folder:
    if decision.is_new_folder:
        name = decision.new_folder_name or clean_folder_name(decision.folder)
        existing = match_folder(folders, name)
        if existing is not None:
            return existing
        if name and len(folders) < MAX_FOLDERS:
            folder = Folder(user_id=user.id, name=name, icon="folder", is_default=False)
            session.add(folder)
            await session.flush()
            return folder
    matched = match_folder(folders, decision.folder)
    if matched is not None:
        return matched
    fallback = match_folder(folders, FALLBACK_FOLDER)
    if fallback is not None:
        return fallback
    if folders:
        return folders[0]
    folder = Folder(user_id=user.id, name=FALLBACK_FOLDER, icon="smile", is_default=True)
    session.add(folder)
    await session.flush()
    return folder


async def file_chat(
    session: AsyncSession,
    user: User,
    chat: Chat,
    first_text: str,
    *,
    keep_folder: bool,
) -> None:
    folders = await list_folders(session, user.id)
    try:
        decision = await classify_first_message(folders, first_text)
    except (SarvamError, KeyError, TypeError, ValueError) as e:
        log.warning("Folder router failed for chat %s, using %s: %s", chat.id, FALLBACK_FOLDER, e)
        decision = RouteDecision(FALLBACK_FOLDER, False, None, first_text)

    if not keep_folder or chat.folder_id is None:
        folder = await resolve_folder(session, user, folders, decision)
        chat.folder_id = folder.id
    if not chat.title:
        chat.title = clean_title(decision.chat_title, first_text)
    await session.commit()
    await session.refresh(chat)
    publish_filed(user.id, chat)


async def already_suggested(session: AsyncSession, chat_id: uuid.UUID, folder_name: str) -> bool:
    cards = (
        await session.scalars(
            select(Message)
            .where(Message.chat_id == chat_id, Message.role == "card")
            .order_by(Message.created_at.desc())
        )
    ).all()
    for card in cards:
        meta = card.meta or {}
        if meta.get("type") == "folder_move" and meta.get("suggested_folder_name") == folder_name:
            return True
    return False


async def suggest_move(session: AsyncSession, user: User, chat: Chat, language: str | None) -> None:
    folders = await list_folders(session, user.id)
    current = next((f for f in folders if f.id == chat.folder_id), None)
    if current is None:
        return
    recent_rows = await user_messages(session, chat.id)
    recent = [m.content or "" for m in recent_rows[-TOPIC_SHIFT_EVERY:]]
    try:
        suggested_name = await classify_topic_shift(folders, current, recent)
    except (SarvamError, KeyError, TypeError, ValueError) as e:
        log.warning("Topic-shift check failed for chat %s: %s", chat.id, e)
        return
    if not suggested_name:
        return
    suggested = match_folder(folders, suggested_name)
    if suggested is None or await already_suggested(session, chat.id, suggested.name):
        return
    lang = language if language in MOVE_SUGGESTION else user.default_language
    text = MOVE_SUGGESTION.get(lang, MOVE_SUGGESTION["en-IN"]).format(folder=suggested.name)
    await add_message(
        session,
        chat,
        "card",
        text,
        language=lang,
        meta={
            "type": "folder_move",
            "suggested_folder_id": str(suggested.id),
            "suggested_folder_name": suggested.name,
            "current_folder_id": str(current.id),
        },
    )


async def prepare_chat(session: AsyncSession, user: User, chat: Chat) -> None:
    """File a new chat or suggest a move. Safe to call at the start of every turn."""
    if chat.kind != "user":
        return
    rows = await user_messages(session, chat.id)
    if not rows:
        return
    latest = await latest_message(session, chat.id)
    first = rows[0]
    if len(rows) == 1 and (chat.folder_id is None or not chat.title):
        await file_chat(session, user, chat, first.content or "", keep_folder=chat.folder_id is not None)
        return
    if (
        chat.folder_id is not None
        and len(rows) >= TOPIC_SHIFT_EVERY
        and len(rows) % TOPIC_SHIFT_EVERY == 0
        and latest is not None
        and latest.role == "user"
    ):
        await suggest_move(session, user, chat, latest.language)
