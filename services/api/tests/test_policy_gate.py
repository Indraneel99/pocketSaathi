"""The policy gate is the product's main safety guarantee: external tools must never run
without an approval record or a matching grant (AGENTS.md rule 1)."""

import dataclasses

import pytest
from sqlalchemy import select

from app.agent import policy_gate
from app.models import ActivityLog, Approval, Grant, Task
from app.tools import REGISTRY
from app.tools.base import Risk, Tool, ToolContext
from tests.helpers import Recorder, no_preview


@pytest.fixture
def swap_handler():
    """Replace a real tool's handler and preview so no Google call is made."""
    originals: dict[str, Tool] = {}

    def swap(name: str, handler: Recorder) -> Recorder:
        originals[name] = REGISTRY[name]
        REGISTRY[name] = dataclasses.replace(REGISTRY[name], handler=handler, preview=no_preview)
        return handler

    yield swap
    REGISTRY.update(originals)


async def test_read_tool_runs_immediately(db, user_chat, fake_tools):
    user, chat = user_chat
    rec = fake_tools("t_read", Risk.READ, Recorder({"rows": 1}))
    res = await policy_gate.execute(ToolContext(db, user, chat_id=chat.id), "t_read", {"x": "1"})
    assert res.status == "ok" and res.output == {"rows": 1}
    assert rec.calls == [{"x": "1"}]


async def test_external_tool_needs_approval_and_runs_stored_args_once(db, user_chat, fake_tools):
    user, chat = user_chat
    rec = fake_tools("t_ext", Risk.EXTERNAL, Recorder())
    ctx = ToolContext(db, user, chat_id=chat.id)

    res = await policy_gate.execute(ctx, "t_ext", {"x": "a"}, tool_call_id="call_1")
    assert res.status == "pending_approval"
    assert rec.calls == []
    approval = res.approval
    assert approval.status == "pending" and approval.tool_call_id == "call_1"
    assert approval.summary_localized == "Run t_ext"

    resolved = await policy_gate.resolve(db, user, approval.id, "allow_once")
    assert resolved.status == "executed" and resolved.result == {"done": True}
    assert rec.calls == [{"x": "a"}]

    with pytest.raises(policy_gate.ApprovalNotPending):
        await policy_gate.resolve(db, user, approval.id, "allow_once")
    assert len(rec.calls) == 1

    # allow_once leaves no grant: the next call asks again.
    again = await policy_gate.execute(ctx, "t_ext", {"x": "b"})
    assert again.status == "pending_approval"
    assert len(rec.calls) == 1


async def test_deny_never_runs_and_tells_the_agent(db, user_chat, fake_tools):
    user, chat = user_chat
    rec = fake_tools("t_ext", Risk.EXTERNAL, Recorder())
    res = await policy_gate.execute(ToolContext(db, user, chat_id=chat.id), "t_ext", {"x": "a"})
    denied = await policy_gate.resolve(db, user, res.approval.id, "deny")
    assert denied.status == "denied"
    assert "Denied by the user" in denied.result["error"]
    assert rec.calls == []


async def test_allow_task_grant_covers_same_tool_in_same_task_only(db, user_chat, fake_tools):
    user, chat = user_chat
    rec = fake_tools("t_ext", Risk.EXTERNAL, Recorder())
    other = fake_tools("t_other", Risk.EXTERNAL, Recorder())
    task = Task(user_id=user.id, chat_id=chat.id, kind="browser", goal="g")
    task2 = Task(user_id=user.id, chat_id=chat.id, kind="browser", goal="g2")
    db.add_all([task, task2])
    await db.commit()
    ctx = ToolContext(db, user, chat_id=chat.id, task_id=task.id)

    first = await policy_gate.execute(ctx, "t_ext", {"x": "1"})
    await policy_gate.resolve(db, user, first.approval.id, "allow_task")
    assert len(rec.calls) == 1

    second = await policy_gate.execute(ctx, "t_ext", {"x": "2"})
    assert second.status == "ok"
    assert rec.calls[-1] == {"x": "2"}

    assert (await policy_gate.execute(ctx, "t_other", {"x": "3"})).status == "pending_approval"
    ctx2 = ToolContext(db, user, chat_id=chat.id, task_id=task2.id)
    assert (await policy_gate.execute(ctx2, "t_ext", {"x": "4"})).status == "pending_approval"
    assert other.calls == [] and len(rec.calls) == 2


async def test_chat_grant_expires(db, user_chat, fake_tools):
    user, chat = user_chat
    rec = fake_tools("t_ext", Risk.EXTERNAL, Recorder())
    ctx = ToolContext(db, user, chat_id=chat.id)
    first = await policy_gate.execute(ctx, "t_ext", {"x": "1"})
    await policy_gate.resolve(db, user, first.approval.id, "allow_task")
    grant = await db.scalar(select(Grant).where(Grant.user_id == user.id))
    assert grant.scope_kind == "chat" and grant.expires_at is not None

    assert (await policy_gate.execute(ctx, "t_ext", {"x": "2"})).status == "ok"
    grant.expires_at = grant.created_at
    await db.commit()
    assert (await policy_gate.execute(ctx, "t_ext", {"x": "3"})).status == "pending_approval"
    assert len(rec.calls) == 2


@pytest.mark.parametrize(
    "tool,args",
    [
        ("gmail_send", {"draft_id": "d1"}),
        ("calendar_create_event", {"title": "x", "start": "2026-12-30T10:00"}),
        ("calendar_update_event", {"event_id": "e1", "title": "y"}),
        ("calendar_delete_event", {"event_id": "e1"}),
    ],
)
async def test_real_external_tools_are_gated(db, user_chat, swap_handler, tool, args):
    user, chat = user_chat
    assert REGISTRY[tool].risk == Risk.EXTERNAL
    rec = swap_handler(tool, Recorder())
    res = await policy_gate.execute(ToolContext(db, user, chat_id=chat.id), tool, args)
    assert res.status == "pending_approval"
    assert rec.calls == []
    row = await db.get(Approval, res.approval.id)
    assert row.status == "pending" and row.args == args


async def test_tool_errors_and_bad_calls_return_errors(db, user_chat, fake_tools):
    user, chat = user_chat
    fake_tools("t_err", Risk.READ, Recorder(error="quota exceeded"))
    ctx = ToolContext(db, user, chat_id=chat.id)
    assert (await policy_gate.execute(ctx, "t_err", {})).output == {"error": "quota exceeded"}
    assert "Unknown tool" in (await policy_gate.execute(ctx, "nope", {})).output["error"]
    bad = await policy_gate.execute(ctx, "t_err", {"_invalid_json": "{"})
    assert bad.status == "error"
    missing = await policy_gate.execute(ctx, "gmail_send", {})
    assert missing.status == "error" and "draft_id" in missing.output["error"]


async def test_every_decision_is_logged(db, user_chat, fake_tools):
    user, chat = user_chat
    fake_tools("t_ext", Risk.EXTERNAL, Recorder())
    res = await policy_gate.execute(ToolContext(db, user, chat_id=chat.id), "t_ext", {"x": "1"})
    await policy_gate.resolve(db, user, res.approval.id, "allow_once")
    events = (await db.scalars(select(ActivityLog.event).where(ActivityLog.user_id == user.id))).all()
    assert events.count("gate.approval_requested") == 1
    assert events.count("gate.decision") == 1
    assert events.count("tool.run") == 1


def test_every_registered_tool_declares_a_risk_class():
    for tool in REGISTRY.values():
        assert isinstance(tool.risk, Risk), tool.name
        if tool.name.startswith(("gmail_send", "calendar_create", "calendar_update", "calendar_delete")):
            assert tool.risk == Risk.EXTERNAL and tool.preview is not None
