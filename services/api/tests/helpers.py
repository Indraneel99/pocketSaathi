from typing import Any

from app.sarvam.client import ChatResult, ToolCall
from app.tools.base import ToolContext, ToolError


class Recorder:
    """Tool handler that records its calls."""

    def __init__(self, result: Any = None, error: str | None = None):
        self.calls: list[dict[str, Any]] = []
        self.result = result if result is not None else {"done": True}
        self.error = error

    async def __call__(self, ctx: ToolContext, args: dict[str, Any]) -> Any:
        self.calls.append(args)
        if self.error:
            raise ToolError(self.error)
        return self.result


async def no_preview(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "test"}


def tool_call(name: str, args: dict[str, Any], call_id: str) -> ChatResult:
    import json

    raw = json.dumps(args)
    return ChatResult(
        content=None,
        tool_calls=[ToolCall(id=call_id, name=name, arguments=args, raw_arguments=raw)],
        finish_reason="tool_calls",
    )


def text(content: str) -> ChatResult:
    return ChatResult(content=content, tool_calls=[], finish_reason="stop")


class FakeSarvam:
    """Returns scripted chat results and records the messages it was sent."""

    def __init__(self, script: list[ChatResult]):
        self.script = list(script)
        self.seen: list[list[dict[str, Any]]] = []

    async def chat(self, messages: Any, **kwargs: Any) -> ChatResult:
        self.seen.append(list(messages))
        if not self.script:
            raise AssertionError("FakeSarvam ran out of scripted replies")
        return self.script.pop(0)
