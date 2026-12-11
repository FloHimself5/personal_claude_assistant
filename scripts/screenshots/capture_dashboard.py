#!/usr/bin/env python3
"""Capture the demo dashboard (dark, 1440x900 @2x) into build/screens/raw/dashboard*.png.

    uv run --with playwright python scripts/screenshots/capture_dashboard.py
(first run: uv run --with playwright python -m playwright install chromium)
Needs the demo running on :8799 (scripts/screenshots/run_demo.sh). Logs in with the demo's own dashboard token."""

from __future__ import annotations

import os
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(os.environ.get("JARVIS_DEMO_ROOT", "~/Jarvis-demo")).expanduser()
TOKEN = (ROOT / "instances/demo/data/dashboard_token").read_text().strip()
BASE = "http://127.0.0.1:8799"
OUT = Path(__file__).resolve().parents[2] / "build/screens/raw"


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=2, color_scheme="dark")
        page = ctx.new_page()
        page.goto(f"{BASE}/login?token={TOKEN}", wait_until="networkidle")
        page.goto(BASE + "/", wait_until="networkidle")
        page.wait_for_timeout(1500)
        page.screenshot(path=str(OUT / "dashboard.png"))
        link = page.locator("a[href^='/tasks/']").first
        if link.count():
            page.goto(BASE + link.get_attribute("href"), wait_until="networkidle")
            page.wait_for_timeout(1000)
            page.screenshot(path=str(OUT / "dashboard-tasks.png"))
        browser.close()


if __name__ == "__main__":
    main()
