"""Browser sub-agent (ARCHITECTURE section 5): a task kind that works towards a goal in
the user's computer, one sarvam-105b action per step.

Every step is persisted before the next one starts, and the handler is re-run from those
steps after a restart, an approval or a user reply (D023), so all state is in run.steps.
Irreversible actions go through the policy gate as the external tool `browser_action`.
"""

import contextlib
import hashlib
import logging
import re
import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from urllib.parse import urldefrag

from playwright.async_api import Error as PlaywrightError

from app.agent.untrusted import wrap_untrusted
from app.computer.browser import (
    Browser,
    Element,
    Observation,
    domain_of,
    open_user_browser,
    screenshot_file,
)
from app.computer.provisioner import ComputerError, touch, user_in_control
from app.config import get_settings
from app.errors import user_message
from app.language import LANGUAGE_NAMES
from app.memory.retrieve import retrieve
from app.models import Approval, Chat, TaskStep
from app.sarvam import SarvamError, get_sarvam
from app.tools.base import Risk, Tool, ToolContext, ToolError, obj, register
from app.worker.base import TaskFailed, TaskKind, TaskRun, register_kind

log = logging.getLogger(__name__)

PROMPT = Path(__file__).resolve().parent.parent / "prompts" / "browser_agent.md"
KIND = "browser"
TOOL = "browser_action"

PAGE_ACTIONS = ["navigate", "click", "type", "select", "press_key", "scroll", "go_back", "wait"]
ACTIONS = [*PAGE_ACTIONS, "extract", "ask_user", "request_access", "done", "fail"]
NEEDS_ID = {"click", "type", "select"}
TEXT_ACTIONS = {"type", "select", "press_key", "scroll", "wait"}
NEEDS_TEXT = {"type", "select", "press_key", "extract", "ask_user", "request_access", "done", "fail"}

ACTION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "thought": {"type": "string"},
        "action": {"type": "string", "enum": ACTIONS},
        "id": {"type": ["integer", "null"]},
        "text": {"type": ["string", "null"]},
        "url": {"type": ["string", "null"]},
        "submit": {"type": "boolean"},
        "irreversible": {"type": "boolean"},
    },
    "required": ["thought", "action", "id", "text", "url", "submit", "irreversible"],
    "additionalProperties": False,
}

HISTORY_LINES = 15
REPEAT_LIMIT = 3
CYCLE_WINDOW = 6
STALL_LIMIT = 5
MODEL_FAILURE_LIMIT = 3

IRREVERSIBLE_EN = re.compile(
    r"\b(pay|pay now|payment|place order|order now|submit|book|book now|confirm|apply|send|delete|"
    r"remove|buy|buy now|purchase|checkout|check out|subscribe|transfer|donate|post|publish|"
    r"sign up|register|unsubscribe|proceed to pay)\b",
    re.IGNORECASE,
)
# Indic scripts have combining marks that break \b, so these match as substrings.
IRREVERSIBLE_INDIC = (
    "भुगतान", "बुक करें", "ऑर्डर करें", "सबमिट", "जमा करें", "पुष्टि", "आवेदन", "भेजें", "हटाएं", "खरीदें",
    "చెల్లించ", "చెల్లింపు", "బుక్ చేయ", "ఆర్డర్ చేయ", "సమర్పించ", "నిర్ధారించ", "దరఖాస్తు", "పంపండి", "తొలగించ", "కొనండి",
    "செலுத்து", "முன்பதிவு", "ஆர்டர் செய்", "சமர்ப்பி", "உறுதிப்படுத்து", "விண்ணப்பி", "அனுப்பு", "நீக்கு", "வாங்கு",
)  # fmt: skip
NOT_IRREVERSIBLE = re.compile(r"filter|sort|search|find|show|view|details|more", re.IGNORECASE)
OTP_NAME = re.compile(r"\botp\b|one[- ]time|verification code", re.IGNORECASE)
PAYMENT_PAGE = re.compile(r"payment|/pay\b|/checkout/pay|upi", re.IGNORECASE)
LOGIN_PATH = re.compile(r"/(?:log[-_]?in|sign[-_]?in|signin|auth)(?:/|$|\?)", re.IGNORECASE)
LOGIN_TITLE = re.compile(r"\b(?:sign in|log in|login|sign-in)\b", re.IGNORECASE)
LOGIN_CHOICE = re.compile(
    r"continue with google|sign in with google|log in with google|continue with apple|"
    r"sign in with apple|continue with email|sign in with email",
    re.IGNORECASE,
)

MESSAGES: dict[str, dict[str, str]] = {
    "stuck": {
        "en-IN": "I seem to be stuck on {site} and my last few steps aren't getting anywhere. How should I continue? You can also take over the browser and then tell me to carry on.",
        "hi-IN": "मैं {site} पर अटक गया हूँ, पिछले कुछ कदमों से कोई प्रगति नहीं हुई। मैं आगे कैसे करूँ? आप ब्राउज़र अपने हाथ में लेकर फिर मुझे आगे बढ़ने को कह सकते हैं।",
        "te-IN": "{site} లో నేను ముందుకు వెళ్ళలేకపోతున్నాను, గత కొన్ని ప్రయత్నాలు ఫలించలేదు. ఎలా కొనసాగించాలి? మీరు బ్రౌజర్‌ని మీ చేతుల్లోకి తీసుకుని, తర్వాత కొనసాగించమని చెప్పవచ్చు.",
        "ta-IN": "{site} இல் நான் முன்னேற முடியவில்லை, கடைசி சில முயற்சிகள் பலன் தரவில்லை. எப்படி தொடரட்டும்? நீங்கள் உலாவியை எடுத்துக்கொண்டு பிறகு தொடரச் சொல்லலாம்.",
    },
    "login": {
        "en-IN": "{site} needs you to sign in. Please take over the browser, log in, and then tell me to continue. I never type passwords.",
        "hi-IN": "{site} पर साइन इन करना ज़रूरी है। कृपया ब्राउज़र अपने हाथ में लेकर लॉग इन करें, फिर मुझे आगे बढ़ने को कहें। मैं कभी पासवर्ड नहीं डालता।",
        "te-IN": "{site} లో సైన్ ఇన్ చేయాలి. దయచేసి బ్రౌజర్‌ని తీసుకుని లాగిన్ అయి, తర్వాత కొనసాగించమని చెప్పండి. నేను పాస్‌వర్డ్‌లు ఎప్పుడూ టైప్ చేయను.",
        "ta-IN": "{site} இல் உள்நுழைய வேண்டும். உலாவியை எடுத்துக்கொண்டு உள்நுழைந்து, பிறகு தொடரச் சொல்லுங்கள். நான் கடவுச்சொற்களை ஒருபோதும் தட்டச்சு செய்வதில்லை.",
    },
    "otp": {
        "en-IN": "{site} is asking for an OTP. Please take over the browser, enter it yourself, and then tell me to continue.",
        "hi-IN": "{site} OTP माँग रहा है। कृपया ब्राउज़र अपने हाथ में लेकर खुद OTP डालें, फिर मुझे आगे बढ़ने को कहें।",
        "te-IN": "{site} OTP అడుగుతోంది. దయచేసి బ్రౌజర్‌ని తీసుకుని OTP మీరే నమోదు చేసి, తర్వాత కొనసాగించమని చెప్పండి.",
        "ta-IN": "{site} OTP கேட்கிறது. உலாவியை எடுத்துக்கொண்டு OTP ஐ நீங்களே உள்ளிட்டு, பிறகு தொடரச் சொல்லுங்கள்.",
    },
    "payment": {
        "en-IN": "I've reached the payment page on {site}. I don't make payments: please take over the browser to review and pay yourself.",
        "hi-IN": "मैं {site} के भुगतान पेज तक पहुँच गया हूँ। मैं भुगतान नहीं करता: कृपया ब्राउज़र अपने हाथ में लेकर खुद देखें और भुगतान करें।",
        "te-IN": "{site} లో చెల్లింపు పేజీకి చేరుకున్నాను. నేను చెల్లింపులు చేయను: దయచేసి బ్రౌజర్‌ని తీసుకుని మీరే చూసి చెల్లించండి.",
        "ta-IN": "{site} இல் பணம் செலுத்தும் பக்கத்தை அடைந்துவிட்டேன். நான் பணம் செலுத்துவதில்லை: உலாவியை எடுத்துக்கொண்டு நீங்களே பார்த்து செலுத்துங்கள்.",
    },
    "takeover": {
        "en-IN": "You're controlling the browser, so I've paused. Press \"Done, continue\" when you want me to carry on.",
        "hi-IN": 'ब्राउज़र अभी आपके हाथ में है, इसलिए मैं रुक गया हूँ। जब आप चाहें कि मैं आगे बढ़ूँ, "हो गया, आगे बढ़ें" दबाएँ।',
        "te-IN": 'బ్రౌజర్ ఇప్పుడు మీ నియంత్రణలో ఉంది, అందుకే నేను ఆగాను. నేను కొనసాగించాలనుకున్నప్పుడు "అయిపోయింది, కొనసాగించు" నొక్కండి.',
        "ta-IN": 'உலாவி இப்போது உங்கள் கட்டுப்பாட்டில் உள்ளது, அதனால் நான் நிறுத்தியுள்ளேன். நான் தொடர வேண்டுமெனில் "முடிந்தது, தொடரவும்" அழுத்துங்கள்.',
    },
}


def _message(key: str, language: str, **values: str) -> str:
    texts = MESSAGES[key]
    return texts.get(language, texts["en-IN"]).format(**values)


# --- Irreversible actions and forced pauses (policy in code, not in the prompt) ---


def is_irreversible(action: dict[str, Any], element: Element | None) -> bool:
    kind = action.get("action")
    if kind == "click" and element is not None and not NOT_IRREVERSIBLE.search(element.name):
        if IRREVERSIBLE_EN.search(element.name) or any(w in element.name for w in IRREVERSIBLE_INDIC):
            return True
    if kind == "click" and element is not None and element.kind in ("checkbox", "radio"):
        return False
    if kind in ("click", "press_key") or (kind == "type" and action.get("submit")):
        return bool(action.get("irreversible"))
    return False


def is_payment_page(obs: Observation) -> bool:
    return bool(obs.signals.get("card_field")) or bool(PAYMENT_PAGE.search(f"{obs.url} {obs.title}"))


def access_wall(obs: Observation) -> str | None:
    """Login, OTP or payment wall on the current page. Finishing here would drop the session."""
    if obs.signals.get("otp_field") or any(
        e.kind.startswith("input") and OTP_NAME.search(e.name) for e in obs.elements
    ):
        return "otp"
    if is_payment_page(obs):
        return "payment"
    if obs.signals.get("password_field") or any(e.kind == "input[password]" for e in obs.elements):
        return "login"
    names = " ".join(e.name for e in obs.elements if e.in_view and not e.covered)
    login_page = bool(LOGIN_PATH.search(obs.url) or LOGIN_TITLE.search(obs.title))
    if login_page or (LOGIN_CHOICE.search(names) and re.search(r"e-?mail", names, re.IGNORECASE)):
        return "login"
    return None


def forced_pause(action: dict[str, Any], obs: Observation) -> str | None:
    """Access kind to stop for, whatever the model wants to do next (AGENTS.md rule 4)."""
    kind = action.get("action")
    if kind not in PAGE_ACTIONS or kind in ("navigate", "go_back", "scroll", "wait"):
        return None
    if is_payment_page(obs):
        return "payment"
    element = obs.element(action["id"]) if isinstance(action.get("id"), int) else None
    if kind == "type" and element is not None:
        if element.kind == "input[password]":
            return "login"
        if OTP_NAME.search(element.name):
            return "otp"
    return None


def access_kind(text: str, obs: Observation) -> str:
    if is_payment_page(obs) or re.search(r"pay|card|upi", text, re.IGNORECASE):
        return "payment"
    if obs.signals.get("otp_field") or re.search(r"\botp\b|one[- ]time", text, re.IGNORECASE):
        return "otp"
    if re.search(r"captcha|robot", text, re.IGNORECASE):
        return "captcha"
    if obs.signals.get("password_field") or re.search(r"log ?in|sign ?in|password", text, re.IGNORECASE):
        return "login"
    return "other"


def page_notices(obs: Observation) -> list[str]:
    notes = []
    if obs.has_popup:
        notes.append(
            "A popup or overlay covers part of the page. Deal with it first: choose an option in it "
            "or close it (look for its buttons in the visible list)."
        )
    suggestions = [e for e in obs.elements if e.kind == "suggestion" and e.in_view and not e.covered]
    if suggestions:
        shown = ", ".join(f"[{e.id}] {e.name}" for e in suggestions[:6])
        notes.append(
            f"A suggestion list is open: {shown}. Click the matching suggestion now instead of typing again. "
            "If none matches, type a shorter name or the code (e.g. a station or airport code)."
        )
    wall = access_wall(obs)
    if wall == "login":
        notes.append(
            "This page is asking for a login, password, or login method. Do not finish with done. "
            "Use request_access, or click the login method the user already chose."
        )
    if wall == "otp" or obs.signals.get("otp_field"):
        notes.append("This page asks for an OTP. Use request_access; never guess codes.")
    if obs.signals.get("captcha"):
        notes.append(
            "This page may show a captcha. If it blocks you, use request_access so the user can solve it."
        )
    if is_payment_page(obs):
        notes.append("This is a payment page. Do not pay: use request_access with what is ready for payment.")
    return notes


# --- Step history ---


def _site(url: str) -> str:
    return domain_of(url) or "this website"


def _page_hash(obs: Observation) -> str:
    return hashlib.sha1(obs.render().encode()).hexdigest()[:12]


def _since_user(steps: list[TaskStep]) -> list[TaskStep]:
    for i in range(len(steps) - 1, -1, -1):
        if (steps[i].action or {}).get("action") == "user_reply":
            return steps[i + 1 :]
    return steps


def is_stuck(steps: list[TaskStep]) -> bool:
    """Same action on the same element 3 times, two actions alternating for 6 steps, or 5 page
    actions without the page changing."""
    recent = [s for s in _since_user(steps) if (s.action or {}).get("action") in PAGE_ACTIONS]
    keys = [
        (
            s.action.get("action"),
            s.action.get("id"),
            s.action.get("text") if s.action.get("action") in TEXT_ACTIONS else None,
        )
        for s in recent
    ]
    if len(keys) >= REPEAT_LIMIT and len(set(keys[-REPEAT_LIMIT:])) == 1:
        return True
    if len(keys) >= CYCLE_WINDOW and len(set(keys[-CYCLE_WINDOW:])) <= 2:
        return True
    hashes = [(s.observation or {}).get("hash") for s in recent[-STALL_LIMIT:]]
    return len(hashes) == STALL_LIMIT and None not in hashes and len(set(hashes)) == 1


def describe_step(step: TaskStep) -> str:
    a = step.action or {}
    o = step.outcome or {}
    kind = a.get("action")
    if kind == "user_reply":
        said = (a.get("text") or "").strip()
        return f"USER REPLIED: {said}" if said else "USER took over the browser and handed it back."
    if kind == "extract":
        return f"extract: {a.get('text')}"
    if kind in ("ask_user", "request_access"):
        return f"{kind}: {a.get('text')}"
    target = f" [{a['id']}]" if a.get("id") is not None else ""
    arg = a.get("url") or a.get("text")
    line = f"{kind}{target}" + (f" {arg!r}" if arg else "")
    if o.get("ok"):
        result = o.get("message", "ok")
        if o.get("navigated_to"):
            result += f", now at {o['navigated_to']}"
        return f"{line} -> {result}"
    return f"{line} -> FAILED: {o.get('error', 'unknown error')}"


def history_text(steps: list[TaskStep]) -> str:
    lines = [f"{s.index + 1}. {describe_step(s)}" for s in steps]
    if len(lines) <= HISTORY_LINES:
        return "\n".join(lines) or "none yet"
    # Findings stay visible however long the task runs.
    older = [
        ln
        for ln, s in zip(lines[:-HISTORY_LINES], steps, strict=False)
        if s.action.get("action") == "extract"
    ]
    return "\n".join(
        [*older, f"... ({len(lines) - HISTORY_LINES - len(older)} earlier steps)", *lines[-HISTORY_LINES:]]
    )


def denied_actions(steps: list[TaskStep]) -> set[tuple[str, str]]:
    return {
        ((s.action or {}).get("action", ""), (s.outcome or {})["denied_element"])
        for s in steps
        if (s.outcome or {}).get("denied_element")
    }


def findings(steps: list[TaskStep]) -> list[str]:
    return [
        s.action["text"]
        for s in steps
        if (s.action or {}).get("action") == "extract" and s.action.get("text")
    ]


# --- Model call ---


def validate(
    action: dict[str, Any],
    obs: Observation,
    saved: Sequence[str] = (),
    last: TaskStep | None = None,
    denied: set[tuple[str, str]] | frozenset[tuple[str, str]] = frozenset(),
) -> str | None:
    kind = action.get("action")
    if kind not in ACTIONS:
        return f"'{kind}' is not a valid action."
    if kind == "extract" and (action.get("text") or "").strip() in saved:
        return (
            "You already saved this finding. If the GOAL is achieved use done; otherwise take the next step."
        )
    target = obs.element(action["id"]) if isinstance(action.get("id"), int) else None
    if target is not None and (kind, target.name) in denied:
        return (
            f"The user denied {kind} on {target.name!r}. Do not ask again: finish with done (say what you "
            "did and that it was not submitted) or fail."
        )
    if last is not None and not (last.outcome or {}).get("ok", True):
        before = last.action or {}
        if all(before.get(k) == action.get(k) for k in ("action", "id", "text", "url")):
            return f"This exact action just failed ({last.outcome.get('error')}). Do something different."
    if kind in NEEDS_ID:
        if target is None:
            return f"{kind} needs 'id' to be the number of an element from the list; {action.get('id')!r} is not in it."
        if target.covered:
            return f"[{target.id}] is behind a popup. Use an element from the 'visible now' list to deal with the popup first."
    if kind in NEEDS_TEXT and not (action.get("text") or "").strip():
        return f"{kind} needs 'text'."
    if kind == "navigate" and not (action.get("url") or action.get("text")):
        return "navigate needs 'url'."
    return None


async def _task_memories(run: TaskRun) -> list[str]:
    cached = run.context.get("memories")
    if isinstance(cached, list):
        return [str(m) for m in cached]
    chat = await run.session.get(Chat, run.task.chat_id) if run.task.chat_id else None
    try:
        facts = await retrieve(run.session, run.user, chat, run.task.goal)
    except Exception:
        log.exception("Memory retrieval failed for task %s", run.task.id)
        facts = []
    run._set_context(memories=facts)
    await run.session.commit()
    return facts


def _user_prompt(run: TaskRun, obs: Observation, error: str | None, memories: list[str] | None = None) -> str:
    parts = [f"GOAL: {run.task.goal}"]
    details = run.context.get("details")
    if details:
        parts.append(f"DETAILS FROM THE USER: {details}")
    if memories:
        parts.append("MEMORIES:\n" + "\n".join(f"- {m}" for m in memories))
    parts += [f"STEPS SO FAR:\n{history_text(run.steps)}", f"CURRENT PAGE:\n{obs.render()}"]
    notes = page_notices(obs)
    if notes:
        parts.append("NOTICE:\n" + "\n".join(f"- {n}" for n in notes))
    if len(run.steps) >= get_settings().browser_max_steps - 3:
        parts.append("NOTICE: you are close to the step limit. Finish with done or fail soon.")
    if error:
        parts.append(f"Your previous answer was invalid: {error} Choose again.")
    return "\n\n".join(parts)


async def next_action(
    run: TaskRun, obs: Observation, language: str
) -> tuple[dict[str, Any] | None, str | None]:
    """(action, None) or (None, error) after one retry on an invalid action."""
    system = PROMPT.read_text().format(language_name=LANGUAGE_NAMES.get(language, "English"))
    error: str | None = None
    always_reason = get_settings().browser_reasoning
    memories = await _task_memories(run)
    for attempt in range(2):
        # Reasoning is slow; by default only the retry after an invalid answer gets it (D015).
        reason = always_reason or attempt > 0
        action = await get_sarvam().chat_json(
            [
                {"role": "system", "content": system},
                {"role": "user", "content": _user_prompt(run, obs, error, memories)},
            ],
            schema_name="browser_action",
            schema=ACTION_SCHEMA,
            reasoning=reason,
            max_tokens=4096 if reason else 1024,
        )
        if not isinstance(action, dict):
            error = "Answer with one JSON object."
            continue
        last = run.steps[-1] if run.steps else None
        error = validate(
            action, obs, [f.strip() for f in findings(run.steps)], last, denied_actions(run.steps)
        )
        if error is None:
            return action, None
    return None, error


# --- The task handler ---


def _clean(action: dict[str, Any]) -> dict[str, Any]:
    keep = ("action", "thought", "id", "text", "url", "submit", "irreversible")
    cleaned = {k: action[k] for k in keep if action.get(k) not in (None, "", False)}
    if cleaned.get("action") in ("click", "go_back", "navigate"):
        cleaned.pop("text", None)
    return cleaned


async def _record(
    run: TaskRun,
    browser: Browser | None,
    action: dict[str, Any],
    outcome: dict[str, Any] | None,
    obs: Observation | None,
) -> None:
    shot = None
    if browser is not None:
        path, url = screenshot_file(run.task.id, f"{len(run.steps)}.jpg")
        try:
            await browser.screenshot(path)
            shot = url
        except PlaywrightError:
            log.warning("Screenshot failed for task %s", run.task.id)
    observation = {**obs.summary(), "hash": _page_hash(obs)} if obs is not None else None
    await run.step(action, outcome, observation=observation, screenshot_path=shot)


async def _record_approval(run: TaskRun, browser: Browser, approval: Approval) -> None:
    action = dict(approval.args.get("action") or {})
    if approval.status == "executed":
        outcome = {"ok": True, **(approval.result or {}), "approved": True}
    elif approval.status == "denied":
        outcome = {
            "ok": False,
            "error": "The user denied this action. Do not try it again.",
            "denied_element": approval.args.get("element_name"),
        }
    else:
        outcome = {"ok": False, "error": (approval.result or {}).get("error", "The action failed.")}
    await _record(run, browser, action, outcome, None)


async def _yield_to_user(run: TaskRun, language: str) -> None:
    """Pause (waiting_user) while the user has taken over the live view. Called before every
    model step and right before any input is sent, so the agent never acts under the user."""
    if await user_in_control(run.session, run.user.id):
        await run.ask_user(_message("takeover", language), kind="takeover")


async def run_browser_task(run: TaskRun) -> dict[str, Any]:
    language = await run.language()
    approval = await run.resolved_approval()
    reply = await run.take_user_reply()
    try:
        async with open_user_browser(run.session, run.user.id) as browser:
            if approval is not None:
                await _record_approval(run, browser, approval)
            if reply is not None:
                await run.step({"action": "user_reply", "text": reply}, {"ok": True})
            await _yield_to_user(run, language)
            if not run.steps:
                await browser.close_other_tabs()
            return await _loop(run, browser, language)
    except ComputerError as e:
        raise TaskFailed(user_message("computer", language)) from e


async def _loop(run: TaskRun, browser: Browser, language: str) -> dict[str, Any]:
    settings = get_settings()
    model_failures = 0
    while True:
        if len(run.steps) >= settings.browser_max_steps:
            found = "; ".join(findings(run.steps)) or "nothing yet"
            raise TaskFailed(
                f"Stopped after {len(run.steps)} steps without finishing. Found so far: "
                + wrap_untrusted("browser task", found)
            )
        await _yield_to_user(run, language)
        await touch(run.session, run.user.id)
        obs = await browser.observe()

        if is_stuck(run.steps):
            await run.step({"action": "ask_user", "text": "stuck", "auto": True}, {"ok": True})
            await run.ask_user(_message("stuck", language, site=_site(obs.url)), kind="question")

        try:
            action, error = await next_action(run, obs, language)
        except SarvamError as e:
            action, error = None, f"model error: {e}"
        if action is None:
            model_failures += 1
            await _record(run, browser, {"action": "invalid"}, {"ok": False, "error": error}, obs)
            if model_failures >= MODEL_FAILURE_LIMIT:
                raise TaskFailed("The AI model could not decide the next step. Please try again later.")
            continue
        model_failures = 0
        kind = action["action"]
        text = (action.get("text") or "").strip()

        pause = forced_pause(action, obs)
        if pause is not None:
            stopped = _clean(action)
            if pause in ("login", "otp") and "text" in stopped:
                stopped["text"] = "(withheld)"  # never store what was meant for a password/OTP field
            await _record(run, None, stopped, {"ok": False, "error": f"stopped: needs {pause}"}, obs)
            await run.step({"action": "request_access", "text": pause, "auto": True}, {"ok": True})
            await run.ask_user(_message(pause, language, site=_site(obs.url)), kind=pause)

        wall = access_wall(obs)
        if kind in ("done", "fail") and wall is not None:
            # A finished task cannot take the next chat reply. Pause so "use Google"
            # or a take-over continues on this same page.
            await _record(run, browser, _clean(action), {"ok": False, "error": f"stopped: needs {wall}"}, obs)
            await run.step({"action": "request_access", "text": wall, "auto": True}, {"ok": True})
            await run.ask_user(_message(wall, language, site=_site(obs.url)), kind=wall)

        if kind == "done":
            await _record(run, browser, _clean(action), {"ok": True}, obs)
            return {
                "answer": wrap_untrusted("browser task", text),
                "findings": [wrap_untrusted("browser task", f) for f in findings(run.steps)],
                "final_url": obs.url,
            }
        if kind == "fail":
            await _record(run, None, _clean(action), {"ok": True}, obs)
            raise TaskFailed(wrap_untrusted("browser task", text))
        if kind == "extract":
            await _record(run, None, _clean(action), {"ok": True}, obs)
            continue
        if kind in ("ask_user", "request_access"):
            await _record(run, None, _clean(action), {"ok": True}, obs)
            pause_kind = "question" if kind == "ask_user" else access_kind(text, obs)
            await run.ask_user(text, kind=pause_kind)

        # The model call takes seconds; the user may have taken over meanwhile.
        await _yield_to_user(run, language)
        element = obs.element(action["id"]) if isinstance(action.get("id"), int) else None
        if is_irreversible(action, element):
            args = {
                "action": _clean(action),
                "page_url": obs.url,
                "page_title": obs.title,
                "element": element.render() if element else None,
                "element_name": element.name if element else None,
            }
            # Pauses the task (TaskPaused) unless a grant for this tool and site exists.
            result = await run.gate(TOOL, args, domain=browser.domain, browser=browser)
            outcome = result.output if result.status == "ok" else {"ok": False, **(result.output or {})}
            await _record(run, browser, _clean(action), outcome, obs)
            continue

        outcome = await browser.execute(action)
        await _record(run, browser, _clean(action), outcome, obs)


register_kind(TaskKind(KIND, run_browser_task, exclusive_per_user=True, uses_computer=True))


# --- The gated tool for irreversible browser actions ---


def _same_page(a: str, b: str) -> bool:
    return urldefrag(a).url.rstrip("/") == urldefrag(b).url.rstrip("/")


async def _perform(browser: Browser, args: dict[str, Any]) -> dict[str, Any]:
    """Run exactly the approved action, only if the page still shows what was approved."""
    action = args["action"]
    obs = await browser.observe()
    if not _same_page(obs.url, args["page_url"]):
        raise ToolError("The page changed before the approved action could run, so it was not performed.")
    if action.get("id") is not None:
        element = obs.element(action["id"])
        if element is None or element.name != args.get("element_name"):
            raise ToolError("The page changed before the approved action could run, so it was not performed.")
    outcome = await browser.execute(action)
    if not outcome.get("ok"):
        raise ToolError(outcome.get("error", "The action failed."))
    return outcome


async def browser_action(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    if await user_in_control(ctx.session, ctx.user.id):
        raise ToolError("You are controlling the browser, so the approved action was not performed.")
    if ctx.browser is not None:
        return await _perform(ctx.browser, args)
    # Approved from the UI while the task is paused: act in the user's computer directly.
    async with open_user_browser(ctx.session, ctx.user.id) as browser:
        return await _perform(browser, args)


async def browser_action_preview(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    action = args.get("action") or {}
    preview: dict[str, Any] = {
        "kind": "browser",
        "page_url": args.get("page_url"),
        "page_title": args.get("page_title"),
        "element": args.get("element_name"),
        "action": action.get("action"),
    }
    if action.get("text"):
        preview["text"] = action["text"]
    if ctx.browser is not None and ctx.task_id is not None:
        path, url = screenshot_file(ctx.task_id, f"approval-{uuid.uuid4().hex[:8]}.jpg")
        with contextlib.suppress(PlaywrightError):
            await ctx.browser.screenshot(path)
            preview["screenshot_url"] = url
    return preview


register(
    Tool(
        name=TOOL,
        description="Perform an irreversible action (submit, book, send...) in the user's browser.",
        parameters=obj(
            {"action": {"type": "object"}, "page_url": {"type": "string"}}, ["action", "page_url"]
        ),
        risk=Risk.EXTERNAL,
        handler=browser_action,
        preview=browser_action_preview,
        for_dispatcher=False,
    )
)
