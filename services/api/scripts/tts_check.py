"""Live F029 check: Bulbul speaks a short reply in each language, then a chat reply gets audio.

uv run python scripts/tts_check.py
"""

from __future__ import annotations

import asyncio
import io
import sys
import time
import wave
from pathlib import Path

import httpx
from sqlalchemy import select

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import get_settings  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.models import User  # noqa: E402
from app.sarvam import get_sarvam  # noqa: E402
from app.security import SESSION_COOKIE, sign_session  # noqa: E402
from app.voice.speak import chunk_text, concat_wavs  # noqa: E402

REPLIES = {
    "en-IN": "You have a team standup tomorrow at ten in the morning.",
    "hi-IN": "कल सुबह दस बजे आपकी टीम स्टैंडअप मीटिंग है।",
    "te-IN": "రేపు ఉదయం పది గంటలకు మీ టీమ్ స్టాండప్ మీటింగ్ ఉంది.",
    "ta-IN": "நாளை காலை பத்து மணிக்கு உங்கள் குழு ஸ்டாண்ட்அப் கூட்டம் உள்ளது.",
}


def _wav_ok(blob: bytes) -> tuple[int, int]:
    with wave.open(io.BytesIO(blob), "rb") as src:
        return src.getnframes(), src.getframerate()


async def main() -> int:
    settings = get_settings()
    sarvam = get_sarvam()
    for lang, text in REPLIES.items():
        speaker = settings.language_voices.get(lang)
        started = time.monotonic()
        wav = await sarvam.tts(text, lang)
        frames, rate = _wav_ok(wav)
        elapsed = time.monotonic() - started
        if frames <= 0:
            print(f"FAIL: empty TTS for {lang}")
            return 1
        print(f"{lang} speaker={speaker} {frames} frames @ {rate} Hz in {elapsed:.1f}s")

    long = "Please check the calendar. " * 120
    chunks = chunk_text(long)
    if len(chunks) < 2:
        print("FAIL: long reply was not chunked")
        return 1
    parts = [await sarvam.tts(chunk, "en-IN") for chunk in chunks]
    joined = concat_wavs(parts)
    frames, _rate = _wav_ok(joined)
    print(f"chunked {len(chunks)} parts -> {frames} frames")

    async with SessionLocal() as session:
        user = await session.scalar(select(User).order_by(User.created_at).limit(1))
        assert user is not None, "sign in first"
        previous = user.voice_replies
        user.voice_replies = True
        await session.commit()
        cookie = sign_session(user.id)
        user_id = user.id

    try:
        async with httpx.AsyncClient(
            base_url=settings.api_base_url,
            cookies={SESSION_COOKIE: cookie},
            timeout=90.0,
        ) as client:
            chat = (await client.post("/api/chats", json={"title": "tts check"})).json()
            started = time.monotonic()
            posted = await client.post(
                f"/api/chats/{chat['id']}/messages",
                json={"content": "Say hello in one short English sentence."},
            )
            posted.raise_for_status()
            reply = None
            for _ in range(60):
                await asyncio.sleep(0.5)
                msgs = (await client.get(f"/api/chats/{chat['id']}/messages")).json()
                assistants = [m for m in msgs if m["role"] == "assistant" and m.get("content")]
                if assistants and assistants[-1].get("audio_url"):
                    reply = assistants[-1]
                    break
            elapsed = time.monotonic() - started
            if reply is None:
                print("FAIL: assistant reply had no audio_url")
                return 1
            audio = await client.get(reply["audio_url"])
            if audio.status_code != 200 or audio.content[:4] != b"RIFF":
                print(f"FAIL: audio download {audio.status_code}")
                return 1
            print(f"chat reply audio {len(audio.content)} bytes in {elapsed:.1f}s: {reply['content']}")
    finally:
        async with SessionLocal() as session:
            row = await session.get(User, user_id)
            if row is not None:
                row.voice_replies = previous
                await session.commit()

    print("OK 4/4 languages + chunked join + chat reply audio")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
