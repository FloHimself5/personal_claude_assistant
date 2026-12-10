import importlib.util
import multiprocessing
import plistlib
import sys
from pathlib import Path

from personal_claude_assistant import desktop
from personal_claude_assistant.core.instance import acquire_single_instance, is_running

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "install_desktop_app.py"
spec = importlib.util.spec_from_file_location("install_desktop_app", SCRIPT)
installer = importlib.util.module_from_spec(spec)
sys.modules["install_desktop_app"] = installer
spec.loader.exec_module(installer)


def _hold(path, ready, release):
    fh = acquire_single_instance(Path(path))
    ready.set()
    release.wait(10)
    del fh


def test_single_instance(tmp_path):
    lock = tmp_path / "sub" / "bot.lock"
    assert not is_running(lock)
    fh = acquire_single_instance(lock)
    assert fh is not None
    assert lock.read_text() == str(__import__("os").getpid())
    fh.close()
    assert not is_running(lock)


def test_single_instance_second_process_blocked(tmp_path):
    lock = tmp_path / "bot.lock"
    ctx = multiprocessing.get_context("spawn")
    ready, release = ctx.Event(), ctx.Event()
    p = ctx.Process(target=_hold, args=(str(lock), ready, release))
    p.start()
    try:
        assert ready.wait(15)
        assert is_running(lock)
        assert acquire_single_instance(lock) is None
    finally:
        release.set()
        p.join(10)
    assert not is_running(lock)
    fh = acquire_single_instance(lock)
    assert fh is not None
    fh.close()


def test_plist_and_launcher(tmp_path):
    p = installer.plist_dict()
    assert p["CFBundleName"] == "Jarvis"
    assert p["CFBundleIdentifier"] == "local.personal-claude-assistant.jarvis"
    assert p["LSUIElement"] is False and p["NSHighResolutionCapable"] is True
    text = installer.launcher_text(Path("/r/repo"), Path("/r/repo/.venv/bin/python"), "/x/uv")
    assert text.startswith("#!/bin/bash")
    assert 'export PATH="/x/uv:' in text
    assert 'cd "/r/repo"' in text
    assert 'exec "/r/repo/.venv/bin/python" -m personal_claude_assistant.desktop' in text

    app = installer.build_app(tmp_path / "Jarvis.app", Path("/r/repo"), Path("/py"), None, icon=False)
    assert plistlib.loads((app / "Contents" / "Info.plist").read_bytes())["CFBundleIconFile"]
    launcher = app / "Contents" / "MacOS" / "Jarvis"
    assert launcher.stat().st_mode & 0o111
    installer.build_app(app, Path("/r/repo2"), Path("/py"), None, icon=False)  # re-run replaces
    assert "/r/repo2" in launcher.read_text()


def test_desktop_helpers():
    assert desktop.base_url("0.0.0.0", 1) == "http://127.0.0.1:1"
    assert desktop.login_path("a b/c") == "/login?token=a%20b%2Fc"
    assert "/tmp/x.log" in desktop.error_page("<boom>", Path("/tmp/x.log"))
    assert "&lt;boom&gt;" in desktop.error_page("<boom>")
    assert desktop.healthy("http://127.0.0.1:1") is False


def test_icon_asset_exists_and_dock_icon_is_safe(tmp_path):
    from personal_claude_assistant import desktop

    assert desktop.ICON_PATH.exists()
    desktop.set_dock_icon(tmp_path / "missing.icns")  # no-op, must not raise
