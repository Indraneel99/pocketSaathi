"""Live F032 check: Brief me now in the user's language, with audio.

Inbox context is scoped to labelled pocketSaathi test mail. Calendar uses today's events.

uv run python scripts/briefing_check.py
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import httpx
from sqlalchemy import select

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import get_settings  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.models import User  # noqa: E402
from app.proactive.briefing import generate_briefing  # noqa: E402
from app.security import SESSION_COOKIE, sign_session  # noqa: E402

PREFIX = 'subject:"pocketSaathi test:"'


async def main() -> int:
    settings = get_settings()
    seed = [sys.executable, str(Path(__file__).with_name("seed_test_emails.py"))]
    await asyncio.to_thread(__import__("subprocess").run, seed, check=True)
    await asyncio.sleep(3)

    async with SessionLocal() as session:
        user = await session.scalar(select(User).order_by(User.created_at).limit(1))
        assert user is not None, "sign in first"
        previous_lang = user.default_language
        user.default_language = "en-IN"
        await session.commit()
        user_id = user.id
        cookie = sign_session(user.id)
        message = await generate_briefing(session, user, email_query=f"is:unread {PREFIX}", force=True)
        text = message.content or ""
        language = message.language
        audio_url = f"/api/messages/{message.id}/audio" if message.audio_path else None
        print(f"language={language}")
        print(f"briefing: {text}")

    try:
        if language != "en-IN":
            print("FAIL: briefing language")
            return 1
        if not text.strip():
            print("FAIL: empty briefing")
            return 1
        lowered = text.lower()
        if "interview" not in lowered and "invoice" not in lowered and "razorpay" not in lowered:
            print("FAIL: briefing did not mention the labelled test mail")
            return 1
        async with httpx.AsyncClient(
            base_url=settings.api_base_url,
            cookies={SESSION_COOKIE: cookie},
            timeout=60.0,
        ) as client:
            posted = await client.post("/api/briefings")
            posted.raise_for_status()
            body = posted.json()
            print(f"api language={body.get('language')} audio={bool(body.get('audio_url'))}")
            if body.get("language") != "en-IN" or not (body.get("content") or "").strip():
                print("FAIL: POST /api/briefings")
                return 1
            url = body.get("audio_url") or audio_url
            if not url:
                print("FAIL: briefing had no audio")
                return 1
            audio = await client.get(url)
            if audio.status_code != 200 or audio.content[:4] != b"RIFF":
                print(f"FAIL: audio download {audio.status_code}")
                return 1
            print(f"audio {len(audio.content)} bytes")
    finally:
        cleanup = [sys.executable, str(Path(__file__).with_name("seed_test_emails.py")), "--cleanup"]
        await asyncio.to_thread(__import__("subprocess").run, cleanup, check=False)
        async with SessionLocal() as session:
            row = await session.get(User, user_id)
            if row is not None:
                row.default_language = previous_lang
                await session.commit()

    print("OK briefing in selected language with audio")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
