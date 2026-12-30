"""A streamed answer on the kiosk page, in a real browser: it grows by edits of one message.

Playwright is not a dependency of the project; without it (or its Chromium) the browser test is skipped:
`uv run --with playwright pytest -q tests/test_kiosk_streamed_answer.py`"""

import json
from pathlib import Path

import pytest

import personal_claude_assistant.kiosk as kiosk_pkg

APP_JS = Path(kiosk_pkg.__file__).parent / "web" / "app.js"
SHELL = Path(kiosk_pkg.__file__).parent / "web"


def test_edits_of_the_answer_on_screen_are_shown():
    """Runs without a browser: the edit branch must stay in `render`."""
    js = APP_JS.read_text(encoding="utf-8")
    assert "else if (m.id === answer) say(m.text);" in js


def frame(kind: str, **message) -> str:
    return f"event: {kind}\ndata: {json.dumps(message, ensure_ascii=False)}\n\n"


STREAM = [
    frame("message.created", id=1, role="user", text="What can I cook?"),
    frame("message.created", id=2, role="assistant", text="The spinach should ▌"),
    frame("message.edited", id=2, role="assistant", text="The spinach should be used first. ▌"),
    frame(
        "message.edited", id=2, role="assistant", text="The spinach should be used first. Curry, 30 minutes."
    ),
]
LATER = [
    frame("message.created", id=3, role="user", text="And tomorrow?"),
    frame("message.edited", id=2, role="assistant", text="An old answer, changed late."),
]


@pytest.mark.parametrize(
    ("frames", "shown"),
    [(STREAM[:2], "The spinach should ▌"), (STREAM, "The spinach should be used first. Curry, 30 minutes.")]
    + [([*STREAM, *LATER], "")],
    ids=["first piece", "whole answer", "a late edit does not come back"],
)
def test_a_streamed_answer_is_shown_to_its_end(frames, shown):
    sync_api = pytest.importorskip("playwright.sync_api")

    def answer(route) -> None:
        path = route.request.url.split("/api/v1", 1)[-1].split("?")[0]
        if path == "/events":
            first = "last_event_id=0" in route.request.url or not answer.sent
            answer.sent = True
            route.fulfill(content_type="text/event-stream", body="".join(frames) if first else ": quiet\n\n")
        elif path == "/status":
            route.fulfill(json={"ready": True})
        elif path == "/messages":
            route.fulfill(json={"messages": []})
        else:
            route.fulfill(status=404, json={"detail": "not found"})

    answer.sent = False
    types = {".html": "text/html", ".js": "text/javascript", ".css": "text/css"}

    def asset(route) -> None:
        name = route.request.url.split("?")[0].rsplit("/", 1)[-1]
        f = SHELL / ("index.html" if name == "kiosk" else name)
        ok = f.is_file()
        route.fulfill(status=200 if ok else 404, content_type=types.get(f.suffix, "application/octet-stream"),
                      body=f.read_bytes() if ok else b"")  # fmt: skip

    with sync_api.sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except sync_api.Error as e:
            pytest.skip(f"no Chromium for Playwright: {str(e).splitlines()[0]}")
        page = browser.new_page(viewport={"width": 1280, "height": 800})
        page.route("**/*", asset)
        page.route("**/api/v1/**", answer)
        page.add_init_script("localStorage.setItem('jarvis.kiosk.token', 'demo-token')")
        page.goto("http://localhost/kiosk")
        page.wait_for_selector("#home:not([hidden])")
        page.wait_for_timeout(700)
        assert page.locator("#say").inner_text().strip() == shown
        browser.close()
