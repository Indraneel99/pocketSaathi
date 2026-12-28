"""Live F025 check against labelled test mail, not the rest of the inbox.

Seeds pocketSaathi test emails, indexes only those (plus the next 30 days of
calendar), prints folder filing and the greeting, then cleans up.

    uv run python scripts/onboarding_check.py
    uv run python scripts/onboarding_check.py --keep   # leave seeded mail in place
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.db import SessionLocal  # noqa: E402
from app.memory.indexer import run_onboarding  # noqa: E402
from app.models import Chat, EmailIndex, Folder, Memory, Message, User  # noqa: E402

PREFIX = "pocketSaathi test:"


async def _user(email: str | None) -> User:
    async with SessionLocal() as session:
        q = select(User).order_by(User.created_at)
        user = await session.scalar(q.where(User.email == email) if email else q.limit(1))
        assert user is not None, "no signed-in user"
        session.expunge(user)
        return user


async def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--email")
    p.add_argument("--keep", action="store_true")
    args = p.parse_args()

    # Reuse the seed script's insert/cleanup against the real account.
    import subprocess

    seed = [sys.executable, str(Path(__file__).with_name("seed_test_emails.py"))]
    if args.email:
        seed += ["--email", args.email]
    await asyncio.to_thread(subprocess.run, seed, check=True)
    await asyncio.sleep(3)  # Gmail search can lag a newly inserted message

    user = await _user(args.email)
    started = time.monotonic()
    async with SessionLocal() as session:
        db_user = await session.get(User, user.id)
        assert db_user is not None
        previous_history = db_user.gmail_history_id
        result = await run_onboarding(
            session,
            db_user,
            query=f'subject:"{PREFIX}"',
            force=True,
        )
        elapsed = time.monotonic() - started
        rows = (await session.scalars(select(EmailIndex).where(EmailIndex.user_id == db_user.id))).all()
        folders = {
            f.id: f.name
            for f in (await session.scalars(select(Folder).where(Folder.user_id == db_user.id))).all()
        }

    print(f"elapsed_s={elapsed:.1f}")
    print(f"emails_indexed={result.get('emails_indexed')} events={result.get('events')}")
    print(f"history_id_set={bool(result.get('history_id'))}")
    print("greeting:", result.get("greeting"))
    print("filing:")
    filed = {}
    for row in rows:
        if not (row.subject or "").startswith(PREFIX):
            continue
        folder = folders.get(row.folder_id, "?")
        filed[row.subject or ""] = folder
        print(f"  {folder:10} {row.subject} -> {row.summary}")

    if not args.keep:
        await asyncio.to_thread(subprocess.run, seed + ["--cleanup"], check=True)
        async with SessionLocal() as session:
            db_user = await session.get(User, user.id)
            assert db_user is not None
            test_rows = (
                await session.scalars(
                    select(EmailIndex).where(
                        EmailIndex.user_id == db_user.id, EmailIndex.subject.startswith(PREFIX)
                    )
                )
            ).all()
            for row in test_rows:
                await session.delete(row)
            chat_ids = (await session.scalars(select(Chat.id).where(Chat.user_id == db_user.id))).all()
            if chat_ids:
                greetings = (
                    await session.scalars(
                        select(Message).where(
                            Message.chat_id.in_(chat_ids),
                            Message.role == "assistant",
                            Message.meta.is_not(None),
                        )
                    )
                ).all()
                for msg in greetings:
                    if (msg.meta or {}).get("type") == "onboarding_greeting":
                        await session.delete(msg)
            facts = (
                await session.scalars(
                    select(Memory).where(Memory.user_id == db_user.id, Memory.source_ref == "onboarding")
                )
            ).all()
            for memory in facts:
                await session.delete(memory)
            db_user.gmail_history_id = previous_history
            await session.commit()

    if elapsed > 120:
        print("FAIL: onboarding took longer than 2 minutes")
        return 1
    greeting = result.get("greeting") or ""
    if not greeting.strip():
        print("FAIL: empty greeting")
        return 1
    interview = next((s for s in filed if "interview" in s.lower()), None)
    train = next((s for s in filed if "train" in s.lower()), None)
    if interview and filed[interview] != "Jobs":
        print(f"FAIL: interview email filed in {filed[interview]}")
        return 1
    if train and filed[train] != "Travel":
        print(f"FAIL: train email filed in {filed[train]}")
        return 1
    print("OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
