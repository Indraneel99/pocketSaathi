"""Computer connect URLs for local API vs API-in-Docker (F042)."""

from app.computer.connect import computer_http, computer_ws, rewrite_debugger_url
from app.config import get_settings


def test_default_computer_urls_use_localhost():
    assert computer_http(9223, "/json/version") == "http://127.0.0.1:9223/json/version"
    assert computer_ws(6080, "/websockify") == "ws://127.0.0.1:6080/websockify"


def test_rewrite_debugger_url_uses_published_port(monkeypatch):
    monkeypatch.setattr(get_settings(), "computer_host", "host.docker.internal")
    monkeypatch.setattr("app.computer.connect.socket.gethostbyname", lambda host: "192.168.65.254")
    rewritten = rewrite_debugger_url("ws://127.0.0.1:9222/devtools/browser/abc", 55001)
    assert rewritten == "ws://192.168.65.254:55001/devtools/browser/abc"
    assert computer_http(55001) == "http://192.168.65.254:55001"
