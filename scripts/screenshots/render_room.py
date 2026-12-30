#!/usr/bin/env python3
"""Render the demo's invented living room: one picture by day, one at dusk, one per lamp with only its light.

    uv run --with playwright python scripts/screenshots/render_room.py            # into demo_room/, minutes
    uv run --with playwright python scripts/screenshots/render_room.py --passes 40 --out DIR   # a quick look

The room is a formula in ``demo_room/room.html``, path traced by the graphics chip in the installed Google
Chrome: no 3D program, no foreign pictures, nobody's real room. The results are committed, so make_media.py
does not need this; run it after changing the room. The format is that of docs/kiosk.md, "Room picture"."""

from __future__ import annotations

import argparse
import base64
import json
import time
from pathlib import Path

from PIL import Image, ImageOps

ROOM = Path(__file__).resolve().parent / "demo_room"
SIZE = (1500, 1240)
LIGHTS = ("dusk", "day", "floor-lamp", "sofa-strip", "shelf", "reading-lamp", "screen")
"""In the order of ``light`` in room.html."""
MANIFEST = {
    "name": "Living room",
    "width": SIZE[0],
    "height": SIZE[1],
    "dusk": "dusk.webp",
    "day": "day.webp",
    "always": [{"image": "screen.webp", "day_opacity": 0.8}],
    "lamps": [
        {"light": "Floor lamp", "image": "floor-lamp.webp", "day_opacity": 0.45},
        {"light": "Sofa strip", "image": "sofa-strip.webp", "day_opacity": 0.35},
        {"light": "Shelf", "image": "shelf.webp", "day_opacity": 0.4},
        {"plug": "Reading lamp", "image": "reading-lamp.webp", "day_opacity": 0.45},
    ],
}


def main() -> None:
    from playwright.sync_api import sync_playwright

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=ROOM)
    ap.add_argument("--passes", type=int, default=900, help="samples per pixel")
    ap.add_argument("--only", default="", help="comma separated: " + ", ".join(LIGHTS))
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    wanted = args.only.split(",") if args.only else LIGHTS
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", args=["--use-angle=metal", "--enable-gpu"])
        for i, name in enumerate(LIGHTS):
            if name not in wanted:
                continue
            page = browser.new_page()
            page.goto((ROOM / "room.html").as_uri())
            start = time.monotonic()
            raw = page.evaluate("a => window.render(...a)", [i, *SIZE, args.passes])
            im = ImageOps.flip(Image.frombytes("RGBA", SIZE, base64.b64decode(raw)))
            path = args.out / f"{name}.webp"
            im.save(path, "WEBP", quality=86, method=6)
            took = time.monotonic() - start
            print(f"{path.name:18} {path.stat().st_size // 1024} KB  {took:.0f} s", flush=True)
            page.close()
        browser.close()
    (args.out / "room.json").write_text(json.dumps(MANIFEST, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
