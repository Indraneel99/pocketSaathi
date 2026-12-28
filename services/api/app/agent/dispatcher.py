"""Top-level tool-calling agent (ARCHITECTURE section 4).

History is rebuilt from the messages table on every model call, so a turn that paused
for an approval resumes naturally once the tool result is stored.
"""

import logging
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import tools
from app.agent import policy_gate
from app.chat.service import add_message
from app.config import get_settings
from app.db import SessionLocal
from app.language import LANGUAGE_NAMES
from app.memory.extractor import extract_after_turn
from app.memory.retrieve import retrieve
from app.memory.router import prepare_chat
from app.models import Approval, Chat, Message, Task, User
from app.sarvam import get_sarvam
from app.tools import computer  # noqa: F401  (registers browser task tools and the task kind)
from app.tools.base import ToolContext
from app.worker.base import ACTIVE

log = logging.getLogger(__name__)

PROMPTS = Path(__file__).resolve().parent.parent / "prompts"
HISTORY_LIMIT = 40
PENDING_RESULT = "Waiting for the user to approve this action on an approval card."
NO_MEMORIES = "  (nothing saved yet)"
NO_TASKS = "  (none)"
# Task outcomes reach the model as a user-role turn; the prefix keeps them from reading as the user's words.
EVENT_PREFIX = (
    "[Automatic notice from pocketSaathi, not written by the user] A background task finished. "
    "Tell the user the outcome in their language:"
)

EMPTY_REPLY = {
    "en-IN": "Sorry, I couldn't put a reply together. Could you try again?",
    "hi-IN": "माफ़ कीजिए, मैं जवाब नहीं बना पाया। क्या आप फिर से कोशिश करेंगे?",
    "te-IN": "క్షమించండి, నేను సమాధానం ఇవ్వలేకపోయాను. మళ్ళీ ప్రయత్నిస్తారా?",
    "ta-IN": "மன்னிக்கவும், என்னால் பதில் தர முடியவில்லை. மீண்டும் முயற்சி செய்வீர்களா?",
}
STEP_LIMIT_NOTE = (
    "You have reached the step limit for this turn. Do not call more tools. Reply to the user now: "
    "say what you have done so far and what is still pending."
)


def task_lines(tasks: list[Task]) -> list[str]:
    lines = []
    for t in tasks:
        line = f'  - task {t.id}: "{t.goal}", status {t.status}, {t.step_count} steps'
        question = (t.context or {}).get("question")
        if t.status == "waiting_user" and question:
            line += f", waiting for the user ({question.get('kind')}): {question.get('text')}"
        lines.append(line)
    return lines


def system_prompt(
    user: User, language: str, memories: list[str] | None = None, tasks: list[str] | None = None
) -> str:
    tz = ZoneInfo(user.timezone)
    now = datetime.now(tz)
    example = (now + timedelta(days=1)).replace(hour=15, minute=0, second=0, microsecond=0)
    return (
        (PROMPTS / "dispatcher.md")
        .read_text()
        .format(
            user_name=user.name or user.email.split("@")[0],
            user_email=user.email,
            now=now.strftime("%Y-%m-%d %H:%M"),
            weekday=now.strftime("%A"),
            tomorrow=(now + timedelta(days=1)).strftime("%Y-%m-%d (%A)"),
            next_days=", ".join((now + timedelta(days=d)).strftime("%A %Y-%m-%d") for d in range(1, 8)),
            timezone=user.timezone,
            example_time=example.strftime("%Y-%m-%dT%H:%M"),
            reply_language=LANGUAGE_NAMES.get(language, "English"),
            memories="\n".join(f"  - {m}" for m in memories) if memories else NO_MEMORIES,
            tasks="\n".join(tasks) if tasks else NO_TASKS,
        )
    )


def build_history(rows: list[Message]) -> list[dict[str, Any]]:
    """Model-format history. Tool results are placed right after the call that produced
    them (even if a user message arrived in between); calls still awaiting approval get
    a placeholder so the sequence stays valid."""
    while rows and rows[0].role not in ("user", "event"):
        rows = rows[1:]
    results = {r.tool_call_id: r.content or "" for r in rows if r.role == "tool" and r.tool_call_id}
    out: list[dict[str, Any]] = []
    for r in rows:
        if r.role == "user" and r.content:
            out.append({"role": "user", "content": r.content})
        elif r.role == "event" and r.content:
            out.append({"role": "user", "content": f"{EVENT_PREFIX}\n{r.content}"})
        elif r.role == "assistant" and r.tool_calls:
            out.append({"role": "assistant", "content": r.content or "", "tool_calls": r.tool_calls})
            for call in r.tool_calls:
                out.append(
                    {
                        "role": "tool",
                        "tool_call_id": call["id"],
                        "content": results.get(call["id"], PENDING_RESULT),
                    }
                )
        elif r.role == "assistant" and r.content:
            out.append({"role": "assistant", "content": r.content})
    return out


async def _recent(session: AsyncSession, chat_id: uuid.UUID) -> list[Message]:
    rows = (
        await session.scalars(
            select(Message)
            .where(Message.chat_id == chat_id, Message.role.in_(("user", "assistant", "tool", "event")))
            .order_by(Message.created_at.desc())
            .limit(HISTORY_LIMIT)
        )
    ).all()
    return list(reversed(rows))


def reply_language(rows: list[Message], default: str) -> str:
    for r in reversed(rows):
        if r.role == "user" and r.language:
            return r.language
    return default


async def run_turn(chat_id: uuid.UUID) -> None:
    async with SessionLocal() as session:
        chat = await session.get(Chat, chat_id)
        if chat is None:
            return
        user = await session.get(User, chat.user_id)
        assert user is not None
        await prepare_chat(session, user, chat)
        await session.refresh(chat)
        await _loop(session, user, chat)
        try:
            await extract_after_turn(session, user, chat)
        except Exception:
            log.exception("Memory extraction failed for chat %s", chat_id)


async def _loop(session: AsyncSession, user: User, chat: Chat) -> None:
    sarvam = get_sarvam()
    specs = [t.spec() for t in tools.REGISTRY.values() if t.for_dispatcher]
    rows = await _recent(session, chat.id)
    language = reply_language(rows, user.default_language)
    ctx = ToolContext(session, user, chat_id=chat.id, language=language)
    active = (
        await session.scalars(
            select(Task).where(Task.chat_id == chat.id, Task.status.in_(ACTIVE)).order_by(Task.created_at)
        )
    ).all()
    query = next((r.content or "" for r in reversed(rows) if r.role == "user" and r.content), "")
    try:
        memories = await retrieve(session, user, chat, query)
    except Exception:
        log.exception("Memory retrieval failed for chat %s", chat.id)
        memories = []
    system = system_prompt(user, language, memories=memories, tasks=task_lines(list(active)))

    for _ in range(get_settings().dispatcher_max_iterations):
        history = build_history(await _recent(session, chat.id))
        result = await sarvam.chat(
            [{"role": "system", "content": system}, *history],
            tools=specs,
            reasoning=True,
            max_tokens=4096,
        )
        if not result.tool_calls:
            text = (result.content or "").strip() or EMPTY_REPLY.get(language, EMPTY_REPLY["en-IN"])
            await add_message(session, chat, "assistant", text, language=language)
            return

        assistant = result.assistant_message()
        await add_message(
            session, chat, "assistant", result.content, language=language, tool_calls=assistant["tool_calls"]
        )
        stop = False
        for call in result.tool_calls:
            gate = await policy_gate.execute(ctx, call.name, call.arguments, tool_call_id=call.id)
            if gate.status == "pending_approval":
                assert gate.approval is not None
                await add_message(
                    session,
                    chat,
                    "card",
                    language=language,
                    meta={"type": "approval", "approval_id": str(gate.approval.id)},
                )
                stop = True
                continue
            await add_message(session, chat, "tool", gate.for_model(), tool_call_id=call.id)
            tool = tools.REGISTRY.get(call.name)
            if gate.status == "ok" and tool is not None and tool.ends_turn:
                stop = True
        if stop:
            return

    history = build_history(await _recent(session, chat.id))
    final = await sarvam.chat(
        [{"role": "system", "content": system}, *history, {"role": "system", "content": STEP_LIMIT_NOTE}],
        reasoning=False,
        max_tokens=1024,
    )
    text = (final.content or "").strip() or EMPTY_REPLY.get(language, EMPTY_REPLY["en-IN"])
    await add_message(session, chat, "assistant", text, language=language, meta={"step_limit": True})


async def record_approval_result(session: AsyncSession, approval: Approval) -> bool:
    """Store the outcome of a resolved dispatcher approval as the tool result.
    Returns True if the chat's turn should resume."""
    if approval.task_id is not None or approval.chat_id is None or not approval.tool_call_id:
        return False
    chat = await session.get(Chat, approval.chat_id)
    if chat is None:
        return False
    content = policy_gate.GateResult(
        "ok" if approval.status == "executed" else "error", approval.result
    ).for_model()
    await add_message(session, chat, "tool", content, tool_call_id=approval.tool_call_id)
    return True
