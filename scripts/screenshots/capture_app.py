#!/usr/bin/env python3
"""Take the pictures and videos of the Android app from the running demo, on a booted throwaway emulator.

    uv run python scripts/screenshots/capture_app.py --root DEMO_ROOT --out RAW_DIR --serial emulator-5592

Pages are opened with the app's own ``jarvis://open/<page>`` links and buttons are found by their text, so
most steps survive a new layout. A step that fails is reported and skipped (exit code 1); the others run.
Normally run by make_media.py.
``--steps chat,inbox --paired`` redoes single steps on an app that is already paired."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
import traceback
from collections.abc import Callable
from pathlib import Path

from phone import APP, Phone
from quiet_proxy import QuietProxy

QUESTION = "When should I leave for the design sync?"
FOREIGN_APPS = tuple(
    "com.android.chrome com.android.vending com.android.camera2 com.google.android.apps.messaging "
    "com.google.android.dialer com.google.android.googlequicksearchbox com.google.android.youtube "
    "com.google.android.gm com.google.android.apps.photos com.google.android.calendar "
    "com.google.android.contacts com.google.android.deskclock com.google.android.apps.maps "
    "com.google.android.apps.youtube.music com.google.android.apps.docs "
    "com.google.android.documentsui".split()
)
SHOPPING = "Add milk to the shopping list"
GLOBE, READING, SHELF = (0.441, 0.252), (0.323, 0.413), (0.823, 0.46)
"""Where these lamps are in the room picture (parts of its width and height)."""
MESSAGE_FIELD = r"Message Jarvis"
SEND = r"Send"
LAUNCHER = "com.google.android.apps.nexuslauncher"
ANDROID = Path(__file__).resolve().parents[2] / "android"
APK = ANDROID / "app/build/outputs/apk/debug/app-debug.apk"
OLDER_APK = ANDROID / "build/older-app.apk"
"""The same app with a lower version number (older_app.gradle)."""
NOTES = {"en": "The room as a picture: tap a lamp to switch it.", "de": "Der Raum als Bild: Lampe antippen."}


def publish(root: Path) -> None:
    """Offer the current app to the demo's phones, like scripts/publish_app.py does on a server."""
    folder = root / "shared" / "app"
    folder.mkdir(parents=True, exist_ok=True)
    data = APK.read_bytes()
    meta = json.loads((APK.parent / "output-metadata.json").read_text("utf-8"))
    meta["elements"][0]["outputFile"] = "jarvis.apk"
    meta["published"] = {"sha256": hashlib.sha256(data).hexdigest(), "notes": NOTES}
    (folder / "jarvis.apk").write_bytes(data)
    (folder / "output-metadata.json").write_text(json.dumps(meta), encoding="utf-8")


def pairing_link(root: Path, port: int) -> str:
    from personal_claude_assistant.app_api.devices import DeviceStore
    from personal_claude_assistant.app_api.pairing import owner_id, pair_link
    from personal_claude_assistant.config import load_settings

    home = root / "instances" / "demo"
    settings = load_settings(str(home / "config.yaml"))
    code, _ = DeviceStore(home / "data" / "app.db").new_code(owner_id(settings))
    return pair_link(f"http://127.0.0.1:{port}", code)


class Shots:
    def __init__(self, phone: Phone, out: Path, root: Path) -> None:
        self.p, self.out, self.root = phone, out, root

    def save(self, name: str) -> None:
        self.p.shot(self.out / f"{name}.png")

    def calm(self, on: bool) -> None:
        """No animations while we look for buttons (uiautomator needs a still screen); on for the videos."""
        self.p.sh("settings", "put", "global", "animator_duration_scale", "0" if on else "1")

    def page(self, name: str, wait: float = 3.5) -> None:
        self.p.open_link(f"jarvis://open/{name}")
        time.sleep(wait)

    # -- setup --------------------------------------------------------------------------------------
    def pair(self, link: str) -> None:
        p = self.p
        p.sh("pm", "clear", APP)
        for perm in ("POST_NOTIFICATIONS", "RECORD_AUDIO"):
            p.sh("pm", "grant", APP, f"android.permission.{perm}")
        self.calm(True)
        # the start screen with tiles; a debug build lets us write that choice directly
        xml = "<map><string name='layout'>new</string></map>"
        p.sh(f'run-as {APP} sh -c "mkdir -p shared_prefs; echo \\"{xml}\\" > shared_prefs/front_page.xml"')
        p.open_link(link)
        p.tap_on("Later", tries=25)
        p.tap_on("Skip")
        time.sleep(3)
        self.restart()

    # -- pictures -----------------------------------------------------------------------------------
    def restart(self) -> None:
        """Start the app with animations on: without them it draws its plain orb instead of the glass one."""
        self.p.sh("am", "force-stop", APP)
        self.calm(False)
        self.p.sh("am", "start", "-n", f"{APP}/.MainActivity")
        time.sleep(5)

    def front(self) -> None:
        self.restart()
        self.save("app-front")

    def today(self) -> None:
        self.page("today")
        self.save("app-today")

    def home(self) -> None:
        self.page("home")
        self.save("app-home")

    def money(self) -> None:
        self.page("money")
        self.p.tap_on("Analysis")
        time.sleep(3)
        self.save("app-money")

    def inbox(self) -> None:
        """From here on two questions wait, and the orb is amber."""
        (self.root / "instances/demo/data/ask-now").touch()
        time.sleep(3)
        self.page("inbox", 6)
        self.save("app-inbox")

    def kitchen(self) -> None:
        self.page("kitchen")
        self.p.tap_on("Recipes")
        time.sleep(3)
        self.save("app-kitchen")

    def learn(self) -> None:
        self.page("learn")
        self.p.tap_on("Progress")
        time.sleep(2)
        self.save("app-learn")

    # -- videos -------------------------------------------------------------------------------------
    def _ask(self, name: str, text: str, after: Callable[[], None]) -> None:
        """Type ``text`` into the chat and send it while recording."""
        p = self.p
        self.calm(True)
        self.page("jarvis")
        for _ in range(3):  # to the newest message: only from there the chat follows new ones
            p.swipe(540, 1650, 540, 900, 150)
        time.sleep(1)
        p.tap_on(MESSAGE_FIELD)
        time.sleep(1.5)
        p.type("Hi")  # the send button only exists with text: learn where it is, then clear the field
        time.sleep(1)
        send = p.wait(SEND)
        for _ in range(4):
            p.key("DEL")
        self.calm(False)
        time.sleep(1)

        def act() -> None:
            p.type(text)
            time.sleep(0.5)
            p.tap((send[0] + send[2]) // 2, (send[1] + send[3]) // 2)
            time.sleep(0.3)
            p.key("BACK")  # hides the keyboard
            after()

        p.record(self.out / f"{name}.mp4", act)
        self.calm(True)

    def chat(self) -> None:
        self._ask("video-ask", QUESTION, lambda: time.sleep(10))
        self.restart()
        self.page("jarvis", 5)
        self.p.swipe(540, 1700, 540, 1330, 900)  # a new start shows the first messages: answer and whole card
        time.sleep(1.5)
        self.save("app-chat")

    def shopping(self) -> None:
        def after() -> None:
            time.sleep(4)
            self.page("kitchen", 1.5)
            self.p.swipe(540, 1100, 540, 1900, 400)  # pull to refresh: the page does not reload by itself
            time.sleep(4)

        self._ask("video-shopping", SHOPPING, after)

    def lamp(self) -> None:
        """Switch lamps by tapping them in the picture of the room."""
        p = self.p
        self.calm(True)
        self.page("home", 6)
        box = p.wait(r"Picture of the room.*")
        self.calm(False)
        p.sh("settings", "put", "system", "show_touches", "1")
        time.sleep(1)

        def tap(spot: tuple[float, float], wait: float = 1.7) -> None:
            p.tap(round(box[0] + (box[2] - box[0]) * spot[0]), round(box[1] + (box[3] - box[1]) * spot[1]))
            time.sleep(wait)

        def act() -> None:
            time.sleep(0.8)
            tap(SHELF)
            tap(GLOBE)
            tap(READING)
            tap(GLOBE)
            tap(READING, 2.2)

        p.record(self.out / "video-lamp.mp4", act)
        p.sh("settings", "put", "system", "show_touches", "0")
        self.calm(True)

    def update(self) -> None:
        """An older app finds the published one, and one button installs it."""
        p = self.p
        self.calm(True)
        print(p.run("install", "-r", "-d", str(OLDER_APK), check=True).strip())
        p.sh("appops", "set", APP, "REQUEST_INSTALL_PACKAGES", "allow")
        publish(self.root)
        p.sh("run-as", APP, "rm", "-f", "shared_prefs/updates.xml")  # it would look again only after 6 hours
        p.sh("am", "start", "-n", f"{APP}/.MainActivity")
        button = p.wait(r"Update", 25)
        p.sh("am", "force-stop", APP)
        p.sh("run-as", APP, "rm", "-f", "shared_prefs/updates.xml")
        self.restart()
        p.sh("settings", "put", "system", "show_touches", "1")
        time.sleep(1)

        def act() -> None:
            time.sleep(1.5)
            p.tap((button[0] + button[2]) // 2, (button[1] + button[3]) // 2)
            time.sleep(2)
            p.tap_on(r"Update", 15)  # Android's own question
            for _ in range(20):
                time.sleep(1)
                if "versionCode=" + str(code) in p.sh("dumpsys", "package", APP):
                    break
            time.sleep(1)
            p.sh("am", "start", "-n", f"{APP}/.MainActivity")
            time.sleep(4)

        code = json.loads((APK.parent / "output-metadata.json").read_text("utf-8"))["elements"][0][
            "versionCode"
        ]
        p.record(self.out / "video-update.mp4", act, limit=60)
        p.sh("settings", "put", "system", "show_touches", "0")
        self.calm(True)

    def training(self) -> None:
        """Start the suggested workout and tick two sets off."""
        p = self.p
        self.calm(True)
        self.page("training")
        self.save("app-training")
        p.tap_on(r"Start .+")
        time.sleep(3)

        def check_buttons() -> list[int]:  # their height; they sit at the end of the "60 × 8" rows
            rows = [box for text, box in p.nodes() if re.fullmatch(r"[\d.]+ × \d+", text)]
            return [(box[1] + box[3]) // 2 for box in rows]

        # the rest timer that appears after a set moves the rows: learn by how much, then undo that set
        before = check_buttons()
        p.tap(955, before[0])
        time.sleep(1.5)
        after = check_buttons()
        p.tap(955, after[0])
        p.tap_on("Skip")
        time.sleep(1)
        self.calm(False)
        time.sleep(1)

        def act() -> None:
            time.sleep(1.2)
            p.tap(955, before[0])
            time.sleep(3.2)
            p.tap(955, after[1])
            time.sleep(3)

        p.record(self.out / "video-workout.mp4", act)
        self.calm(True)
        time.sleep(1)
        self.save("app-workout")

    # -- home screen --------------------------------------------------------------------------------
    def _add_widget(self, label: str, drop: tuple[int, int]) -> None:
        p = self.p
        p.key("HOME")
        time.sleep(1.5)
        p.swipe(800, 1480, 800, 1480, 900)  # long press on an empty spot
        p.tap_on("Widgets")
        time.sleep(2)
        p.tap_on("Search")
        time.sleep(2)
        p.sh("input", "text", "Jarvis")
        p.key("BACK")
        time.sleep(1.5)
        p.tap_on(r"Jarvis: .+, Jarvis: .+")  # the app's row: unfolds its widgets
        time.sleep(2)
        for _ in range(30):
            box = p.find(re.escape(label))
            if box and 700 < box[1] < 2300:
                size = p.find_below(r"\d+ × \d+", box)
                rows = int(size.split(" × ")[1]) if size else 1
                x, y = (box[0] + box[2]) // 2, box[1] - 130 * rows  # the preview sits above its label
                p.sh("input", "draganddrop", *map(str, (x, y, *drop, 2500)))
                time.sleep(4)
                return
            p.swipe(540, 1900, 540, 1450, 900)  # slow, so it does not fly past
            time.sleep(1)
        raise LookupError(f"widget not in the picker: {label}")

    def widget(self) -> None:
        """Home screen with the board widget; its line opens the talk sheet for a typed question."""
        p = self.p
        self.calm(True)
        for app in FOREIGN_APPS:  # no other maker's logos in the picture
            p.sh("pm", "disable-user", "--user", "0", app)
        p.sh("pm", "clear", LAUNCHER)
        p.key("HOME")
        time.sleep(7)
        self._add_widget("Jarvis: Board", (540, 1100))
        self.page("today")  # opening the app fills its widgets
        p.key("HOME")
        time.sleep(5)
        p.tap_on(r"You need to leave.*|Next at.*|Still open.*|Tonight.*")  # the line beside the orb
        time.sleep(3)
        p.tap_on(r"Type a question")
        time.sleep(1.5)
        p.type("Do I need an umbrella today?")
        p.tap_on(SEND)
        time.sleep(9)
        self.save("app-talk")
        for _ in range(4):  # the launcher suggests an app in the dock at first; it goes after some use
            self.page("today")
            p.key("HOME")
            time.sleep(6)
            if not p.find(r"(Predicted app: )?Settings"):
                break
        self.save("app-widgets")


STEPS = (
    "front", "today", "home", "money", "shopping", "kitchen", "learn",
    "chat", "lamp", "widget", "update", "training", "inbox",
)  # fmt: skip


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--serial", required=True, help="emulator-<port>; anything else is refused")
    ap.add_argument("--port", type=int, default=int(os.environ.get("JARVIS_DEMO_PORT") or 8799))
    ap.add_argument("--steps", default="", help="comma separated: " + ", ".join(STEPS))
    ap.add_argument("--paired", action="store_true", help="the app is already paired with this demo")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    shots = Shots(Phone(args.serial), args.out, args.root)
    proxy = QuietProxy(args.port)
    shots.p.proxy(proxy.port)
    if not args.paired:
        shots.pair(pairing_link(args.root, args.port))
    failed = []
    for step in args.steps.split(",") if args.steps else STEPS:
        print("app:", step, flush=True)
        try:
            getattr(shots, step)()
        except Exception:  # noqa: BLE001 - one changed screen must not cost the other pictures
            traceback.print_exc()
            failed.append(step)
    proxy.close()
    if failed:
        print("could not capture:", ", ".join(failed), file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
