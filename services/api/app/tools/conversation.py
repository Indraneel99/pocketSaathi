from typing import Any

from app.chat.service import add_message
from app.models import Chat
from app.tools.base import Risk, Tool, ToolContext, ToolError, obj, register

ACCESS_KINDS = ["login", "captcha", "otp", "payment", "permission", "other"]


async def _chat(ctx: ToolContext) -> Chat:
    chat = await ctx.session.get(Chat, ctx.chat_id) if ctx.chat_id else None
    if chat is None:
        raise ToolError("No chat to talk to the user in.")
    return chat


async def ask_user(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    await add_message(ctx.session, await _chat(ctx), "assistant", args["question"], language=ctx.language)
    return {"status": "Question shown to the user. Their answer will arrive as the next message."}


async def request_access(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    kind = args["kind"] if args["kind"] in ACCESS_KINDS else "other"
    await add_message(
        ctx.session,
        await _chat(ctx),
        "card",
        args["reason"],
        language=ctx.language,
        meta={"type": "access", "kind": kind, "reason": args["reason"]},
    )
    return {"status": "Access request shown to the user."}


register(
    Tool(
        name="ask_user",
        description=(
            "Ask the user a short clarifying question when you cannot proceed without their answer. "
            "Write the question in the user's language. Ends your turn."
        ),
        parameters=obj({"question": {"type": "string"}}, ["question"]),
        risk=Risk.INTERNAL,
        handler=ask_user,
        ends_turn=True,
    )
)
register(
    Tool(
        name="request_access",
        description=(
            "Tell the user you need something only they can provide: a login, captcha, OTP, payment, "
            "or a permission/integration you do not have. Write the reason in the user's language. "
            "Ends your turn."
        ),
        parameters=obj(
            {
                "kind": {"type": "string", "enum": ACCESS_KINDS},
                "reason": {"type": "string", "description": "What is needed and why"},
            },
            ["kind", "reason"],
        ),
        risk=Risk.INTERNAL,
        handler=request_access,
        ends_turn=True,
    )
)
