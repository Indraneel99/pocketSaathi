"""Playwright control of the user's computer and the text observation the browser agent
sees (ARCHITECTURE section 5, D005). The model never gets screenshots; it gets a numbered
list of interactive elements (tagged in the page with data-ps-id) and truncated page text.
"""

import asyncio
import contextlib
import ipaddress
import logging
import re
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse, urlunparse

import httpx
from playwright.async_api import BrowserContext, Page, async_playwright
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeout
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.untrusted import wrap_untrusted
from app.computer.connect import computer_http
from app.computer.provisioner import ensure_computer
from app.config import get_settings

log = logging.getLogger(__name__)

ATTR = "data-ps-id"
MAX_ELEMENTS = 150
MAX_TEXT = 3000
MAX_WAIT_SECONDS = 5
ACTION_TIMEOUT_MS = 6000
NAVIGATION_TIMEOUT_MS = 25000
KEYS = {
    "enter": "Enter",
    "tab": "Tab",
    "escape": "Escape",
    "esc": "Escape",
    "backspace": "Backspace",
    "arrowdown": "ArrowDown",
    "arrowup": "ArrowUp",
    "arrowleft": "ArrowLeft",
    "arrowright": "ArrowRight",
    "pagedown": "PageDown",
    "pageup": "PageUp",
    "space": "Space",
}
FREE_TEXT_KINDS = {
    "input[text]",
    "input[search]",
    "input[email]",
    "input[tel]",
    "input[url]",
    "textarea",
    "textbox",
    "searchbox",
    "combobox",
}
BLOCKED_HOSTS = {"localhost", "host.docker.internal", "gateway.docker.internal", "metadata.google.internal"}

OBSERVE_JS = r"""
({attr, maxElements, maxText}) => {
  document.querySelectorAll('[' + attr + ']').forEach(e => e.removeAttribute(attr));
  const SELECTOR = [
    'a[href]', 'button', 'input:not([type=hidden])', 'select', 'textarea', 'summary',
    '[role=button]', '[role=link]', '[role=tab]', '[role=menuitem]', '[role=menuitemcheckbox]',
    '[role=menuitemradio]', '[role=checkbox]', '[role=radio]', '[role=option]', '[role=combobox]',
    '[role=switch]', '[role=textbox]', '[role=searchbox]', '[contenteditable=""]', '[contenteditable=true]',
  ].join(',');
  const vw = window.innerWidth, vh = window.innerHeight;
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const cut = (s, n) => s.length > n ? s.slice(0, n - 1) + '…' : s;

  const shown = el => {
    const r = el.getBoundingClientRect();
    if (r.width < 1 || r.height < 1) return null;
    const st = getComputedStyle(el);
    if (st.visibility === 'hidden' || st.display === 'none' || parseFloat(st.opacity) === 0) return null;
    if (el.closest('[aria-hidden="true"]')) return null;
    return r;
  };

  const inputType = el => (el.getAttribute('type') || 'text').toLowerCase();

  const kind = el => {
    const tag = el.tagName.toLowerCase();
    const role = el.getAttribute('role');
    if (tag === 'input') {
      const t = inputType(el);
      if (['submit', 'button', 'reset', 'image'].includes(t)) return 'button';
      if (t === 'checkbox' || t === 'radio') return t;
      return 'input[' + t + ']';
    }
    if (tag === 'select') return 'select';
    if (tag === 'textarea') return 'textarea';
    if (role) return role;
    if (tag === 'a') return 'link';
    if (tag === 'button' || tag === 'summary') return 'button';
    if (el.isContentEditable) return 'textbox';
    return tag;
  };

  const aria = el => {
    const label = el.getAttribute('aria-label');
    if (clean(label)) return label;
    const by = el.getAttribute('aria-labelledby');
    if (by) {
      const t = by.split(/\s+/).map(id => (document.getElementById(id) || {}).innerText || '').join(' ');
      if (clean(t)) return t;
    }
    return '';
  };

  const name = el => {
    const tag = el.tagName;
    const role = el.getAttribute('role');
    const field = tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || el.isContentEditable
      || ['textbox', 'searchbox', 'combobox'].includes(role);
    if (tag === 'INPUT' && ['submit', 'button', 'reset'].includes(inputType(el))) return el.value || aria(el);
    // What the user sees beats aria-label on buttons and links: some sites put junk there.
    if (!field) {
      const visible = clean(el.innerText);
      if (visible && visible.length <= 80) return visible;
    }
    const a = aria(el);
    if (a) return a;
    if (el.labels && el.labels.length) {
      const t = Array.from(el.labels).map(l => l.innerText).join(' ');
      if (clean(t)) return t;
    }
    if (field) {
      return el.getAttribute('placeholder') || el.getAttribute('title') || el.getAttribute('name') || '';
    }
    let t = el.innerText;
    if (!clean(t)) {
      const img = el.querySelector('img[alt]');
      t = img ? img.alt : '';
    }
    return t || el.getAttribute('title') || '';
  };

  const value = el => {
    const tag = el.tagName;
    if (tag === 'INPUT') {
      const t = inputType(el);
      if (t === 'checkbox' || t === 'radio') return el.checked ? 'checked' : 'unchecked';
      if (t === 'password') return el.value ? '(filled)' : '';
      if (['submit', 'button', 'reset', 'image'].includes(t)) return null;
      return el.value;
    }
    if (tag === 'TEXTAREA') return el.value;
    if (tag === 'SELECT') return el.selectedIndex >= 0 ? clean(el.options[el.selectedIndex].text) : '';
    if (el.isContentEditable) return el.innerText;
    const checked = el.getAttribute('aria-checked') || el.getAttribute('aria-selected');
    return checked === null ? null : (checked === 'true' ? 'checked' : 'unchecked');
  };

  // Covered by a popup, cookie banner or overlay: the topmost element at its centre is unrelated.
  const covered = (el, r) => {
    const x = Math.min(Math.max(r.left + r.width / 2, 0), vw - 1);
    const y = Math.min(Math.max(r.top + r.height / 2, 0), vh - 1);
    const top = document.elementFromPoint(x, y);
    return !!top && !(top === el || el.contains(top) || top.contains(el));
  };

  // Calendar cells, autocomplete suggestions and similar widgets are plain divs/tds wired up
  // with JS; the pointer cursor (or an onclick attribute) is the only hint they are clickable.
  const SKIP_TAGS = new Set(['HTML', 'BODY', 'SCRIPT', 'STYLE', 'NOSCRIPT', 'SVG', 'PATH', 'IFRAME']);
  const LIST_RE = /auto-?complete|suggest|typeahead|dropdown|ui-menu|listbox/i;
  const listRow = el => {
    const p = el.parentElement;
    return !!p && LIST_RE.test((typeof p.className === 'string' ? p.className : '') + ' ' + p.id);
  };
  const pointer = el => el.hasAttribute('onclick') || getComputedStyle(el).cursor === 'pointer' || listRow(el);
  const scriptClickable = el => {
    if (SKIP_TAGS.has(el.tagName.toUpperCase()) || el.closest(SELECTOR) || el.querySelector(SELECTOR)) return false;
    if (!pointer(el)) return false;
    // cursor is inherited: only the outermost pointer element is the real target.
    const p = el.parentElement;
    if (p && p !== document.body && (p.hasAttribute('onclick') || getComputedStyle(p).cursor === 'pointer')) return false;
    const t = clean(el.innerText);
    const img = el.tagName === 'IMG' ? el : el.querySelector('img[alt]');
    return (t.length > 0 && t.length <= 80) || !!(img && clean(img.alt));
  };

  const candidates = [];
  const seen = new Set();
  const all = document.body ? document.body.querySelectorAll('*') : [];
  Array.from(all).forEach((el, order) => {
    const native = el.matches(SELECTOR);
    if (!native && !scriptClickable(el)) return;
    let target = el;
    let rect = shown(el);
    // Styled checkboxes/radios hide the real input; act on its visible label instead.
    if (!rect && el.tagName === 'INPUT' && ['checkbox', 'radio'].includes(inputType(el)) && el.labels && el.labels[0]) {
      target = el.labels[0];
      rect = shown(target);
    }
    if (!rect || seen.has(target)) return;
    const label = cut(clean(name(el)), 80);
    // Skip wrappers repeating the same label as an ancestor that is already listed.
    const parent = el.parentElement && el.parentElement.closest(SELECTOR);
    if (parent && seen.has(parent) && clean(name(parent)) === clean(name(el))) return;
    seen.add(target);
    const inView = rect.bottom > 0 && rect.top < vh && rect.right > 0 && rect.left < vw;
    const dist = inView ? 0 : (rect.top >= vh ? rect.top - vh : -rect.bottom + vh * 4);
    const item = {el: target, order, inView, dist, native, kind: native ? kind(el) : (listRow(el) ? 'suggestion' : 'clickable'), name: label,
                  covered: inView && covered(target, rect),
                  disabled: !!(el.disabled || el.getAttribute('aria-disabled') === 'true')};
    const v = value(el);
    if (v !== null && v !== undefined) item.value = cut(clean(v), 100);
    if (el.tagName === 'SELECT') {
      item.options = Array.from(el.options).slice(0, 15).map(o => cut(clean(o.text), 40));
    }
    candidates.push(item);
  });

  // A script-clickable with the same text as a real control is its caption ("From" next to the
  // From input); listing both makes the model click the caption.
  const nativeNames = new Set(candidates.filter(c => c.native).map(c => c.name.toLowerCase()));
  const caption = c => /\p{L}{2}/u.test(c.name) && nativeNames.has(c.name.toLowerCase());
  const usable = candidates.filter(c => c.native || !caption(c));
  // Usable on-screen elements first: an open popup or calendar must not lose its slots to the
  // page it covers.
  const rank = c => c.inView ? (c.covered ? 1 : 0) : 2 + c.dist;
  const chosen = usable.slice().sort((a, b) => rank(a) - rank(b)).slice(0, maxElements);
  chosen.sort((a, b) => a.order - b.order);
  const elements = chosen.map((c, i) => {
    c.el.setAttribute(attr, String(i + 1));
    const out = {id: i + 1, kind: c.kind, name: c.name, in_view: c.inView, covered: c.covered,
                 disabled: c.disabled};
    if ('value' in c) out.value = c.value;
    if (c.options) out.options = c.options;
    return out;
  });

  const body = document.body ? document.body.innerText : '';
  const text = body.replace(/[ \t\u00a0]+/g, ' ').replace(/\n\s*\n+/g, '\n').trim();
  const pageHeight = Math.max(document.documentElement.scrollHeight, document.body ? document.body.scrollHeight : 0);
  // innerText has no positions; start the excerpt roughly where the viewport is.
  const start = pageHeight > vh
    ? Math.max(0, Math.floor(text.length * window.scrollY / pageHeight) - 200) : 0;
  const excerpt = text.slice(start, start + maxText);

  const q = s => document.querySelector(s) !== null;
  const iframes = Array.from(document.querySelectorAll('iframe')).map(f => f.src || '').filter(Boolean);
  const signals = {
    password_field: q('input[type=password]'),
    otp_field: q('input[autocomplete="one-time-code"], input[name*=otp i], input[id*=otp i], input[placeholder*=OTP]'),
    card_field: q('input[autocomplete^="cc-"], input[name*=cardnumber i], input[name*=card_number i], input[id*=cardnumber i]'),
    captcha: iframes.some(s => /recaptcha|hcaptcha|turnstile|challenges\.cloudflare|captcha/i.test(s))
      || q('.g-recaptcha, .h-captcha, .cf-turnstile, [data-sitekey]'),
  };
  return {
    url: location.href, title: document.title, elements,
    text: excerpt, text_start: start, text_length: text.length,
    scroll_y: Math.round(window.scrollY), viewport_height: vh, page_height: pageHeight, signals,
  };
}
"""


class ActionError(Exception):
    """The action could not be carried out; the message goes back to the model."""


@dataclass
class Element:
    id: int
    kind: str
    name: str
    in_view: bool = True
    covered: bool = False
    disabled: bool = False
    value: str | None = None
    options: list[str] = field(default_factory=list)

    def render(self) -> str:
        line = f'[{self.id}] {self.kind} "{self.name}"'
        if self.value is not None:
            line += f' value="{self.value}"'
        if self.options:
            line += " options=" + "|".join(self.options)
        if self.disabled:
            line += " (disabled)"
        return line


@dataclass
class Observation:
    url: str
    title: str
    elements: list[Element]
    text: str
    tabs: int = 1
    text_start: int = 0
    text_length: int = 0
    scroll_y: int = 0
    viewport_height: int = 0
    page_height: int = 0
    signals: dict[str, bool] = field(default_factory=dict)

    @classmethod
    def from_page(cls, raw: dict[str, Any], tabs: int) -> "Observation":
        elements = [
            Element(
                id=e["id"],
                kind=e["kind"],
                name=e["name"],
                in_view=e["in_view"],
                covered=e["covered"],
                disabled=e["disabled"],
                value=e.get("value"),
                options=e.get("options") or [],
            )
            for e in raw["elements"]
        ]
        return cls(
            url=raw["url"],
            title=raw["title"],
            elements=elements,
            text=raw["text"],
            tabs=tabs,
            text_start=raw["text_start"],
            text_length=raw["text_length"],
            scroll_y=raw["scroll_y"],
            viewport_height=raw["viewport_height"],
            page_height=raw["page_height"],
            signals=raw["signals"],
        )

    def element(self, element_id: int) -> Element | None:
        return next((e for e in self.elements if e.id == element_id), None)

    def scroll_note(self) -> str:
        if self.page_height <= self.viewport_height + 10:
            return "whole page visible"
        below = self.page_height - self.scroll_y - self.viewport_height
        parts = [f"at {self.scroll_y}px of {self.page_height}px"]
        parts.append("more below" if below > 10 else "at the bottom")
        if self.scroll_y > 10:
            parts.append("more above")
        return ", ".join(parts)

    @property
    def has_popup(self) -> bool:
        return any(e.covered for e in self.elements)

    def render(self) -> str:
        """The text the model sees. Everything from the page is wrapped as untrusted."""
        in_view = [e.render() for e in self.elements if e.in_view and not e.covered]
        covered = [e.render() for e in self.elements if e.covered]
        off_view = [e.render() for e in self.elements if not e.in_view]
        page = ["ELEMENTS (visible now):", *(in_view or ["(none)"])]
        if covered:
            # Not listed: the model kept picking them (e.g. a banner's close button) over the popup's own.
            page.append(
                f"({len(covered)} more elements are behind a popup or overlay and cannot be used until it is closed)"
            )
        if off_view:
            page += ["ELEMENTS (off screen, scroll to reach or act directly):", *off_view]
        excerpt = self.text
        if self.text_start > 0:
            excerpt = "..." + excerpt
        if self.text_start + len(self.text) < self.text_length:
            excerpt += "..."
        page += ["PAGE TEXT:", excerpt or "(empty)"]
        return "\n".join(
            [
                f"URL: {self.url}",
                f"TITLE: {self.title}",
                f"TABS: {self.tabs} open",
                f"SCROLL: {self.scroll_note()}",
                wrap_untrusted("web page", "\n".join(page)),
            ]
        )

    def summary(self) -> dict[str, Any]:
        """Compact form stored in task_steps.observation (not the full page)."""
        return {
            "url": self.url,
            "title": self.title,
            "elements": len(self.elements),
            "tabs": self.tabs,
            "signals": {k: v for k, v in self.signals.items() if v},
        }


def check_url(url: str) -> str:
    """Normalise a URL the model wants to open; only public http(s) sites are allowed."""
    url = (url or "").strip()
    if not url:
        raise ActionError("navigate needs a url")
    # "javascript:..." has a scheme; "example.com:8080/x" does not.
    if not re.match(r"[a-z][a-z0-9+.-]*:(?!\d)", url, re.IGNORECASE):
        url = "https://" + url
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ActionError(f"Only http and https web addresses can be opened, not {url!r}")
    host = parsed.hostname.lower()
    if host in BLOCKED_HOSTS or host.endswith((".internal", ".local", ".localhost")):
        raise ActionError(f"{host} is not a public website")
    with contextlib.suppress(ValueError):
        ip = ipaddress.ip_address(host)
        if not ip.is_global:
            raise ActionError(f"{host} is not a public website")
    return url


def domain_of(url: str) -> str:
    return (urlparse(url).hostname or "").lower()


class Browser:
    """One connection to a Chromium instance; tracks which tab the agent is working in."""

    def __init__(self, context: BrowserContext, page: Page):
        self.context = context
        self.page = page
        self.last: Observation | None = None

    @property
    def domain(self) -> str:
        return domain_of(self.page.url)

    def _current_page(self) -> Page:
        if self.page.is_closed():
            open_pages = [p for p in self.context.pages if not p.is_closed()]
            if not open_pages:
                raise ActionError("The browser has no open tabs")
            self.page = open_pages[-1]
        return self.page

    async def close_other_tabs(self) -> int:
        """Close every tab but the current one. Logins live in cookies, so nothing is lost,
        and leftover heavy tabs starve the small computer's CPU."""
        current = self._current_page()
        others = [p for p in self.context.pages if p is not current and not p.is_closed()]
        for p in others:
            with contextlib.suppress(PlaywrightError):
                await p.close()
        return len(others)

    async def _settle(self) -> None:
        page = self._current_page()
        # Polling readyState instead of wait_for_load_state: the latter stalls on pages
        # restored from the back/forward cache.
        for _ in range(40):
            try:
                if await page.evaluate("document.readyState") != "loading":
                    break
            except PlaywrightError:
                pass  # mid-navigation; the old document is gone
            await asyncio.sleep(0.2)
        with contextlib.suppress(PlaywrightTimeout, PlaywrightError):
            await page.wait_for_load_state("networkidle", timeout=2500)

    async def observe(self) -> Observation:
        page = self._current_page()
        raw: dict[str, Any] | None = None
        for _ in range(3):
            try:
                raw = await page.evaluate(
                    OBSERVE_JS, {"attr": ATTR, "maxElements": MAX_ELEMENTS, "maxText": MAX_TEXT}
                )
                break
            except PlaywrightError as e:
                # The page navigated while we were reading it.
                if "context was destroyed" not in str(e) and "navigation" not in str(e).lower():
                    raise
                await self._settle()
        if raw is None:
            raise ActionError("The page kept changing and could not be read")
        tabs = len([p for p in self.context.pages if not p.is_closed()])
        self.last = Observation.from_page(raw, tabs)
        return self.last

    async def screenshot(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        data = await self._current_page().screenshot(type="jpeg", quality=60, timeout=10000)
        await asyncio.to_thread(path.write_bytes, data)

    async def _element(self, element_id: Any) -> tuple[Any, Element | None]:
        try:
            n = int(element_id)
        except (TypeError, ValueError):
            raise ActionError("This action needs the number of an element from the list in 'id'") from None
        known = self.last.element(n) if self.last else None
        if self.last is not None and known is None:
            raise ActionError(f"There is no element [{n}] in the current list. Use an id from the list.")
        locator = self._current_page().locator(f'[{ATTR}="{n}"]')
        if await locator.count() == 0:
            raise ActionError(f"Element [{n}] is no longer on the page (it changed). Look at the new list.")
        if known is not None and known.disabled:
            raise ActionError(f"Element [{n}] is disabled. Fill the required fields first or pick another.")
        return locator.first, known

    async def _relocate(self, action: dict[str, Any]) -> dict[str, Any] | None:
        """The page re-rendered the chosen element (losing our tag): find the same control again."""
        try:
            old = self.last.element(int(action.get("id"))) if self.last else None
        except (TypeError, ValueError):
            return None
        page = self._current_page()
        if old is None or page.url != self.last.url or await page.locator(f'[{ATTR}="{old.id}"]').count():
            return None
        obs = await self.observe()
        same = [e for e in obs.elements if e.kind == old.kind and e.name == old.name]
        return {**action, "id": same[0].id} if len(same) == 1 else None

    async def _dispatch_relocating(self, name: Any, action: dict[str, Any]) -> str:
        try:
            return await self._dispatch(name, action)
        except (ActionError, PlaywrightTimeout):
            if action.get("id") is None:
                raise
            moved = await self._relocate(action)
            if moved is None:
                raise
            return await self._dispatch(name, moved)

    async def execute(self, action: dict[str, Any]) -> dict[str, Any]:
        """Run one action. Returns an outcome dict; failures come back as ok=False with a reason."""
        name = action.get("action")
        before_url = self._current_page().url
        before_pages = {id(p) for p in self.context.pages}
        try:
            message = await self._dispatch_relocating(name, action)
        except ActionError as e:
            return {"ok": False, "error": str(e)}
        except PlaywrightTimeout as e:
            if name in ("navigate", "go_back"):
                return {"ok": False, "error": f"{name} timed out; the site is slow or not responding"}
            if "intercepts pointer events" in str(e):
                return {
                    "ok": False,
                    "error": f"[{action.get('id')}] is covered by another element (a popup, banner or open "
                    "list). Close it or pick from it first.",
                }
            return {"ok": False, "error": f"{name} timed out; the element may be covered or not ready"}
        except PlaywrightError as e:
            first = str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__
            return {"ok": False, "error": f"{name} failed: {first[:200]}"}

        new_tab = False
        if name in ("click", "type", "press_key"):
            await asyncio.sleep(0.4)
            fresh = [p for p in self.context.pages if id(p) not in before_pages and not p.is_closed()]
            if fresh:
                self.page = fresh[-1]
                with contextlib.suppress(PlaywrightError):
                    await self.page.bring_to_front()
                new_tab = True
        await self._settle()
        after_url = self._current_page().url
        outcome: dict[str, Any] = {"ok": True, "message": message}
        if after_url != before_url:
            outcome["navigated_to"] = after_url
        if new_tab:
            outcome["new_tab"] = True
        return outcome

    async def _dispatch(self, name: Any, action: dict[str, Any]) -> str:
        page = self._current_page()
        text = action.get("text")
        if name == "navigate":
            url = check_url(action.get("url") or text or "")
            await page.goto(url, wait_until="domcontentloaded", timeout=NAVIGATION_TIMEOUT_MS)
            return f"opened {url}"
        if name == "click":
            locator, el = await self._element(action.get("id"))
            await locator.scroll_into_view_if_needed(timeout=ACTION_TIMEOUT_MS)
            await locator.click(timeout=ACTION_TIMEOUT_MS)
            return f"clicked {el.render() if el else action.get('id')}"
        if name == "type":
            locator, el = await self._element(action.get("id"))
            if text is None:
                raise ActionError("type needs the text to enter in 'text'")
            if el is not None and el.kind in (
                "checkbox",
                "radio",
                "button",
                "link",
                "select",
                "clickable",
                "suggestion",
            ):
                raise ActionError(f"[{el.id}] is a {el.kind}; use click or select instead of type")
            await locator.scroll_into_view_if_needed(timeout=ACTION_TIMEOUT_MS)
            text = str(text)
            try:
                # fill() fires no key events; autocomplete widgets that listen for keyup only
                # open their suggestions if the last character is really typed. Date, time and
                # number inputs reject partial values, so they get the whole value at once.
                if text and (el is None or el.kind in FREE_TEXT_KINDS):
                    await locator.fill(text[:-1], timeout=ACTION_TIMEOUT_MS)
                    await locator.press_sequentially(text[-1], timeout=ACTION_TIMEOUT_MS)
                else:
                    await locator.fill(text, timeout=ACTION_TIMEOUT_MS)
            except PlaywrightError:
                await locator.click(timeout=ACTION_TIMEOUT_MS)
                await page.keyboard.press("ControlOrMeta+A")
                await page.keyboard.type(str(text), delay=20)
            kept = ""
            with contextlib.suppress(PlaywrightError):
                actual = await locator.input_value(timeout=1000)
                if actual and actual != text and text.startswith(actual):
                    kept = (
                        f"; the field only kept {actual!r} (it has a length limit). "
                        "Pick a suggestion or type a shorter name or code"
                    )
            if action.get("submit"):
                await locator.press("Enter", timeout=ACTION_TIMEOUT_MS)
                return f"typed into [{action.get('id')}] and pressed Enter{kept}"
            return f"typed into [{action.get('id')}]{kept}"
        if name == "select":
            locator, el = await self._element(action.get("id"))
            if not text:
                raise ActionError("select needs the option to choose in 'text'")
            if el is not None and el.kind != "select":
                raise ActionError(
                    f"[{el.id}] is not a dropdown list; click it to open it, then click the option"
                )
            wanted = str(text).strip().lower()
            options = el.options if el else []
            match = next((o for o in options if o.lower() == wanted), None) or next(
                (o for o in options if wanted in o.lower()), None
            )
            # The observation lists at most 15 options; longer lists are searched by Playwright.
            if match is None and 0 < len(options) < 15:
                raise ActionError(f"No option {text!r} in [{action.get('id')}]. Options: {options}")
            try:
                chosen = await locator.select_option(label=match or str(text), timeout=2000)
            except PlaywrightTimeout:
                raise ActionError(f"No option {text!r} in [{action.get('id')}]") from None
            return f"selected {', '.join(chosen)} in [{action.get('id')}]"
        if name == "press_key":
            key = KEYS.get(str(text or "").lower().replace(" ", ""), str(text or ""))
            if not key:
                raise ActionError("press_key needs the key name in 'text', e.g. Enter")
            await page.keyboard.press(key)
            return f"pressed {key}"
        if name == "scroll":
            direction = -1 if str(text or "down").lower().startswith("up") else 1
            await page.evaluate("d => window.scrollBy(0, d * window.innerHeight * 0.8)", direction)
            return "scrolled " + ("up" if direction < 0 else "down")
        if name == "go_back":
            before = page.url
            # Pages restored from the back/forward cache fire no load events and return no
            # response, so wait only for the commit and compare URLs.
            await page.go_back(wait_until="commit", timeout=NAVIGATION_TIMEOUT_MS)
            if page.url == before:
                raise ActionError("There is no previous page in this tab")
            return "went back"
        if name == "wait":
            try:
                seconds = float(text or 2)
            except ValueError:
                seconds = 2
            await asyncio.sleep(max(0.5, min(seconds, MAX_WAIT_SECONDS)))
            return f"waited {seconds:g}s"
        raise ActionError(f"Unknown browser action {name!r}")


async def _active_page(context: BrowserContext) -> Page:
    pages = [p for p in context.pages if not p.url.startswith("devtools://")]
    for page in reversed(pages):
        with contextlib.suppress(PlaywrightError):
            if await page.evaluate("document.visibilityState") == "visible":
                return page
    return pages[-1] if pages else await context.new_page()


async def _reachable_cdp_url(cdp_url: str) -> str:
    """Playwright follows Chromium's webSocketDebuggerUrl, which often names 127.0.0.1:9222.
    Rewrite that to the host and published port we actually used to reach the computer."""
    parsed = urlparse(cdp_url)
    if parsed.scheme in ("ws", "wss") or not parsed.hostname or not parsed.port:
        return cdp_url
    try:
        async with httpx.AsyncClient(timeout=5.0) as http:
            advertised = (
                (await http.get(cdp_url.rstrip("/") + "/json/version")).json().get("webSocketDebuggerUrl")
            )
    except (httpx.HTTPError, ValueError):
        return cdp_url
    if not advertised:
        return cdp_url
    scheme = "wss" if parsed.scheme == "https" else "ws"
    rewritten = urlparse(advertised)._replace(scheme=scheme, netloc=f"{parsed.hostname}:{parsed.port}")
    return urlunparse(rewritten)


@contextlib.asynccontextmanager
async def connect(cdp_url: str) -> AsyncIterator[Browser]:
    """Attach to a running Chromium over CDP. Leaving the block only drops the connection;
    the browser (and the user's tabs and logins) keep running."""
    endpoint = await _reachable_cdp_url(cdp_url)
    async with async_playwright() as pw:
        browser = await pw.chromium.connect_over_cdp(endpoint, timeout=15000)
        # The default context is the persistent /profile one, so logins are shared with take-over.
        context = browser.contexts[0] if browser.contexts else await browser.new_context()
        yield Browser(context, await _active_page(context))


@contextlib.asynccontextmanager
async def open_user_browser(session: AsyncSession, user_id: uuid.UUID) -> AsyncIterator[Browser]:
    computer = await ensure_computer(session, user_id)
    async with connect(computer_http(computer.cdp_port)) as browser:
        yield browser


SCREENSHOT_NAME = re.compile(r"^[a-z0-9-]{1,40}\.jpg$")


def screenshot_file(task_id: uuid.UUID, name: str) -> tuple[Path, str]:
    """(absolute path, URL the web app loads it from). `name` is e.g. "3.jpg"."""
    if not SCREENSHOT_NAME.match(name):
        raise ValueError(f"bad screenshot name {name!r}")
    return (
        get_settings().media_path / "screenshots" / str(task_id) / name,
        f"/api/tasks/{task_id}/screenshots/{name}",
    )
