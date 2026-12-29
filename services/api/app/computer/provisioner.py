"""Lifecycle of the per-user agent computer (one Docker container + profile volume per user)."""

import asyncio
import contextlib
import json
import logging
import os
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import docker
import httpx
import websockets
from docker.errors import APIError, DockerException, ImageNotFound, NotFound
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.computer.connect import computer_http, rewrite_debugger_url
from app.computer.status import publish_computer
from app.config import get_settings
from app.db import SessionLocal
from app.models import Computer

log = logging.getLogger(__name__)

CDP_CONTAINER_PORT = "9223/tcp"
NOVNC_CONTAINER_PORT = "6080/tcp"
LABEL = "pocketsaathi.computer"
START_TIMEOUT_SECONDS = 90.0

_locks: dict[uuid.UUID, asyncio.Lock] = {}
_background: set[asyncio.Task[None]] = set()


class ComputerError(Exception):
    pass


def _docker() -> docker.DockerClient:
    # Docker Desktop on macOS exposes its socket under ~/.docker/run; the SDK doesn't read contexts.
    if "DOCKER_HOST" not in os.environ:
        desktop_sock = Path.home() / ".docker/run/docker.sock"
        if desktop_sock.exists():
            return docker.DockerClient(base_url=f"unix://{desktop_sock}")
    return docker.from_env()


def _names(user_id: uuid.UUID) -> tuple[str, str]:
    short = user_id.hex[:12]
    return f"pocketsaathi-computer-{short}", f"pocketsaathi-profile-{short}"


def _ensure_network(client: docker.DockerClient) -> None:
    name = get_settings().computer_network
    if not client.networks.list(names=[name]):
        # enable_icc=false: computers can reach the internet but not each other.
        client.networks.create(
            name,
            driver="bridge",
            options={"com.docker.network.bridge.enable_icc": "false"},
        )


def _current_container(client: docker.DockerClient, name: str) -> Any | None:
    """The user's container, or None if missing. A container built from an older image is
    removed so image fixes reach existing users; the profile volume is kept."""
    try:
        container = client.containers.get(name)
    except NotFound:
        return None
    try:
        latest = client.images.get(get_settings().computer_image).id
    except ImageNotFound:
        return container
    # Compare ids as strings: resolving an untagged old image can itself raise NotFound.
    if container.attrs.get("Image") == latest:
        return container
    log.info("Recreating %s on the rebuilt image", name)
    container.remove(force=True)
    for _ in range(50):
        try:
            client.containers.get(name)
        except NotFound:
            return None
        time.sleep(0.2)
    raise ComputerError(f"Old container {name} could not be removed")


def _start_container(user_id: uuid.UUID) -> tuple[str, int, int]:
    """Create/start the container (blocking). Returns (container_id, cdp_port, novnc_port)."""
    s = get_settings()
    client = _docker()
    container_name, volume_name = _names(user_id)
    _ensure_network(client)

    try:
        client.volumes.get(volume_name)
    except NotFound:
        client.volumes.create(volume_name, labels={LABEL: str(user_id)})

    container = _current_container(client, container_name)
    if container is not None and container.status != "running":
        container.start()
    if container is None:
        try:
            container = client.containers.run(
                s.computer_image,
                name=container_name,
                detach=True,
                labels={LABEL: str(user_id)},
                network=s.computer_network,
                volumes={volume_name: {"bind": "/profile", "mode": "rw"}},
                ports={
                    CDP_CONTAINER_PORT: (s.computer_publish_host, None),
                    NOVNC_CONTAINER_PORT: (s.computer_publish_host, None),
                },
                nano_cpus=int(s.computer_cpu_limit * 1e9),
                mem_limit=s.computer_memory_limit,
                shm_size="512m",
                restart_policy={"Name": "no"},
            )
        except ImageNotFound as e:
            raise ComputerError(
                f"Image {s.computer_image} not found. Build it: docker build -t {s.computer_image} sandbox/computer"
            ) from e

    container.reload()
    ports = container.attrs["NetworkSettings"]["Ports"]
    cdp = int(ports[CDP_CONTAINER_PORT][0]["HostPort"])
    novnc = int(ports[NOVNC_CONTAINER_PORT][0]["HostPort"])
    return container.id, cdp, novnc


def _stop_container(container_name: str) -> None:
    try:
        _docker().containers.get(container_name).stop(timeout=5)
    except NotFound:
        pass


def _remove_all(user_id: uuid.UUID) -> None:
    client = _docker()
    container_name, volume_name = _names(user_id)
    try:
        client.containers.get(container_name).remove(force=True)
    except NotFound:
        pass
    try:
        client.volumes.get(volume_name).remove(force=True)
    except NotFound:
        pass


async def _wait_for_cdp(port: int, wait_seconds: float = 60.0) -> None:
    deadline = asyncio.get_running_loop().time() + wait_seconds
    async with httpx.AsyncClient(timeout=2.0) as http:
        while asyncio.get_running_loop().time() < deadline:
            try:
                r = await http.get(computer_http(port, "/json/version"))
                if r.status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            await asyncio.sleep(0.5)
    raise ComputerError("Browser in the computer did not become ready in time")


async def _get_or_create_row(session: AsyncSession, user_id: uuid.UUID) -> Computer:
    row = await session.scalar(select(Computer).where(Computer.user_id == user_id))
    if row is None:
        container_name, volume_name = _names(user_id)
        row = Computer(user_id=user_id, container_name=container_name, volume_name=volume_name)
        session.add(row)
        await session.flush()
    return row


async def ensure_computer(session: AsyncSession, user_id: uuid.UUID) -> Computer:
    """Start the user's computer if needed and wait until its browser is reachable."""
    lock = _locks.setdefault(user_id, asyncio.Lock())
    async with lock:
        row = await _get_or_create_row(session, user_id)
        row.status = "starting"
        row.last_error = None
        await session.commit()
        publish_computer(row, user_id)
        try:
            container_id, cdp, novnc = await asyncio.wait_for(
                asyncio.to_thread(_start_container, user_id), START_TIMEOUT_SECONDS
            )
            await _wait_for_cdp(cdp)
        except TimeoutError as e:
            row.status = "error"
            row.last_error = "Computer start timed out"
            await session.commit()
            publish_computer(row, user_id)
            raise ComputerError(row.last_error) from e
        except (ComputerError, APIError, docker.errors.DockerException) as e:
            row.status = "error"
            row.last_error = str(e)
            await session.commit()
            publish_computer(row, user_id)
            raise ComputerError(str(e)) from e
        row.container_id = container_id
        row.cdp_port = cdp
        row.novnc_port = novnc
        row.status = "ready"
        row.last_active_at = datetime.now(UTC)
        await session.commit()
        publish_computer(row, user_id)
        return row


def ensure_computer_background(user_id: uuid.UUID) -> None:
    """Fire-and-forget start. Sign-in does not call this; a task or Start computer does."""

    async def run() -> None:
        async with SessionLocal() as session:
            try:
                await ensure_computer(session, user_id)
            except ComputerError:
                log.exception("Provisioning computer for %s failed", user_id)

    task = asyncio.create_task(run())
    _background.add(task)
    task.add_done_callback(_background.discard)


async def touch(session: AsyncSession, user_id: uuid.UUID) -> None:
    row = await session.scalar(select(Computer).where(Computer.user_id == user_id))
    if row:
        row.last_active_at = datetime.now(UTC)
        await session.commit()


async def user_in_control(session: AsyncSession, user_id: uuid.UUID) -> bool:
    # A column select always reads the database; a loaded Computer row could be stale.
    since = await session.scalar(select(Computer.user_control_since).where(Computer.user_id == user_id))
    return since is not None


async def set_user_control(session: AsyncSession, user_id: uuid.UUID, on: bool) -> Computer | None:
    row = await session.scalar(select(Computer).where(Computer.user_id == user_id))
    if row is None:
        return None
    row.user_control_since = datetime.now(UTC) if on else None
    row.last_active_at = datetime.now(UTC)
    await session.commit()
    return row


async def _close_browser_gracefully(cdp_port: int) -> None:
    """Chromium only flushes cookies to disk periodically or on clean exit; a container stop
    kills it too fast, so logins would be lost. Ask it to quit first."""
    try:
        async with httpx.AsyncClient(timeout=3.0) as http:
            ws_url = rewrite_debugger_url(
                (await http.get(computer_http(cdp_port, "/json/version"))).json()["webSocketDebuggerUrl"],
                cdp_port,
            )
        async with websockets.connect(ws_url, max_size=None) as ws:
            await ws.send(json.dumps({"id": 1, "method": "Browser.close"}))
            with contextlib.suppress(TimeoutError, websockets.ConnectionClosed):
                await asyncio.wait_for(ws.recv(), timeout=5)
        await asyncio.sleep(1.5)
    except (httpx.HTTPError, OSError, KeyError, ValueError, websockets.WebSocketException):
        log.warning("Graceful browser close failed on port %s", cdp_port, exc_info=True)


async def stop_computer(session: AsyncSession, row: Computer) -> None:
    if row.cdp_port:
        await _close_browser_gracefully(row.cdp_port)
    await asyncio.to_thread(_stop_container, row.container_name)
    row.status = "stopped"
    row.cdp_port = None
    row.novnc_port = None
    row.user_control_since = None
    await session.commit()
    publish_computer(row, row.user_id)


async def delete_computer(session: AsyncSession, user_id: uuid.UUID) -> None:
    await asyncio.to_thread(_remove_all, user_id)
    row = await session.scalar(select(Computer).where(Computer.user_id == user_id))
    if row:
        await session.delete(row)
        await session.commit()


# Held while a task still needs the page, including a pause for approval or the user.
HOLD_STATUSES = ("queued", "running", "waiting_approval", "waiting_user")
# A waiting task still needs the page the user is about to answer on.
REAPER_HOLD_STATUSES = ("queued", "running", "waiting_approval", "waiting_user")


async def _computer_task_active(session: AsyncSession, user_id: uuid.UUID, statuses: tuple[str, ...]) -> bool:
    from app.models import Task
    from app.worker.base import KINDS

    kinds = [name for name, kind in KINDS.items() if kind.uses_computer]
    if not kinds:
        return False
    found = await session.scalar(
        select(Task.id)
        .where(Task.user_id == user_id, Task.kind.in_(kinds), Task.status.in_(statuses))
        .limit(1)
    )
    return found is not None


async def release_after_computer_task(
    session: AsyncSession, user_id: uuid.UUID, kind_name: str, status: str
) -> None:
    """After a computer task ends. Cancel stops now; done and failed leave a short session.

    Other task kinds leave the computer alone. The idle reaper stops a finished session.
    """
    from app.worker.base import KINDS

    kind = KINDS.get(kind_name)
    if kind is None or not kind.uses_computer:
        return
    if status == "cancelled":
        await release_computer_if_idle(session, user_id)
        return
    await touch(session, user_id)


async def release_computer_if_idle(session: AsyncSession, user_id: uuid.UUID) -> None:
    """Stop the computer when no task needs it and the user has not taken over.

    The profile volume stays, so the next start is the same browser session.
    """
    if await user_in_control(session, user_id):
        return
    if await _computer_task_active(session, user_id, HOLD_STATUSES):
        return
    row = await session.scalar(select(Computer).where(Computer.user_id == user_id))
    if row is None or row.status != "ready":
        return
    await stop_computer(session, row)


async def reap_idle_once() -> int:
    """Stop computers idle longer than COMPUTER_IDLE_MINUTES. Returns how many were stopped.

    Skips a computer the user is driving, and one with a queued, running, or waiting
    browser task. A finished session is stopped after the idle window; the next start
    uses the same profile.
    """
    cutoff = datetime.now(UTC) - timedelta(minutes=get_settings().computer_idle_minutes)
    stopped = 0
    async with SessionLocal() as session:
        rows = (
            await session.scalars(
                select(Computer).where(Computer.status == "ready", Computer.last_active_at < cutoff)
            )
        ).all()
        for row in rows:
            if row.user_control_since is not None:
                continue
            if await _computer_task_active(session, row.user_id, REAPER_HOLD_STATUSES):
                continue
            try:
                await stop_computer(session, row)
                stopped += 1
            except DockerException as e:
                # Daemon gone (e.g. Docker Desktop quit): nothing is running, so the row is stale.
                log.warning("Docker unavailable, marking %s stopped: %s", row.container_name, e)
                row.status = "stopped"
                row.cdp_port = None
                row.novnc_port = None
                row.user_control_since = None
                await session.commit()
                publish_computer(row, row.user_id)
            except Exception:
                log.exception("Failed to stop idle computer %s", row.container_name)
    return stopped


async def idle_reaper_loop(interval_seconds: int = 60) -> None:
    while True:
        try:
            n = await reap_idle_once()
            if n:
                log.info("Stopped %d idle computers", n)
        except Exception:
            log.exception("Idle reaper iteration failed")
        await asyncio.sleep(interval_seconds)
