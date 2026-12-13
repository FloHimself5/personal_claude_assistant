#!/usr/bin/env python3
"""Install the companion APK on ONE phone at a time, only when nobody is using it.

Protocol (per phone):
  1. Reachable?           adb get-state must say "device".
  2. In use?              busy if a call is active, or the screen is on and unlocked.
                          Idle = screen off, or the lock screen is showing.
  3. Busy -> wait         with --wait N, re-check every --every seconds for up to N minutes;
                          otherwise stop and report "busy" (exit 3). Nothing is touched.
  4. Install              adb install -r (keeps data; only the companion app restarts).
  5. Verify               installed versionName must match --expect (if given).
  6. Log                  one line per attempt appended to --log (keep it in a private folder).

  scripts/phone_install.py --serial <adb-serial> --apk app-debug.apk --expect 0.4.2 \
      --label phone-a --wait 120 --log ~/private/app-installs.log

--force skips the in-use check (only when the owner said "install now").
Stdlib only. Exit codes: 0 installed, 2 unreachable, 3 busy, 4 install/verify failed.
"""

from __future__ import annotations

import argparse
import datetime as dt
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

PACKAGE = "io.github.jarvis.companion"


def default_adb(
    env: dict[str, str] | None = None,
    platform: str = sys.platform,
    which: Callable[[str], str | None] | None = None,
) -> str:
    """Where adb is: ``$ANDROID_SDK_ROOT``/``$ANDROID_HOME``, else ``adb`` on the PATH, else Android
    Studio's standard SDK folder for this OS."""
    env = dict(os.environ) if env is None else env
    exe = "adb.exe" if platform == "win32" else "adb"
    for var in ("ANDROID_SDK_ROOT", "ANDROID_HOME"):
        if env.get(var):
            return str(Path(env[var]) / "platform-tools" / exe)
    if found := (which or shutil.which)("adb"):
        return found
    if platform == "darwin":
        sdk = Path("~/Library/Android/sdk")
    elif platform == "win32":
        sdk = Path(env.get("LOCALAPPDATA") or "~/AppData/Local") / "Android" / "Sdk"
    else:
        sdk = Path("~/Android/Sdk")
    return str(sdk.expanduser() / "platform-tools" / exe)


Runner = Callable[[list[str]], str]


@dataclass
class PhoneState:
    reachable: bool
    screen_on: bool = False
    locked: bool = False
    in_call: bool = False
    foreground: str = ""

    @property
    def busy(self) -> bool:
        if self.in_call:
            return True
        return self.screen_on and not self.locked

    def describe(self) -> str:
        if not self.reachable:
            return "unreachable"
        parts = [
            "call" if self.in_call else "no call",
            "screen on" if self.screen_on else "screen off",
            "locked" if self.locked else "unlocked",
        ]
        if self.foreground:
            parts.append(f"front={self.foreground}")
        return ", ".join(parts)


def make_runner(adb: str, serial: str) -> Runner:
    def run(args: list[str]) -> str:
        proc = subprocess.run(  # adb prints UTF-8 on every OS
            [adb, "-s", serial, *args], capture_output=True, encoding="utf-8", errors="replace", timeout=180
        )
        return (proc.stdout or "") + (proc.stderr or "")

    return run


def parse_state(power: str, window: str, telephony: str) -> PhoneState:
    m = re.search(r"mWakefulness=(\w+)", power)
    screen_on = bool(m and m.group(1) == "Awake")
    locked = bool(
        re.search(r"isKeyguardShowing=true", window)
        or re.search(r"mDreamingLockscreen=true", window)
        or re.search(r"mShowingLockscreen=true", window)
    )
    calls = re.findall(r"mCallState=(\d)", telephony)
    in_call = any(c != "0" for c in calls)
    fg = ""
    f = re.search(r"mCurrentFocus=Window\{\S+ \S+ ([\w.]+)/", window)
    if f:
        fg = f.group(1)
    return PhoneState(True, screen_on, locked, in_call, fg)


def read_state(run: Runner) -> PhoneState:
    if run(["get-state"]).strip() != "device":
        return PhoneState(reachable=False)
    return parse_state(
        run(["shell", "dumpsys", "power"]),
        run(["shell", "dumpsys", "window"]),
        run(["shell", "dumpsys", "telephony.registry"]),
    )


def installed_version(run: Runner) -> str:
    m = re.search(r"versionName=(\S+)", run(["shell", "dumpsys", "package", PACKAGE]))
    return m.group(1) if m else ""


def install(
    run: Runner,
    apk: str,
    *,
    expect: str = "",
    wait_min: float = 0,
    every_s: float = 60,
    force: bool = False,
    notify: bool = True,
    sleep: Callable[[float], None] = time.sleep,
    log: Callable[[str], None] = print,
) -> int:
    deadline = time.monotonic() + wait_min * 60
    while True:
        state = read_state(run)
        log(f"state: {state.describe()}")
        if not state.reachable:
            return 2
        if force or not state.busy:
            break
        if time.monotonic() >= deadline:
            log("busy: someone is using the phone; not installing")
            return 3
        sleep(every_s)
    before = installed_version(run)
    out = run(["install", "-r", apk])
    if "Success" not in out:
        log(f"install failed: {out.strip().splitlines()[-1] if out.strip() else 'no output'}")
        return 4
    after = installed_version(run)
    if expect and after != expect:
        log(f"verify failed: installed {after or '?'}, expected {expect}")
        return 4
    log(f"installed {before or '?'} -> {after or '?'}")
    if notify:
        notify_installed(run, before, after)
    return 0


def notify_installed(run: Runner, before: str, after: str) -> None:
    """Post a phone notification ("Jarvis updated to X") via the shell's notification command."""
    text = f"Version {after or '?'} installed" + (f" (was {before})" if before else "")
    run(
        [
            "shell",
            "cmd",
            "notification",
            "post",
            "-S",
            "bigtext",
            "-t",
            f"'Jarvis updated to {after or '?'}'",
            "jarvis-update",
            f"'{text}'",
        ]
    )


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--serial", required=True)
    p.add_argument("--apk", required=True)
    p.add_argument("--expect", default="", help="versionName that must be installed afterwards")
    p.add_argument("--label", default="", help="name for the log (never the serial)")
    p.add_argument("--wait", type=float, default=0, help="minutes to wait while the phone is in use")
    p.add_argument("--every", type=float, default=60, help="seconds between checks while waiting")
    p.add_argument("--force", action="store_true", help="skip the in-use check")
    p.add_argument("--no-notify", action="store_true", help="no 'Jarvis updated' notification on the phone")
    p.add_argument("--log", default="", help="append a line per attempt to this file")
    p.add_argument("--adb", default=os.environ.get("ADB") or default_adb())
    a = p.parse_args(argv)
    if not Path(a.apk).is_file():
        print(f"apk not found: {a.apk}", file=sys.stderr)
        return 4
    label = a.label or "phone"
    lines: list[str] = []

    def log(msg: str) -> None:
        print(f"[{label}] {msg}")
        lines.append(msg)

    code = install(
        make_runner(a.adb, a.serial),
        a.apk,
        expect=a.expect,
        wait_min=a.wait,
        every_s=a.every,
        force=a.force,
        notify=not a.no_notify,
        log=log,
    )
    if a.log:
        path = Path(os.path.expanduser(a.log))
        path.parent.mkdir(parents=True, exist_ok=True)
        stamp = dt.datetime.now().isoformat(timespec="seconds")
        result = {0: "installed", 2: "unreachable", 3: "busy", 4: "failed"}.get(code, str(code))
        with path.open("a", encoding="utf-8") as fh:
            fh.write(f"{stamp}\t{label}\t{result}\t{a.expect or '-'}\t{lines[-1] if lines else ''}\n")
    return code


if __name__ == "__main__":
    sys.exit(main())
