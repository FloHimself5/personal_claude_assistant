"""A throwaway Android emulator for the pictures, and nothing but that emulator.

``Phone`` puts the serial into every adb call and refuses a serial that is not ``emulator-<port>``, so a phone
that happens to be connected to this computer is never touched. The virtual device lives in the folder given
(delete it afterwards); only a system image that is already installed is used, nothing is downloaded."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
import xml.etree.ElementTree as ET
from pathlib import Path

AVD = "jarvis-media"
APP = "io.github.jarvis.companion"
SERIAL = re.compile(r"emulator-\d{4,5}")
Box = tuple[int, int, int, int]


def sdk() -> Path:
    for name in ("ANDROID_SDK_ROOT", "ANDROID_HOME"):
        if os.environ.get(name):
            return Path(os.environ[name])
    mac = Path("~/Library/Android/sdk").expanduser()
    return mac if mac.is_dir() else Path("~/Android/Sdk").expanduser()


def system_image(root: Path) -> str | None:
    """The newest installed image with Google APIs for this processor, as config.ini wants it."""
    found = [p for p in root.glob("system-images/android-*/google_apis*/*") if (p / "system.img").is_file()]

    def api(p: Path) -> float:
        m = re.search(r"android-(\d+(?:\.\d+)?)", str(p))
        return float(m.group(1)) if m else 0.0

    return f"{max(found, key=api).relative_to(root)}/" if found else None


def config_ini(image: str) -> str:
    arch = "arm64" if "arm64" in image else "x86_64"
    tag = image.split("/")[2]
    rows = {
        "AvdId": AVD, "PlayStore.enabled": "false", "abi.type": image.split("/")[3], "hw.cpu.arch": arch,
        "hw.cpu.ncore": 2, "hw.ramSize": 4096, "hw.lcd.width": 1080, "hw.lcd.height": 2400,
        "hw.lcd.density": 420, "hw.keyboard": "yes", "hw.gpu.enabled": "yes", "hw.gpu.mode": "auto",
        "hw.sdCard": "no", "disk.dataPartition.size": "6G", "image.sysdir.1": image, "tag.id": tag,
    }  # fmt: skip
    return "".join(f"{k}={v}\n" for k, v in rows.items())


class Phone:
    def __init__(self, serial: str) -> None:
        if not SERIAL.fullmatch(serial):
            raise ValueError(f"not an emulator: only emulator-<port> is allowed, got {serial[:3]}...")
        self.serial = serial
        self.adb = str(sdk() / "platform-tools" / "adb")

    def run(self, *args: str, check: bool = False) -> str:
        cmd = [self.adb, "-s", self.serial, *args]
        out = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace", check=check)
        return out.stdout

    def sh(self, *args: str) -> str:
        return self.run("shell", *args)

    def spawn(self, *args: str) -> subprocess.Popen[bytes]:
        return subprocess.Popen([self.adb, "-s", self.serial, *args], stdout=subprocess.DEVNULL)

    # -- life of the emulator -----------------------------------------------------------------------
    def boot(self, folder: Path, *, window: bool = False) -> None:
        image = system_image(sdk())
        if image is None:
            raise SystemExit("no Android system image is installed (Android Studio > SDK Manager)")
        avd = folder / f"{AVD}.avd"
        shutil.rmtree(avd, ignore_errors=True)
        avd.mkdir(parents=True)
        target = image.split("/")[1]
        (folder / f"{AVD}.ini").write_text(f"path={avd}\ntarget={target}\n", encoding="utf-8")
        (avd / "config.ini").write_text(config_ini(image), encoding="utf-8")
        port = self.serial.removeprefix("emulator-")
        nice = [] if os.name == "nt" else ["nice", "-n", "15"]
        cmd = [*nice, str(sdk() / "emulator" / "emulator"), "-avd", AVD, "-port", port]
        cmd += ["-no-snapshot", "-no-audio", "-no-boot-anim", "-cores", "2", "-gpu", "host"]
        cmd += [] if window else ["-no-window"]
        with (folder / "emulator.log").open("wb") as log:
            env = {**os.environ, "ANDROID_AVD_HOME": str(folder)}
            subprocess.Popen(cmd, stdout=log, stderr=log, env=env, start_new_session=True)
        for _ in range(300):
            if self.sh("getprop", "sys.boot_completed").strip() == "1":
                return
            time.sleep(2)
        raise SystemExit(f"the emulator did not start, see {folder / 'emulator.log'}")

    def stop(self) -> None:
        self.run("emu", "kill")
        for _ in range(30):
            if self.run("get-state").strip() != "device":
                return
            time.sleep(1)

    def prepare(self, zone: str) -> None:
        """No animations of the system, a clean status bar, a plain dark wallpaper."""
        self.sh("settings", "put", "global", "auto_time_zone", "0")
        self.sh("cmd", "alarm", "set-timezone", zone)
        for key in ("window_animation_scale", "transition_animation_scale"):
            self.sh("settings", "put", "global", key, "0")
        self.sh("settings", "put", "system", "accelerometer_rotation", "0")
        self.sh("settings", "put", "system", "time_12_24", "24")
        self.sh("settings", "put", "secure", "show_ime_with_hard_keyboard", "0")
        self.sh("svc", "power", "stayon", "true")
        self.sh("cmd", "wallpaper", "set-dim-amount", "1")
        self.sh("settings", "put", "global", "captive_portal_mode", "0")  # no "no internet" notice
        self.status_bar()

    def proxy(self, port: int) -> None:
        """Send all web traffic to ``port`` on this computer (quiet_proxy.py)."""
        self.run("reverse", f"tcp:{port}", f"tcp:{port}")
        self.sh("settings", "put", "global", "http_proxy", f"127.0.0.1:{port}")

    def status_bar(self) -> None:
        self.sh("cmd", "statusbar", "send-disable-flag", "notification-icons")
        self.sh("settings", "put", "global", "sysui_demo_allowed", "1")
        for extra in (
            ("exit",),  # start from the defaults: a second "enter" on top can leave odd icons
            ("enter",),
            ("network", "-e", "wifi", "show", "-e", "level", "4", "-e", "fully", "true"),
            ("clock", "-e", "hhmm", self.sh("date", "+%H%M").strip()),
            ("battery", "-e", "level", "100", "-e", "plugged", "false"),
            ("notifications", "-e", "visible", "false"),
        ):
            self.sh("am", "broadcast", "-a", "com.android.systemui.demo", "-e", "command", *extra)

    def dark(self, on: bool) -> None:
        self.sh("cmd", "uimode", "night", "yes" if on else "no")

    # -- what is on the screen ----------------------------------------------------------------------
    def nodes(self) -> list[tuple[str, Box]]:
        self.sh("uiautomator", "dump", "/data/local/tmp/ui.xml")
        try:
            root = ET.fromstring(self.sh("cat", "/data/local/tmp/ui.xml"))
        except ET.ParseError:
            return []
        out = []
        for n in root.iter("node"):
            m = re.match(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]", n.get("bounds") or "")
            for text in {n.get("text"), n.get("content-desc")} - {None, ""}:
                if m:
                    out.append((str(text), (int(m[1]), int(m[2]), int(m[3]), int(m[4]))))
        return out

    def find(self, pattern: str) -> Box | None:
        rx = re.compile(pattern)
        return next((box for text, box in self.nodes() if rx.fullmatch(text)), None)

    def find_below(self, pattern: str, box: Box) -> str | None:
        """The text matching ``pattern`` that is closest below ``box`` (within its width)."""
        rx = re.compile(pattern)
        hits = [
            (b[1], text)
            for text, b in self.nodes()
            if rx.fullmatch(text) and b[1] >= box[3] - 5 and box[0] <= (b[0] + b[2]) // 2 <= box[2]
        ]
        return min(hits)[1] if hits else None

    def wait(self, pattern: str, tries: int = 12) -> Box:
        for _ in range(tries):
            if box := self.find(pattern):
                return box
            time.sleep(1)
        raise LookupError(f"not on the screen: {pattern}")

    # -- fingers ------------------------------------------------------------------------------------
    def tap(self, x: int, y: int) -> None:
        self.sh("input", "tap", str(x), str(y))

    def tap_on(self, pattern: str, tries: int = 12) -> Box:
        box = self.wait(pattern, tries)
        self.tap((box[0] + box[2]) // 2, (box[1] + box[3]) // 2)
        return box

    def swipe(self, x1: int, y1: int, x2: int, y2: int, ms: int = 500) -> None:
        self.sh("input", "swipe", *map(str, (x1, y1, x2, y2, ms)))

    def key(self, name: str) -> None:
        self.sh("input", "keyevent", f"KEYCODE_{name}")

    def type(self, text: str) -> None:
        """Word by word, so a video shows somebody typing."""
        for word in text.split(" "):
            self.sh("input", "text", f"'{word}%s'")

    # -- app ----------------------------------------------------------------------------------------
    def open_link(self, link: str) -> None:
        self.sh("am", "start", "-a", "android.intent.action.VIEW", "-d", f"'{link}'", APP)

    def shot(self, path: Path) -> None:
        self.status_bar()  # a notification that arrived meanwhile brings its icon back
        time.sleep(0.6)
        cmd = [self.adb, "-s", self.serial, "exec-out", "screencap", "-p"]
        path.write_bytes(subprocess.run(cmd, capture_output=True, check=True).stdout)

    def record(self, path: Path, act, limit: int = 30) -> None:  # noqa: ANN001
        """Record the screen while ``act()`` runs."""
        remote = "/data/local/tmp/video.mp4"
        self.sh("rm", "-f", remote)
        self.status_bar()
        job = self.spawn(
            "shell", "screenrecord", "--bit-rate", "12000000", "--time-limit", str(limit), remote
        )
        time.sleep(1.5)
        try:
            act()
        finally:
            self.sh("pkill", "-INT", "screenrecord")
            job.wait(timeout=limit + 10)
        time.sleep(1)
        self.run("pull", remote, str(path))
