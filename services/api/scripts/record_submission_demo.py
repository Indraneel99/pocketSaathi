"""Record the hackathon submission demo on the public URL.

Shows typed Indian-language text, a spoken Hindi request, labelled email scan,
and live computer use. Session cookie is read from recordings/ps_session.

    uv run python scripts/record_submission_demo.py
"""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import time
from pathlib import Path

from playwright.async_api import Browser, Page, async_playwright

REPO = Path(__file__).resolve().parents[3]
RAW = REPO / "recordings" / "submission"
COOKIE_PATH = REPO / "recordings" / "ps_session"
VOICE_WAV = REPO / "recordings" / "voice-hi-fake.wav"
OUT = REPO / "docs" / "demo"
SHOTS = REPO / "docs" / "screenshots"
BASE = "https://35-187-241-106.sslip.io"
VIEW = {"width": 1280, "height": 800}
SESSION_COOKIE = "ps_session"

MAIL_PROMPT = "ఈ వారం నా pocketSaathi demo మెయిల్‌లో ముఖ్యమైనది ఏమైనా ఉందా?"
BOOKS_PROMPT = "books.toscrape.com திறந்து Travel பிரிவில் முதல் மூன்று புத்தகங்களின் பெயர் மற்றும் விலையை சொல்."


def cookie_value() -> str:
    value = COOKIE_PATH.read_text().strip()
    if not value:
        raise SystemExit(f"missing session cookie at {COOKIE_PATH}")
    return value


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


async def send_prompt(page: Page, text: str, timeout_ms: int = 90_000) -> None:
    box = page.get_by_placeholder("Ask pocketSaathi...")
    await box.click()
    await box.fill(text)
    await pause(page, 900)
    await page.get_by_role("button", name="Send").click()
    await wait_idle(page, timeout_ms)


async def new_chat(page: Page) -> None:
    await page.get_by_role("button", name="New chat").first.click()
    await page.get_by_placeholder("Ask pocketSaathi...").wait_for(state="visible")
    await pause(page, 800)


async def dismiss_suggestions(page: Page) -> None:
    for _ in range(16):
        dismiss = page.get_by_role("button", name="Dismiss")
        if not await dismiss.count() or not await dismiss.first.is_visible():
            return
        await dismiss.first.click()
        await pause(page, 350)


async def shot(page: Page, name: str) -> None:
    SHOTS.mkdir(parents=True, exist_ok=True)
    await page.screenshot(path=str(SHOTS / name), full_page=False)


class Marks:
    def __init__(self) -> None:
        self.t0 = time.monotonic()
        self.events: list[dict[str, float | str]] = []

    def mark(self, name: str) -> None:
        self.events.append({"name": name, "t": round(time.monotonic() - self.t0, 2)})
        print(f"mark {name} @ {self.events[-1]['t']}s", flush=True)


async def record_landing(browser: Browser) -> Path:
    context = await browser.new_context(
        viewport=VIEW,
        record_video_dir=str(RAW / "landing"),
        record_video_size=VIEW,
    )
    page = await context.new_page()
    await page.goto(f"{BASE}/", wait_until="networkidle")
    await hide_dev_overlay(page)
    await shot(page, "landing.png")
    await pause(page, 9000)
    video = page.video
    await context.close()
    assert video is not None
    return Path(await video.path())


async def ensure_voice_replies(page: Page) -> None:
    box = page.get_by_role("checkbox", name="Speak replies")
    if not await box.is_checked():
        await box.check()
        await pause(page, 400)


async def speak_hindi(page: Page) -> None:
    speak = page.get_by_role("button", name="Speak")
    await speak.click()
    stop = page.get_by_role("button", name="Stop")
    await stop.wait_for(state="visible", timeout=8_000)
    await pause(page, 2800)
    await stop.click()
    await wait_idle(page, 90_000)


async def wait_for_books(page: Page) -> None:
    deadline = asyncio.get_event_loop().time() + 150
    while asyncio.get_event_loop().time() < deadline:
        body = await page.inner_text("body")
        if "£" in body or "A Light in the Attic" in body or "Sapiens" in body:
            return
        allow = page.get_by_role("button", name="Allow once")
        if await allow.count() and await allow.first.is_visible():
            await allow.first.click()
            await wait_idle(page, 60_000)
        reply = page.get_by_role("button", name="Reply")
        if await reply.count() and await reply.first.is_visible():
            await page.get_by_placeholder("Ask pocketSaathi...").fill(
                "Continue and read the first three Travel titles and prices."
            )
            await page.get_by_role("button", name="Send").click()
            await wait_idle(page, 60_000)
        start = page.get_by_role("button", name="Start computer")
        if await start.count() and await start.first.is_visible():
            await start.first.click()
        await pause(page, 2000)
    raise SystemExit("computer task did not return Travel book titles")


async def record_app(browser: Browser, marks: Marks) -> Path:
    context = await browser.new_context(
        viewport=VIEW,
        record_video_dir=str(RAW / "app"),
        record_video_size=VIEW,
        permissions=["microphone"],
        locale="en-IN",
    )
    await context.add_cookies(
        [
            {
                "name": SESSION_COOKIE,
                "value": cookie_value(),
                "domain": "35-187-241-106.sslip.io",
                "path": "/",
                "httpOnly": True,
                "secure": True,
                "sameSite": "Lax",
            }
        ]
    )
    page = await context.new_page()
    marks.mark("app_open")
    await page.goto(f"{BASE}/app", wait_until="networkidle")
    await hide_dev_overlay(page)
    await page.get_by_text("Your computer").wait_for(timeout=20_000)
    await dismiss_suggestions(page)
    # Dismissed cards stay in the current view; reload so the demo starts clean.
    await page.goto(f"{BASE}/app", wait_until="networkidle")
    await hide_dev_overlay(page)
    await page.get_by_text("Your computer").wait_for(timeout=20_000)
    await ensure_voice_replies(page)
    await new_chat(page)
    await shot(page, "app.png")
    await pause(page, 5000)

    marks.mark("mail_typed")
    await send_prompt(page, MAIL_PROMPT, timeout_ms=90_000)
    await shot(page, "mail-summary.png")
    await pause(page, 9000)
    marks.mark("mail_done")

    await new_chat(page)
    marks.mark("speak_start")
    await speak_hindi(page)
    await pause(page, 8000)
    marks.mark("speak_done")

    await new_chat(page)
    start = page.get_by_role("button", name="Start computer")
    if await start.count() and await start.first.is_visible():
        marks.mark("computer_start")
        await start.first.click()
        await page.get_by_text("Ready").wait_for(timeout=90_000)
        await pause(page, 2500)
    marks.mark("books_typed")
    await send_prompt(page, BOOKS_PROMPT, timeout_ms=120_000)
    await wait_for_books(page)
    await pause(page, 5000)
    await page.get_by_role("button", name="Task").click()
    await pause(page, 5000)
    await shot(page, "computer-task.png")
    await page.get_by_role("button", name="Computer").click()
    iframe = page.locator("iframe[title='Live view of your computer']")
    try:
        await iframe.wait_for(state="visible", timeout=15_000)
    except Exception:
        pass
    await pause(page, 8000)
    marks.mark("books_done")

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
            "23",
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
    if not VOICE_WAV.exists():
        raise SystemExit(f"missing fake mic audio {VOICE_WAV}")
    marks = Marks()
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            headless=True,
            args=[
                "--use-fake-ui-for-media-stream",
                "--use-fake-device-for-media-stream",
                f"--use-file-for-fake-audio-capture={VOICE_WAV}%noloop",
            ],
        )
        landing = await record_landing(browser)
        app = await record_app(browser, marks)
        await browser.close()
    raw_out = RAW / "raw.mp4"
    await asyncio.to_thread(concat_mp4, [landing, app], raw_out)
    (RAW / "marks.json").write_text(json.dumps(marks.events, indent=2))
    print(f"wrote {raw_out}")


if __name__ == "__main__":
    asyncio.run(main())
