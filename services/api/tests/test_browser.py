"""Page observation and action executors against local HTML in headless Chromium."""

import pytest
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import async_playwright

from app.computer.browser import ActionError, Browser, check_url

FORM = """
<html><head><title>Book a train</title></head><body>
<h1>Search trains</h1>
<label for="from">From station</label><input id="from" value="">
<input id="to" placeholder="To station">
<input aria-label="Journey date" type="date">
<label>Password <input type="password" value="secret123"></label>
<select id="cls" aria-label="Class"><option>All</option><option>AC 3 Tier (3A)</option><option>Sleeper (SL)</option></select>
<label class="pretty"><input type="checkbox" id="tatkal" style="opacity:0;position:absolute"> Tatkal only</label>
<button id="search" onclick="document.getElementById('out').textContent='Searched ' + document.getElementById('from').value">Search trains</button>
<button disabled>Book now</button>
<button style="display:none">Hidden button</button>
<div aria-hidden="true"><button>Decorative</button></div>
<a href="#" role="button" aria-label="Open menu"><span role="button">Open menu</span></a>
<button id="popup" onclick="window.open('about:blank')">Open offers</button>
<p id="out"></p>
<div style="height:3000px"></div>
<a href="#bottom" id="far">Terms and conditions</a>
<iframe src="https://www.google.com/recaptcha/api2/anchor?k=x" width="10" height="10"></iframe>
</body></html>
"""


@pytest.fixture
async def browser():
    async with async_playwright() as pw:
        try:
            chromium = await pw.chromium.launch()
        except PlaywrightError as e:
            pytest.skip(f"Chromium not installed for Playwright: {e}")
        context = await chromium.new_context(viewport={"width": 1280, "height": 800})
        page = await context.new_page()
        await page.route("**/recaptcha/**", lambda route: route.fulfill(body="<html></html>"))
        await page.set_content(FORM)
        yield Browser(context, page)
        await chromium.close()


def _by_name(obs, name):
    return next(e for e in obs.elements if e.name == name)


async def test_observation_lists_labelled_visible_elements(browser):
    obs = await browser.observe()
    names = [e.name for e in obs.elements]
    assert names[:3] == ["From station", "To station", "Journey date"]
    assert "Hidden button" not in names and "Decorative" not in names
    assert names.count("Open menu") == 1  # nested wrapper with the same label is skipped

    assert _by_name(obs, "Password").value == "(filled)"  # never the real password
    assert _by_name(obs, "Class").options == ["All", "AC 3 Tier (3A)", "Sleeper (SL)"]
    assert _by_name(obs, "Tatkal only").kind == "checkbox"
    assert _by_name(obs, "Book now").disabled
    assert not _by_name(obs, "Terms and conditions").in_view
    assert obs.signals["password_field"] and obs.signals["captcha"]
    assert not obs.signals["card_field"]

    text = obs.render()
    assert text.startswith("URL: about:blank\nTITLE: Book a train")
    assert '[1] input[text] "From station" value=""' in text
    assert '<untrusted source="webpage">' in text and "Search trains" in text
    assert text.index("Terms and conditions") > text.index("off screen")
    assert "secret123" not in text


async def test_ids_point_at_the_listed_elements(browser):
    obs = await browser.observe()
    for el in obs.elements:
        tagged = await browser.page.locator(f'[data-ps-id="{el.id}"]').count()
        assert tagged == 1, el


async def test_type_click_select_and_checkbox(browser):
    obs = await browser.observe()
    frm, search = _by_name(obs, "From station").id, _by_name(obs, "Search trains").id
    assert (await browser.execute({"action": "type", "id": frm, "text": "Hyderabad"}))["ok"]
    assert (await browser.execute({"action": "click", "id": search}))["ok"]
    assert await browser.page.text_content("#out") == "Searched Hyderabad"

    r = await browser.execute({"action": "select", "id": _by_name(obs, "Class").id, "text": "3A"})
    assert r["ok"], r
    assert await browser.page.eval_on_selector("#cls", "e => e.value") == "AC 3 Tier (3A)"

    assert (await browser.execute({"action": "click", "id": _by_name(obs, "Tatkal only").id}))["ok"]
    assert await browser.page.is_checked("#tatkal")
    assert _by_name(await browser.observe(), "Tatkal only").value == "checked"


async def test_clear_errors_for_bad_ids_and_wrong_actions(browser):
    obs = await browser.observe()
    r = await browser.execute({"action": "click", "id": 999})
    assert not r["ok"] and "no element [999]" in r["error"]
    r = await browser.execute({"action": "click", "id": None})
    assert not r["ok"] and "number of an element" in r["error"]
    r = await browser.execute({"action": "click", "id": _by_name(obs, "Book now").id})
    assert not r["ok"] and "disabled" in r["error"]
    r = await browser.execute({"action": "type", "id": _by_name(obs, "Search trains").id, "text": "x"})
    assert not r["ok"] and "use click" in r["error"]
    r = await browser.execute({"action": "select", "id": _by_name(obs, "Class").id, "text": "First class"})
    assert not r["ok"] and "No option" in r["error"]
    r = await browser.execute({"action": "fly"})
    assert not r["ok"] and "Unknown browser action" in r["error"]


async def test_stale_id_after_page_change(browser):
    obs = await browser.observe()
    target = _by_name(obs, "From station").id
    await browser.page.set_content("<button>Something else</button>")
    r = await browser.execute({"action": "type", "id": target, "text": "x"})
    assert not r["ok"] and "no longer on the page" in r["error"]


async def test_scroll_press_key_wait_and_new_tab(browser):
    r = await browser.execute({"action": "scroll", "text": "down"})
    assert r == {"ok": True, "message": "scrolled down"}
    obs = await browser.observe()
    assert obs.scroll_y > 0 and "more above" in obs.scroll_note()

    assert (await browser.execute({"action": "press_key", "text": "escape"}))["message"] == "pressed Escape"
    assert (await browser.execute({"action": "wait", "text": "0.5"}))["ok"]

    first = browser.page
    r = await browser.execute({"action": "click", "id": _by_name(obs, "Open offers").id})
    assert r["ok"] and r.get("new_tab")
    assert browser.page is not first
    assert (await browser.observe()).tabs == 2


@pytest.mark.parametrize(
    "url,expected",
    [
        ("irctc.co.in", "https://irctc.co.in"),
        ("https://www.redbus.in/search?x=1", "https://www.redbus.in/search?x=1"),
        ("http://example.com", "http://example.com"),
    ],
)
def test_check_url_accepts_public_sites(url, expected):
    assert check_url(url) == expected


@pytest.mark.parametrize(
    "url",
    [
        "",
        "file:///etc/hosts",
        "javascript:alert(1)",
        "chrome://settings",
        "http://localhost:8000/api/me",
        "http://127.0.0.1:5432",
        "http://192.168.1.1/admin",
        "http://169.254.169.254/latest/meta-data",
        "http://host.docker.internal:8000",
        "http://printer.local",
    ],
)
def test_check_url_blocks_local_and_non_web_addresses(url):
    with pytest.raises(ActionError):
        check_url(url)
