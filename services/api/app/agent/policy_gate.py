"""The only path from a model's tool call to a tool handler (D007, AGENTS.md rule 1).

read / internal tools run immediately. external tools run only with an approval the
user resolved, or an unconsumed, unexpired grant matching the tool (and task / chat).
"""

import json
import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.activity import log_activity
from app.auth.google import GoogleReconnectRequired, GoogleTimeoutError
from app.errors import user_message
from app.events import bus
from app.language import LANGUAGE_NAMES
from app.models import Approval, Grant, User
from app.sarvam import SarvamError, get_sarvam
from app.schemas import ApprovalEvent, ApprovalOut
from app.tools.base import REGISTRY, Risk, Tool, ToolContext, ToolError
from app.tools.calendar import conflict_warning

log = logging.getLogger(__name__)

PROMPTS = Path(__file__).resolve().parent.parent / "prompts"
CHAT_GRANT_TTL = timedelta(minutes=30)
MODEL_OUTPUT_CHARS = 8000
Decision = Literal["allow_once", "allow_task", "deny"]


class ApprovalNotPending(Exception):
    pass


@dataclass
class GateResult:
    status: Literal["ok", "error", "pending_approval"]
    output: Any = None
    approval: Approval | None = None

    def for_model(self) -> str:
        if self.status == "pending_approval":
            return "Waiting for the user to approve this action on an approval card."
        text = json.dumps(self.output, ensure_ascii=False, default=str)
        if len(text) > MODEL_OUTPUT_CHARS:
            text = text[:MODEL_OUTPUT_CHARS] + "...(truncated)"
        return text


async def _run(ctx: ToolContext, tool: Tool, args: dict[str, Any]) -> GateResult:
    try:
        return GateResult("ok", await tool.handler(ctx, args))
    except ToolError as e:
        return GateResult("error", {"error": str(e)})
    except GoogleReconnectRequired:
        return GateResult("error", {"error": user_message("google_reconnect", ctx.language)})
    except GoogleTimeoutError:
        return GateResult("error", {"error": user_message("timeout", ctx.language)})
    except Exception:
        log.exception("Tool %s crashed", tool.name)
        return GateResult("error", {"error": user_message("internal", ctx.language)})


async def _matching_grant(ctx: ToolContext, tool: Tool, domain: str | None) -> Grant | None:
    if ctx.task_id is None and ctx.chat_id is None:
        return None
    q = select(Grant).where(
        Grant.user_id == ctx.user.id,
        Grant.tool == tool.name,
        Grant.consumed.is_(False),
        or_(Grant.expires_at.is_(None), Grant.expires_at > datetime.now(UTC)),
    )
    if ctx.task_id is not None:
        q = q.where(Grant.task_id == ctx.task_id)
    else:
        q = q.where(Grant.chat_id == ctx.chat_id, Grant.scope_kind == "chat")
    if domain is not None:
        q = q.where(Grant.domain == domain)
    return await ctx.session.scalar(q.limit(1))


async def _summary(tool: Tool, args: dict[str, Any], preview: dict[str, Any], language: str) -> str:
    """One sentence in the user's language describing the action, for the approval card."""
    prompt = (PROMPTS / "approval_summary.md").read_text().format(language_name=LANGUAGE_NAMES[language])
    details = json.dumps({"tool": tool.name, "arguments": args, "preview": preview}, ensure_ascii=False)
    try:
        result = await get_sarvam().chat(
            [{"role": "system", "content": prompt}, {"role": "user", "content": details[:6000]}],
            reasoning=False,
            max_tokens=300,
        )
        if result.content and result.content.strip():
            return result.content.strip()
    except SarvamError as e:
        log.warning("Approval summary failed: %s", e)
    return f"pocketSaathi wants to run {tool.name}. Please review the details."


def _with_conflict_warning(summary: str, preview: dict[str, Any], language: str) -> str:
    warning = conflict_warning(preview, language)
    if warning and warning not in summary:
        return f"{summary} {warning}"
    return summary


async def execute(
    ctx: ToolContext,
    name: str,
    args: dict[str, Any],
    *,
    tool_call_id: str | None = None,
    domain: str | None = None,
) -> GateResult:
    tool = REGISTRY.get(name)
    if tool is None:
        return GateResult("error", {"error": f"Unknown tool {name}"})
    if "_invalid_json" in args:
        return GateResult("error", {"error": "Arguments were not valid JSON. Call the tool again."})
    missing = tool.missing_args(args)
    if missing:
        return GateResult("error", {"error": f"Missing required arguments: {', '.join(missing)}"})

    uid, tid = ctx.user.id, ctx.task_id
    if tool.risk != Risk.EXTERNAL:
        result = await _run(ctx, tool, args)
        log_activity(ctx.session, uid, "tool.run", {"tool": name, "status": result.status}, tid)
        await ctx.session.commit()
        return result

    grant = await _matching_grant(ctx, tool, domain)
    if grant is not None:
        if grant.scope_kind == "once":
            grant.consumed = True
        log_activity(
            ctx.session, uid, "gate.allowed_by_grant", {"tool": name, "grant_id": str(grant.id)}, tid
        )
        result = await _run(ctx, tool, args)
        log_activity(ctx.session, uid, "tool.run", {"tool": name, "args": args, "status": result.status}, tid)
        await ctx.session.commit()
        return result

    preview: dict[str, Any] = {}
    if tool.preview is not None:
        try:
            preview = await tool.preview(ctx, args)
        except ToolError as e:
            return GateResult("error", {"error": str(e)})
    if domain is not None:
        preview["domain"] = domain
    approval = Approval(
        user_id=uid,
        task_id=tid,
        chat_id=ctx.chat_id,
        tool=name,
        tool_call_id=tool_call_id,
        args=args,
        preview=preview,
        summary_localized=_with_conflict_warning(
            await _summary(tool, args, preview, ctx.language), preview, ctx.language
        ),
        status="pending",
    )
    ctx.session.add(approval)
    await ctx.session.flush()
    log_activity(
        ctx.session, uid, "gate.approval_requested", {"tool": name, "approval_id": str(approval.id)}, tid
    )
    await ctx.session.commit()
    await ctx.session.refresh(approval)
    bus.publish(uid, "approval.requested", ApprovalEvent(approval=ApprovalOut.model_validate(approval)))
    return GateResult("pending_approval", approval=approval)


async def resolve(
    session: AsyncSession,
    user: User,
    approval_id: uuid.UUID,
    decision: Decision,
    language: str | None = None,
) -> Approval:
    """Apply the user's decision. Approved actions run here, with exactly the stored arguments."""
    approval = await session.get(Approval, approval_id, with_for_update=True, populate_existing=True)
    if approval is None or approval.user_id != user.id:
        raise LookupError("approval not found")
    if approval.status != "pending":
        raise ApprovalNotPending(approval.status)

    now = datetime.now(UTC)
    approval.decision = decision
    approval.resolved_at = now
    details = {
        "tool": approval.tool,
        "approval_id": str(approval.id),
        "decision": decision,
        "decided_by": user.email,
        "requested_at": approval.created_at.isoformat(),
    }
    log_activity(session, user.id, "gate.decision", details, approval.task_id)

    if decision == "deny":
        approval.status = "denied"
        approval.result = {"error": "Denied by the user. Do not retry this action unless they ask again."}
    else:
        if decision == "allow_task":
            session.add(
                Grant(
                    user_id=user.id,
                    task_id=approval.task_id,
                    chat_id=None if approval.task_id else approval.chat_id,
                    tool=approval.tool,
                    scope_kind="task" if approval.task_id else "chat",
                    domain=(approval.preview or {}).get("domain"),
                    expires_at=None if approval.task_id else now + CHAT_GRANT_TTL,
                )
            )
        tool = REGISTRY[approval.tool]
        ctx = ToolContext(
            session,
            user,
            chat_id=approval.chat_id,
            task_id=approval.task_id,
            language=language or user.default_language,
        )
        result = await _run(ctx, tool, approval.args)
        approval.status = "executed" if result.status == "ok" else "failed"
        approval.result = result.output
        log_activity(
            session,
            user.id,
            "tool.run",
            {
                "tool": approval.tool,
                "args": approval.args,
                "status": result.status,
                "approval_id": str(approval.id),
            },
            approval.task_id,
        )

    await session.commit()
    await session.refresh(approval)
    bus.publish(user.id, "approval.resolved", ApprovalEvent(approval=ApprovalOut.model_validate(approval)))
    return approval
