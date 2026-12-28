"""Record a 2-3 minute backup demo of pocketSaathi (F043).

Uses a signed local session cookie so the recorder does not need Google's
consent screen. Demo mail stays scoped to the pocketSaathi demo: prefix.

    uv run python scripts/record_demo_video.py
"""

from __future__ import annotations

import asyncio
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

from playwright.async_api import Browser, Page, async_playwright
from sqlalchemy import select

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db import SessionLocal  # noqa: E402
from app.models import User  # noqa: E402
from app.security import SESSION_COOKIE, sign_session  # noqa: E402

REPO = Path(__file__).resolve().parents[3]
RAW = REPO / "recordings"
SHOTS = REPO / "docs" / "screenshots"
OUT = REPO / "docs" / "demo"
BASE = "http://localhost:3000"
USER_EMAIL = "indraneelkumar3@gmail.com"
VIEW = {"width": 1280, "height": 800}

MAIL_PROMPT = "Is there anything important in my pocketSaathi demo mail this week?"
PRIYA_PROMPT = (
    "Reply to Priya that I'll join the meeting but 15 minutes late. Use only the pocketSaathi demo email."
)
BOOKS_PROMPT = "books.toscrape.com திறந்து Travel பிரிவில் முதல் மூன்று புத்தகங்களின் பெயர் மற்றும் விலையை சொல்."


async def user_id() -> uuid.UUID:
    async with SessionLocal() as session:
        user = await session.scalar(select(User).where(User.email == USER_EMAIL))
        if user is None:
            raise SystemExit(f"no user {USER_EMAIL}")
        return user.id


async def hide_dev_overlay(page: Page) -> None:
    await page.add_style_tag(content="nextjs-portal, [data-next-badge-root] { display: none !important; }")


async def pause(page: Page, ms: int) -> None:
    await page.wait_for_timeout(ms)


async def wait_idle(page: Page, timeout_ms: int = 90_000) -> None:
    typing = page.get_by_text("pocketSaathi is typing...")
    try:
        await typing.wait_for(state="visible", timeout=8_000)
    except Exception:
        pass
    await typing.wait_for(state="hidden", timeout=timeout_ms)


async def maybe_allow(page: Page) -> bool:
    allow = page.get_by_role("button", name="Allow once")
    try:
        await allow.first.wait_for(state="visible", timeout=12_000)
    except Exception:
        return False
    await pause(page, 2500)
    await allow.first.click()
    await wait_idle(page, 90_000)
    return True


async def send_prompt(page: Page, text: str, timeout_ms: int = 90_000) -> None:
    box = page.get_by_placeholder("Ask pocketSaathi...")
    await box.click()
    await box.fill(text)
    await pause(page, 800)
    await page.get_by_role("button", name="Send").click()
    await wait_idle(page, timeout_ms)


async def new_chat(page: Page) -> None:
    await page.get_by_role("button", name="New chat").first.click()
    await page.get_by_placeholder("Ask pocketSaathi...").wait_for(state="visible")
    await pause(page, 800)


async def dismiss_suggestions(page: Page) -> None:
    for _ in range(8):
        dismiss = page.get_by_role("button", name="Dismiss")
        if not await dismiss.count() or not await dismiss.first.is_visible():
            return
        await dismiss.first.click()
        await pause(page, 400)


async def shot(page: Page, name: str) -> None:
    SHOTS.mkdir(parents=True, exist_ok=True)
    await page.screenshot(path=str(SHOTS / name), full_page=False)


async def record_landing(browser: Browser) -> Path:
    context = await browser.new_context(
        viewport=VIEW,
        record_video_dir=str(RAW / "landing"),
        record_video_size=VIEW,
    )
    page = await context.new_page()
    await page.goto(f"{BASE}/", wait_until="networkidle")
    await hide_dev_overlay(page)
    # Signed-in cookies are absent here, so the landing page stays visible.
    await shot(page, "landing.png")
    await pause(page, 12000)
    video = page.video
    await context.close()
    assert video is not None
    return Path(await video.path())


async def record_app(browser: Browser, cookie: str) -> Path:
    context = await browser.new_context(
        viewport=VIEW,
        record_video_dir=str(RAW / "app"),
        record_video_size=VIEW,
    )
    await context.add_cookies(
        [
            {
                "name": SESSION_COOKIE,
                "value": cookie,
                "domain": "localhost",
                "path": "/",
                "httpOnly": True,
                "sameSite": "Lax",
            }
        ]
    )
    page = await context.new_page()
    await page.goto(f"{BASE}/app", wait_until="networkidle")
    await hide_dev_overlay(page)
    await page.get_by_text("Your computer").wait_for(timeout=20_000)
    await dismiss_suggestions(page)
    await new_chat(page)
    await shot(page, "app.png")
    await pause(page, 8000)

    await send_prompt(page, MAIL_PROMPT, timeout_ms=90_000)
    await shot(page, "mail-summary.png")
    await pause(page, 12000)

    await new_chat(page)
    await send_prompt(page, PRIYA_PROMPT, timeout_ms=90_000)
    await page.get_by_role("button", name="Allow once").first.wait_for(state="visible", timeout=20_000)
    await shot(page, "approval.png")
    await pause(page, 8000)
    await maybe_allow(page)
    await pause(page, 8000)

    await new_chat(page)
    await send_prompt(page, BOOKS_PROMPT, timeout_ms=120_000)
    # Browser tasks keep running after the dispatcher reply; wait for titles or prices.
    deadline = asyncio.get_event_loop().time() + 120
    while asyncio.get_event_loop().time() < deadline:
        body = await page.inner_text("body")
        if "£" in body or "A Light in the Attic" in body or "Sapiens" in body:
            break
        allow = page.get_by_role("button", name="Allow once")
        if await allow.count() and await allow.first.is_visible():
            await maybe_allow(page)
        reply = page.get_by_role("button", name="Reply")
        if await reply.count() and await reply.first.is_visible():
            # Stuck-scroll pause: nudge the agent instead of leaving the card hanging.
            await page.get_by_placeholder("Ask pocketSaathi...").fill(
                "Continue and read the first three Travel titles and prices."
            )
            await page.get_by_role("button", name="Send").click()
            await wait_idle(page, 60_000)
        await pause(page, 2000)
    await pause(page, 8000)
    await page.get_by_role("button", name="Task").click()
    await pause(page, 6000)
    await shot(page, "computer-task.png")
    await page.get_by_role("button", name="Computer").click()
    await pause(page, 5000)

    jobs = page.locator("section").filter(has=page.locator("h3", has_text="Jobs"))
    await jobs.get_by_role("button", name="Memories").click()
    await page.get_by_role("heading", name="Jobs memories").wait_for(timeout=10_000)
    await page.get_by_text("3 years of Python and FastAPI").wait_for(timeout=10_000)
    await shot(page, "memories.png")
    await pause(page, 12000)

    await page.get_by_role("link", name="Sarvam live demo").click()
    await page.get_by_role("heading", name="Sarvam pipeline, live").wait_for()
    await hide_dev_overlay(page)
    telugu = "నా ఇమెయిల్‌లో Razorpay నుండి వచ్చిన ఇంటర్వ్యూ మెయిల్ వెతుకు"
    await page.get_by_role("button", name=telugu).click()
    running = page.get_by_text("Calling Sarvam models...")
    try:
        await running.wait_for(state="visible", timeout=5_000)
    except Exception:
        pass
    await running.wait_for(state="hidden", timeout=60_000)
    await shot(page, "sarvam-demo.png")
    await pause(page, 16000)

    video = page.video
    await context.close()
    assert video is not None
    return Path(await video.path())


def concat_mp4(parts: list[Path], dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    listing = RAW / "concat.txt"
    listing.write_text("".join(f"file '{p}'\n" for p in parts))
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(listing),
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-crf",
            "26",
            "-preset",
            "fast",
            "-movflags",
            "+faststart",
            "-an",
            str(dest),
        ],
        check=True,
    )


async def main() -> None:
    if RAW.exists():
        shutil.rmtree(RAW)
    RAW.mkdir(parents=True)
    cookie = sign_session(await user_id())
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        landing = await record_landing(browser)
        app = await record_app(browser, cookie)
        await browser.close()
    dest = OUT / "pocketsaathi-demo.mp4"
    await asyncio.to_thread(concat_mp4, [landing, app], dest)
    probe = await asyncio.to_thread(
        subprocess.check_output,
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(dest),
        ],
        text=True,
    )
    print(f"wrote {dest} duration={probe.strip()}s")


if __name__ == "__main__":
    asyncio.run(main())
