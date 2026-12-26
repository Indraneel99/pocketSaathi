import asyncio
import logging

import httpx
import websockets
from fastapi import (
    APIRouter,
    Cookie,
    Depends,
    HTTPException,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import current_user
from app.computer.provisioner import (
    ComputerError,
    ensure_computer,
    stop_computer,
    touch,
)
from app.config import get_settings
from app.db import SessionLocal, get_session
from app.models import Computer, User
from app.security import SESSION_COOKIE, read_session

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/computer", tags=["computer"])


class ComputerOut(BaseModel):
    status: str
    vnc_url: str | None
    last_error: str | None


def _vnc_url(view_only: bool = True) -> str:
    base = get_settings().api_base_url.rstrip("/")
    return (
        f"{base}/api/computer/vnc/vnc.html?path=api/computer/vnc/websockify"
        f"&autoconnect=1&resize=scale&reconnect=1&view_only={1 if view_only else 0}"
    )


@router.get("", response_model=ComputerOut)
async def get_computer(
    user: User = Depends(current_user), session: AsyncSession = Depends(get_session)
) -> ComputerOut:
    row = await session.scalar(select(Computer).where(Computer.user_id == user.id))
    if row is None:
        return ComputerOut(status="none", vnc_url=None, last_error=None)
    return ComputerOut(
        status=row.status,
        vnc_url=_vnc_url() if row.status == "ready" else None,
        last_error=row.last_error,
    )


@router.post("/start", response_model=ComputerOut)
async def start_computer(
    user: User = Depends(current_user), session: AsyncSession = Depends(get_session)
) -> ComputerOut:
    try:
        row = await ensure_computer(session, user.id)
    except ComputerError as e:
        raise HTTPException(503, str(e)) from e
    return ComputerOut(status=row.status, vnc_url=_vnc_url(), last_error=None)


@router.post("/restart", response_model=ComputerOut)
async def restart_computer(
    user: User = Depends(current_user), session: AsyncSession = Depends(get_session)
) -> ComputerOut:
    row = await session.scalar(select(Computer).where(Computer.user_id == user.id))
    if row is not None and row.status == "ready":
        await stop_computer(session, row)
    return await start_computer(user, session)


async def _novnc_port(user: User, session: AsyncSession) -> int:
    row = await session.scalar(select(Computer).where(Computer.user_id == user.id))
    if row is None or row.status != "ready" or not row.novnc_port:
        raise HTTPException(409, "Computer is not running")
    return row.novnc_port


@router.get("/vnc/{path:path}")
async def vnc_static(
    path: str,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
) -> Response:
    """Serve noVNC's web client from the user's container, so container ports are never public."""
    port = await _novnc_port(user, session)
    async with httpx.AsyncClient(timeout=10.0) as http:
        r = await http.get(f"http://127.0.0.1:{port}/{path}")
    headers = {k: v for k, v in r.headers.items() if k.lower() in ("content-type", "cache-control")}
    return Response(content=r.content, status_code=r.status_code, headers=headers)


@router.websocket("/vnc/websockify")
async def vnc_websocket(
    ws: WebSocket, ps_session: str | None = Cookie(default=None, alias=SESSION_COOKIE)
) -> None:
    user_id = read_session(ps_session)
    if user_id is None:
        await ws.close(code=4401)
        return
    async with SessionLocal() as session:
        row = await session.scalar(select(Computer).where(Computer.user_id == user_id))
        port = row.novnc_port if row and row.status == "ready" else None
        if port:
            await touch(session, user_id)
    if not port:
        await ws.close(code=4409)
        return

    requested = ws.headers.get("sec-websocket-protocol", "")
    subprotocol = "binary" if "binary" in requested else None
    await ws.accept(subprotocol=subprotocol)
    try:
        async with websockets.connect(
            f"ws://127.0.0.1:{port}/websockify",
            subprotocols=[websockets.Subprotocol("binary")],
            max_size=None,
        ) as upstream:

            async def client_to_upstream() -> None:
                while True:
                    msg = await ws.receive()
                    if msg["type"] == "websocket.disconnect":
                        await upstream.close()
                        return
                    data = msg.get("bytes") if msg.get("bytes") is not None else msg.get("text")
                    if data is not None:
                        await upstream.send(data)

            async def upstream_to_client() -> None:
                async for data in upstream:
                    if isinstance(data, bytes):
                        await ws.send_bytes(data)
                    else:
                        await ws.send_text(data)

            tasks = [
                asyncio.create_task(client_to_upstream()),
                asyncio.create_task(upstream_to_client()),
            ]
            _, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for t in pending:
                t.cancel()
    except (WebSocketDisconnect, websockets.ConnectionClosed, OSError):
        pass
    finally:
        try:
            await ws.close()
        except RuntimeError:
            pass
