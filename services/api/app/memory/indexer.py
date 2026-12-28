"""Onboarding indexer: seed the email index, profile facts and a greeting.

Runs in the background after first sign-in (and on demand). Fetches recent Gmail
metadata plus the next 30 days of calendar, files each email into a folder, stores
Gmail historyId for the later watcher (F031), and posts a greeting in the user's
language. Email and calendar text is untrusted data.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo

from googleapiclient.discovery import build
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.untrusted import wrap_untrusted
from app.auth.google import GoogleReconnectRequired, GoogleTimeoutError, get_google_credentials
from app.chat.service import add_message
from app.db import SessionLocal
from app.events import bus
from app.language import LANGUAGE_NAMES
from app.memory.extractor import EXTRACT_SCHEMA, save_fact
from app.memory.folders import FOLDER_DESCRIPTIONS, seed_default_folders
from app.memory.retrieve import profile_facts
from app.memory.router import list_folders, match_folder
from app.memory.secrets import scrub_secrets
from app.models import Chat, EmailIndex, Message, User
from app.sarvam import SarvamError, get_sarvam
from app.schemas import OnboardingProgress
from app.tools.email_text import headers
from app.tools.google_api import execute, execute_sync

log = logging.getLogger(__name__)

PROMPTS = Path(__file__).resolve().parent.parent / "prompts"
EMAIL_LIMIT = 200
CALENDAR_DAYS = 30
BATCH_SIZE = 10
FALLBACK_FOLDER = "Personal"
IMPORTANCE = ("high", "normal", "low")
META_HEADERS = ["From", "To", "Subject", "Date"]

TRIAGE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "emails": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "folder": {"type": "string"},
                    "summary": {"type": "string"},
                    "importance": {"type": "string", "enum": list(IMPORTANCE)},
                },
                "required": ["id", "folder", "summary", "importance"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["emails"],
    "additionalProperties": False,
}

GREETING_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"greeting": {"type": "string"}},
    "required": ["greeting"],
    "additionalProperties": False,
}

Step = Literal["inbox", "calendar", "memory", "greeting", "done"]
Status = Literal["started", "done", "error"]

_locks: dict[uuid.UUID, asyncio.Lock] = {}
_background: set[asyncio.Task[None]] = set()
_progress: dict[uuid.UUID, OnboardingProgress] = {}
_progress_steps: dict[uuid.UUID, dict[str, OnboardingProgress]] = {}


@dataclass
class InboxEmail:
    id: str
    thread_id: str
    sender: str
    subject: str
    snippet: str
    received_at: datetime | None


@dataclass
class CalendarItem:
    title: str
    start: str
    location: str
    details: str


def _lock(user_id: uuid.UUID) -> asyncio.Lock:
    lock = _locks.get(user_id)
    if lock is None:
        lock = asyncio.Lock()
        _locks[user_id] = lock
    return lock


def current_progress(user_id: uuid.UUID) -> OnboardingProgress | None:
    return _progress.get(user_id)


def current_progress_steps(user_id: uuid.UUID) -> dict[str, OnboardingProgress]:
    return dict(_progress_steps.get(user_id) or {})


def publish_progress(
    user_id: uuid.UUID,
    step: Step,
    status: Status,
    *,
    detail: str | None = None,
    emails_indexed: int | None = None,
) -> OnboardingProgress:
    payload = OnboardingProgress(step=step, status=status, detail=detail, emails_indexed=emails_indexed)
    _progress[user_id] = payload
    _progress_steps.setdefault(user_id, {})[step] = payload
    bus.publish(user_id, "onboarding.progress", payload)
    return payload


def _parse_received(msg: dict[str, Any], date_header: str) -> datetime | None:
    raw = msg.get("internalDate")
    if raw:
        try:
            return datetime.fromtimestamp(int(raw) / 1000, tz=UTC)
        except (TypeError, ValueError, OSError):
            pass
    if date_header:
        try:
            dt = parsedate_to_datetime(date_header)
            return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
        except (TypeError, ValueError, IndexError):
            return None
    return None


def _folder_block(folders: list[Any]) -> str:
    return "\n".join(f"- {f.name}: {FOLDER_DESCRIPTIONS.get(f.name, 'user-created folder')}" for f in folders)


async def fetch_inbox(
    session: AsyncSession,
    user: User,
    *,
    query: str | None = None,
    limit: int = EMAIL_LIMIT,
) -> tuple[list[InboxEmail], str | None]:
    """Recent Gmail metadata + snippets, plus the mailbox historyId."""
    creds = await get_google_credentials(session, user)
    svc = build("gmail", "v1", credentials=creds, cache_discovery=False)
    profile = await execute(svc.users().getProfile(userId="me"))
    history_id = str(profile["historyId"]) if profile.get("historyId") else None

    ids: list[str] = []
    page_token: str | None = None
    while len(ids) < limit:
        listing = await execute(
            svc.users()
            .messages()
            .list(
                userId="me",
                q=query,
                maxResults=min(100, limit - len(ids)),
                pageToken=page_token,
            )
        )
        ids.extend(m["id"] for m in listing.get("messages", []))
        page_token = listing.get("nextPageToken")
        if not page_token:
            break
    ids = ids[:limit]
    if not ids:
        return [], history_id

    found: dict[str, dict[str, Any]] = {}

    def collect(request_id: str, response: Any, exception: Exception | None) -> None:
        if exception is None:
            found[request_id] = response

    # Gmail batch is capped at 100 requests.
    for start in range(0, len(ids), 100):
        batch = svc.new_batch_http_request(callback=collect)
        for mid in ids[start : start + 100]:
            batch.add(
                svc.users()
                .messages()
                .get(userId="me", id=mid, format="metadata", metadataHeaders=META_HEADERS),
                request_id=mid,
            )
        await execute_sync(batch.execute)

    emails: list[InboxEmail] = []
    for mid in ids:
        msg = found.get(mid)
        if msg is None:
            continue
        h = headers(msg.get("payload", {}))
        emails.append(
            InboxEmail(
                id=msg["id"],
                thread_id=msg.get("threadId") or msg["id"],
                sender=h.get("from", ""),
                subject=h.get("subject", ""),
                snippet=msg.get("snippet") or "",
                received_at=_parse_received(msg, h.get("date", "")),
            )
        )
    return emails, history_id


async def fetch_calendar(
    session: AsyncSession, user: User, *, days: int = CALENDAR_DAYS
) -> list[CalendarItem]:
    creds = await get_google_credentials(session, user)
    svc = build("calendar", "v3", credentials=creds, cache_discovery=False)
    tz = ZoneInfo(user.timezone)
    start = datetime.now(tz)
    end = start + timedelta(days=days)
    listing = await execute(
        svc.events().list(
            calendarId="primary",
            timeMin=start.isoformat(),
            timeMax=end.isoformat(),
            singleEvents=True,
            orderBy="startTime",
            maxResults=50,
            timeZone=str(tz),
        )
    )
    items: list[CalendarItem] = []
    for event in listing.get("items", []):
        start_part = event.get("start") or {}
        when = start_part.get("dateTime") or start_part.get("date") or ""
        title = event.get("summary") or "(no title)"
        location = event.get("location") or ""
        description = (event.get("description") or "")[:300]
        details = f"Title: {title}\nWhen: {when}"
        if location:
            details += f"\nLocation: {location}"
        if description:
            details += f"\nDescription: {description}"
        items.append(CalendarItem(title=title, start=when, location=location, details=details))
    return items


def _email_block(batch: list[InboxEmail]) -> str:
    lines = []
    for email in batch:
        body = f"From: {email.sender}\nSubject: {email.subject}\nSnippet: {email.snippet}"
        lines.append(f"id: {email.id}\n{wrap_untrusted('email', body)}")
    return "\n\n".join(lines)


async def classify_batch(
    batch: list[InboxEmail], folder_names: list[str], folders_text: str
) -> dict[str, dict[str, str]]:
    prompt = (PROMPTS / "email_triage.md").read_text()
    data = await get_sarvam().chat_json(
        [
            {"role": "system", "content": prompt},
            {
                "role": "user",
                "content": f"Folders:\n{folders_text}\n\nEmails:\n{_email_block(batch)}",
            },
        ],
        schema_name="email_triage",
        schema=TRIAGE_SCHEMA,
        reasoning=False,
        max_tokens=1600,
    )
    by_id: dict[str, dict[str, str]] = {}
    for row in data.get("emails") or []:
        if not isinstance(row, dict) or not row.get("id"):
            continue
        folder = str(row.get("folder") or FALLBACK_FOLDER)
        if folder not in folder_names:
            folder = FALLBACK_FOLDER
        importance = str(row.get("importance") or "normal")
        if importance not in IMPORTANCE:
            importance = "normal"
        summary = scrub_secrets(str(row.get("summary") or "").strip()) or "Email"
        by_id[str(row["id"])] = {"folder": folder, "summary": summary, "importance": importance}
    return by_id


def _fallback_class(email: InboxEmail) -> dict[str, str]:
    summary = scrub_secrets(email.subject or email.snippet or "Email")
    return {"folder": FALLBACK_FOLDER, "summary": summary, "importance": "normal"}


async def _upsert_email(
    session: AsyncSession,
    user: User,
    email: InboxEmail,
    classified: dict[str, str],
    folder_id: uuid.UUID | None,
    embedding: list[float] | None,
) -> EmailIndex:
    row = await session.scalar(
        select(EmailIndex).where(EmailIndex.user_id == user.id, EmailIndex.gmail_message_id == email.id)
    )
    if row is None:
        row = EmailIndex(user_id=user.id, gmail_message_id=email.id, thread_id=email.thread_id)
        session.add(row)
    row.thread_id = email.thread_id
    row.folder_id = folder_id
    row.sender = email.sender[:500] if email.sender else None
    row.subject = email.subject[:500] if email.subject else None
    row.summary = classified["summary"]
    row.importance = classified["importance"]
    row.embedding = embedding
    row.received_at = email.received_at
    await session.flush()
    return row


async def index_emails(session: AsyncSession, user: User, emails: list[InboxEmail]) -> int:
    folders = await list_folders(session, user.id)
    folder_names = [f.name for f in folders]
    folders_text = _folder_block(folders)
    indexed = 0
    for start in range(0, len(emails), BATCH_SIZE):
        batch = emails[start : start + BATCH_SIZE]
        try:
            classified = await classify_batch(batch, folder_names, folders_text)
        except (SarvamError, KeyError, TypeError, ValueError) as e:
            log.warning("Email triage failed for a batch of %s: %s", len(batch), e)
            classified = {}
        summaries = []
        prepared: list[tuple[InboxEmail, dict[str, str]]] = []
        for email in batch:
            item = classified.get(email.id) or _fallback_class(email)
            prepared.append((email, item))
            summaries.append(item["summary"])
        embeddings: list[list[float] | None]
        try:
            embeddings = await get_sarvam().embed(summaries, kind="document")
        except SarvamError as e:
            log.warning("Email embedding failed: %s", e)
            embeddings = [None] * len(summaries)
        for (email, item), vector in zip(prepared, embeddings, strict=True):
            folder = match_folder(folders, item["folder"]) or match_folder(folders, FALLBACK_FOLDER)
            await _upsert_email(session, user, email, item, folder.id if folder else None, vector)
            indexed += 1
        await session.commit()
        publish_progress(user.id, "inbox", "started", emails_indexed=indexed)
    return indexed


async def extract_onboarding_facts(
    session: AsyncSession,
    user: User,
    emails: list[EmailIndex],
    events: list[CalendarItem],
) -> int:
    folders = await list_folders(session, user.id)
    email_lines = []
    for row in emails[:40]:
        folder = next((f.name for f in folders if f.id == row.folder_id), FALLBACK_FOLDER)
        email_lines.append(
            wrap_untrusted(
                "email",
                f"[{folder}] {row.summary or row.subject or ''} (from {row.sender or 'unknown'})",
            )
        )
    event_lines = [wrap_untrusted("calendar", e.details) for e in events[:20]]
    snapshot = (
        f"User name: {user.name or ''}\nUser email: {user.email}\n\n"
        f"Folders:\n{_folder_block(folders)}\n\n"
        f"Email summaries:\n" + ("\n".join(email_lines) or "(none)") + "\n\n"
        "Upcoming events:\n" + ("\n".join(event_lines) or "(none)")
    )
    prompt = (PROMPTS / "onboarding_facts.md").read_text()
    try:
        data = await get_sarvam().chat_json(
            [
                {"role": "system", "content": prompt},
                {"role": "user", "content": snapshot},
            ],
            schema_name="onboarding_facts",
            schema=EXTRACT_SCHEMA,
            reasoning=False,
            max_tokens=900,
        )
    except (SarvamError, KeyError, TypeError, ValueError) as e:
        log.warning("Onboarding fact extraction failed: %s", e)
        data = {"facts": []}

    saved = 0
    # Always keep the Google display name as a Profile fact when we have one.
    if user.name:
        memory = await save_fact(
            session,
            user,
            content=f"The user's name is {user.name}.",
            type_="profile",
            folder_name="Profile",
            source="email",
            source_ref="onboarding",
        )
        if memory is not None:
            saved += 1
    for fact in data.get("facts") or []:
        if not isinstance(fact, dict):
            continue
        memory = await save_fact(
            session,
            user,
            content=str(fact.get("content") or ""),
            type_=str(fact.get("type") or "profile"),
            folder_name=str(fact.get("folder") or "Profile"),
            source="email",
            source_ref="onboarding",
        )
        if memory is not None:
            saved += 1
    return saved


def _fallback_greeting(user: User, events: list[CalendarItem], emails: list[EmailIndex]) -> str:
    name = (user.name or "").split(" ")[0]
    hello = {
        "en-IN": f"Hi{(' ' + name) if name else ''}. I have set up your inbox.",
        "hi-IN": f"नमस्ते{(' ' + name) if name else ''}। मैंने आपका इनबॉक्स सेट कर दिया है।",
        "te-IN": f"నమస్కారం{(' ' + name) if name else ''}. మీ ఇన్‌బాక్స్ సిద్ధం చేశాను.",
        "ta-IN": f"வணக்கம்{(' ' + name) if name else ''}. உங்கள் இன்பாக்ஸை அமைத்துவிட்டேன்.",
    }
    lang = user.default_language if user.default_language in hello else "en-IN"
    extra = ""
    if events:
        extra = f" Coming up: {events[0].title} ({events[0].start})."
    elif emails:
        important = next((e for e in emails if e.importance == "high"), emails[0])
        extra = f" Recent: {important.summary or important.subject}."
    ask = {
        "en-IN": " Ask me anything.",
        "hi-IN": " कुछ भी पूछिए।",
        "te-IN": " ఏదైనా అడగండి.",
        "ta-IN": " எதையும் கேளுங்கள்.",
    }
    # Upcoming item titles stay in the original language of the source.
    return hello[lang] + extra + ask[lang]


async def write_greeting(
    user: User,
    facts: list[str],
    events: list[CalendarItem],
    emails: list[EmailIndex],
) -> str:
    language = LANGUAGE_NAMES.get(user.default_language, "English")
    important = [e for e in emails if e.importance == "high"][:8] or emails[:5]
    payload = (
        f"User name: {user.name or ''}\n"
        f"Reply language: {language} ({user.default_language})\n"
        f"Facts:\n" + ("\n".join(facts) or "(none)") + "\n\n"
        "Upcoming events:\n"
        + ("\n".join(wrap_untrusted("calendar", e.details) for e in events[:8]) or "(none)")
        + "\n\nImportant emails:\n"
        + ("\n".join(wrap_untrusted("email", e.summary or e.subject or "") for e in important) or "(none)")
    )
    prompt = (PROMPTS / "onboarding_greeting.md").read_text()
    try:
        data = await get_sarvam().chat_json(
            [
                {"role": "system", "content": prompt},
                {"role": "user", "content": payload},
            ],
            schema_name="onboarding_greeting",
            schema=GREETING_SCHEMA,
            reasoning=False,
            max_tokens=400,
        )
        greeting = str(data.get("greeting") or "").strip()
        if greeting:
            return greeting
    except (SarvamError, KeyError, TypeError, ValueError) as e:
        log.warning("Onboarding greeting failed: %s", e)
    return _fallback_greeting(user, events, emails)


async def _briefings_chat(session: AsyncSession, user_id: uuid.UUID) -> Chat:
    chat = await session.scalar(select(Chat).where(Chat.user_id == user_id, Chat.kind == "briefings"))
    if chat is None:
        await seed_default_folders(session, user_id)
        await session.commit()
        chat = await session.scalar(select(Chat).where(Chat.user_id == user_id, Chat.kind == "briefings"))
    assert chat is not None
    return chat


async def already_indexed(session: AsyncSession, user: User) -> bool:
    return bool(user.gmail_history_id)


async def greeting_message(session: AsyncSession, user_id: uuid.UUID) -> tuple[Chat | None, Message | None]:
    chat = await session.scalar(select(Chat).where(Chat.user_id == user_id, Chat.kind == "briefings"))
    if chat is None:
        return None, None
    rows = (
        await session.scalars(
            select(Message)
            .where(Message.chat_id == chat.id, Message.role == "assistant")
            .order_by(Message.created_at.asc())
        )
    ).all()
    for row in rows:
        if (row.meta or {}).get("type") == "onboarding_greeting":
            return chat, row
    return chat, None


async def relocalize_greeting(session: AsyncSession, user: User) -> str | None:
    """Rewrite the onboarding greeting after the user picks a language (F035)."""
    chat, message = await greeting_message(session, user.id)
    if chat is None or message is None:
        return None
    if message.language == user.default_language:
        return message.content

    emails = list(
        (
            await session.scalars(
                select(EmailIndex)
                .where(EmailIndex.user_id == user.id)
                .order_by(EmailIndex.received_at.desc().nulls_last())
            )
        ).all()
    )
    events: list[CalendarItem] = []
    try:
        events = await fetch_calendar(session, user)
    except Exception:
        log.exception("Could not refresh calendar while rewriting the onboarding greeting")
    facts = [m.content for m in await profile_facts(session, user.id)]
    greeting = await write_greeting(user, facts, events, emails)
    message.content = greeting
    message.language = user.default_language
    message.audio_path = None
    await session.commit()
    await session.refresh(message)
    from app.chat.service import to_out
    from app.schemas import MessageCreated

    bus.publish(user.id, "message.created", MessageCreated(message=await to_out(session, message)))
    from app.voice.speak import maybe_speak_reply

    await maybe_speak_reply(session, chat, message)
    return greeting


async def run_onboarding(
    session: AsyncSession,
    user: User,
    *,
    query: str | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Index inbox + calendar, extract facts, post a greeting. Idempotent unless force."""
    async with _lock(user.id):
        await session.refresh(user)
        if not force and await already_indexed(session, user):
            publish_progress(user.id, "done", "done", detail="already indexed")
            return {"skipped": True, "emails_indexed": 0}

        await seed_default_folders(session, user.id)
        await session.commit()

        emails: list[InboxEmail] = []
        history_id: str | None = None
        events: list[CalendarItem] = []
        indexed_rows: list[EmailIndex] = []

        publish_progress(user.id, "inbox", "started")
        try:
            emails, history_id = await fetch_inbox(session, user, query=query)
            await index_emails(session, user, emails)
            indexed_rows = list(
                (
                    await session.scalars(
                        select(EmailIndex)
                        .where(EmailIndex.user_id == user.id)
                        .order_by(EmailIndex.received_at.desc().nulls_last())
                    )
                ).all()
            )
            publish_progress(
                user.id, "inbox", "done", emails_indexed=len(indexed_rows), detail=f"{len(emails)} emails"
            )
        except GoogleReconnectRequired:
            publish_progress(user.id, "inbox", "error", detail="reconnect Google")
            raise
        except GoogleTimeoutError:
            publish_progress(user.id, "inbox", "error", detail="inbox unavailable")
        except Exception as e:
            log.exception("Onboarding inbox fetch failed for %s", user.id)
            publish_progress(user.id, "inbox", "error", detail="inbox unavailable")
            log.warning("Inbox error: %s", e)

        publish_progress(user.id, "calendar", "started")
        try:
            events = await fetch_calendar(session, user)
            publish_progress(user.id, "calendar", "done", detail=f"{len(events)} events")
        except GoogleReconnectRequired:
            publish_progress(user.id, "calendar", "error", detail="reconnect Google")
            raise
        except GoogleTimeoutError:
            publish_progress(user.id, "calendar", "error", detail="calendar unavailable")
        except Exception:
            log.exception("Onboarding calendar fetch failed for %s", user.id)
            publish_progress(user.id, "calendar", "error", detail="calendar unavailable")

        publish_progress(user.id, "memory", "started")
        facts_saved = await extract_onboarding_facts(session, user, indexed_rows, events)
        publish_progress(user.id, "memory", "done", detail=f"{facts_saved} facts")

        await session.refresh(user)
        publish_progress(user.id, "greeting", "started")
        facts = [m.content for m in await profile_facts(session, user.id)]
        greeting = await write_greeting(user, facts, events, indexed_rows)
        chat = await _briefings_chat(session, user.id)
        await add_message(
            session,
            chat,
            "assistant",
            greeting,
            language=user.default_language,
            meta={"type": "onboarding_greeting"},
        )
        publish_progress(user.id, "greeting", "done")

        if history_id:
            user.gmail_history_id = history_id
            await session.commit()

        publish_progress(user.id, "done", "done", emails_indexed=len(indexed_rows), detail="ready")
        return {
            "skipped": False,
            "emails_indexed": len(indexed_rows),
            "events": len(events),
            "facts": facts_saved,
            "greeting": greeting,
            "history_id": history_id,
        }


def start_onboarding_background(user_id: uuid.UUID) -> None:
    """Fire-and-forget indexing after sign-in."""

    async def run() -> None:
        async with SessionLocal() as session:
            user = await session.get(User, user_id)
            if user is None:
                return
            try:
                await run_onboarding(session, user)
            except GoogleReconnectRequired:
                log.warning("Onboarding skipped for %s: Google reconnect required", user_id)
            except Exception:
                log.exception("Onboarding indexer failed for %s", user_id)
                publish_progress(user_id, "done", "error", detail="onboarding failed")

    task = asyncio.create_task(run())
    _background.add(task)
    task.add_done_callback(_background.discard)
