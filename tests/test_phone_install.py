"""scripts/phone_install.py: one phone at a time, only when nobody is using it."""

import importlib.util
import sys
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location(
    "phone_install", Path(__file__).parent.parent / "scripts" / "phone_install.py"
)
pi = importlib.util.module_from_spec(_spec)
sys.modules["phone_install"] = pi  # dataclasses need the module registered
_spec.loader.exec_module(pi)

FG = "mCurrentFocus=Window{abc u0 com.example.maps/com.example.maps.Main}"


class FakePhone:
    def __init__(self, states, version="0.4.1", install_ok=True, reachable=True):
        self.states = list(states)  # (screen_on, locked, call)
        self.version = version
        self.install_ok = install_ok
        self.reachable = reachable
        self.installed = False
        self.calls = []

    def __call__(self, args):
        self.calls.append(args)
        if args == ["get-state"]:
            return "device\n" if self.reachable else "error: device offline"
        if args[:2] == ["shell", "dumpsys"]:
            what = args[2]
            screen, locked, call = self.states[0]
            if what == "power":
                return f"mWakefulness={'Awake' if screen else 'Asleep'}\n"
            if what == "window":
                if len(self.states) > 1:
                    self.states.pop(0)
                return f"{FG}\nisKeyguardShowing={'true' if locked else 'false'}\n"
            if what == "telephony.registry":
                return f"mCallState={2 if call else 0}\n"
            if what == "package":
                return f"versionName={self.version}\n"
        if args[0] == "install":
            if self.install_ok:
                self.installed = True
                self.version = "0.4.2"
                return "Performing Streamed Install\nSuccess\n"
            return "Failure [INSTALL_FAILED_UPDATE_INCOMPATIBLE]\n"
        return ""


def run(phone, **kw):
    log = []
    code = pi.install(phone, "app.apk", sleep=lambda s: None, log=log.append, **kw)
    return code, log


def test_screen_off_installs_and_verifies():
    phone = FakePhone([(False, False, False)])
    code, log = run(phone, expect="0.4.2")
    assert code == 0 and phone.installed
    assert "0.4.1 -> 0.4.2" in log[-1]
    post = [c for c in phone.calls if c[:3] == ["shell", "cmd", "notification"]]
    assert len(post) == 1 and "0.4.2" in " ".join(post[0])


def test_no_notification_when_busy_or_disabled():
    busy = FakePhone([(True, False, False)])
    run(busy)
    quiet = FakePhone([(False, False, False)])
    run(quiet, notify=False)
    for phone in (busy, quiet):
        assert not any(c[:3] == ["shell", "cmd", "notification"] for c in phone.calls)


@pytest.mark.parametrize(
    ("state", "code"),
    [((True, True, False), 0), ((False, False, True), 3)],
    ids=["locked-screen-is-idle", "call-is-busy-with-screen-off"],
)
def test_phone_state_idle_or_busy(state, code):
    assert run(FakePhone([state]))[0] == code


def test_unlocked_screen_is_busy_and_nothing_is_touched():
    phone = FakePhone([(True, False, False)])
    code, log = run(phone)
    assert code == 3 and not phone.installed
    assert not any(c and c[0] == "install" for c in phone.calls)
    assert "front=com.example.maps" in log[0]


def test_waits_until_idle(monkeypatch):
    phone = FakePhone([(True, False, False), (True, False, False), (False, False, False)])
    code, log = run(phone, wait_min=60)
    assert code == 0 and phone.installed
    assert sum(1 for line in log if line.startswith("state:")) == 3


def test_force_skips_check():
    code, _ = run(FakePhone([(True, False, False)]), force=True)
    assert code == 0


def test_unreachable():
    code, _ = run(FakePhone([(False, False, False)], reachable=False))
    assert code == 2


def test_install_failure_and_version_mismatch():
    assert run(FakePhone([(False, False, False)], install_ok=False))[0] == 4
    assert run(FakePhone([(False, False, False)]), expect="9.9.9")[0] == 4


def test_default_adb_env_then_path_then_sdk_folder_per_os():
    none = lambda t: None  # noqa: E731
    sdk = pi.default_adb({"ANDROID_SDK_ROOT": "/sdk"}, "linux", lambda t: "/usr/bin/adb")
    assert Path(sdk) == Path("/sdk/platform-tools/adb")  # the env var wins over the PATH
    assert Path(pi.default_adb({"ANDROID_HOME": "/home-sdk"}, "win32", none)).name == "adb.exe"
    assert pi.default_adb({}, "linux", lambda t: "/usr/bin/adb") == "/usr/bin/adb"
    assert Path(pi.default_adb({}, "darwin", none)).parts[-5:] == (
        "Library",
        "Android",
        "sdk",
        "platform-tools",
        "adb",
    )
    assert Path(pi.default_adb({}, "linux", none)).parts[-4:] == ("Android", "Sdk", "platform-tools", "adb")
    win = Path(pi.default_adb({"LOCALAPPDATA": "/local"}, "win32", none))
    assert win.parts[-4:] == ("Android", "Sdk", "platform-tools", "adb.exe") and "local" in win.parts
