"""Live F028 check: TTS a short prompt in each language, upload as a voice note, wait for a reply.

uv run python scripts/voice_check.py
"""

from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

import httpx
from sqlalchemy import select

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import get_settings  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.models import Chat, User  # noqa: E402
from app.sarvam import get_sarvam  # noqa: E402
from app.security import SESSION_COOKIE, sign_session  # noqa: E402

PROMPTS = {
    "en-IN": "What is on my calendar tomorrow?",
    "hi-IN": "कल मेरा कैलेंडर क्या है?",
    "te-IN": "రేపు నా క్యాలెండర్ ఏమిటి?",
    "ta-IN": "நாளை என் நாட்காட்டி என்ன?",
}


async def main() -> int:
    async with SessionLocal() as session:
        user = await session.scalar(select(User).order_by(User.created_at).limit(1))
        assert user is not None, "sign in first"
        chat = Chat(user_id=user.id, title="voice check", kind="user")
        session.add(chat)
        await session.commit()
        await session.refresh(chat)
        cookie = sign_session(user.id)
        chat_id = chat.id

    settings = get_settings()
    sarvam = get_sarvam()
    ok = 0
    async with httpx.AsyncClient(
        base_url=settings.api_base_url,
        cookies={SESSION_COOKIE: cookie},
        timeout=60.0,
    ) as client:
        for lang, text in PROMPTS.items():
            wav = await sarvam.tts(text, lang)
            started = time.monotonic()
            r = await client.post(
                f"/api/chats/{chat_id}/voice",
                files={"audio": ("voice.wav", wav, "audio/wav")},
            )
            r.raise_for_status()
            msg = r.json()
            print(f"{lang} transcript ({msg['language']}): {msg['content']}")
            audio = await client.get(msg["audio_url"])
            if audio.status_code != 200 or not audio.content:
                print(f"FAIL: audio missing for {lang}")
                return 1
            reply = None
            for _ in range(40):
                await asyncio.sleep(0.5)
                msgs = (await client.get(f"/api/chats/{chat_id}/messages")).json()
                assistants = [m for m in msgs if m["role"] == "assistant"]
                if len(assistants) >= ok + 1:
                    reply = assistants[-1]
                    break
            elapsed = time.monotonic() - started
            if reply is None:
                print(f"FAIL: no reply for {lang}")
                return 1
            print(f"  reply ({reply['language']}, {elapsed:.1f}s): {reply['content']}")
            if reply["language"] != lang:
                print(f"FAIL: expected reply in {lang}")
                return 1
            ok += 1
    print(f"OK {ok}/4")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
