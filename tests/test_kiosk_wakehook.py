"""Kiosk "Hey Jarvis" page hook (kiosk/web/wakehook.js): node logic, asset registration, wiring."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from personal_claude_assistant.kiosk.web import ASSETS, WEB

JS_TEST = Path(__file__).parent / "js" / "wakehook_test.js"
ROOT = Path(__file__).parent.parent


def _node() -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    return node


def test_wakehook_tests_pass_under_node():
    r = subprocess.run([_node(), str(JS_TEST)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr


def test_wakehook_asset_is_registered_and_in_the_page():
    assert ASSETS["wakehook.js"].startswith("text/javascript")
    assert (WEB / "wakehook.js").is_file()
    html = (WEB / "index.html").read_text()
    app = (WEB / "app.js").read_text()
    assert 'src="/kiosk/wakehook.js"' in html and '"/kiosk/wakehook.js"' in app
    assert html.index("/kiosk/idle.js") < html.index("/kiosk/wakehook.js") < html.index("/kiosk/app.js")
    assert '"kiosk.wake"' in app
    assert subprocess.run([_node(), "--check", str(WEB / "wakehook.js")], capture_output=True).returncode == 0


def test_deck_setup_script_is_a_dry_run_by_default():
    script = ROOT / "scripts" / "kiosk_wake_setup_deck.sh"
    r = subprocess.run(["bash", str(script), "somehost"], capture_output=True, text=True, timeout=20)
    assert r.returncode == 0
    assert "Dry run" in r.stdout and "--extra wake" in r.stdout and "wake-setup" in r.stdout
    assert "enabled: true" in r.stdout
    assert subprocess.run(["bash", str(script)], capture_output=True).returncode == 2
