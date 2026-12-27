"""Run one browser task in the user's computer with the real model and print every step.

    uv run python scripts/browser_task.py --email you@gmail.com "Find the price of ... on ..."
    uv run python scripts/browser_task.py --email you@gmail.com --approve allow_once --runs 3 "..."

The task runs in a scratch chat ("browser test") with an in-process worker; the API does
not need to be running. If it is, either worker may run the task, and the one-browser-task-
per-user rule still holds.
--approve answers approval cards automatically; without it the script stops at the
first pause. Questions and access requests always stop the run.
"""

import argparse
import asyncio
import sys
import time
from pathlib import Path

from sqlalchemy import select

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app.agent.dispatcher  # noqa: E402, F401  (registers the browser task kind)
from app.agent import policy_gate, turns  # noqa: E402
from app.agent.browser_agent import KIND, describe_step  # noqa: E402
from app.computer.browser import open_user_browser  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.models import Approval, Chat, Task, TaskStep, User  # noqa: E402
from app.worker import runner  # noqa: E402
from app.worker.base import FINISHED, create_task  # noqa: E402


async def _chat(email: str) -> tuple[User, Chat]:
    async with SessionLocal() as s:
        user = await s.scalar(select(User).where(User.email == email))
        if user is None:
            raise SystemExit(f"No user {email}")
        chat = await s.scalar(select(Chat).where(Chat.user_id == user.id, Chat.title == "browser test"))
        if chat is None:
            chat = Chat(user_id=user.id, title="browser test")
            s.add(chat)
            await s.commit()
        return user, chat


async def _blank_browser(user: User) -> None:
    """Each run starts from an empty tab, so runs do not reuse the previous run's page."""
    async with SessionLocal() as s, open_user_browser(s, user.id) as browser:
        await browser.close_other_tabs()
        await browser.page.goto("about:blank")


async def run_once(user: User, chat: Chat, goal: str, approve: str | None, max_seconds: float) -> str:
    await _blank_browser(user)
    async with SessionLocal() as s:
        task = await create_task(s, user.id, KIND, goal, chat_id=chat.id)
    printed = 0
    started = time.time()
    while time.time() - started < max_seconds:
        await asyncio.sleep(1)
        async with SessionLocal() as s:
            task = await s.get(Task, task.id)
            steps = (
                await s.scalars(select(TaskStep).where(TaskStep.task_id == task.id).order_by(TaskStep.index))
            ).all()
            for st in steps[printed:]:
                thought = (st.action or {}).get("thought", "")
                print(
                    f"  [{time.time() - started:5.1f}s] {describe_step(st)}"
                    + (f"   # {thought}" if thought else "")
                )
            printed = len(steps)
            if task.status in FINISHED:
                print(f"  => {task.status}: {task.result or task.error}")
                return task.status
            if task.status == "waiting_user":
                print(f"  => waiting for user: {(task.context or {}).get('question')}")
                return task.status
            if task.status == "waiting_approval":
                approval = await s.scalar(
                    select(Approval).where(Approval.task_id == task.id, Approval.status == "pending")
                )
                if approval is None:
                    continue
                print(f"  => approval: {approval.summary_localized} | preview={approval.preview}")
                if not approve:
                    return task.status
                await policy_gate.resolve(s, user, approval.id, approve)  # type: ignore[arg-type]
                await runner.requeue(task.id, from_statuses=("waiting_approval",))
    print("  => timed out")
    return "timeout"


async def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("goal")
    p.add_argument("--email", required=True)
    p.add_argument("--approve", choices=["allow_once", "allow_task", "deny"])
    p.add_argument("--runs", type=int, default=1)
    p.add_argument("--max-seconds", type=float, default=300)
    args = p.parse_args()

    turns.turns.schedule = lambda chat_id, user_id: None  # no dispatcher reply in the scratch chat
    user, chat = await _chat(args.email)
    await runner.worker.start(recover=False)
    try:
        results = []
        for i in range(args.runs):
            print(f"run {i + 1}: {args.goal}")
            results.append(await run_once(user, chat, args.goal, args.approve, args.max_seconds))
        print("results:", results)
    finally:
        await runner.worker.stop()


if __name__ == "__main__":
    asyncio.run(main())
