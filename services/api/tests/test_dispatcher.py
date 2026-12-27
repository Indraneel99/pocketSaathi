import uuid

import pytest
from sqlalchemy import select

from app.agent import dispatcher, policy_gate
from app.chat.service import add_message
from app.config import get_settings
from app.models import Message, User
from app.tools.base import Risk
from tests.helpers import FakeSarvam, Recorder, text, tool_call


def _msg(role: str, content: str | None = None, **kw) -> Message:
    return Message(id=uuid.uuid4(), chat_id=uuid.uuid4(), role=role, content=content, **kw)


def test_history_keeps_tool_results_next_to_their_call_and_fills_pending():
    calls = [
        {"id": "c1", "type": "function", "function": {"name": "a", "arguments": "{}"}},
        {"id": "c2", "type": "function", "function": {"name": "b", "arguments": "{}"}},
    ]
    rows = [
        _msg("tool", "orphan", tool_call_id="old"),
        _msg("assistant", "stale"),
        _msg("user", "send it"),
        _msg("assistant", "", tool_calls=calls),
        _msg("user", "actually wait"),
        _msg("tool", '{"ok": 1}', tool_call_id="c1"),
    ]
    h = dispatcher.build_history(rows)
    assert [m["role"] for m in h] == ["user", "assistant", "tool", "tool", "user"]
    assert h[2] == {"role": "tool", "tool_call_id": "c1", "content": '{"ok": 1}'}
    assert h[3]["content"] == dispatcher.PENDING_RESULT
    assert h[4]["content"] == "actually wait"


def test_system_prompt_has_language_and_date():
    u = User(email="a@b.c", name="Asha", timezone="Asia/Kolkata", default_language="en-IN")
    p = dispatcher.system_prompt(u, "te-IN")
    assert "Reply language: Telugu" in p and "Asia/Kolkata" in p and "Asha" in p
    assert "<untrusted" in p


@pytest.fixture
def fake_model(monkeypatch):
    def install(*script):
        fake = FakeSarvam(list(script))
        monkeypatch.setattr(dispatcher, "get_sarvam", lambda: fake)
        return fake

    return install


async def _roles(db, chat_id):
    rows = (
        await db.scalars(select(Message).where(Message.chat_id == chat_id).order_by(Message.created_at))
    ).all()
    return rows, [r.role for r in rows]


async def test_two_tools_in_one_turn(db, user_chat, fake_tools, fake_model):
    user, chat = user_chat
    search = fake_tools("t_search", Risk.READ, Recorder({"thread_id": "th1"}))
    read = fake_tools("t_read", Risk.READ, Recorder({"body": "Interview on Monday"}))
    fake = fake_model(
        tool_call("t_search", {"x": "interview"}, "c1"),
        tool_call("t_read", {"x": "th1"}, "c2"),
        text("సోమవారం ఇంటర్వ్యూ ఉంది."),
    )
    await add_message(db, chat, "user", "నా ఇంటర్వ్యూ ఎప్పుడు?", language="te-IN")
    await dispatcher._loop(db, user, chat)

    rows, roles = await _roles(db, chat.id)
    assert roles == ["user", "assistant", "tool", "assistant", "tool", "assistant"]
    assert rows[-1].content == "సోమవారం ఇంటర్వ్యూ ఉంది." and rows[-1].language == "te-IN"
    assert search.calls == [{"x": "interview"}] and read.calls == [{"x": "th1"}]
    last_call_history = fake.seen[-1]
    assert "Reply language: Telugu" in last_call_history[0]["content"]
    assert {
        "role": "tool",
        "tool_call_id": "c2",
        "content": '{"body": "Interview on Monday"}',
    } in last_call_history


async def test_tool_error_is_shown_to_model_and_turn_continues(db, user_chat, fake_tools, fake_model):
    user, chat = user_chat
    fake_tools("t_err", Risk.READ, Recorder(error="Google API error 500"))
    fake = fake_model(tool_call("t_err", {}, "c1"), text("Gmail is having trouble, try later."))
    await add_message(db, chat, "user", "check mail", language="en-IN")
    await dispatcher._loop(db, user, chat)
    rows, roles = await _roles(db, chat.id)
    assert roles[-1] == "assistant" and "trouble" in rows[-1].content
    assert any(m.get("content") == '{"error": "Google API error 500"}' for m in fake.seen[-1])


async def test_external_tool_pauses_turn_then_resumes_after_approval(db, user_chat, fake_tools, fake_model):
    user, chat = user_chat
    send = fake_tools("t_send", Risk.EXTERNAL, Recorder({"sent": True}))
    fake = fake_model(tool_call("t_send", {"x": "d1"}, "c1"))
    await add_message(db, chat, "user", "send it", language="hi-IN")
    await dispatcher._loop(db, user, chat)

    rows, roles = await _roles(db, chat.id)
    assert roles == ["user", "assistant", "card"]
    assert send.calls == [] and len(fake.seen) == 1
    approval_id = uuid.UUID(rows[-1].meta["approval_id"])

    approval = await policy_gate.resolve(db, user, approval_id, "allow_once")
    assert await dispatcher.record_approval_result(db, approval)
    fake.script.append(text("भेज दिया।"))
    await dispatcher._loop(db, user, chat)

    rows, roles = await _roles(db, chat.id)
    assert roles == ["user", "assistant", "card", "tool", "assistant"]
    assert send.calls == [{"x": "d1"}]
    assert rows[-1].content == "भेज दिया।" and rows[-1].language == "hi-IN"


async def test_denied_action_reaches_model_as_denied(db, user_chat, fake_tools, fake_model):
    user, chat = user_chat
    send = fake_tools("t_send", Risk.EXTERNAL, Recorder())
    fake = fake_model(tool_call("t_send", {"x": "d1"}, "c1"))
    await add_message(db, chat, "user", "send it", language="en-IN")
    await dispatcher._loop(db, user, chat)
    rows, _ = await _roles(db, chat.id)
    approval = await policy_gate.resolve(db, user, uuid.UUID(rows[-1].meta["approval_id"]), "deny")
    await dispatcher.record_approval_result(db, approval)
    fake.script.append(text("Okay, I won't send it."))
    await dispatcher._loop(db, user, chat)
    tool_msg = next(m for m in fake.seen[-1] if m.get("role") == "tool")
    assert "Denied by the user" in tool_msg["content"]
    assert send.calls == []


async def test_ask_user_ends_turn_with_visible_question(db, user_chat, fake_model):
    user, chat = user_chat
    fake = fake_model(tool_call("ask_user", {"question": "Which Priya?"}, "c1"))
    await add_message(db, chat, "user", "reply to Priya", language="en-IN")
    await dispatcher._loop(db, user, chat)
    rows, roles = await _roles(db, chat.id)
    assert len(fake.seen) == 1
    assert roles == ["user", "assistant", "assistant", "tool"]
    assert rows[2].content == "Which Priya?"


async def test_step_limit_ends_with_progress_reply(db, user_chat, fake_tools, fake_model, monkeypatch):
    user, chat = user_chat
    monkeypatch.setattr(get_settings(), "dispatcher_max_iterations", 2)
    fake_tools("t_read", Risk.READ, Recorder())
    fake = fake_model(
        tool_call("t_read", {}, "c1"), tool_call("t_read", {}, "c2"), text("I checked twice; still looking.")
    )
    await add_message(db, chat, "user", "loop", language="en-IN")
    await dispatcher._loop(db, user, chat)
    rows, _ = await _roles(db, chat.id)
    assert rows[-1].meta == {"step_limit": True}
    assert dispatcher.STEP_LIMIT_NOTE in fake.seen[-1][-1]["content"]


async def test_task_finished_event_gets_a_reply_in_the_users_language(db, user_chat, fake_model):
    user, chat = user_chat
    fake = fake_model(text("आपका टिकट बुक हो गया।"))
    await add_message(db, chat, "user", "मेरा टिकट बुक करो", language="hi-IN")
    await add_message(db, chat, "assistant", "ठीक है, मैं शुरू कर रहा हूँ।", language="hi-IN")
    await add_message(db, chat, "event", '{"status": "done", "result": {"pnr": "123"}}')
    await dispatcher._loop(db, user, chat)
    rows, roles = await _roles(db, chat.id)
    assert roles == ["user", "assistant", "event", "assistant"]
    assert rows[-1].content == "आपका टिकट बुक हो गया।" and rows[-1].language == "hi-IN"
    sent = fake.seen[0]
    assert "Reply language: Hindi" in sent[0]["content"]
    assert sent[-1]["role"] == "user" and sent[-1]["content"].startswith(dispatcher.EVENT_PREFIX)
    assert '"pnr": "123"' in sent[-1]["content"]
