"""URLs the API uses to reach a user's computer (CDP and noVNC)."""

import socket
from urllib.parse import urlparse, urlunparse

from app.config import get_settings


def computer_connect_host() -> str:
    """Return a host Chromium CDP will accept.

    Chrome rejects DevTools HTTP requests whose Host header is a DNS name other
    than localhost. Production sets COMPUTER_HOST=host.docker.internal, so
    resolve that name to an IP before connecting.
    """
    host = get_settings().computer_host
    if host in {"127.0.0.1", "localhost", "::1"}:
        return host
    try:
        return socket.gethostbyname(host)
    except OSError:
        return host


def computer_http(port: int, path: str = "") -> str:
    if path and not path.startswith("/"):
        path = f"/{path}"
    return f"http://{computer_connect_host()}:{port}{path}"


def computer_ws(port: int, path: str = "") -> str:
    if path and not path.startswith("/"):
        path = f"/{path}"
    return f"ws://{computer_connect_host()}:{port}{path}"


def rewrite_debugger_url(ws_url: str, port: int) -> str:
    """Chromium often advertises ws://127.0.0.1:9222/...; reach it through the published port."""
    parsed = urlparse(ws_url)
    rewritten = parsed._replace(netloc=f"{computer_connect_host()}:{port}")
    return urlunparse(rewritten)
