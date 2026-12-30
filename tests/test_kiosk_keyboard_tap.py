"""One tap with the on-screen keyboard open, in a real browser (touch events, a finger that rests ~90 ms).

Playwright is not a dependency of the project; without it (or its Chromium) these tests are skipped:
`uv run --with playwright pytest -q tests/test_kiosk_keyboard_tap.py`"""

import threading
import time
from collections.abc import Iterator
from types import SimpleNamespace

import pytest
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from personal_claude_assistant.kiosk.web import kiosk_web_router

sync_api = pytest.importorskip("playwright.sync_api")

SIZES = [(1280, 800), (800, 480)]
KB_OPEN = "document.body.classList.contains('kb-open')"


@pytest.fixture(scope="module")
def server() -> Iterator[SimpleNamespace]:
    """The real page with an invented API on a free loopback port; `calls` collects what the page posts."""
    app = FastAPI()
    calls: list[tuple[str, dict]] = []
    app.include_router(kiosk_web_router())

    @app.get("/api/v1/status")
    async def status() -> dict:
        return {"ready": True}

    @app.post("/api/v1/pair")
    async def pair(request: Request) -> dict:
        calls.append(("pair", await request.json()))
        return {"token": "demo-token"}

    @app.post("/api/v1/chat")
    async def chat(request: Request) -> dict:
        calls.append(("chat", await request.json()))
        return {"ok": True}

    @app.api_route("/api/v1/{path:path}", methods=["GET", "POST"])
    async def other(path: str) -> JSONResponse:
        return JSONResponse({"detail": "not found"}, status_code=404)

    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error"))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    end = time.monotonic() + 10
    while not srv.started and time.monotonic() < end:
        time.sleep(0.02)
    port = srv.servers[0].sockets[0].getsockname()[1]
    yield SimpleNamespace(url=f"http://127.0.0.1:{port}/kiosk", calls=calls)
    srv.should_exit = True
    thread.join(10)


@pytest.fixture(scope="module")
def browser() -> Iterator:
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except sync_api.Error as e:
            pytest.skip(f"no Chromium for Playwright: {str(e).splitlines()[0]}")
        yield b
        b.close()


@pytest.fixture(params=SIZES, ids=lambda s: f"{s[0]}x{s[1]}")
def kiosk(request, server, browser) -> Iterator[SimpleNamespace]:
    w, h = request.param
    ctx = browser.new_context(viewport={"width": w, "height": h}, has_touch=True)
    page = ctx.new_page()
    cdp = ctx.new_cdp_session(page)
    server.calls.clear()

    def tap(selector: str) -> None:
        box = page.locator(selector).bounding_box()
        assert box, selector
        point = {"x": box["x"] + box["width"] / 2, "y": box["y"] + box["height"] / 2}
        cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [point]})
        page.wait_for_timeout(90)
        cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        page.wait_for_timeout(500)

    def paired() -> None:
        page.add_init_script("localStorage.setItem('jarvis.kiosk.token', 'demo-token')")
        page.goto(server.url)
        page.wait_for_selector("#home:not([hidden])")
        page.wait_for_timeout(400)

    yield SimpleNamespace(page=page, tap=tap, paired=paired, url=server.url, calls=server.calls)
    ctx.close()


def test_one_tap_on_send_sends_and_closes_the_keyboard(kiosk):
    kiosk.paired()
    kiosk.tap("#kbd-toggle")
    assert kiosk.page.evaluate(KB_OPEN)
    kiosk.tap('#kb [data-key="h"]')
    kiosk.tap("#chat-send")
    assert [(n, b["text"]) for n, b in kiosk.calls] == [("chat", "H")]
    assert not kiosk.page.evaluate(KB_OPEN)


def test_one_tap_on_pair_pairs_and_closes_the_keyboard(kiosk):
    kiosk.page.goto(kiosk.url)
    kiosk.page.wait_for_selector("#pair:not([hidden])")
    kiosk.tap("#pair-code")
    assert kiosk.page.evaluate(KB_OPEN)
    kiosk.tap('#kb [data-key="x"]')
    kiosk.tap("#pair-go")
    assert [(n, b["code"]) for n, b in kiosk.calls] == [("pair", "X")]
    assert not kiosk.page.evaluate(KB_OPEN)
    assert kiosk.page.locator("#home").is_visible()


def test_send_with_an_empty_box_only_closes_the_keyboard(kiosk):
    kiosk.paired()
    kiosk.tap("#kbd-toggle")
    kiosk.tap("#chat-send")
    assert kiosk.calls == [] and not kiosk.page.evaluate(KB_OPEN)


@pytest.mark.parametrize("outside", ["#home-clock", "#speaker", "#kb .close"])
def test_a_tap_elsewhere_still_closes_the_keyboard(kiosk, outside):
    kiosk.paired()
    kiosk.tap("#kbd-toggle")
    kiosk.tap('#kb [data-key="h"]')
    assert kiosk.page.evaluate(KB_OPEN)
    kiosk.tap(outside)
    assert not kiosk.page.evaluate(KB_OPEN)
    assert kiosk.calls == []


def test_a_tap_outside_the_pair_form_still_closes_the_keyboard(kiosk):
    kiosk.page.goto(kiosk.url)
    kiosk.page.wait_for_selector("#pair:not([hidden])")
    kiosk.tap("#pair-code")
    assert kiosk.page.evaluate(KB_OPEN)
    kiosk.tap("#pair-hint")
    assert not kiosk.page.evaluate(KB_OPEN)
    assert kiosk.calls == []


def test_one_tap_on_start_starts_the_timer_and_closes_the_keyboard(kiosk):
    kiosk.paired()
    kiosk.tap('.tile[data-panel="timer"]')
    kiosk.tap('input[data-kb="start"]')
    assert kiosk.page.evaluate(KB_OPEN)
    kiosk.tap('#kb [data-key="7"]')
    kiosk.tap('form:has(input[data-kb="start"]) button')
    assert not kiosk.page.evaluate(KB_OPEN)
    assert kiosk.page.evaluate("Object.values(localStorage).some((v) => Number(v) > Date.now() + 360000)")
