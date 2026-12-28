"""APScheduler jobs for the proactive layer (D012)."""

from __future__ import annotations

import logging
from datetime import datetime

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from app.config import get_settings
from app.proactive.briefing import run_due_briefings
from app.proactive.calendar_check import run_calendar_checks
from app.proactive.gmail_watcher import poll_all_users
from app.worker.watchdog import fail_stuck_tasks

log = logging.getLogger(__name__)

_scheduler: AsyncIOScheduler | None = None


def start_scheduler() -> None:
    global _scheduler
    if _scheduler is not None:
        return
    minutes = max(1, get_settings().gmail_poll_minutes)
    scheduler = AsyncIOScheduler()
    scheduler.add_job(
        poll_all_users,
        "interval",
        minutes=minutes,
        id="gmail_watcher",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        run_due_briefings,
        "interval",
        minutes=15,
        id="morning_briefing",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    calendar_minutes = max(1, get_settings().calendar_check_minutes)
    scheduler.add_job(
        run_calendar_checks,
        "interval",
        minutes=calendar_minutes,
        id="calendar_check",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
        next_run_time=datetime.now(),
    )
    scheduler.add_job(
        fail_stuck_tasks,
        "interval",
        minutes=1,
        id="task_watchdog",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    scheduler.start()
    _scheduler = scheduler
    log.info(
        "Scheduler started; Gmail watcher every %s min; briefing check every 15 min (hour %s); "
        "calendar check every %s min; task watchdog every 1 min",
        minutes,
        get_settings().briefing_hour,
        calendar_minutes,
    )


def stop_scheduler() -> None:
    global _scheduler
    if _scheduler is None:
        return
    _scheduler.shutdown(wait=False)
    _scheduler = None
