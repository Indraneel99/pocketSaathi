"""Turn Gmail API message payloads into compact plain text for the model."""

import base64
import re
from html import unescape
from html.parser import HTMLParser
from typing import Any

BODY_CHARS = 3000

_BLOCK_TAGS = {"p", "div", "br", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6", "table", "section"}
_SKIP_TAGS = {"script", "style", "head", "title"}
_QUOTE_START = re.compile(
    r"^(On .{5,200}wrote:|-{2,}\s*Original Message\s*-{2,}|-{5,} Forwarded message -{5,}|From: .+)$",
    re.IGNORECASE,
)


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIP_TAGS:
            self._skip += 1
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP_TAGS and self._skip:
            self._skip -= 1
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


def html_to_text(html: str) -> str:
    p = _TextExtractor()
    p.feed(html)
    p.close()
    return unescape("".join(p.parts))


def _decode(data: str) -> str:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", errors="replace")


def headers(payload: dict[str, Any]) -> dict[str, str]:
    return {h["name"].lower(): h["value"] for h in payload.get("headers", [])}


def extract_body(payload: dict[str, Any]) -> str:
    plain: list[str] = []
    html: list[str] = []

    def walk(part: dict[str, Any]) -> None:
        if part.get("filename"):
            return
        mime = part.get("mimeType", "")
        data = (part.get("body") or {}).get("data")
        if data and mime == "text/plain":
            plain.append(_decode(data))
        elif data and mime == "text/html":
            html.append(_decode(data))
        for sub in part.get("parts") or []:
            walk(sub)

    walk(payload)
    text = "\n".join(plain) if plain else html_to_text("\n".join(html))
    return text


def strip_quoted(text: str) -> str:
    """Drop the quoted history below a reply so threads don't repeat themselves."""
    out: list[str] = []
    for line in text.splitlines():
        s = line.strip()
        if _QUOTE_START.match(s) and out:
            break
        if s.startswith(">"):
            continue
        out.append(line.rstrip())
    return "\n".join(out)


def compact(text: str, limit: int = BODY_CHARS) -> str:
    text = re.sub(r"[ \t\u00a0]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text).strip()
    return text if len(text) <= limit else text[:limit] + " ...(truncated)"


def readable_body(payload: dict[str, Any], limit: int = BODY_CHARS) -> str:
    return compact(strip_quoted(extract_body(payload)), limit)
