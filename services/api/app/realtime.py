import asyncio
import contextlib

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.config import get_settings
from app.db import SessionLocal
from app.events import bus
from app.models import User
from app.security import SESSION_COOKIE, read_session

router = APIRouter()


@router.websocket("/api/ws")
async def events_ws(ws: WebSocket) -> None:
    """One socket per browser tab; pushes every event for the signed-in user."""
    # Cookies ride along on cross-site websocket handshakes, so check the origin explicitly.
    origin = ws.headers.get("origin")
    if origin and origin.rstrip("/") not in {
        get_settings().web_origin.rstrip("/"),
        get_settings().api_base_url.rstrip("/"),
    }:
        await ws.close(code=4403)
        return
    user_id = read_session(ws.cookies.get(SESSION_COOKIE))
    if user_id is not None:
        async with SessionLocal() as session:
            if await session.get(User, user_id) is None:
                user_id = None
    if user_id is None:
        await ws.close(code=4401)
        return

    await ws.accept()
    queue = bus.subscribe(user_id)

    async def pump() -> None:
        while True:
            event = await queue.get()
            await ws.send_text(event.model_dump_json())

    async def drain() -> None:
        while True:
            await ws.receive_text()

    tasks = [asyncio.create_task(pump()), asyncio.create_task(drain())]
    try:
        await ws.send_text('{"type":"hello","data":{}}')
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        for t in tasks:
            t.cancel()
        bus.unsubscribe(user_id, queue)
        with contextlib.suppress(RuntimeError):
            await ws.close()
