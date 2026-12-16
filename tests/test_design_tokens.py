"""Draft design system: tokens.css stays generated from tokens.json; contrast helper is correct."""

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
    assert data["status"] == "draft"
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
    assert "draft" in html.lower()
    assert "http://" not in html and "https://" not in html
