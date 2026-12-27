"""Print the browser agent's observation of pages in a computer (debugging F017/F018).

    uv run python scripts/observe_page.py --email you@gmail.com https://duckduckgo.com
    uv run python scripts/observe_page.py --cdp http://127.0.0.1:55001 https://example.com
    uv run python scripts/observe_page.py --email you@gmail.com --act '{"action": "type", "id": 1, "text": "hi"}'

With no URL the current tab is observed. --act runs actions (JSON) after the navigation,
printing each outcome and the new observation. --shot saves a screenshot.
"""

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

from sqlalchemy import select

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.computer.browser import connect, open_user_browser  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.models import User  # noqa: E402


async def run(args: argparse.Namespace) -> None:
    async with SessionLocal() as session:
        if args.cdp:
            ctx = connect(args.cdp)
        else:
            user = await session.scalar(select(User).where(User.email == args.email))
            if user is None:
                raise SystemExit(f"No user {args.email}")
            ctx = open_user_browser(session, user.id)
        async with ctx as browser:
            for url in args.urls:
                t = time.time()
                print(await browser.execute({"action": "navigate", "url": url}))
                obs = await browser.observe()
                print(f"--- observed in {time.time() - t:.1f}s ---")
                print(obs.render())
            if not args.urls:
                print((await browser.observe()).render())
            for raw in args.act or []:
                print(f"\n>>> {raw}\n{await browser.execute(json.loads(raw))}")
                print((await browser.observe()).render())
            if args.shot:
                await browser.screenshot(Path(args.shot))
                print(f"screenshot: {args.shot}")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("urls", nargs="*")
    p.add_argument("--email", help="user whose computer to use (started if stopped)")
    p.add_argument("--cdp", help="CDP URL of a browser, instead of --email")
    p.add_argument("--act", action="append", help="action JSON to run after navigating (repeatable)")
    p.add_argument("--shot", help="save a JPEG screenshot here at the end")
    args = p.parse_args()
    if not args.email and not args.cdp:
        p.error("--email or --cdp is required")
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
