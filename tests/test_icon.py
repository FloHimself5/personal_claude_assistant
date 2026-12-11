import io

from fastapi.testclient import TestClient
from PIL import Image
from test_dashboard import ctx  # noqa: F401  (fixture)

from personal_claude_assistant.dashboard.app import create_app
from personal_claude_assistant.icon import draw_icon, write_pwa_icons

ACCENT, BG = (0x3E, 0xE0, 0xC5), (0x0A, 0x16, 0x24)


def close(px, want, tol=12):
    return all(abs(a - b) <= tol for a, b in zip(px[:3], want, strict=True))


def test_write_pwa_icons_sizes(tmp_path):
    write_pwa_icons(tmp_path)
    for name, size in (
        ("icon-192.png", 192),
        ("icon-512.png", 512),
        ("icon-512-maskable.png", 512),
        ("apple-touch-icon.png", 180),
        ("favicon-32.png", 32),
    ):
        img = Image.open(tmp_path / name)
        assert img.size == (size, size) and img.mode == "RGBA"
    ico = Image.open(tmp_path / "favicon.ico")
    assert ico.info["sizes"] == {(16, 16), (32, 32), (48, 48)}


def test_macos_icon_has_transparent_corners():
    img = draw_icon(512)
    assert img.size == (512, 512)
    assert img.getpixel((0, 0))[3] == 0 and img.getpixel((511, 511))[3] == 0
    assert img.getpixel((256, 256))[3] == 255


def test_favicon_public(ctx):  # noqa: F811
    with TestClient(create_app(ctx)) as c:
        r = c.get("/favicon.ico")
        assert r.status_code == 200
        assert Image.open(io.BytesIO(r.content)).format == "ICO"
