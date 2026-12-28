"""Live F033 check: overlapping labelled events warn on the approval card.

Creates two pocketSaathi test events, asks the policy gate to create a third
that overlaps, then denies the approval so nothing extra is written. Cleans up
the labelled events and any suggestion the calendar job created.

uv run python scripts/calendar_check.py
"""

from __future__ import annotations

import asyncio
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from googleapiclient.discovery import build
from sqlalchemy import select

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agent import policy_gate  # noqa: E402
from app.auth.google import get_google_credentials  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.models import Chat, Message, Suggestion, User  # noqa: E402
from app.proactive.calendar_check import check_user  # noqa: E402
from app.tools.base import ToolContext  # noqa: E402
from app.tools.calendar import find_conflicts  # noqa: E402
from app.tools.google_api import execute  # noqa: E402

PREFIX = "pocketSaathi test:"


async def _calendar(session, user):
    creds = await get_google_credentials(session, user)
    return build("calendar", "v3", credentials=creds, cache_discovery=False)


async def _insert(svc, title: str, start: datetime, end: datetime, tz: str) -> str:
    event = await execute(
        svc.events().insert(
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


async def _cleanup(svc, event_ids: list[str]) -> None:
    for event_id in event_ids:
        try:
            await execute(svc.events().delete(calendarId="primary", eventId=event_id, sendUpdates="none"))
        except Exception as e:
            print(f"cleanup {event_id}: {e}")


async def main() -> int:
    created: list[str] = []
    reminder_ids: list = []
    async with SessionLocal() as session:
        user = await session.scalar(select(User).order_by(User.created_at).limit(1))
        assert user is not None, "sign in first"
        tz = ZoneInfo(user.timezone)
        now = datetime.now(tz).replace(second=0, microsecond=0)
        start = now + timedelta(hours=2)
        end = start + timedelta(hours=1)
        reminder_start = now + timedelta(minutes=12)
        svc = await _calendar(session, user)
        try:
            created.append(await _insert(svc, f"{PREFIX} standup", start, end, user.timezone))
            created.append(
                await _insert(
                    svc,
                    f"{PREFIX} overlap",
                    start + timedelta(minutes=30),
                    end + timedelta(minutes=30),
                    user.timezone,
                )
            )
            created.append(
                await _insert(
                    svc,
                    f"{PREFIX} reminder",
                    reminder_start,
                    reminder_start + timedelta(minutes=20),
                    user.timezone,
                )
            )
            await asyncio.sleep(1)
            conflicts = await find_conflicts(svc, start + timedelta(minutes=15), end, tz)
            titles = [c["title"] for c in conflicts]
            print(f"conflicts={titles}")
            if not any(PREFIX in t for t in titles):
                print("FAIL: find_conflicts missed the labelled events")
                return 1

            chat = await session.scalar(
                select(Chat).where(Chat.user_id == user.id, Chat.kind == "user").order_by(Chat.created_at)
            )
            if chat is None:
                chat = Chat(user_id=user.id, title="F033 check", kind="user")
                session.add(chat)
                await session.commit()
                await session.refresh(chat)

            result = await policy_gate.execute(
                ToolContext(session, user, chat_id=chat.id, language=user.default_language),
                "calendar_create_event",
                {
                    "title": f"{PREFIX} create overlap",
                    "start": (start + timedelta(minutes=15)).isoformat(),
                    "end": end.isoformat(),
                },
            )
            if result.status != "pending_approval" or result.approval is None:
                print(f"FAIL: expected approval card, got {result.status}")
                return 1
            summary = result.approval.summary_localized or ""
            preview_conflicts = (result.approval.preview or {}).get("conflicts") or []
            print(f"summary={summary}")
            print(f"preview_conflicts={[c.get('title') for c in preview_conflicts]}")
            if not preview_conflicts:
                print("FAIL: approval preview has no conflicts")
                return 1
            if "overlap" not in summary.lower() and PREFIX not in summary:
                print("FAIL: approval summary did not mention the conflict")
                return 1
            await policy_gate.resolve(session, user, result.approval.id, "deny")

            reminders, _suggestions = await check_user(session, user)
            reminder_ids = [m.id for m in reminders if PREFIX in (m.content or "")]
            reminder_hit = any(f"{PREFIX} reminder" in (m.content or "") for m in reminders)
            if not reminder_hit:
                existing = (await session.scalars(select(Message).where(Message.role == "assistant"))).all()
                reminder_hit = any(
                    (m.meta or {}).get("event_id") == created[2] and PREFIX in (m.content or "")
                    for m in existing
                )
                reminder_ids = [m.id for m in existing if (m.meta or {}).get("event_id") in set(created)]
            print(f"reminder={reminder_hit}")
            if not reminder_hit:
                print("FAIL: event starting within 30 min did not create a reminder")
                return 1

            pending = (
                await session.scalars(
                    select(Suggestion).where(
                        Suggestion.user_id == user.id,
                        Suggestion.action.contains({"kind": "calendar_conflict"}),
                    )
                )
            ).all()
            pair_ids = set(created[:2])
            pair = [
                s
                for s in pending
                if isinstance(s.action, dict) and set(s.action.get("event_ids") or []) == pair_ids
            ]
            print(f"overlap_suggestions={len(pair)}")
            if not pair:
                print("FAIL: overlapping labelled events did not create a suggestion")
                return 1
            print("PASS")
            return 0
        finally:
            await _cleanup(svc, created)
            pending = (
                await session.scalars(
                    select(Suggestion).where(
                        Suggestion.user_id == user.id,
                        Suggestion.action.contains({"kind": "calendar_conflict"}),
                    )
                )
            ).all()
            created_ids = set(created)
            for suggestion in pending:
                ids = set((suggestion.action or {}).get("event_ids") or [])
                if ids & created_ids:
                    await session.delete(suggestion)
            if reminder_ids:
                rows = (await session.scalars(select(Message).where(Message.id.in_(reminder_ids)))).all()
                for row in rows:
                    await session.delete(row)
            leftover = (await session.scalars(select(Message).where(Message.role == "assistant"))).all()
            for row in leftover:
                if (row.meta or {}).get("event_id") in created_ids:
                    await session.delete(row)
            await session.commit()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
