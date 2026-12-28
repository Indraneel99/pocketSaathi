"""Seed a signed-in account with labelled demo mail, calendar events and memories.

    uv run python scripts/seed_demo.py            # replace any previous demo seed
    uv run python scripts/seed_demo.py --cleanup  # trash demo mail, events, memories

Every subject and event title starts with "pocketSaathi demo:" so a personal inbox
can be searched and cleaned without touching other mail. Messages are inserted
into the signed-in mailbox (nothing is sent to anyone else). From addresses use
example.com so the watcher does not skip them as SENT; Reply-To is the user's
own email so a demo reply stays in that inbox.

Live checks and the demo script must keep Gmail queries scoped to this prefix
when the signed-in account is a personal inbox. See docs/DEMO_SCRIPT.md.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import sys
from datetime import datetime, timedelta
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from pathlib import Path
from zoneinfo import ZoneInfo

from googleapiclient.discovery import build
from sqlalchemy import select

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.auth.google import get_google_credentials  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.memory.extractor import save_fact  # noqa: E402
from app.models import EmailIndex, Memory, Suggestion, User  # noqa: E402
from app.proactive.gmail_watcher import current_history_id, poll_user  # noqa: E402
from app.tools.google_api import execute  # noqa: E402

PREFIX = "pocketSaathi demo:"
SOURCE_REF = "seed_demo"
DEMO_MEMORY_MARKERS = (
    "pocketSaathi demo",
    "9876543210",
    "Banjara Hills",
    "pizza",
    "confirmation before submitting",
    "DEMO42",
    "12658",
    "6E 204",
    "Razorpay",
    "Priya",
    "TSSPDCL",
    "electricity bill",
    "hackathon demo",
    "FastAPI",
    "IRCTC",
    "resume summary",
    "B.Tech in Computer Science",
    "Chennai to Bengaluru",
    "coach B2",
    "15 minutes late",
    "Hyderabad to Delhi",
)


def _next_weekday(now: datetime, weekday: int) -> datetime:
    """Next occurrence of weekday (Mon=0). If today is that day, use next week."""
    days = (weekday - now.weekday()) % 7
    if days == 0:
        days = 7
    return (now + timedelta(days=days)).replace(hour=0, minute=0, second=0, microsecond=0)


def demo_emails(user_email: str, now: datetime) -> list[tuple[str, str, str]]:
    interview = (now + timedelta(days=2)).strftime("%-d %B")
    friday = _next_weekday(now, 4).strftime("%-d %B")
    return [
        (
            "Priya Sharma <priya.demo@example.com>",
            f"{PREFIX} demo review meeting",
            "Hi,\n\nCan we meet tomorrow at 4 pm to review the hackathon demo? "
            "Half an hour should be enough. Let me know if that works.\n\nThanks,\nPriya",
        ),
        (
            "Razorpay Recruiting <jobs.demo@example.com>",
            f"{PREFIX} interview invite",
            f"Hi,\n\nWe would like to invite you to an interview for the backend engineer role "
            f"on {interview} at 11:00 IST. Please reply to confirm.\n\nThanks,\nRazorpay Talent",
        ),
        (
            "IRCTC <travel.demo@example.com>",
            f"{PREFIX} train booking Chennai to Bengaluru",
            f"Your train 12658 is confirmed for {friday} morning. From: Chennai Central. "
            "To: Bengaluru. Class: AC 3-tier. Coach B2, seat 34. Departure 06:10.\n\nIRCTC",
        ),
        (
            "IndiGo <flights.demo@example.com>",
            f"{PREFIX} flight confirmation Hyderabad to Delhi",
            f"Booking confirmed. Flight 6E 204 on {friday}. Hyderabad (HYD) 19:40 to "
            "Delhi (DEL) 22:05. PNR DEMO42. Seat 12A.\n\nIndiGo",
        ),
        (
            "Accounts Team <billing.demo@example.com>",
            f"{PREFIX} electricity bill overdue",
            "Your TSSPDCL bill for December is overdue. Amount due: Rs 2,350. "
            "Due date was last Friday. Please pay to avoid disconnection.\n\nAccounts",
        ),
    ]


def demo_memories() -> list[tuple[str, str, str]]:
    return [
        ("Profile", "profile", "The user's name is Indraneel Kumar."),
        (
            "Profile",
            "profile",
            "The user lives at 12-3-45 Banjara Hills, Hyderabad, Telangana 500034.",
        ),
        ("Profile", "profile", "The user's phone number is 9876543210."),
        ("Profile", "profile", "The user's email for job applications is the signed-in Gmail address."),
        (
            "Jobs",
            "profile",
            "The user is applying for backend engineer roles. Resume summary: 3 years of "
            "Python and FastAPI, built internal tools, B.Tech Computer Science.",
        ),
        ("Travel", "preference", "The user prefers AC 3-tier on trains."),
        ("Travel", "preference", "The user prefers a window seat on flights."),
    ]


async def _user(email: str | None) -> User:
    async with SessionLocal() as session:
        q = select(User).order_by(User.created_at)
        user = await session.scalar(q.where(User.email == email) if email else q.limit(1))
        if user is None:
            raise SystemExit("No signed-in user. Sign in through the web app first.")
        session.expunge(user)
        return user


async def _google(user: User):
    async with SessionLocal() as session:
        db_user = await session.get(User, user.id)
        assert db_user is not None
        creds = await get_google_credentials(session, db_user)
    gmail = build("gmail", "v1", credentials=creds, cache_discovery=False)
    calendar = build("calendar", "v3", credentials=creds, cache_discovery=False)
    return gmail, calendar


def _insert_email(gmail, user_email: str, sender: str, subject: str, body: str) -> str:
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = user_email
    msg["Reply-To"] = user_email
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain="pocketsaathi.demo")
    msg.set_content(body)
    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
    inserted = (
        gmail.users()
        .messages()
        .insert(userId="me", body={"raw": raw, "labelIds": ["INBOX", "UNREAD"]})
        .execute()
    )
    return inserted["id"]


async def _insert_event(calendar, title: str, start: datetime, end: datetime, tz: str) -> str:
    event = await execute(
        calendar.events().insert(
            calendarId="primary",
            body={
                "summary": title,
                "start": {"dateTime": start.isoformat(), "timeZone": tz},
                "end": {"dateTime": end.isoformat(), "timeZone": tz},
            },
            sendUpdates="none",
        )
    )
    return event["id"]


async def _list_demo_events(calendar) -> list[dict]:
    found = await execute(
        calendar.events().list(
            calendarId="primary",
            q=PREFIX,
            maxResults=50,
            singleEvents=True,
        )
    )
    return [e for e in found.get("items", []) if str(e.get("summary") or "").startswith(PREFIX)]


async def cleanup(user: User) -> None:
    gmail, calendar = await _google(user)
    drafts = gmail.users().drafts()
    found_drafts = drafts.list(userId="me", q=f'subject:"{PREFIX}"', maxResults=50).execute()
    for draft in found_drafts.get("drafts", []):
        drafts.delete(userId="me", id=draft["id"]).execute()
    msgs = gmail.users().messages()
    found = msgs.list(userId="me", q=f'subject:"{PREFIX}"', maxResults=50).execute()
    for item in found.get("messages", []):
        msgs.trash(userId="me", id=item["id"]).execute()
    events = await _list_demo_events(calendar)
    for event in events:
        await execute(calendar.events().delete(calendarId="primary", eventId=event["id"], sendUpdates="none"))

    async with SessionLocal() as session:
        memories = (await session.scalars(select(Memory).where(Memory.user_id == user.id))).all()
        dropped_memories = []
        for memory in memories:
            text = memory.content or ""
            if memory.source_ref == SOURCE_REF or any(marker in text for marker in DEMO_MEMORY_MARKERS):
                dropped_memories.append(memory)
                await session.delete(memory)
        memories = dropped_memories
        index_rows = (
            await session.scalars(
                select(EmailIndex).where(EmailIndex.user_id == user.id, EmailIndex.subject.startswith(PREFIX))
            )
        ).all()
        for row in index_rows:
            await session.delete(row)
        suggestions = (await session.scalars(select(Suggestion).where(Suggestion.user_id == user.id))).all()
        dropped = 0
        for suggestion in suggestions:
            subject = ""
            if isinstance(suggestion.action, dict):
                subject = str(suggestion.action.get("subject") or "")
            if subject.startswith(PREFIX) or PREFIX in (suggestion.summary_localized or ""):
                await session.delete(suggestion)
                dropped += 1
        await session.commit()

    print(
        f"cleanup: trashed {len(found.get('messages', []))} emails, "
        f"deleted {len(found_drafts.get('drafts', []))} drafts, "
        f"{len(events)} events, {len(memories)} memories, "
        f"{len(index_rows)} index rows, {dropped} suggestions"
    )


async def seed(user: User, watch: bool) -> None:
    await cleanup(user)
    tz = ZoneInfo(user.timezone)
    now = datetime.now(tz).replace(second=0, microsecond=0)
    gmail, calendar = await _google(user)

    if watch:
        async with SessionLocal() as session:
            db_user = await session.get(User, user.id)
            assert db_user is not None
            if not db_user.gmail_history_id:
                # Do not backfill a personal inbox; start the cursor at now.
                db_user.gmail_history_id = await current_history_id(gmail)
                await session.commit()
                print("stored Gmail history cursor without indexing the inbox")

    for sender, subject, body in demo_emails(user.email, now):
        message_id = _insert_email(gmail, user.email, sender, subject, body)
        print("inserted", message_id, subject)

    tomorrow = (now + timedelta(days=1)).replace(hour=16, minute=0)
    interview = (now + timedelta(days=2)).replace(hour=11, minute=0)
    friday = _next_weekday(now, 4).replace(hour=6, minute=10)
    events = [
        (f"{PREFIX} Priya demo review", tomorrow, tomorrow + timedelta(minutes=30)),
        (f"{PREFIX} Razorpay interview", interview, interview + timedelta(hours=1)),
        (f"{PREFIX} train Chennai to Bengaluru", friday, friday + timedelta(hours=5)),
    ]
    for title, start, end in events:
        event_id = await _insert_event(calendar, title, start, end, user.timezone)
        print("event", event_id, title)

    async with SessionLocal() as session:
        db_user = await session.get(User, user.id)
        assert db_user is not None
        for folder, type_, content in demo_memories():
            saved = await save_fact(
                session,
                db_user,
                content=content,
                type_=type_,
                folder_name=folder,
                source="demo",
                source_ref=SOURCE_REF,
            )
            print("memory", folder, (saved.content if saved else "skipped")[:80])

    if watch:
        await asyncio.sleep(5)
        async with SessionLocal() as session:
            db_user = await session.get(User, user.id)
            assert db_user is not None
            created = await poll_user(session, db_user)
        print(f"watcher suggestions={len(created)}")
        for suggestion in created:
            subject = ""
            if isinstance(suggestion.action, dict):
                subject = str(suggestion.action.get("subject") or "")
            if subject.startswith(PREFIX) or PREFIX in (suggestion.summary_localized or ""):
                print("  suggestion:", suggestion.summary_localized)


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--email", help="User email (default: first user)")
    parser.add_argument("--cleanup", action="store_true")
    parser.add_argument("--no-watch", action="store_true", help="Skip the Gmail watcher poll")
    args = parser.parse_args()
    user = await _user(args.email)
    if args.cleanup:
        await cleanup(user)
        return
    await seed(user, watch=not args.no_watch)


if __name__ == "__main__":
    asyncio.run(main())
