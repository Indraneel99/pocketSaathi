"""Live check of take-over (F020) against the running API (make api) and the real model.

    uv run python scripts/takeover_check.py login     # login wall -> take over -> sign in -> continue
    uv run python scripts/takeover_check.py midtask   # take over while the agent works -> continue

The user's typing during take-over is simulated with Playwright over CDP, which reaches the
computer's Chromium the same way noVNC input does. Uses the public practice site
the-internet.herokuapp.com (its demo credentials are printed on the page) and a throwaway chat.
"""

import argparse
import asyncio
import sys
import time
from pathlib import Path

import httpx
from playwright.async_api import async_playwright
from sqlalchemy import delete, select

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agent import browser_agent  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.models import Chat, Computer, User  # noqa: E402
from app.security import SESSION_COOKIE, sign_session  # noqa: E402
from app.worker.base import create_task  # noqa: E402

API = "http://localhost:8000"
GOALS = {
    "login": "Open https://the-internet.herokuapp.com/login, get into the secure area and report "
    "the exact message shown there.",
    "midtask": "On https://books.toscrape.com open the Travel category and report the first three "
    "book titles with prices.",
}


async def wait_task(http: httpx.AsyncClient, tid: str, statuses: set[str], within: float = 120) -> dict:
    deadline = time.monotonic() + within
    while time.monotonic() < deadline:
        task = (await http.get(f"/api/tasks/{tid}")).json()
        if task["status"] in statuses:
            return task
        await asyncio.sleep(0.5)
    raise SystemExit(f"Task stuck in {task['status']}")


async def main(mode: str) -> None:
    async with SessionLocal() as s:
        user = await s.scalar(select(User).order_by(User.created_at).limit(1))
        assert user is not None, "Sign in through the web app first."
        chat = Chat(user_id=user.id, title="take-over check")
        s.add(chat)
        await s.commit()
    http = httpx.AsyncClient(base_url=API, cookies={SESSION_COOKIE: sign_session(user.id)}, timeout=120)
    t0 = time.monotonic()

    def say(msg: str) -> None:
        print(f"[{time.monotonic() - t0:5.1f}s] {msg}")

    try:
        say(f"computer: {(await http.post('/api/computer/start')).json()['status']}")
        await http.post("/api/computer/release")
        async with SessionLocal() as s:
            cdp = (await s.scalar(select(Computer).where(Computer.user_id == user.id))).cdp_port
        async with async_playwright() as pw:
            browser = await pw.chromium.connect_over_cdp(f"http://127.0.0.1:{cdp}")
            context = browser.contexts[0]
            page = context.pages[0] if context.pages else await context.new_page()
            await page.goto("https://the-internet.herokuapp.com/logout")
            await page.goto("about:blank")

            async with SessionLocal() as s:
                task = await create_task(s, user.id, browser_agent.KIND, GOALS[mode], chat_id=chat.id)
            tid = str(task.id)
            say(f"task {tid} created")

            if mode == "login":
                task = await wait_task(http, tid, {"waiting_user", "done", "failed"})
                say(f"task {task['status']}: {task['question']}")
                assert task["status"] == "waiting_user" and task["question"]["kind"] == "login", task
            else:
                deadline = time.monotonic() + 60
                while (await http.get(f"/api/tasks/{tid}")).json()["step_count"] < 1:
                    if time.monotonic() > deadline:
                        raise SystemExit("The agent made no step within 60 s")
                    await asyncio.sleep(0.3)
                say("agent made its first step")

            before = (await http.get(f"/api/tasks/{tid}")).json()["step_count"]
            r = (await http.post("/api/computer/takeover")).json()
            say(f"take over -> user_control={r['user_control']} view_only=0: {'view_only=0' in r['vnc_url']}")

            if mode == "login":
                page = next(p for p in context.pages if "herokuapp" in p.url)
                await page.fill("#username", "tomsmith")
                await page.fill("#password", "SuperSecretPassword!")
                await page.click("button[type=submit]")
                await page.wait_for_url("**/secure")
                say(f"user signed in, page is {page.url}")
            else:
                task = await wait_task(http, tid, {"waiting_user"})
                say(f"task paused: {task['question']}")
                assert task["question"]["kind"] == "takeover", task
                # An action already executing when the user pressed Take over still finishes.
                say(f"in-flight steps finished after take-over: {task['step_count'] - before}")

            paused_at = (await http.get(f"/api/tasks/{tid}")).json()["step_count"]
            await asyncio.sleep(3)
            task = (await http.get(f"/api/tasks/{tid}")).json()
            say(
                f"while in control: status={task['status']}, new agent steps={task['step_count'] - paused_at}"
            )
            assert task["status"] == "waiting_user" and task["step_count"] == paused_at, task

            await http.post(f"/api/tasks/{tid}/resume", json={})
            say(f"done, continue -> user_control={(await http.get('/api/computer')).json()['user_control']}")
            task = await wait_task(http, tid, {"done", "failed", "waiting_user", "waiting_approval"})
            say(f"task {task['status']}: {task['result'] or task['error'] or task['question']}")
            for st in task["steps"]:
                a = st["action"]
                detail = (a.get("text") or a.get("url") or "")[:60]
                say(f"  {st['index']}. {a.get('action')} {a.get('id') or ''} {detail}")
            await page.goto("https://the-internet.herokuapp.com/logout")
    finally:
        await http.post("/api/computer/release")
        await http.aclose()
        async with SessionLocal() as s:
            await s.execute(delete(Chat).where(Chat.id == chat.id))
            await s.commit()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=list(GOALS))
    asyncio.run(main(parser.parse_args().mode))
