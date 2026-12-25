"""Design system: tokens.css stays generated from tokens.json; contrast helper is correct."""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("design_tokens", ROOT / "scripts" / "design_tokens.py")
dt = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(dt)


def test_tokens_css_in_sync():
    assert dt.in_sync(), "run: uv run python scripts/design_tokens.py write"


def test_every_token_has_name_and_role():
    data = dt.load()
    assert data["status"] == "confirmed"
    names = [t["name"] for g in ("color", *dt.GROUPS) for t in data[g]]
    assert len(names) == len(set(names))
    assert all(t["role"] for g in ("color", *dt.GROUPS) for t in data[g])


def test_contrast_extremes():
    assert round(dt.contrast("#000000", "#ffffff"), 1) == 21.0
    assert dt.contrast("#777777", "#777777") == 1.0


def test_main_text_is_readable_in_both_themes():
    ok = {(t, f, b): r for t, f, b, r, _ in dt.contrast_report(dt.load())}
    for theme in ("day", "night"):
        assert ok[(theme, "text", "bg0")] >= 7
        assert ok[(theme, "muted", "bg0")] >= 4.5


def test_styleguide_is_self_contained():
    html = (ROOT / "docs" / "design-system" / "styleguide.html").read_text(encoding="utf-8")
    assert "approved" in html.lower()
    assert "http://" not in html and "https://" not in html


def test_every_checked_contrast_pair_passes_day_and_night():
    bad = [x for x in dt.contrast_report(dt.load()) if x[3] < x[4]]
    assert not bad, bad


def test_the_kiosk_stylesheet_uses_the_token_values():
    css = (ROOT / "src/personal_claude_assistant/kiosk/web/style.css").read_text(encoding="utf-8")
    colours = {c["name"].removeprefix("color."): c for c in dt.load()["color"]}
    names = {"b0": "bg0", "b1": "bg1", "b2": "bg2", "b3": "bg3", "t": "text", "m": "muted", "a": "accent"}
    names |= {"ad": "accent-dim", "at": "on-accent", "on": "on", "ont": "on-on", "ok": "ok", "wn": "warn"}
    names |= {"bad": "bad", "rec": "rec"}
    blocks = {"day": css.split(":root {", 1)[1], "night": css.split("body.night {", 1)[1]}
    for theme, text in blocks.items():
        block = text.split("}", 1)[0]
        for var, token in names.items():
            assert f"--{var}: {colours[token][theme]};" in block, (theme, var)
