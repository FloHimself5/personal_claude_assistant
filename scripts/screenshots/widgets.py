#!/usr/bin/env python3
"""Place the Jarvis widgets on the emulator's home screen (Pixel launcher) via adb drag and drop.

    python3 scripts/screenshots/widgets.py [serial]

Resets the launcher, then drags: Ask bar, Today, Shopping, Learn from the widget picker to fixed spots.
Layout depends on the launcher grid; if the launcher changes, adjust DROPS. Snapshot the AVD afterwards."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

SDK = os.environ.get("ANDROID_SDK_ROOT", os.path.expanduser("~/Library/Android/sdk"))
ADB = f"{SDK}/platform-tools/adb"
SERIAL = sys.argv[1] if len(sys.argv) > 1 else "emulator-5580"
LAUNCHER = "com.google.android.apps.nexuslauncher"
# (picker label, drop point on the home screen)
# "At a glance" plus Today (2 rows), Shopping (2 rows) and Learn fill the page; the Ask bar needs
# the Learn row, so main() swaps Learn for the Ask bar after the first screenshot.
DROPS = [
    ("Jarvis: Today", (540, 640)),
    ("Jarvis: Shopping list", (300, 1190)),
    ("Jarvis: Learn", (540, 1690)),
]
ICONS = ("Photos", "YouTube", "Play Store", "Gmail")  # default workspace icons next to the Shopping widget


def adb(*a: str) -> str:
    return subprocess.run(
        [ADB, "-s", SERIAL, *a], capture_output=True, encoding="utf-8", errors="replace", check=False
    ).stdout


def tap(x: int, y: int) -> None:
    adb("shell", "input", "tap", str(x), str(y))


def nodes() -> list[tuple[str, tuple[int, int, int, int]]]:
    adb("shell", "uiautomator", "dump", "/sdcard/ui.xml")
    root = ET.fromstring(adb("exec-out", "cat", "/sdcard/ui.xml") or "<hierarchy/>")
    out = []
    for n in root.iter("node"):
        text = n.get("text") or n.get("content-desc") or ""
        m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", n.get("bounds") or "")
        if text and m:
            out.append((text, tuple(map(int, m.groups()))))
    return out


def find(label: str):
    for text, b in nodes():
        if text == label:
            return b
    return None


def wait_for(label: str, tries: int = 8):
    for _ in range(tries):
        if b := find(label):
            return b
        time.sleep(1)
    raise SystemExit(f"not found on screen: {label}")


def open_picker(term: str = "Jarvis") -> None:
    adb("shell", "input", "keyevent", "KEYCODE_HOME")
    time.sleep(1)
    adb("shell", "input", "swipe", "800", "1480", "800", "1480", "900")  # long-press empty home area
    b = wait_for("Widgets")
    tap((b[0] + b[2]) // 2, (b[1] + b[3]) // 2)
    time.sleep(2)
    tap(540, 410)  # search
    time.sleep(2)
    adb("shell", "input", "text", term)
    adb("shell", "input", "keyevent", "KEYCODE_BACK")
    time.sleep(1)
    tap(
        980, 627
    )  # expand the Jarvis app row (it may remember being expanded: toggle back if the list is hidden)
    time.sleep(2)
    if not any(t.startswith("Jarvis: ") or t == "Talk to Jarvis" for t, _ in nodes()):
        tap(980, 627)
        time.sleep(2)


def add(label: str, drop: tuple[int, int]) -> None:
    open_picker(
        "Talk" if label == "Talk to Jarvis" else "Jarvis"
    )  # (a list at its top would close on a down-swipe)
    for _ in range(30):
        b = find(label)
        if b and 640 < b[1] < 2380:
            y = b[1] - (150 if label == "Talk to Jarvis" else 260)  # the preview sits above its label
            adb("shell", "input", "draganddrop", "540", str(y), str(drop[0]), str(drop[1]), "2500")
            time.sleep(3)
            print("placed", label)
            return
        adb("shell", "input", "swipe", "540", "1900", "540", "1300", "900")  # slow: no fling overshoot
        time.sleep(1)
    raise SystemExit(f"widget not in picker: {label}")


def remove(label: str, below: int = 900) -> None:
    """Long-press a home screen item and choose Remove from its menu."""
    adb("shell", "input", "keyevent", "KEYCODE_HOME")
    time.sleep(1)
    b = next((b for t, b in nodes() if t == label and b[1] > below and b[3] < 1900), None)
    if not b:
        return
    x, y = (b[0] + b[2]) // 2, (b[1] + b[3]) // 2
    adb("shell", "input", "swipe", str(x), str(y), str(x), str(y), "1000")
    r = wait_for("Remove")
    tap((r[0] + r[2]) // 2, (r[1] + r[3]) // 2)
    time.sleep(2)


def shot(name: str) -> None:
    """Save a screenshot of the home screen into build/screens/raw/."""
    adb("shell", "input", "keyevent", "KEYCODE_HOME")
    time.sleep(2)
    out = subprocess.run(
        [ADB, "-s", SERIAL, "exec-out", "screencap", "-p"], capture_output=True, check=True
    ).stdout
    raw = os.path.join(os.path.dirname(__file__), "../../build/screens/raw")
    os.makedirs(raw, exist_ok=True)
    with open(os.path.join(raw, f"{name}.png"), "wb") as f:
        f.write(out)


def remove_widget_at(x: int, y: int) -> None:
    adb("shell", "input", "swipe", str(x), str(y), str(x), str(y), "1000")
    r = wait_for("Remove")
    tap((r[0] + r[2]) // 2, (r[1] + r[3]) // 2)
    time.sleep(2)


def main() -> None:
    """Today + Shopping + Learn -> widgets-home.png; then Learn is swapped for the Ask bar -> widgets-ask.png.
    (The launcher dock is painted over by compose.py; the hotseat is predictive and cannot be emptied.)"""
    only = os.environ.get("ONLY")  # e.g. ONLY="Jarvis: Learn" keeps the current home screen
    if not only:
        adb("shell", "pm", "clear", LAUNCHER)
        time.sleep(6)
    for label, drop in DROPS:
        if only and label not in only:
            continue
        add(label, drop)
    if not only:
        for icon in ICONS:
            remove(icon)
    shot("widgets-home")
    if not only:
        remove_widget_at(540, 1700)  # the Learn widget
        add("Talk to Jarvis", (540, 1690))
        shot("widgets-ask")
    adb("shell", "input", "keyevent", "KEYCODE_HOME")


if __name__ == "__main__":
    main()
