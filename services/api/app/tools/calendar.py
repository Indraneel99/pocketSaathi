from datetime import datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from app.agent.untrusted import wrap_untrusted
from app.tools.base import Risk, Tool, ToolContext, ToolError, obj, register
from app.tools.google_api import calendar, execute

MAX_EVENTS = 50
MAX_SLOTS = 10
DESCRIPTION_CHARS = 500
CONFLICT_WARNING = {
    "en-IN": "This overlaps with: {titles}.",
    "hi-IN": "यह इनसे टकराता है: {titles}.",
    "te-IN": "ఇది వీటితో ఢీకొంటుంది: {titles}.",
    "ta-IN": "இது இவற்றுடன் மோதுகிறது: {titles}.",
}


def conflict_warning(preview: dict[str, Any] | None, language: str) -> str | None:
    """Deterministic warning so an approval card always names overlapping events."""
    if not preview:
        return None
    conflicts = preview.get("conflicts")
    if not isinstance(conflicts, list) or not conflicts:
        return None
    titles = [str(item.get("title") or "(no title)") for item in conflicts if isinstance(item, dict)]
    if not titles:
        return None
    lang = language if language in CONFLICT_WARNING else "en-IN"
    return CONFLICT_WARNING[lang].format(titles=", ".join(titles))


def _tz(ctx: ToolContext) -> ZoneInfo:
    return ZoneInfo(ctx.user.timezone)


def parse_dt(value: str, tz: ZoneInfo) -> datetime:
    """ISO 8601 date or datetime; a value without an offset is in the user's timezone."""
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except (ValueError, AttributeError) as e:
        raise ToolError(f"Invalid date/time {value!r}. Use ISO 8601, e.g. 2026-12-28T15:00.") from e
    return dt.replace(tzinfo=tz) if dt.tzinfo is None else dt


def _when(e: dict[str, Any], key: str, tz: ZoneInfo) -> tuple[str, bool]:
    part = e.get(key, {})
    if "dateTime" in part:
        return parse_dt(part["dateTime"], tz).astimezone(tz).isoformat(), False
    return part.get("date", ""), True


def event_out(e: dict[str, Any], tz: ZoneInfo) -> dict[str, Any]:
    start, all_day = _when(e, "start", tz)
    end, _ = _when(e, "end", tz)
    details = f"Title: {e.get('summary', '(no title)')}"
    if e.get("location"):
        details += f"\nLocation: {e['location']}"
    if e.get("description"):
        details += f"\nDescription: {e['description'][:DESCRIPTION_CHARS]}"
    return {
        "id": e["id"],
        "start": start,
        "end": end,
        "all_day": all_day,
        "attendees": [a["email"] for a in e.get("attendees", [])[:10] if a.get("email")],
        "details": wrap_untrusted("calendar", details),
    }


def _blocks_time(e: dict[str, Any]) -> bool:
    return "dateTime" in e.get("start", {}) and e.get("transparency") != "transparent"


async def _events(svc: Any, start: datetime, end: datetime, tz: ZoneInfo, q: str | None = None) -> list[dict]:
    req = svc.events().list(
        calendarId="primary",
        timeMin=start.isoformat(),
        timeMax=end.isoformat(),
        singleEvents=True,
        orderBy="startTime",
        maxResults=MAX_EVENTS,
        timeZone=str(tz),
        **({"q": q} if q else {}),
    )
    return (await execute(req)).get("items", [])


async def find_conflicts(
    svc: Any, start: datetime, end: datetime, tz: ZoneInfo, exclude_id: str | None = None
) -> list[dict[str, Any]]:
    """Timed, busy events overlapping [start, end). Reused by the proactive layer (F033)."""
    items = await _events(svc, start, end, tz)
    return [
        {"id": e["id"], "title": e.get("summary", "(no title)"), "start": _when(e, "start", tz)[0]}
        for e in items
        if _blocks_time(e) and e["id"] != exclude_id
    ]


async def calendar_list_events(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    tz = _tz(ctx)
    start, end = parse_dt(args["time_min"], tz), parse_dt(args["time_max"], tz)
    if end <= start:
        raise ToolError("time_max must be after time_min.")
    items = await _events(await calendar(ctx), start, end, tz, args.get("query"))
    return {"timezone": str(tz), "count": len(items), "events": [event_out(e, tz) for e in items]}


async def calendar_find_free_slots(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    tz = _tz(ctx)
    duration = timedelta(minutes=int(args["duration_minutes"]))
    if duration <= timedelta(0):
        raise ToolError("duration_minutes must be positive.")
    window_start = max(parse_dt(args["window_start"], tz), datetime.now(tz))
    window_end = parse_dt(args["window_end"], tz)
    if window_end <= window_start:
        raise ToolError("The window has already passed or ends before it starts.")
    day_start = time.fromisoformat(args.get("day_start") or "09:00")
    day_end = time.fromisoformat(args.get("day_end") or "20:00")

    items = await _events(await calendar(ctx), window_start, window_end, tz)
    busy = sorted(
        (parse_dt(e["start"]["dateTime"], tz), parse_dt(e["end"]["dateTime"], tz))
        for e in items
        if _blocks_time(e)
    )

    slots: list[dict[str, str]] = []
    day = window_start.astimezone(tz).date()
    while day <= window_end.astimezone(tz).date() and len(slots) < MAX_SLOTS:
        cursor = max(datetime.combine(day, day_start, tz), window_start)
        limit = min(datetime.combine(day, day_end, tz), window_end)
        for b_start, b_end in busy:
            if b_end <= cursor or b_start >= limit:
                continue
            if b_start - cursor >= duration:
                slots.append({"start": cursor.isoformat(), "end": b_start.isoformat()})
            cursor = max(cursor, b_end)
        if limit - cursor >= duration:
            slots.append({"start": cursor.isoformat(), "end": limit.isoformat()})
        day += timedelta(days=1)
    suggestions: list[dict[str, str]] = []
    for gap in slots:
        start, end = datetime.fromisoformat(gap["start"]), datetime.fromisoformat(gap["end"])
        while start + duration <= end and len(suggestions) < MAX_SLOTS:
            suggestions.append({"start": start.isoformat(), "end": (start + duration).isoformat()})
            start += duration
    return {
        "timezone": str(tz),
        "duration_minutes": int(args["duration_minutes"]),
        "free_windows": slots[:MAX_SLOTS],
        "suggested_slots": suggestions,
        "note": "free_windows are whole free gaps; suggested_slots are back-to-back options of exactly "
        "the requested length inside them.",
    }


def _attendees(value: Any) -> list[str]:
    if not value:
        return []
    items = value if isinstance(value, list) else str(value).split(",")
    return [a.strip() for a in items if a and a.strip()]


def _times(args: dict[str, Any], tz: ZoneInfo, default_minutes: int = 60) -> tuple[datetime, datetime]:
    start = parse_dt(args["start"], tz)
    if args.get("end"):
        end = parse_dt(args["end"], tz)
    else:
        end = start + timedelta(minutes=int(args.get("duration_minutes") or default_minutes))
    if end <= start:
        raise ToolError("end must be after start.")
    return start, end


def _event_body(args: dict[str, Any], tz: ZoneInfo, start: datetime, end: datetime) -> dict[str, Any]:
    body: dict[str, Any] = {
        "summary": args["title"],
        "start": {"dateTime": start.isoformat(), "timeZone": str(tz)},
        "end": {"dateTime": end.isoformat(), "timeZone": str(tz)},
    }
    if args.get("description"):
        body["description"] = args["description"]
    if args.get("location"):
        body["location"] = args["location"]
    if attendees := _attendees(args.get("attendees")):
        body["attendees"] = [{"email": a} for a in attendees]
    return body


async def _create_preview(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    tz = _tz(ctx)
    start, end = _times(args, tz)
    return {
        "kind": "event",
        "title": args["title"],
        "start": start.astimezone(tz).isoformat(),
        "end": end.astimezone(tz).isoformat(),
        "timezone": str(tz),
        "location": args.get("location"),
        "attendees": _attendees(args.get("attendees")),
        "conflicts": await find_conflicts(await calendar(ctx), start, end, tz),
    }


async def calendar_create_event(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    tz = _tz(ctx)
    start, end = _times(args, tz)
    body = _event_body(args, tz, start, end)
    svc = await calendar(ctx)
    event = await execute(
        svc.events().insert(
            calendarId="primary", body=body, sendUpdates="all" if body.get("attendees") else "none"
        )
    )
    return {"created": True, **event_out(event, tz)}


async def _update_patch(ctx: ToolContext, args: dict[str, Any]) -> tuple[dict, dict, ZoneInfo]:
    tz = _tz(ctx)
    svc = await calendar(ctx)
    current = await execute(svc.events().get(calendarId="primary", eventId=args["event_id"]))
    patch: dict[str, Any] = {}
    if args.get("title"):
        patch["summary"] = args["title"]
    for key in ("description", "location"):
        if args.get(key):
            patch[key] = args[key]
    if args.get("attendees"):
        patch["attendees"] = [{"email": a} for a in _attendees(args["attendees"])]
    if args.get("start") or args.get("end"):
        if "dateTime" not in current.get("start", {}):
            raise ToolError("Changing the time of all-day events is not supported.")
        old_start = parse_dt(current["start"]["dateTime"], tz)
        old_end = parse_dt(current["end"]["dateTime"], tz)
        start = parse_dt(args["start"], tz) if args.get("start") else old_start
        end = parse_dt(args["end"], tz) if args.get("end") else start + (old_end - old_start)
        if end <= start:
            raise ToolError("end must be after start.")
        patch["start"] = {"dateTime": start.isoformat(), "timeZone": str(tz)}
        patch["end"] = {"dateTime": end.isoformat(), "timeZone": str(tz)}
    if not patch:
        raise ToolError("Nothing to change. Pass at least one of title, start, end, description, location.")
    return current, patch, tz


async def _update_preview(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    current, patch, tz = await _update_patch(ctx, args)
    conflicts: list[dict[str, Any]] = []
    if "start" in patch:
        conflicts = await find_conflicts(
            await calendar(ctx),
            parse_dt(patch["start"]["dateTime"], tz),
            parse_dt(patch["end"]["dateTime"], tz),
            tz,
            exclude_id=current["id"],
        )
    return {
        "kind": "event_update",
        "title": current.get("summary", "(no title)"),
        "before": {"start": _when(current, "start", tz)[0], "end": _when(current, "end", tz)[0]},
        "changes": patch,
        "conflicts": conflicts,
    }


async def calendar_update_event(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    current, patch, tz = await _update_patch(ctx, args)
    svc = await calendar(ctx)
    event = await execute(
        svc.events().patch(
            calendarId="primary",
            eventId=current["id"],
            body=patch,
            sendUpdates="all" if current.get("attendees") or patch.get("attendees") else "none",
        )
    )
    return {"updated": True, **event_out(event, tz)}


async def _delete_preview(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    tz = _tz(ctx)
    event = await execute((await calendar(ctx)).events().get(calendarId="primary", eventId=args["event_id"]))
    return {
        "kind": "event_delete",
        "title": event.get("summary", "(no title)"),
        "start": _when(event, "start", tz)[0],
        "end": _when(event, "end", tz)[0],
        "attendees": [a["email"] for a in event.get("attendees", []) if a.get("email")],
    }


async def calendar_delete_event(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    svc = await calendar(ctx)
    await execute(svc.events().delete(calendarId="primary", eventId=args["event_id"], sendUpdates="all"))
    return {"deleted": True, "event_id": args["event_id"]}


_TIME_HINT = "ISO 8601 in the user's timezone, e.g. 2026-12-28T15:00"

register(
    Tool(
        name="calendar_list_events",
        description="List events on the user's primary Google Calendar between two times.",
        parameters=obj(
            {
                "time_min": {"type": "string", "description": _TIME_HINT},
                "time_max": {"type": "string", "description": _TIME_HINT},
                "query": {"type": "string", "description": "Optional free-text filter"},
            },
            ["time_min", "time_max"],
        ),
        risk=Risk.READ,
        handler=calendar_list_events,
    )
)
register(
    Tool(
        name="calendar_find_free_slots",
        description="Find free time on the user's calendar within a window (working hours by default).",
        parameters=obj(
            {
                "duration_minutes": {"type": "integer"},
                "window_start": {"type": "string", "description": _TIME_HINT},
                "window_end": {"type": "string", "description": _TIME_HINT},
                "day_start": {"type": "string", "description": "HH:MM, default 09:00"},
                "day_end": {"type": "string", "description": "HH:MM, default 20:00"},
            },
            ["duration_minutes", "window_start", "window_end"],
        ),
        risk=Risk.READ,
        handler=calendar_find_free_slots,
    )
)
register(
    Tool(
        name="calendar_create_event",
        description=(
            "Create an event on the user's calendar. The user approves it on a card that also shows "
            "conflicts. Give end or duration_minutes (default 60)."
        ),
        parameters=obj(
            {
                "title": {"type": "string"},
                "start": {"type": "string", "description": _TIME_HINT},
                "end": {"type": "string", "description": _TIME_HINT},
                "duration_minutes": {"type": "integer"},
                "description": {"type": "string"},
                "location": {"type": "string"},
                "attendees": {"type": "array", "items": {"type": "string"}, "description": "Emails"},
            },
            ["title", "start"],
        ),
        risk=Risk.EXTERNAL,
        handler=calendar_create_event,
        preview=_create_preview,
    )
)
register(
    Tool(
        name="calendar_update_event",
        description=(
            "Change an existing event (title, time, description, location, attendees). If only start "
            "changes, the duration is kept. Requires user approval."
        ),
        parameters=obj(
            {
                "event_id": {"type": "string"},
                "title": {"type": "string"},
                "start": {"type": "string", "description": _TIME_HINT},
                "end": {"type": "string", "description": _TIME_HINT},
                "description": {"type": "string"},
                "location": {"type": "string"},
                "attendees": {"type": "array", "items": {"type": "string"}},
            },
            ["event_id"],
        ),
        risk=Risk.EXTERNAL,
        handler=calendar_update_event,
        preview=_update_preview,
    )
)
register(
    Tool(
        name="calendar_delete_event",
        description="Delete an event from the user's calendar. Requires user approval.",
        parameters=obj({"event_id": {"type": "string"}}, ["event_id"]),
        risk=Risk.EXTERNAL,
        handler=calendar_delete_event,
        preview=_delete_preview,
    )
)
