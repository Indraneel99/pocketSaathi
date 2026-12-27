"""Talk to the running API (make api) as a real signed-in user, over REST + the event WebSocket.

    uv run python scripts/live_chat.py "What's on my calendar tomorrow?"
    uv run python scripts/live_chat.py --chat <id> --approve allow_once "Send it"

Prints every event of the turn. With --approve, approval cards are answered automatically
(allow_once / allow_task / deny); without it the script stops at the first card.
"""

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
from app.models import User  # noqa: E402
from app.security import SESSION_COOKIE, sign_session  # noqa: E402


async def _cookie(email: str | None) -> str:
    async with SessionLocal() as s:
        q = select(User).order_by(User.created_at)
        user = await s.scalar(q.where(User.email == email) if email else q.limit(1))
        if user is None:
            raise SystemExit("No such user; sign in through the web app first.")
        return sign_session(user.id)


def _show(event: dict, t0: float) -> None:
    data = event["data"]
    stamp = f"[{time.perf_counter() - t0:5.1f}s] {event['type']}"
    if event["type"] == "message.created":
        m = data["message"]
        if m["role"] == "card" and m.get("approval"):
            a = m["approval"]
            print(f"{stamp} APPROVAL CARD {a['tool']} -> {a['summary_localized']}")
            print("         preview:", json.dumps(a["preview"], ensure_ascii=False)[:600])
        elif m["role"] == "card":
            print(f"{stamp} CARD {m['meta']}: {m['content']}")
        else:
            print(f"{stamp} {m['role']} ({m['language']}): {m['content']}")
    elif event["type"] == "approval.resolved":
        a = data["approval"]
        print(f"{stamp} {a['tool']} {a['status']}: {json.dumps(a['result'], ensure_ascii=False)[:400]}")
    elif event["type"] == "turn.status":
        print(f"{stamp} running={data['running']}")


async def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("message")
    p.add_argument("--chat", help="Existing chat id (default: create a new chat)")
    p.add_argument("--email", help="User email (default: first user)")
    p.add_argument("--approve", choices=["allow_once", "allow_task", "deny"])
    p.add_argument("--timeout", type=float, default=180)
    args = p.parse_args()

    s = get_settings()
    base = s.api_base_url.rstrip("/")
    cookie = await _cookie(args.email)
    headers = {"Origin": s.web_origin, "Cookie": f"{SESSION_COOKIE}={cookie}"}

    async with (
        httpx.AsyncClient(base_url=base, cookies={SESSION_COOKIE: cookie}, timeout=60) as http,
        websockets.connect(base.replace("http", "ws", 1) + "/api/ws", additional_headers=headers) as ws,
    ):
        assert json.loads(await ws.recv())["type"] == "hello"
        chat_id = args.chat or (await http.post("/api/chats", json={})).json()["id"]
        print("chat", chat_id)
        t0 = time.perf_counter()
        r = await http.post(f"/api/chats/{chat_id}/messages", json={"content": args.message})
        r.raise_for_status()
        print(f"[{time.perf_counter() - t0:5.1f}s] POST returned {r.status_code}")

        deadline = time.monotonic() + args.timeout
        pending: set[str] = set()
        while time.monotonic() < deadline:
            event = json.loads(await asyncio.wait_for(ws.recv(), deadline - time.monotonic()))
            data = event["data"]
            owner = (data.get("message") or data.get("approval") or data).get("chat_id")
            if owner != chat_id:
                continue
            _show(event, t0)
            if event["type"] == "approval.requested":
                pending.add(data["approval"]["id"])
                if args.approve:
                    d = await http.post(
                        f"/api/approvals/{data['approval']['id']}", json={"decision": args.approve}
                    )
                    print(f"         -> {args.approve}: HTTP {d.status_code}")
            elif event["type"] == "approval.resolved":
                pending.discard(data["approval"]["id"])
            elif event["type"] == "turn.status" and not data["running"] and data["chat_id"] == chat_id:
                if not pending or not args.approve:
                    break
        print("chat", chat_id)


if __name__ == "__main__":
    asyncio.run(main())
