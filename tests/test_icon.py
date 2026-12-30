"""The committed icon files: complete, inside the safe zone, and what scripts/make_icons.py draws."""

import importlib.util
import io
import math
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageChops, ImageStat
from test_dashboard import ctx  # noqa: F401  (fixture)

from personal_claude_assistant.dashboard.app import create_app

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "android/app/src/main"
RES = APP / "res"
STATIC = ROOT / "src/personal_claude_assistant/dashboard/static/icons"
DENSITY = {"mdpi": 1.0, "hdpi": 1.5, "xhdpi": 2.0, "xxhdpi": 3.0, "xxxhdpi": 4.0}
ACCENTS = ("", "_pink", "_green", "_purple", "_orange", "_teal")


@pytest.fixture(scope="module")
def maker():
    pytest.importorskip("numpy")  # only the drawing script needs it
    spec = importlib.util.spec_from_file_location("make_icons", ROOT / "scripts/make_icons.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def reach(img: Image.Image, dp: float) -> float:
    """How far from the centre, in dp, the drawing is solid."""
    a, half = img.convert("RGBA").getchannel("A"), img.width / 2
    solid = [
        math.hypot(x + 0.5 - half, y + 0.5 - half)
        for y in range(a.height)
        for x in range(a.width)
        if a.getpixel((x, y)) > 128
    ]
    return max(solid) * dp / img.width


def alike(a: Image.Image, b: Image.Image) -> bool:
    a, b = (Image.alpha_composite(Image.new("RGBA", i.size, "#456"), i.convert("RGBA")) for i in (a, b))
    return a.size == b.size and max(ImageStat.Stat(ImageChops.difference(a, b)).mean) < 3


@pytest.mark.parametrize("density", DENSITY)
def test_android_layers_have_every_size(density):
    k, folder = DENSITY[density], RES / f"mipmap-{density}"
    layers = [f"ic_launcher{a}_foreground" for a in ACCENTS] + ["ic_launcher_monochrome"]
    for name in layers:
        assert Image.open(folder / f"{name}.webp").size == (round(108 * k),) * 2, name
    assert {f.stem for f in folder.iterdir()} == set(layers)  # nothing left over from an older icon
    assert Image.open(RES / f"drawable-{density}/ic_stat_jarvis.webp").size == (round(24 * k),) * 2


def test_android_drawing_stays_in_the_safe_zone():
    for name in [f"ic_launcher{a}_foreground" for a in ACCENTS] + ["ic_launcher_monochrome"]:
        assert 28 < reach(Image.open(RES / f"mipmap-xhdpi/{name}.webp"), 108) <= 33, name
    assert reach(Image.open(RES / "drawable-xhdpi/ic_stat_jarvis.webp"), 24) <= 12


def test_manifest_and_layers_fit_together():
    used = set(re.findall(r"@mipmap/(\w+)", (APP / "AndroidManifest.xml").read_text(encoding="utf-8")))
    assert used == {f"ic_launcher{a}" for a in ACCENTS}
    for name in used:
        xml = (RES / f"mipmap-anydpi-v26/{name}.xml").read_text(encoding="utf-8")
        for layer in (
            f"@drawable/{name}_background",
            f"@mipmap/{name}_foreground",
            "@mipmap/ic_launcher_monochrome",
        ):
            assert layer in xml
        assert (RES / f"drawable/{name}_background.xml").exists()


def test_web_and_mac_files():
    for name, px in (("icon-192", 192), ("icon-512", 512), ("favicon-32", 32), ("badge-96", 96)):
        img = Image.open(STATIC / f"{name}.png")
        assert img.size == (px, px) and img.convert("RGBA").getpixel((0, 0))[3] == 0, name
    for name, px in (("icon-512-maskable", 512), ("apple-touch-icon", 180)):  # the system cuts these itself
        img = Image.open(STATIC / f"{name}.png")
        assert img.size == (px, px) and img.mode == "RGB", name
    assert Image.open(STATIC / "favicon.ico").info["sizes"] == {(p, p) for p in (16, 32, 48, 64)}
    mac = ROOT / "assets/icons"
    assert Image.open(mac / "jarvis_1024.png").size == (1024, 1024) and (mac / "jarvis.icns").exists()
    for state in ("", "Busy"):
        for retina, px in (("", 18), ("@2x", 36)):
            assert Image.open(mac / f"jarvisMenu{state}Template{retina}.png").size == (px, px)


def test_script_knows_the_accents_of_the_app(maker):
    kt = (APP / "java/io/github/jarvis/companion/ui/Palettes.kt").read_text(encoding="utf-8")
    entries = re.findall(r'[A-Z]+\("(\w+)", (\d+)f\)', kt.split("enum class Accent")[1].split("}")[0])
    assert {name: int(hue) for name, hue in entries} == maker.ACCENTS


def test_committed_files_are_what_the_script_draws(maker):
    for accent, hue in maker.ACCENTS.items():
        name = f"ic_launcher{maker.suffix(accent)}"
        assert (RES / f"drawable/{name}_background.xml").read_text(encoding="utf-8") == maker.background_xml(
            hue
        )
        assert (RES / f"mipmap-anydpi-v26/{name}.xml").read_text(encoding="utf-8") == maker.adaptive_xml(
            accent
        )
        drawn = maker.scaled(maker.painted(maker.foreground, 216, hue), 108)
        assert alike(drawn, Image.open(RES / f"mipmap-mdpi/{name}_foreground.webp")), name
    themed = maker.scaled(maker.painted(maker.mono, 432), 108)
    assert alike(themed, Image.open(RES / "mipmap-mdpi/ic_launcher_monochrome.webp"))
    assert alike(maker.sign(48), Image.open(RES / "drawable-xhdpi/ic_stat_jarvis.webp"))
    assert alike(maker.sign(96), Image.open(STATIC / "badge-96.png"))


def test_favicon_public(ctx):  # noqa: F811
    with TestClient(create_app(ctx)) as c:
        r = c.get("/favicon.ico")
        assert r.status_code == 200
        assert Image.open(io.BytesIO(r.content)).format == "ICO"
