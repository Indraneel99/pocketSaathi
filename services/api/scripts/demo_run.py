"""Run the F040 demo scenarios against the signed-in account.

Gmail prompts stay scoped to "pocketSaathi demo:" mail. Requires `make api`.

    uv run python scripts/demo_run.py
    uv run python scripts/demo_run.py --runs 3 --keep
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

import httpx
import websockets
from sqlalchemy import select

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import get_settings  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.models import Folder, Memory, User  # noqa: E402
from app.security import SESSION_COOKIE, sign_session  # noqa: E402

PREFIX = "pocketSaathi demo:"
SEED = Path(__file__).with_name("seed_demo.py")


async def _user(email: str | None) -> User:
    async with SessionLocal() as session:
        q = select(User).order_by(User.created_at)
        user = await session.scalar(q.where(User.email == email) if email else q.limit(1))
        if user is None:
            raise SystemExit("No signed-in user")
        session.expunge(user)
        return user


async def _seed(email: str | None, cleanup: bool) -> None:
    cmd = [sys.executable, str(SEED)]
    if email:
        cmd += ["--email", email]
    if cleanup:
        cmd.append("--cleanup")
    proc = await asyncio.to_thread(__import__("subprocess").run, cmd, check=False)
    if proc.returncode != 0:
        raise SystemExit(f"seed_demo.py exited {proc.returncode}")


class ChatRun:
    def __init__(self, http: httpx.AsyncClient, ws, chat_id: str):
        self.http = http
        self.ws = ws
        self.chat_id = chat_id
        self.replies: list[str] = []
        self.approvals: list[dict] = []
        self.tasks: dict[str, str] = {}
        self.cards: list[dict] = []
        self.resumes = 0

    async def say(self, text: str, approve: str | None, max_seconds: float) -> None:
        self.replies.clear()
        self.approvals.clear()
        self.cards.clear()
        t0 = time.perf_counter()
        response = await self.http.post(f"/api/chats/{self.chat_id}/messages", json={"content": text})
        response.raise_for_status()
        deadline = time.monotonic() + max_seconds
        pending: set[str] = set()
        idle = False
        while time.monotonic() < deadline:
            event = json.loads(await asyncio.wait_for(self.ws.recv(), deadline - time.monotonic()))
            data = event["data"]
            if event["type"] == "task.step":
                owner = self.chat_id if data["step"]["task_id"] in self.tasks else None
            else:
                owner = (data.get("message") or data.get("approval") or data.get("task") or data).get(
                    "chat_id"
                )
            if owner != self.chat_id:
                continue
            if event["type"] == "message.created":
                message = data["message"]
                if message["role"] == "assistant":
                    self.replies.append(message.get("content") or "")
                    print(f"  assistant: {(message.get('content') or '')[:240]}")
                elif message["role"] == "card":
                    self.cards.append(message)
                    print(f"  card: {(message.get('content') or '')[:200]}")
            elif event["type"] == "approval.requested":
                approval = data["approval"]
                pending.add(approval["id"])
                self.approvals.append(approval)
                print(f"  approval {approval['tool']}: {approval.get('summary_localized')}")
                if approve:
                    decided = await self.http.post(
                        f"/api/approvals/{approval['id']}", json={"decision": approve}
                    )
                    print(f"  -> {approve} HTTP {decided.status_code}")
            elif event["type"] == "approval.resolved":
                pending.discard(data["approval"]["id"])
            elif event["type"] == "task.updated":
                task = data["task"]
                self.tasks[task["id"]] = task["status"]
                print(f"  task {task['status']} steps={task['step_count']}")
                if task["status"] in ("done", "failed"):
                    idle = False
            elif event["type"] == "turn.status" and data["chat_id"] == self.chat_id:
                idle = not data["running"]
            active = [s for s in self.tasks.values() if s in ("queued", "running", "waiting_approval")]
            waiting_user = "waiting_user" in self.tasks.values()
            if idle and not active and (not pending or not approve or waiting_user):
                if waiting_user and approve and self.resumes < 2:
                    self.resumes += 1
                    task_id = next(tid for tid, status in self.tasks.items() if status == "waiting_user")
                    resumed = await self.http.post(
                        f"/api/tasks/{task_id}/resume",
                        json={"reply": "Yes, continue and submit if that is the goal."},
                    )
                    print(f"  -> resume waiting_user HTTP {resumed.status_code}")
                    self.tasks[task_id] = "queued"
                    idle = False
                    continue
                print(f"  turn finished in {time.perf_counter() - t0:.1f}s")
                return
        raise TimeoutError(f"chat turn timed out after {max_seconds}s")


async def _new_chat(http: httpx.AsyncClient) -> str:
    created = await http.post("/api/chats", json={})
    created.raise_for_status()
    return created.json()["id"]


def _joined(run: ChatRun) -> str:
    return "\n".join(run.replies).lower()


async def scenario_mail(run: ChatRun) -> None:
    await run.say(
        "Is there anything important in my pocketSaathi demo mail this week? "
        "Search only emails whose subject contains pocketSaathi demo.",
        approve=None,
        max_seconds=90,
    )
    text = _joined(run)
    hits = sum(word in text for word in ("interview", "priya", "train", "flight", "bill", "razorpay"))
    if hits < 2:
        raise AssertionError(f"mail summary missed demo items: {run.replies!r}")


async def scenario_priya(run: ChatRun, http: httpx.AsyncClient) -> None:
    await run.say(
        "Reply to Priya that I'll join the meeting but 15 minutes late. "
        "Use only the email whose subject contains pocketSaathi demo and Priya.",
        approve="allow_once",
        max_seconds=120,
    )
    if not run.approvals:
        raise AssertionError("Priya reply did not produce an approval card")
    if run.approvals[0]["tool"] not in ("gmail_send", "gmail_create_draft"):
        # Draft is internal; send is the approval. Accept either if a send card appeared.
        tools = [a["tool"] for a in run.approvals]
        if "gmail_send" not in tools:
            raise AssertionError(f"expected gmail_send approval, got {tools}")
    text = _joined(run)
    if "denied" in text:
        raise AssertionError("Priya reply was denied")
    # Drain a leftover send card if the first turn drafted without sending.
    if "gmail_send" not in [a["tool"] for a in run.approvals]:
        await run.say("Send the draft.", approve="allow_once", max_seconds=90)
        if "gmail_send" not in [a["tool"] for a in run.approvals]:
            raise AssertionError("draft was not sent after approval")
    _ = http


async def scenario_browser(run: ChatRun) -> None:
    await run.say(
        "Open books.toscrape.com and tell me the first three Travel books and their prices.",
        approve=None,
        max_seconds=180,
    )
    if "waiting_user" in run.tasks.values():
        raise AssertionError("browser task stopped for the user on books.toscrape.com")
    if any(status == "failed" for status in run.tasks.values()):
        raise AssertionError("browser task failed")
    text = _joined(run)
    if "travel" not in text and "£" not in text and "price" not in text:
        # The dispatcher reply should mention books or prices.
        if not any(token in text for token in ("book", "£", "price", "travel")):
            raise AssertionError(f"browser summary looked empty: {run.replies!r}")


async def scenario_form(run: ChatRun) -> None:
    await run.say(
        "Open https://httpbin.org/forms/post and fill Customer name and Telephone from memory. "
        "Put my resume summary in Delivery instructions. Choose Medium pizza. "
        "Then submit the order.",
        approve="allow_once",
        max_seconds=240,
    )
    tools = [a["tool"] for a in run.approvals]
    if "browser_action" not in tools:
        raise AssertionError(f"form submit did not hit the approval gate: {tools} tasks={run.tasks}")
    if any(status == "failed" for status in run.tasks.values()):
        raise AssertionError("form task failed")


async def scenario_memory(http: httpx.AsyncClient, user: User) -> None:
    async with SessionLocal() as session:
        jobs = await session.scalar(select(Folder).where(Folder.user_id == user.id, Folder.name == "Jobs"))
        if jobs is None:
            raise AssertionError("Jobs folder missing")
        folder_id = jobs.id
    listed = await http.get(f"/api/folders/{folder_id}/memories")
    listed.raise_for_status()
    memories = listed.json()
    demo = [m for m in memories if "resume" in (m.get("content") or "").lower()]
    if not demo:
        raise AssertionError(f"Jobs resume memory missing: {memories!r}")
    memory_id = demo[0]["id"]
    forgotten = await http.delete(f"/api/memories/{memory_id}")
    if forgotten.status_code not in (200, 204):
        raise AssertionError(f"forget memory HTTP {forgotten.status_code}")
    listed = await http.get(f"/api/folders/{folder_id}/memories")
    listed.raise_for_status()
    memories = listed.json()
    if any(m.get("id") == memory_id for m in memories):
        raise AssertionError("forgotten memory still listed")
    async with SessionLocal() as session:
        row = await session.get(Memory, memory_id)
        if row is not None:
            raise AssertionError("forgotten memory still in the database")


async def run_once(user: User, index: int) -> None:
    print(f"\n===== demo run {index} =====")
    await _seed(user.email, cleanup=False)
    settings = get_settings()
    cookie = sign_session(user.id)
    headers = {"Origin": settings.web_origin, "Cookie": f"{SESSION_COOKIE}={cookie}"}
    async with (
        httpx.AsyncClient(
            base_url=settings.api_base_url.rstrip("/"),
            cookies={SESSION_COOKIE: cookie},
            timeout=60,
        ) as http,
        websockets.connect(
            settings.api_base_url.rstrip("/").replace("http", "ws", 1) + "/api/ws",
            additional_headers=headers,
        ) as ws,
    ):
        hello = json.loads(await ws.recv())
        if hello.get("type") != "hello":
            raise AssertionError(f"websocket hello missing: {hello}")

        print("scenario 1: demo mail")
        mail = ChatRun(http, ws, await _new_chat(http))
        await scenario_mail(mail)

        print("scenario 2: reply to Priya")
        priya = ChatRun(http, ws, await _new_chat(http))
        await scenario_priya(priya, http)

        print("scenario 3: books.toscrape Travel")
        books = ChatRun(http, ws, await _new_chat(http))
        await scenario_browser(books)

        print("scenario 4: form from memory")
        form = ChatRun(http, ws, await _new_chat(http))
        await scenario_form(form)

        print("scenario 5: forget a Jobs memory")
        await scenario_memory(http, user)

    print(f"run {index} PASS")


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--email")
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--keep", action="store_true", help="Leave demo seed in place")
    args = parser.parse_args()
    user = await _user(args.email)
    try:
        for i in range(1, args.runs + 1):
            await run_once(user, i)
    except Exception as e:
        print(f"FAIL: {e}")
        if not args.keep:
            await _seed(user.email, cleanup=True)
        return 1
    if not args.keep:
        await _seed(user.email, cleanup=True)
    print(f"OK {args.runs} consecutive demo run(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
