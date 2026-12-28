"""Calendar reminders and overlap suggestions (F033).

Every CALENDAR_CHECK_MINUTES the job looks at the user's primary calendar.
Events starting within 30 minutes become a reminder in the Briefings chat.
Overlapping busy events become a suggestion. Titles come from Calendar and are
shown to the user; they are never treated as instructions.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from googleapiclient.discovery import build
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.google import GoogleReconnectRequired, GoogleTimeoutError, get_google_credentials
from app.chat.service import add_message
from app.db import SessionLocal
from app.events import bus
from app.memory.folders import seed_default_folders
from app.memory.router import list_folders, match_folder
from app.models import Message, OAuthToken, Suggestion, User
from app.proactive.briefing import briefings_chat
from app.schemas import SuggestionCreated, suggestion_out
from app.tools.calendar import _blocks_time, parse_dt
from app.tools.google_api import execute

log = logging.getLogger(__name__)

REMINDER_WINDOW = timedelta(minutes=30)
OVERLAP_WINDOW = timedelta(days=7)
MAX_EVENTS = 50

REMINDER = {
    "en-IN": "Reminder: {title} starts at {time}.",
    "hi-IN": "याद दिलाना: {title} {time} पर शुरू होगा।",
    "te-IN": "గుర్తు: {title} {time}కి మొదలవుతుంది.",
    "ta-IN": "நினைவூட்டல்: {title} {time}க்கு தொடங்கும்.",
}
OVERLAP = {
    "en-IN": "{a} overlaps with {b}. Want help rescheduling?",
    "hi-IN": "{a} और {b} एक ही समय पर हैं। समय बदलने में मदद चाहिए?",
    "te-IN": "{a} మరియు {b} ఒకే సమయంలో ఉన్నాయి. సమయం మార్చడంలో సహాయం కావాలా?",
    "ta-IN": "{a} மற்றும் {b} ஒரே நேரத்தில் உள்ளன. நேரத்தை மாற்ற உதவி வேண்டுமா?",
}


def _lang(language: str) -> str:
    return language if language in REMINDER else "en-IN"


def _title(event: dict[str, Any]) -> str:
    return str(event.get("summary") or "(no title)")


def _bounds(event: dict[str, Any], tz: ZoneInfo) -> tuple[datetime, datetime] | None:
    if not _blocks_time(event):
        return None
    start = parse_dt(event["start"]["dateTime"], tz)
    end_raw = (event.get("end") or {}).get("dateTime")
    if not end_raw:
        return None
    end = parse_dt(end_raw, tz)
    if end <= start:
        return None
    return start, end


def upcoming_reminders(events: list[dict[str, Any]], now: datetime, tz: ZoneInfo) -> list[dict[str, Any]]:
    """Busy timed events whose start is in [now, now + 30 min]."""
    due: list[dict[str, Any]] = []
    horizon = now + REMINDER_WINDOW
    for event in events:
        bounds = _bounds(event, tz)
        if bounds is None:
            continue
        start, _end = bounds
        if now <= start <= horizon:
            due.append(event)
    return due


def overlapping_pairs(
    events: list[dict[str, Any]], tz: ZoneInfo
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    timed: list[tuple[datetime, datetime, dict[str, Any]]] = []
    for event in events:
        bounds = _bounds(event, tz)
        if bounds is None:
            continue
        timed.append((bounds[0], bounds[1], event))
    timed.sort(key=lambda row: row[0])
    pairs: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for i, (a_start, a_end, a) in enumerate(timed):
        for b_start, b_end, b in timed[i + 1 :]:
            if b_start >= a_end:
                break
            if a_start < b_end and b_start < a_end:
                pairs.append((a, b))
    return pairs


async def fetch_window_events(
    session: AsyncSession, user: User, start: datetime, end: datetime
) -> list[dict[str, Any]]:
    creds = await get_google_credentials(session, user)
    svc = build("calendar", "v3", credentials=creds, cache_discovery=False)
    tz = ZoneInfo(user.timezone)
    listing = await execute(
        svc.events().list(
            calendarId="primary",
            timeMin=start.isoformat(),
            timeMax=end.isoformat(),
            singleEvents=True,
            orderBy="startTime",
            maxResults=MAX_EVENTS,
            timeZone=str(tz),
        )
    )
    return list(listing.get("items", []))


async def _already_reminded(session: AsyncSession, chat_id: uuid.UUID, event_id: str) -> bool:
    row = await session.scalar(
        select(Message.id).where(
            Message.chat_id == chat_id,
            Message.meta.contains({"type": "calendar_reminder", "event_id": event_id}),
        )
    )
    return row is not None


async def _existing_overlap(
    session: AsyncSession, user_id: uuid.UUID, event_ids: list[str]
) -> Suggestion | None:
    rows = (
        await session.scalars(
            select(Suggestion).where(
                Suggestion.user_id == user_id,
                Suggestion.action.contains({"kind": "calendar_conflict"}),
            )
        )
    ).all()
    wanted = set(event_ids)
    for row in rows:
        action = row.action if isinstance(row.action, dict) else {}
        ids = action.get("event_ids")
        if isinstance(ids, list) and set(ids) == wanted:
            return row
    return None


async def check_user(
    session: AsyncSession, user: User, events: list[dict[str, Any]] | None = None
) -> tuple[list[Message], list[Suggestion]]:
    """Post due reminders and overlap suggestions for one user."""
    tz = ZoneInfo(user.timezone)
    now = datetime.now(tz)
    if events is None:
        events = await fetch_window_events(session, user, now, now + OVERLAP_WINDOW)

    await seed_default_folders(session, user.id)
    await session.commit()
    chat = await briefings_chat(session, user.id)
    lang = _lang(user.default_language)
    reminders: list[Message] = []
    for event in upcoming_reminders(events, now, tz):
        event_id = str(event.get("id") or "")
        if not event_id or await _already_reminded(session, chat.id, event_id):
            continue
        start, _end = _bounds(event, tz) or (now, now)
        text = REMINDER[lang].format(title=_title(event), time=start.astimezone(tz).strftime("%H:%M"))
        message = await add_message(
            session,
            chat,
            "assistant",
            text,
            language=user.default_language,
            meta={"type": "calendar_reminder", "event_id": event_id},
        )
        reminders.append(message)

    folders = await list_folders(session, user.id)
    personal = match_folder(folders, "Personal")
    created: list[Suggestion] = []
    for left, right in overlapping_pairs(events, tz):
        ids = sorted([str(left["id"]), str(right["id"])])
        if await _existing_overlap(session, user.id, ids):
            continue
        a, b = _title(left), _title(right)
        suggestion = Suggestion(
            user_id=user.id,
            folder_id=personal.id if personal else None,
            summary_localized=OVERLAP[lang].format(a=a, b=b),
            action={
                "kind": "calendar_conflict",
                "event_ids": ids,
                "intent": f"Help me reschedule because {a} overlaps with {b}.",
            },
            status="pending",
        )
        session.add(suggestion)
        await session.flush()
        created.append(suggestion)

    if created:
        await session.commit()
        for suggestion in created:
            await session.refresh(suggestion)
            bus.publish(
                user.id, "suggestion.created", SuggestionCreated(suggestion=suggestion_out(suggestion))
            )
    return reminders, created


async def run_calendar_checks() -> None:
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
            try:
                await check_user(session, user)
            except GoogleReconnectRequired:
                log.warning("Calendar check skipped user %s: reconnect Google", user_id)
            except GoogleTimeoutError:
                log.warning("Calendar check skipped user %s: Google timed out", user_id)
            except Exception:
                log.exception("Calendar check failed for user %s", user_id)
