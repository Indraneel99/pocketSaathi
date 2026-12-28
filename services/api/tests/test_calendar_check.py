"""Calendar reminders, overlap suggestions, and conflict warnings on approval cards."""

import dataclasses
import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select

from app.agent import policy_gate
from app.memory.folders import seed_default_folders
from app.models import Chat, Message, Suggestion, User
from app.proactive import calendar_check
from app.tools import REGISTRY
from app.tools.base import ToolContext
from app.tools.calendar import conflict_warning
from tests.helpers import Recorder

TZ = ZoneInfo("Asia/Kolkata")


def _event(event_id: str, title: str, start: datetime, minutes: int = 60) -> dict:
    end = start + timedelta(minutes=minutes)
    return {
        "id": event_id,
        "summary": title,
        "start": {"dateTime": start.isoformat()},
        "end": {"dateTime": end.isoformat()},
    }


@pytest.fixture
async def cal_user(db):
    user = User(
        google_sub=f"test-{uuid.uuid4()}",
        email=f"{uuid.uuid4().hex[:10]}@example.com",
        name="Asha",
        default_language="en-IN",
        timezone="Asia/Kolkata",
        voice_replies=False,
    )
    db.add(user)
    await db.flush()
    await seed_default_folders(db, user.id)
    await db.commit()
    return user


def test_upcoming_reminders_only_include_the_next_half_hour():
    now = datetime(2026, 12, 28, 15, 0, tzinfo=TZ)
    events = [
        _event("soon", "pocketSaathi test: soon", now + timedelta(minutes=10)),
        _event("later", "pocketSaathi test: later", now + timedelta(minutes=45)),
        _event("past", "pocketSaathi test: past", now - timedelta(minutes=5)),
        {
            "id": "allday",
            "summary": "Holiday",
            "start": {"date": "2026-12-28"},
            "end": {"date": "2026-12-29"},
        },
    ]
    due = calendar_check.upcoming_reminders(events, now, TZ)
    assert [e["id"] for e in due] == ["soon"]


def test_overlapping_pairs_detects_busy_timed_events():
    start = datetime(2026, 12, 28, 15, 0, tzinfo=TZ)
    events = [
        _event("a", "pocketSaathi test: A", start, 60),
        _event("b", "pocketSaathi test: B", start + timedelta(minutes=30), 60),
        _event("c", "pocketSaathi test: C", start + timedelta(hours=3), 30),
    ]
    pairs = calendar_check.overlapping_pairs(events, TZ)
    assert [(left["id"], right["id"]) for left, right in pairs] == [("a", "b")]


def test_conflict_warning_lists_titles():
    warning = conflict_warning({"conflicts": [{"title": "pocketSaathi test: standup"}]}, "en-IN")
    assert warning == "This overlaps with: pocketSaathi test: standup."
    assert conflict_warning({"conflicts": []}, "en-IN") is None


async def test_check_user_posts_one_reminder_and_one_overlap_suggestion(db, cal_user):
    now = datetime.now(TZ)
    events = [
        _event("soon", "pocketSaathi test: soon", now + timedelta(minutes=12), 30),
        _event("overlap", "pocketSaathi test: overlap", now + timedelta(minutes=20), 30),
    ]
    reminders, suggestions = await calendar_check.check_user(db, cal_user, events)
    assert len(reminders) == 2
    assert all((m.meta or {}).get("type") == "calendar_reminder" for m in reminders)
    chat = await db.scalar(select(Chat).where(Chat.user_id == cal_user.id, Chat.kind == "briefings"))
    assert chat is not None
    stored = (
        await db.scalars(select(Message).where(Message.chat_id == chat.id, Message.role == "assistant"))
    ).all()
    reminder_rows = [m for m in stored if (m.meta or {}).get("type") == "calendar_reminder"]
    assert len(reminder_rows) == 2

    assert len(suggestions) == 1
    assert suggestions[0].action["kind"] == "calendar_conflict"
    assert set(suggestions[0].action["event_ids"]) == {"soon", "overlap"}
    assert "pocketSaathi test: soon" in suggestions[0].summary_localized

    again_reminders, again_suggestions = await calendar_check.check_user(db, cal_user, events)
    assert again_reminders == []
    assert again_suggestions == []
    pending = (
        await db.scalars(
            select(Suggestion).where(Suggestion.user_id == cal_user.id, Suggestion.status == "pending")
        )
    ).all()
    assert len(pending) == 1


async def test_conflict_warning_is_appended_to_calendar_approval(db, user_chat):
    user, chat = user_chat
    original = REGISTRY["calendar_create_event"]

    async def preview(_ctx, args):
        return {
            "kind": "event",
            "title": args["title"],
            "conflicts": [
                {
                    "id": "e1",
                    "title": "pocketSaathi test: standup",
                    "start": "2026-12-28T15:00:00+05:30",
                }
            ],
        }

    REGISTRY["calendar_create_event"] = dataclasses.replace(original, handler=Recorder(), preview=preview)
    try:
        result = await policy_gate.execute(
            ToolContext(db, user, chat_id=chat.id),
            "calendar_create_event",
            {"title": "pocketSaathi test: overlap create", "start": "2026-12-28T15:15:00"},
        )
        assert result.status == "pending_approval"
        summary = result.approval.summary_localized or ""
        assert "This overlaps with: pocketSaathi test: standup." in summary
        assert result.approval.preview["conflicts"][0]["title"] == "pocketSaathi test: standup"
    finally:
        REGISTRY["calendar_create_event"] = original
