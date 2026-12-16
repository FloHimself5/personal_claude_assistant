"""Kiosk real night sky (kiosk/web/sky.js + skydata.js): math under node, asset registration, page wiring."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from personal_claude_assistant.kiosk.web import ASSETS, WEB

JS_TEST = Path(__file__).parent / "js" / "sky_test.js"


def _node() -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    return node


def test_sky_math_tests_pass_under_node():
    r = subprocess.run([_node(), str(JS_TEST)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr


@pytest.mark.parametrize("name", ["sky.js", "skydata.js"])
def test_sky_assets_are_registered_and_in_the_page(name):
    assert ASSETS[name].startswith("text/javascript")
    assert (WEB / name).is_file()
    html = (WEB / "index.html").read_text()
    app = (WEB / "app.js").read_text()
    assert f'src="/kiosk/{name}"' in html and f'"/kiosk/{name}"' in app
    assert html.index("/kiosk/skydata.js") < html.index("/kiosk/sky.js") < html.index("/kiosk/idle.js")
    assert subprocess.run([_node(), "--check", str(WEB / name)], capture_output=True).returncode == 0
