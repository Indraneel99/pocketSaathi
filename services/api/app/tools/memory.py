from typing import Any

from app.memory.extractor import save_fact
from app.memory.retrieve import search_memories
from app.tools.base import Risk, Tool, ToolContext, ToolError, obj, register


async def memory_save(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    fact = (args.get("fact") or "").strip()
    folder = (args.get("folder") or "Profile").strip()
    if not fact:
        raise ToolError("fact is required")
    memory = await save_fact(
        ctx.session,
        ctx.user,
        content=fact,
        type_="profile" if folder.lower() == "profile" else "preference",
        folder_name=folder,
        source="chat",
        source_ref=str(ctx.chat_id) if ctx.chat_id else None,
    )
    if memory is None:
        raise ToolError("That fact was empty or looked like a secret, so it was not saved.")
    return {"saved": True, "id": str(memory.id), "folder": folder, "content": memory.content}


async def memory_search(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    query = (args.get("query") or "").strip()
    if not query:
        raise ToolError("query is required")
    folder = (args.get("folder") or "").strip() or None
    facts = await search_memories(ctx.session, ctx.user, query, folder)
    return {"facts": facts}


register(
    Tool(
        name="memory_save",
        description=(
            "Save a durable fact about the user when they ask you to remember something, "
            "or when they state a lasting preference or profile detail. "
            "Write the fact in English. Never save passwords, OTPs, card numbers or tokens."
        ),
        parameters=obj(
            {
                "fact": {"type": "string", "description": "One English sentence to remember"},
                "folder": {
                    "type": "string",
                    "description": "Folder name: Profile, Jobs, Travel, Finance, Shopping, Health, Work or Personal",
                },
            },
            ["fact", "folder"],
        ),
        risk=Risk.INTERNAL,
        handler=memory_save,
    )
)
register(
    Tool(
        name="memory_search",
        description=(
            "Look up saved facts about the user. Use this when you need an address, preference, "
            "or something they asked you to remember. Optional folder limits the search."
        ),
        parameters=obj(
            {
                "query": {"type": "string", "description": "What to look up, in English"},
                "folder": {"type": "string", "description": "Optional folder name"},
            },
            ["query"],
        ),
        risk=Risk.READ,
        handler=memory_search,
    )
)
