import asyncio
from typing import Any

from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from app.tools.base import ToolContext, ToolError


async def gmail(ctx: ToolContext) -> Any:
    return build("gmail", "v1", credentials=await ctx.google(), cache_discovery=False)


async def calendar(ctx: ToolContext) -> Any:
    return build("calendar", "v3", credentials=await ctx.google(), cache_discovery=False)


async def execute(request: Any) -> Any:
    """Run a googleapiclient request off the event loop, mapping HTTP errors to ToolError."""
    try:
        return await asyncio.to_thread(request.execute)
    except HttpError as e:
        reason = e.reason if hasattr(e, "reason") else str(e)
        if e.resp.status == 404:
            raise ToolError(f"Not found ({reason}). Check the id.") from e
        raise ToolError(f"Google API error {e.resp.status}: {reason}") from e
