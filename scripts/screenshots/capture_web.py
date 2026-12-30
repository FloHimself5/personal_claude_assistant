#!/usr/bin/env python3
"""Take the pictures and videos of the kiosk, the admin console and the dashboard from the running demo.

    uv run --with playwright python scripts/screenshots/capture_web.py --root DEMO_ROOT --out RAW_DIR

Uses the installed Google Chrome (no browser download) with a fresh, empty profile. Normally run by
make_media.py."""

from __future__ import annotations

import argparse
import base64
import json
import math
import os
import struct
import sys
import traceback
import urllib.request
import wave
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from demo_time import dark_night, zone_for_hour
from playwright.sync_api import Page, Route, sync_playwright

KIOSK = {"width": 1280, "height": 800}
DASHBOARD = {"width": 1280, "height": 900}
ADMIN = {"width": 1100, "height": 640}
FLAGS = [
    "--use-fake-device-for-media-stream",
    "--use-fake-ui-for-media-stream",
    *(
        ["--use-angle=metal"] if sys.platform == "darwin" else []
    ),  # the kiosk's orb and sky need the graphics chip
]


def murmur(path: Path) -> str:
    """Six seconds of a hummed "sentence" for the fake microphone; silence is not sent."""
    rate = 16_000
    out = bytearray()
    for i in range(6 * rate):
        t = i / rate
        loud = 0.5 + 0.5 * math.sin(2 * math.pi * 3.1 * t) * math.sin(2 * math.pi * 0.7 * t + 1)
        wave_ = sum(math.sin(2 * math.pi * (150 + 12 * math.sin(4 * t)) * k * t) / k for k in range(1, 6))
        out += struct.pack("<h", int(9000 * loud * wave_ / 2))
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(bytes(out))
    return f"--use-file-for-fake-audio-capture={path}"


def record(page: Page, folder: Path, act: Callable[[], None]) -> None:
    """Save every frame Chrome paints while ``act`` runs, plus their times (``frames.json``)."""
    folder.mkdir(parents=True, exist_ok=True)
    cdp = page.context.new_cdp_session(page)
    times: list[float] = []

    def on_frame(ev: dict[str, Any]) -> None:
        (folder / f"f{len(times):05d}.jpg").write_bytes(base64.b64decode(ev["data"]))
        times.append(float(ev["metadata"]["timestamp"]))
        cdp.send("Page.screencastFrameAck", {"sessionId": ev["sessionId"]})

    cdp.on("Page.screencastFrame", on_frame)
    cdp.send("Page.startScreencast", {"format": "jpeg", "quality": 95, "everyNthFrame": 2})
    act()
    cdp.send("Page.stopScreencast")
    (folder / "frames.json").write_text(json.dumps(times), encoding="utf-8")


def open_kiosk(browser: Any, base: str, settings: dict[str, str], **ctx: Any) -> Page:
    context = browser.new_context(
        viewport=ctx.pop("viewport", KIOSK),
        device_scale_factor=ctx.pop("scale", 2),
        color_scheme="dark",
        **ctx,
    )
    page = context.new_page()
    page.goto(f"{base}/healthz")
    keys = {"jarvis.kiosk.lang": "en", "jarvis.kiosk.speaker": "0", **settings}
    page.evaluate("kv => { for (const k in kv) localStorage.setItem(k, kv[k]) }", keys)
    return page


def settle(page: Page) -> None:
    """Wait for the tiles, let the "Reconnected" note of the first pairing go, drop the focus ring."""
    page.wait_for_selector("#tile-weather:visible")
    page.wait_for_timeout(9000)
    page.evaluate("() => document.activeElement && document.activeElement.blur()")
    page.wait_for_timeout(500)


def kiosk_board(browser: Any, base: str, out: Path) -> None:
    page = open_kiosk(browser, base, {})
    page.goto(f"{base}/kiosk")
    settle(page)
    page.screenshot(path=str(out / "kiosk.png"))
    page.context.close()


def kiosk_night(browser: Any, base: str, out: Path) -> None:
    """The idle screen at night: a browser in a time zone where it is late, over an invented home there."""
    now = datetime.now(UTC)
    zone, offset = zone_for_hour(now, 22)
    page = open_kiosk(
        browser,
        base,
        {"jarvis.kiosk.idle.daynight": "night", "jarvis.kiosk.idle.sky": "real"},
        timezone_id=zone,
    )

    def night(route: Route) -> None:
        body = route.fetch().json()
        body["sun"] = {
            "sunrise": "07:40", "sunset": "17:10", "is_day": False, "lat": 50.0, "lon": offset * 15.0,
        }  # fmt: skip
        route.fulfill(json=body)

    page.route("**/kiosk/glance*", night)
    page.clock.install(time=dark_night(now))
    page.goto(f"{base}/kiosk")
    page.wait_for_selector("#tile-weather:visible")
    page.wait_for_timeout(1500)
    page.clock.fast_forward("05:00")  # the page falls asleep after minutes without a touch
    page.wait_for_selector("#idle:visible", timeout=90_000)
    page.wait_for_timeout(4000)
    page.screenshot(path=str(out / "kiosk-night.png"))
    page.context.close()


def evening() -> dict[str, str]:
    """A browser where it is eight in the evening."""
    return {"timezone_id": zone_for_hour(datetime.now(UTC), 20)[0]}


def open_lights(page: Page) -> None:
    page.click("#tile-lights")
    page.wait_for_selector(".roompic.ready")
    page.wait_for_timeout(2500)


def kiosk_lights(browser: Any, base: str, out: Path) -> None:
    """The living room with every lamp on: in the evening, and for the hero at the hour the phones show."""
    for name, ctx in (("kiosk-hero", {}), ("kiosk-lights", evening())):
        page = open_kiosk(browser, base, {}, **ctx)
        page.goto(f"{base}/kiosk")
        settle(page)
        open_lights(page)
        page.locator(".rsw", has_text="Shelf").click()
        page.wait_for_timeout(2500)
        page.evaluate("() => document.activeElement && document.activeElement.blur()")
        page.screenshot(path=str(out / f"{name}.png"))
        page.locator(".rsw", has_text="Shelf").click()
        page.wait_for_timeout(1500)
        page.context.close()


def kiosk_small(browser: Any, base: str, out: Path) -> None:
    """A 7 inch screen."""
    page = open_kiosk(browser, base, {}, viewport={"width": 800, "height": 480})
    page.goto(f"{base}/kiosk")
    settle(page)
    page.screenshot(path=str(out / "kiosk-small.png"))
    page.context.close()


FINGER = """() => {
  const f = document.createElement("div");
  f.style.cssText = "position:fixed;z-index:99999;width:46px;height:46px;" +
    "margin:-23px;border-radius:50%;pointer-events:none;" +
    "background:rgba(255,255,255,.35);border:2px solid rgba(255,255,255,.75);" +
    "opacity:0;transition:opacity .18s";
  document.body.appendChild(f);
  const at = (e) => { f.style.left = e.clientX + "px"; f.style.top = e.clientY + "px"; };
  addEventListener("pointerdown", (e) => { at(e); f.style.opacity = 1; }, true);
  addEventListener("pointermove", at, true);
  addEventListener("pointerup", () => { f.style.opacity = 0; }, true);
}"""


def kiosk_tiles(browser: Any, base: str, out: Path) -> None:
    page = open_kiosk(browser, base, {}, scale=1)
    page.goto(f"{base}/kiosk")
    settle(page)
    page.evaluate(FINGER)

    def act() -> None:
        page.wait_for_timeout(1200)
        page.click("#tile-lights")
        page.wait_for_timeout(2200)
        page.locator(".rsw", has_text="Shelf").click()
        page.wait_for_timeout(1500)
        page.locator(".rsw", has_text="Floor lamp").click()
        page.wait_for_timeout(1500)
        page.locator(".rsw", has_text="Floor lamp").click()
        page.wait_for_timeout(1500)
        page.click("#drawer-close")
        page.wait_for_timeout(1300)
        page.click("#tile-shopping")
        page.wait_for_timeout(2600)
        page.click("#drawer-close")
        page.wait_for_timeout(1200)

    record(page, out / "kiosk-tiles", act)
    page.context.close()


def kiosk_talk(browser: Any, base: str, out: Path) -> None:
    """Hold the orb, ask, read the answer. The microphone hums; patch_voice() knows the words."""
    page = open_kiosk(browser, base, {}, scale=1, permissions=["microphone"])
    page.goto(f"{base}/kiosk")
    settle(page)
    page.evaluate(FINGER)
    box = page.locator("#orb-gl:visible, #orb:visible").first.bounding_box()
    assert box

    def act() -> None:
        page.wait_for_timeout(900)
        page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        page.mouse.down()
        page.wait_for_timeout(2300)
        page.mouse.up()
        page.wait_for_timeout(7500)

    record(page, out / "kiosk-talk", act)
    page.context.close()


def admin(browser: Any, base: str, root: Path, out: Path) -> None:
    """The admin console: paired like the Mac app, through the dashboard token of this machine."""

    def post(path: str, bearer: str, body: dict[str, str]) -> dict[str, str]:
        head = {"Authorization": f"Bearer {bearer}", "Content-Type": "application/json"}
        req = urllib.request.Request(base + path, json.dumps(body).encode(), head)
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.load(r)

    dash = (root / "instances/demo/data/dashboard_token").read_text(encoding="utf-8").strip()
    token = post("/admin/api/v1/pair/local", dash, {"name": "Living room Mac"})["token"]
    context = browser.new_context(viewport=ADMIN, device_scale_factor=2, color_scheme="dark")
    page = context.new_page()
    page.goto(base + post("/admin/api/v1/session", token, {})["path"])
    page.goto(f"{base}/admin")
    page.wait_for_timeout(2500)
    page.screenshot(path=str(out / "admin.png"))
    context.close()


def dashboard(browser: Any, base: str, root: Path, out: Path) -> None:
    token = (root / "instances/demo/data/dashboard_token").read_text(encoding="utf-8").strip()
    for scheme in ("dark", "light"):
        context = browser.new_context(viewport=DASHBOARD, device_scale_factor=2, color_scheme=scheme)
        page = context.new_page()
        page.goto(f"{base}/login?token={token}", wait_until="load")
        page.goto(base + "/", wait_until="load")
        page.wait_for_timeout(2500)
        page.screenshot(path=str(out / f"dashboard-{scheme}.png"))
        context.close()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, required=True, help="demo root (seed_demo.py)")
    ap.add_argument("--out", type=Path, required=True, help="folder for the raw pictures")
    ap.add_argument("--port", type=int, default=int(os.environ.get("JARVIS_DEMO_PORT") or 8799))
    ap.add_argument("--steps", default="", help="comma separated: board, small, lights, night, ...")
    args = ap.parse_args()
    failed = False
    args.out.mkdir(parents=True, exist_ok=True)
    base = f"http://127.0.0.1:{args.port}"
    zone, _ = zone_for_hour(datetime.now(UTC), 9)
    with sync_playwright() as p:
        browser = p.chromium.launch(
            channel="chrome",
            env={**os.environ, "TZ": zone},
            args=[*FLAGS, murmur(args.root / "microphone.wav")],
        )
        steps: dict[str, Callable[[], None]] = {
            "board": lambda: kiosk_board(browser, base, args.out),
            "small": lambda: kiosk_small(browser, base, args.out),
            "lights": lambda: kiosk_lights(browser, base, args.out),
            "night": lambda: kiosk_night(browser, base, args.out),
            "admin": lambda: admin(browser, base, args.root, args.out),
            "dashboard": lambda: dashboard(browser, base, args.root, args.out),
            "tiles": lambda: kiosk_tiles(browser, base, args.out),
            "talk": lambda: kiosk_talk(browser, base, args.out),
        }
        for name in args.steps.split(",") if args.steps else steps:
            print("web:", name, flush=True)
            try:
                steps[name]()
            except Exception:  # noqa: BLE001 - one changed page must not cost the other pictures
                traceback.print_exc()
                failed = True
        browser.close()
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
