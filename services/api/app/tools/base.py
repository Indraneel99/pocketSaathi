"""Tool registry. Tools are only ever run by app.agent.policy_gate, never directly."""

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from google.oauth2.credentials import Credentials
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.google import get_google_credentials
from app.models import User


class Risk(StrEnum):
    READ = "read"
    INTERNAL = "internal"
    EXTERNAL = "external"


class ToolError(Exception):
    """An expected failure; the message is returned to the model so it can recover."""


@dataclass
class ToolContext:
    session: AsyncSession
    user: User
    chat_id: uuid.UUID | None = None
    task_id: uuid.UUID | None = None
    language: str = "en-IN"
    # The live app.computer.browser.Browser when a browser task runs the tool.
    browser: Any = field(default=None, repr=False)
    _creds: Credentials | None = field(default=None, repr=False)

    async def google(self) -> Credentials:
        if self._creds is None or not self._creds.valid:
            self._creds = await get_google_credentials(self.session, self.user)
        return self._creds


Handler = Callable[[ToolContext, dict[str, Any]], Awaitable[Any]]
Previewer = Callable[[ToolContext, dict[str, Any]], Awaitable[dict[str, Any]]]


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]
    risk: Risk
    handler: Handler
    # Builds the approval-card preview (exact draft, event details) for external tools.
    preview: Previewer | None = None
    # The tool shows something to the user and the dispatcher turn stops (ask_user, request_access).
    ends_turn: bool = False
    # False for tools only task handlers call through the gate (e.g. browser_action).
    for_dispatcher: bool = True

    def spec(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }

    def missing_args(self, args: dict[str, Any]) -> list[str]:
        return [k for k in self.parameters.get("required", []) if args.get(k) in (None, "")]


REGISTRY: dict[str, Tool] = {}


def register(tool: Tool) -> Tool:
    if tool.name in REGISTRY:
        raise ValueError(f"Tool {tool.name} registered twice")
    REGISTRY[tool.name] = tool
    return tool


def obj(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": required or []}
