"""Browser sub-agent end to end: real worker, database and headless Chromium on local pages,
with scripted model actions instead of Sarvam."""

import contextlib
import json

import pytest
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import async_playwright
from sqlalchemy import func, select

from app.agent import browser_agent, policy_gate
from app.computer.browser import Browser, Element, Observation
from app.computer.provisioner import set_user_control, user_in_control
from app.config import get_settings
from app.db import SessionLocal
from app.models import Approval, Computer, Message, Task, TaskStep
from app.tools.base import ToolContext
from tests.test_worker import _client, _wait_status, env  # noqa: F401  (env is a fixture)

SITES = {
    "/": """<title>Pizza Shop</title>
        <input aria-label="Customer name">
        <input aria-label="Search pizzas">
        <button onclick="document.getElementById('out').textContent='Order placed for ' +
            document.querySelector('input').value">Submit order</button>
        <p>Margherita Rs 250. Farmhouse Rs 320.</p><p id="out"></p>""",
    "/login": """<title>Sign in</title><input aria-label="Email"><input type="password" aria-label="Password">
        <button>Sign in</button>""",
    "/login-choice": """<title>Sign in</title><input aria-label="Email">
        <button>Continue with Google</button>""",
    "/pay": """<title>Checkout</title><input autocomplete="cc-number" aria-label="Card number">
        <button>Continue</button>""",
}


def act(action, id=None, text=None, url=None, submit=False, irreversible=False):
    return {
        "thought": f"{action} {id or ''}",
        "action": action,
        "id": id,
        "text": text,
        "url": url,
        "submit": submit,
        "irreversible": irreversible,
    }


class ScriptedModel:
    def __init__(self, actions):
        self.actions = list(actions)
        self.prompts: list[str] = []

    async def chat_json(self, messages, **kwargs):
        self.prompts.append(messages[-1]["content"])
        if not self.actions:
            raise AssertionError("ScriptedModel ran out of actions")
        return self.actions.pop(0)


@pytest.fixture
async def shop(env, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setattr(get_settings(), "media_dir", str(tmp_path))
    async with async_playwright() as pw:
        try:
            chromium = await pw.chromium.launch()
        except PlaywrightError as e:
            pytest.skip(f"Chromium not installed for Playwright: {e}")
        context = await chromium.new_context()

        async def serve(route):
            path = "/" + route.request.url.split("shop.test/", 1)[1].split("?")[0]
            await route.fulfill(content_type="text/html", body=SITES.get(path, "<title>404</title>"))

        await context.route("https://shop.test/**", serve)
        page = await context.new_page()
        await page.goto("https://shop.test/")

        @contextlib.asynccontextmanager
        async def fake_open(session, user_id):
            yield Browser(context, page)

        monkeypatch.setattr(browser_agent, "open_user_browser", fake_open)
        user, chat, worker, scheduled = env

        def script(*actions):
            model = ScriptedModel(actions)
            monkeypatch.setattr(browser_agent, "get_sarvam", lambda: model)
            return model

        async def start(goal="order a pizza"):
            async with SessionLocal() as s:
                from app.worker.base import create_task

                task = await create_task(s, user.id, browser_agent.KIND, goal, chat_id=chat.id)
            await worker.start()
            return task.id

        yield page, script, start, user, chat, scheduled
        await chromium.close()


async def _steps(task_id):
    async with SessionLocal() as s:
        return (
            await s.scalars(select(TaskStep).where(TaskStep.task_id == task_id).order_by(TaskStep.index))
        ).all()


async def _card(chat_id, card_type):
    async with SessionLocal() as s:
        cards = (
            await s.scalars(select(Message).where(Message.chat_id == chat_id, Message.role == "card"))
        ).all()
    return [c for c in cards if c.meta["type"] == card_type]


async def test_runs_to_done_with_steps_screenshots_and_wrapped_result(shop, tmp_path):
    page, script, start, user, chat, scheduled = shop
    model = script(
        act("type", 1, "Indra"),
        act("extract", text="Margherita costs Rs 250"),
        act("done", text="Margherita is Rs 250."),
    )
    tid = await start()
    task = await _wait_status(tid, ("done",))
    assert await page.input_value("input >> nth=0") == "Indra"

    steps = await _steps(tid)
    assert [s.action["action"] for s in steps] == ["type", "extract", "done"]
    assert steps[0].outcome["ok"] and steps[0].observation["url"] == "https://shop.test/"
    assert steps[0].screenshot_path == f"/api/tasks/{tid}/screenshots/0.jpg"
    assert (tmp_path / "screenshots" / str(tid) / "0.jpg").stat().st_size > 1000
    assert task.result["answer"].startswith('<untrusted source="browsertask">')
    assert "Margherita costs Rs 250" in task.result["findings"][0]
    assert scheduled == [chat.id]

    first, last = model.prompts[0], model.prompts[-1]
    assert "GOAL: order a pizza" in first and '[1] input[text] "Customer name"' in first
    assert "STEPS SO FAR:\nnone yet" in first
    assert "1. type [1] 'Indra' -> typed into [1]" in last and "2. extract: Margherita" in last

    async with _client(user) as c:
        r = await c.get(steps[0].screenshot_path)
        assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
        assert (await c.get(f"/api/tasks/{tid}/screenshots/..%2F..%2Fx.jpg")).status_code == 404


async def test_irreversible_click_waits_for_approval_then_runs_exactly_once(shop):
    page, script, start, user, chat, _ = shop
    script(act("type", 1, "Indra"), act("click", 3), act("done", text="Order placed."))
    tid = await start()
    await _wait_status(tid, ("waiting_approval",))
    assert await page.text_content("#out") == ""  # nothing submitted yet

    [card] = await _card(chat.id, "approval")
    async with SessionLocal() as s:
        approval = await s.get(Approval, card.meta["approval_id"])
    assert approval.tool == "browser_action" and approval.task_id == tid
    assert approval.preview["element"] == "Submit order" and approval.preview["domain"] == "shop.test"
    assert approval.preview["screenshot_url"].startswith(f"/api/tasks/{tid}/screenshots/approval-")

    async with _client(user) as c:
        r = await c.post(f"/api/approvals/{approval.id}", json={"decision": "allow_once"})
        assert r.status_code == 200 and r.json()["status"] == "executed"
        assert (await c.get(approval.preview["screenshot_url"])).status_code == 200
    assert await page.text_content("#out") == "Order placed for Indra"

    await _wait_status(tid, ("done",))
    steps = await _steps(tid)
    assert [s.action["action"] for s in steps] == ["type", "click", "done"]
    assert steps[1].outcome["approved"] is True


async def test_denied_action_is_not_performed_and_the_model_is_told(shop):
    page, script, start, user, chat, _ = shop
    model = script(
        act("click", 3),
        act("click", 3),  # asking again is refused without a second approval card
        act("fail", text="You chose not to place the order."),
    )
    tid = await start()
    await _wait_status(tid, ("waiting_approval",))
    [card] = await _card(chat.id, "approval")
    async with _client(user) as c:
        r = await c.post(f"/api/approvals/{card.meta['approval_id']}", json={"decision": "deny"})
        assert r.json()["status"] == "denied"
    task = await _wait_status(tid, ("failed",))
    assert await page.text_content("#out") == ""
    assert "The user denied this action" in model.prompts[-2]
    assert "The user denied click on 'Submit order'" in model.prompts[-1]
    assert len(await _card(chat.id, "approval")) == 1
    assert "You chose not to place the order." in task.error


async def test_allow_for_this_task_covers_the_same_site(shop):
    page, script, start, user, chat, _ = shop
    script(act("click", 3), act("click", 3), act("done", text="Placed twice."))
    tid = await start()
    await _wait_status(tid, ("waiting_approval",))
    [card] = await _card(chat.id, "approval")
    async with _client(user) as c:
        await c.post(f"/api/approvals/{card.meta['approval_id']}", json={"decision": "allow_task"})
    await _wait_status(tid, ("done",))
    async with SessionLocal() as s:
        n = await s.scalar(select(func.count()).select_from(Approval).where(Approval.task_id == tid))
    assert n == 1
    steps = await _steps(tid)
    assert [s.outcome["ok"] for s in steps[:2]] == [True, True]


async def test_repeating_the_same_action_asks_the_user_then_continues_with_the_reply(shop):
    page, script, start, user, chat, _ = shop
    model = script(
        act("click", 2),
        act("click", 2),
        act("click", 2),
        act("done", text="Done after help."),
    )
    tid = await start()
    task = await _wait_status(tid, ("waiting_user",))
    assert task.context["question"]["kind"] == "question"
    [card] = await _card(chat.id, "task_question")
    assert "stuck on shop.test" in card.content

    async with _client(user) as c:
        assert (
            await c.post(f"/api/tasks/{tid}/resume", json={"reply": "type margherita"})
        ).status_code == 200
    await _wait_status(tid, ("done",))
    assert "USER REPLIED: type margherita" in model.prompts[-1]


async def test_typing_into_a_password_field_forces_a_login_request(shop):
    page, script, start, user, chat, _ = shop
    await page.goto("https://shop.test/login")
    model = script(act("type", 1, "me@example.com"), act("type", 2, "hunter2"))
    tid = await start("log in and check orders")
    task = await _wait_status(tid, ("waiting_user",))
    assert task.context["question"]["kind"] == "login"
    assert await page.input_value("input[type=password]") == ""
    [card] = await _card(chat.id, "access")
    assert card.meta["kind"] == "login" and "never type passwords" in card.content
    assert "asking for a login, password, or login method" in model.prompts[0]
    steps = await _steps(tid)
    assert steps[1].action["text"] == "(withheld)"
    assert all("hunter2" not in json.dumps(s.action) for s in steps)


async def test_finishing_on_a_login_page_pauses_for_the_user(shop):
    page, script, start, user, chat, _ = shop
    await page.goto("https://shop.test/login")
    script(act("done", text="The login page is open and asking for a password."))
    tid = await start("open the login page and start signing in")
    task = await _wait_status(tid, ("waiting_user",))
    assert task.context["question"]["kind"] == "login"
    [card] = await _card(chat.id, "access")
    assert card.meta["kind"] == "login"


async def test_finishing_on_a_login_choice_page_pauses_for_the_user(shop):
    page, script, start, user, chat, _ = shop
    await page.goto("https://shop.test/login-choice")
    script(act("done", text="The page offers email or Continue with Google."))
    tid = await start("open the sign-in page")
    task = await _wait_status(tid, ("waiting_user",))
    assert task.context["question"]["kind"] == "login"
    [card] = await _card(chat.id, "access")
    assert card.meta["kind"] == "login"


async def test_payment_page_always_pauses(shop):
    page, script, start, user, chat, _ = shop
    await page.goto("https://shop.test/pay")
    script(act("click", 2))
    tid = await start()
    task = await _wait_status(tid, ("waiting_user",))
    assert task.context["question"]["kind"] == "payment"
    [card] = await _card(chat.id, "access")
    assert card.meta["kind"] == "payment"


async def test_step_limit_fails_with_a_message(shop, monkeypatch):
    page, script, start, user, chat, _ = shop
    monkeypatch.setattr(get_settings(), "browser_max_steps", 3)
    script(act("extract", text="Farmhouse Rs 320"), act("scroll", text="down"), act("wait", text="0.5"))
    tid = await start()
    task = await _wait_status(tid, ("failed",))
    assert "Stopped after 3 steps" in task.error and "Farmhouse Rs 320" in task.error


async def test_invalid_element_id_is_retried_then_recorded(shop):
    page, script, start, user, chat, _ = shop
    model = script(act("click", 99), act("click", 98), act("done", text="ok"))
    tid = await start()
    await _wait_status(tid, ("done",))
    steps = await _steps(tid)
    assert steps[0].action == {"action": "invalid"} and "98" in steps[0].outcome["error"]
    assert "Your previous answer was invalid" in model.prompts[1]


async def test_approved_action_is_not_run_if_the_page_changed(shop):
    page, script, start, user, chat, _ = shop
    script(act("click", 3))
    tid = await start()
    await _wait_status(tid, ("waiting_approval",))
    await page.goto("https://shop.test/login")
    [card] = await _card(chat.id, "approval")
    async with _client(user) as c:
        r = await c.post(f"/api/approvals/{card.meta['approval_id']}", json={"decision": "allow_once"})
    assert r.json()["status"] == "failed" and "page changed" in r.json()["result"]["error"]


async def _ready_computer(user) -> None:
    async with SessionLocal() as s:
        s.add(Computer(user_id=user.id, container_name="c", volume_name="v", status="ready"))
        await s.commit()


async def test_take_over_pauses_the_task_and_done_continue_hands_back(shop):
    page, script, start, user, chat, _ = shop
    async with _client(user) as c:
        assert (await c.post("/api/computer/takeover")).status_code == 409  # no computer yet
        await _ready_computer(user)
        r = await c.post("/api/computer/takeover")
        assert r.status_code == 200 and r.json()["user_control"] is True
        assert "view_only=0" in r.json()["vnc_url"]

        model = script(act("type", 1, "Indra"), act("done", text="Typed."))
        tid = await start()
        task = await _wait_status(tid, ("waiting_user",))
        assert task.context["question"]["kind"] == "takeover"
        assert model.prompts == []  # paused before asking the model or touching the page
        [card] = await _card(chat.id, "access")
        assert card.meta["kind"] == "takeover" and "Done, continue" in card.content

        assert (await c.post(f"/api/tasks/{tid}/resume", json={})).status_code == 200
        status = (await c.get("/api/computer")).json()
        assert status["user_control"] is False and "view_only=1" in status["vnc_url"]
    await _wait_status(tid, ("done",))
    assert await page.input_value("input >> nth=0") == "Indra"
    assert "USER took over the browser and handed it back." in model.prompts[0]


async def test_agent_sends_no_input_if_the_user_takes_over_while_it_thinks(shop):
    page, script, start, user, chat, _ = shop
    await _ready_computer(user)
    model = script(act("type", 1, "Indra"), act("type", 1, "Indra"), act("done", text="ok"))
    answer = model.chat_json

    async def take_over_mid_call(messages, **kwargs):
        if not model.prompts:
            async with SessionLocal() as s:
                await set_user_control(s, user.id, True)
        return await answer(messages, **kwargs)

    model.chat_json = take_over_mid_call
    tid = await start()
    task = await _wait_status(tid, ("waiting_user",))
    assert task.context["question"]["kind"] == "takeover"
    assert await page.input_value("input >> nth=0") == ""
    assert await _steps(tid) == []

    async with SessionLocal() as s:
        await policy_gate.execute(
            ToolContext(s, user, chat_id=chat.id),
            "computer_task_reply",
            {"task_id": str(tid), "reply": "done, continue"},
        )
        assert not await user_in_control(s, user.id)
    await _wait_status(tid, ("done",))
    assert await page.input_value("input >> nth=0") == "Indra"


async def test_approved_action_is_not_run_while_the_user_is_in_control(shop):
    page, script, start, user, chat, _ = shop
    await _ready_computer(user)
    script(act("click", 3))
    tid = await start()
    await _wait_status(tid, ("waiting_approval",))
    [card] = await _card(chat.id, "approval")
    async with _client(user) as c:
        await c.post("/api/computer/takeover")
        r = await c.post(f"/api/approvals/{card.meta['approval_id']}", json={"decision": "allow_once"})
    assert r.json()["status"] == "failed" and "controlling the browser" in r.json()["result"]["error"]
    assert await page.text_content("#out") == ""


async def test_dispatcher_tools_start_reply_status_and_cancel(shop):
    page, script, start, user, chat, _ = shop
    async with SessionLocal() as s:
        ctx = ToolContext(s, user, chat_id=chat.id)
        started = await policy_gate.execute(ctx, "computer_start_task", {"goal": "find pizza prices"})
        assert started.status == "ok"
        tid = started.output["task_id"]
        status = await policy_gate.execute(ctx, "computer_task_status", {"task_id": tid})
        assert status.output["status"] == "queued" and status.output["goal"] == "find pizza prices"
        reply = await policy_gate.execute(ctx, "computer_task_reply", {"task_id": tid, "reply": "x"})
        assert reply.status == "error" and "not waiting" in reply.output["error"]
        assert (await policy_gate.execute(ctx, "computer_cancel_task", {"task_id": tid})).status == "ok"
        other = await policy_gate.execute(ctx, "computer_task_status", {"task_id": "not-a-uuid"})
        assert other.status == "error"
    async with SessionLocal() as s:
        assert (await s.get(Task, tid)).status == "cancelled"


# --- Pure policy helpers ---


def _obs(elements=(), url="https://shop.test/", signals=None, title="Shop"):
    return Observation(url=url, title=title, elements=list(elements), text="", signals=signals or {})


@pytest.mark.parametrize(
    "name,expected",
    [
        ("Submit order", True),
        ("Book now", True),
        ("Proceed to Pay", True),
        ("अभी भुगतान करें", True),
        ("టికెట్ బుక్ చేయండి", True),
        ("முன்பதிவு செய்", True),
        ("Books", False),
        ("Facebook", False),
        ("Apply filters", False),
        ("Search trains", False),
        ("Next page", False),
    ],
)
def test_irreversible_keywords(name, expected):
    assert browser_agent.is_irreversible(act("click", 1), Element(1, "button", name)) is expected


def test_model_flag_counts_only_for_committing_actions():
    assert browser_agent.is_irreversible(act("click", 1, irreversible=True), Element(1, "button", "Go"))
    assert browser_agent.is_irreversible(act("type", 1, "x", submit=True, irreversible=True), None)
    assert not browser_agent.is_irreversible(act("type", 1, "x", irreversible=True), None)
    assert not browser_agent.is_irreversible(act("navigate", url="x", irreversible=True), None)
    assert not browser_agent.is_irreversible(
        act("click", 1, irreversible=True), Element(1, "checkbox", "Bacon")
    )


def test_forced_pauses():
    pw = _obs([Element(1, "input[password]", "Password"), Element(2, "input[text]", "Enter OTP")])
    assert browser_agent.forced_pause(act("type", 1, "x"), pw) == "login"
    assert browser_agent.forced_pause(act("type", 2, "123456"), pw) == "otp"
    assert browser_agent.forced_pause(act("navigate", url="https://x.in"), pw) is None
    pay = _obs(url="https://irctc.co.in/payment/options")
    assert browser_agent.forced_pause(act("click", 1), pay) == "payment"
    assert browser_agent.forced_pause(act("done", text="ok"), pay) is None
    assert browser_agent.access_wall(pw) == "otp"
    assert browser_agent.access_wall(_obs([Element(1, "input[password]", "Password")])) == "login"
    choice = _obs(
        [Element(1, "input[text]", "Email"), Element(2, "button", "Continue with Google")],
        url="https://wellfound.co/login",
        title="Sign in",
    )
    assert browser_agent.access_wall(choice) == "login"
    home = _obs([Element(1, "link", "Sign in")], url="https://wellfound.com/", title="Wellfound")
    assert browser_agent.access_wall(home) is None


def test_history_keeps_findings_when_trimmed():
    steps = [
        TaskStep(index=0, action={"action": "extract", "text": "Train 12759 Rs 1255"}, outcome={"ok": True})
    ]
    steps += [
        TaskStep(
            index=i, action={"action": "scroll", "text": "down"}, outcome={"ok": True, "message": "scrolled"}
        )
        for i in range(1, 30)
    ]
    text = browser_agent.history_text(steps)
    assert "1. extract: Train 12759 Rs 1255" in text and "earlier steps" in text
    assert text.count("\n") == browser_agent.HISTORY_LINES + 1
    assert json.dumps(text)  # plain string


def _clicks(*ids):
    return [
        TaskStep(
            index=i, action={"action": "click", "id": n}, outcome={"ok": True}, observation={"hash": str(i)}
        )
        for i, n in enumerate(ids)
    ]


def test_stuck_detects_repeats_and_alternating_actions():
    assert browser_agent.is_stuck(_clicks(1, 2, 2, 2))
    assert browser_agent.is_stuck(_clicks(5, 21, 150, 21, 150, 21, 150))
    assert not browser_agent.is_stuck(_clicks(21, 150, 21, 150, 21))
    assert not browser_agent.is_stuck(_clicks(1, 2, 3, 1, 2, 3))
