"""Morning briefing: today's calendar, important unread mail, pending work (F032).

Posted in the Briefings chat. Email and calendar text is wrapped untrusted.
Live checks should pass a scoped Gmail query so personal mail is not summarised.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from googleapiclient.discovery import build
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.untrusted import wrap_untrusted
from app.auth.google import GoogleReconnectRequired, get_google_credentials
from app.chat.service import add_message
from app.db import SessionLocal
from app.language import LANGUAGE_NAMES
from app.memory.folders import seed_default_folders
from app.memory.secrets import scrub_secrets
from app.models import Approval, Chat, Message, OAuthToken, Suggestion, Task, User
from app.sarvam import SarvamError, get_sarvam
from app.tools.email_text import headers
from app.tools.google_api import execute
from app.worker.base import ACTIVE

log = logging.getLogger(__name__)

PROMPTS = Path(__file__).resolve().parent.parent / "prompts"
BRIEFING_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"briefing": {"type": "string"}},
    "required": ["briefing"],
    "additionalProperties": False,
}
UNREAD_LIMIT = 12
EVENT_LIMIT = 12


async def briefings_chat(session: AsyncSession, user_id: uuid.UUID) -> Chat:
    chat = await session.scalar(select(Chat).where(Chat.user_id == user_id, Chat.kind == "briefings"))
    if chat is None:
        await seed_default_folders(session, user_id)
        await session.commit()
        chat = await session.scalar(select(Chat).where(Chat.user_id == user_id, Chat.kind == "briefings"))
    assert chat is not None
    return chat


def _today_bounds(user: User) -> tuple[datetime, datetime]:
    tz = ZoneInfo(user.timezone)
    start = datetime.now(tz).replace(hour=0, minute=0, second=0, microsecond=0)
    return start, start + timedelta(days=1)


async def fetch_today_events(session: AsyncSession, user: User) -> list[str]:
    creds = await get_google_credentials(session, user)
    svc = build("calendar", "v3", credentials=creds, cache_discovery=False)
    tz = ZoneInfo(user.timezone)
    start, end = _today_bounds(user)
    listing = await execute(
        svc.events().list(
            calendarId="primary",
            timeMin=start.isoformat(),
            timeMax=end.isoformat(),
            singleEvents=True,
            orderBy="startTime",
            maxResults=EVENT_LIMIT,
            timeZone=str(tz),
        )
    )
    lines: list[str] = []
    for event in listing.get("items", []):
        start_part = event.get("start") or {}
        when = start_part.get("dateTime") or start_part.get("date") or ""
        title = event.get("summary") or "(no title)"
        location = event.get("location") or ""
        details = f"Title: {title}\nWhen: {when}"
        if location:
            details += f"\nLocation: {location}"
        lines.append(wrap_untrusted("calendar", details))
    return lines


async def fetch_unread_emails(session: AsyncSession, user: User, *, query: str | None = None) -> list[str]:
    creds = await get_google_credentials(session, user)
    svc = build("gmail", "v1", credentials=creds, cache_discovery=False)
    q = query or "is:unread"
    listing = await execute(svc.users().messages().list(userId="me", q=q, maxResults=UNREAD_LIMIT))
    ids = [m["id"] for m in listing.get("messages", [])]
    lines: list[str] = []
    for mid in ids:
        msg = await execute(
            svc.users()
            .messages()
            .get(userId="me", id=mid, format="metadata", metadataHeaders=["From", "Subject", "Date"])
        )
        h = headers(msg.get("payload", {}))
        body = (
            f"From: {h.get('from', '')}\nSubject: {h.get('subject', '')}\nSnippet: {msg.get('snippet') or ''}"
        )
        lines.append(wrap_untrusted("email", scrub_secrets(body)))
    return lines


async def pending_lines(session: AsyncSession, user: User) -> list[str]:
    lines: list[str] = []
    tasks = (
        await session.scalars(
            select(Task).where(Task.user_id == user.id, Task.status.in_(ACTIVE)).order_by(Task.created_at)
        )
    ).all()
    for task in tasks:
        lines.append(f"Task {task.status}: {task.goal}")
    approvals = (
        await session.scalars(
            select(Approval).where(Approval.user_id == user.id, Approval.status == "pending")
        )
    ).all()
    for approval in approvals:
        lines.append(f"Approval waiting: {approval.summary_localized or approval.tool}")
    suggestions = (
        await session.scalars(
            select(Suggestion).where(Suggestion.user_id == user.id, Suggestion.status == "pending")
        )
    ).all()
    for suggestion in suggestions:
        lines.append(f"Suggestion: {suggestion.summary_localized}")
    return lines


def _fallback(user: User, events: list[str], emails: list[str], pending: list[str]) -> str:
    name = (user.name or "").split(" ")[0]
    hello = {
        "en-IN": f"Good morning{(' ' + name) if name else ''}.",
        "hi-IN": f"सुप्रभात{(' ' + name) if name else ''}।",
        "te-IN": f"శుభోదయం{(' ' + name) if name else ''}.",
        "ta-IN": f"காலை வணக்கம்{(' ' + name) if name else ''}.",
    }
    lang = user.default_language if user.default_language in hello else "en-IN"
    bits = [hello[lang]]
    if events:
        bits.append(f"{len(events)} event(s) today.")
    if emails:
        bits.append(f"{len(emails)} unread email(s).")
    if pending:
        bits.append(f"{len(pending)} pending item(s).")
    return " ".join(bits)


async def write_briefing(user: User, events: list[str], emails: list[str], pending: list[str]) -> str:
    language = LANGUAGE_NAMES.get(user.default_language, "English")
    payload = (
        f"User name: {user.name or ''}\n"
        f"Reply language: {language} ({user.default_language})\n"
        f"Timezone: {user.timezone}\n\n"
        "Today's events:\n" + ("\n".join(events) or "(none)") + "\n\n"
        "Important unread emails:\n" + ("\n".join(emails) or "(none)") + "\n\n"
        "Pending items:\n" + ("\n".join(pending) or "(none)")
    )
    prompt = (PROMPTS / "briefing.md").read_text()
    try:
        data = await get_sarvam().chat_json(
            [
                {"role": "system", "content": prompt},
                {"role": "user", "content": payload},
            ],
            schema_name="morning_briefing",
            schema=BRIEFING_SCHEMA,
            reasoning=False,
            max_tokens=700,
        )
        text = str(data.get("briefing") or "").strip()
        if text:
            return text
    except (SarvamError, KeyError, TypeError, ValueError) as e:
        log.warning("Briefing generation failed: %s", e)
    return _fallback(user, events, emails, pending)


async def already_briefed_today(session: AsyncSession, user: User, chat: Chat) -> bool:
    tz = ZoneInfo(user.timezone)
    start, _end = _today_bounds(user)
    rows = (
        await session.scalars(
            select(Message)
            .where(Message.chat_id == chat.id, Message.role == "assistant")
            .order_by(Message.created_at.desc())
            .limit(8)
        )
    ).all()
    for row in rows:
        if (row.meta or {}).get("type") != "briefing":
            continue
        created = row.created_at
        if created.tzinfo is None:
            created = created.replace(tzinfo=ZoneInfo("UTC"))
        if created.astimezone(tz) >= start:
            return True
    return False


async def generate_briefing(
    session: AsyncSession,
    user: User,
    *,
    email_query: str | None = None,
    force: bool = False,
) -> Message:
    chat = await briefings_chat(session, user.id)
    if not force and await already_briefed_today(session, user, chat):
        existing = await session.scalar(
            select(Message)
            .where(Message.chat_id == chat.id, Message.role == "assistant")
            .order_by(Message.created_at.desc())
            .limit(1)
        )
        if existing is not None:
            return existing

    events: list[str] = []
    emails: list[str] = []
    try:
        events = await fetch_today_events(session, user)
    except GoogleReconnectRequired:
        raise
    except Exception:
        log.exception("Briefing calendar fetch failed for %s", user.id)
    try:
        emails = await fetch_unread_emails(session, user, query=email_query)
    except GoogleReconnectRequired:
        raise
    except Exception:
        log.exception("Briefing inbox fetch failed for %s", user.id)
    pending = await pending_lines(session, user)
    text = await write_briefing(user, events, emails, pending)
    return await add_message(
        session,
        chat,
        "assistant",
        text,
        language=user.default_language,
        meta={"type": "briefing"},
    )


async def run_due_briefings() -> None:
    """Post a briefing for each user whose local hour is BRIEFING_HOUR and who has none today."""
    from app.config import get_settings

    hour = get_settings().briefing_hour
    async with SessionLocal() as session:
        users = (
            await session.scalars(
                select(User)
                .join(OAuthToken, OAuthToken.user_id == User.id)
                .where(OAuthToken.provider == "google", OAuthToken.status == "active")
            )
        ).all()
        ids = [u.id for u in users]
    for user_id in ids:
        async with SessionLocal() as session:
            user = await session.get(User, user_id)
            if user is None:
                continue
            local_hour = datetime.now(ZoneInfo(user.timezone)).hour
            if local_hour != hour:
                continue
            try:
                await generate_briefing(session, user, force=False)
            except Exception:
                log.exception("Scheduled briefing failed for user %s", user_id)
