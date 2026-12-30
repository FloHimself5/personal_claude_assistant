#!/usr/bin/env python3
"""Turn the raw captures into the README media in docs/images/.

    uv run python scripts/screenshots/compose.py --raw RAW_DIR [--out docs/images]

Stills become WebP files with rounded corners and a thin frame, recordings become animated WebP files that
play by themselves in a README, each with a still (``<name>-still.webp``) for readers who prefer no motion.
Every file is written fresh, so no metadata of a capture is carried over. Needs ffmpeg and
img2webp (``brew install ffmpeg webp``). Raw captures that are missing are skipped; their old files stay."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parents[2]
ICON = ROOT / "assets/icons/jarvis_1024.png"
Rgb = tuple[int, int, int]
FONT = ROOT / "src/personal_claude_assistant/kiosk/web/manrope.woff2"
EDGE = (110, 135, 165, 255)
PHONE_W, WIDE_W = 480, 1280
FPS = 12
MAX_FILE = 3_000_000
MAX_STILLS = 6_000_000
"""All pictures of the README together; the videos come on top."""

PHONES = (
    "app-front", "app-today", "app-chat", "app-home", "app-kitchen", "app-money",
    "app-training", "app-workout", "app-learn", "app-inbox", "app-widgets", "app-talk",
)  # fmt: skip
WIDE = {"kiosk": 0.015, "kiosk-night": 0.015, "kiosk-lights": 0.015, "kiosk-small": 0.02, "admin": 0.01,
        "dashboard-dark": 0.01, "dashboard-light": 0.01}  # fmt: skip
"""Name -> corner radius as a part of the width."""
VIDEOS = {  # raw name -> (published name, width, seconds cut from the start, longest length)
    "video-ask.mp4": ("ask", 360, 1.0, 9.0),
    "video-shopping.mp4": ("shopping", 360, 1.0, 14.0),
    "video-workout.mp4": ("workout", 360, 1.0, 9.0),
    "kiosk-tiles": ("kiosk-tiles", 830, 0.4, 14.0),
    "kiosk-talk": ("kiosk-talk", 830, 0.3, 12.0),
    "video-lamp.mp4": ("app-lamp", 400, 1.4, 12.0),
    "video-update.mp4": ("app-update", 400, 1.4, 20.0),
}


def framed(im: Image.Image, width: int, radius: float, edge: bool = True) -> Image.Image:
    """Scaled to ``width``, rounded corners, a thin frame that shows on dark and light pages."""
    im = im.convert("RGB").resize((width, round(im.height * width / im.width)), Image.Resampling.LANCZOS)
    r = round(width * radius)
    big = Image.new("L", (im.width * 2, im.height * 2), 0)
    ImageDraw.Draw(big).rounded_rectangle((0, 0, big.width - 1, big.height - 1), r * 2, fill=255)
    out = im.convert("RGBA")
    out.putalpha(big.resize(im.size, Image.Resampling.LANCZOS))
    if edge:
        ImageDraw.Draw(out).rounded_rectangle((0, 0, im.width - 1, im.height - 1), r, outline=EDGE, width=2)
    return out


def save(im: Image.Image, path: Path, quality: int = 86) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    im.save(path, "WEBP", quality=quality, method=6)
    print(f"{path.name:28} {im.width}x{im.height}  {path.stat().st_size // 1024} KB")


def font(size: int, weight: int = 600) -> ImageFont.FreeTypeFont:
    face = ImageFont.truetype(str(FONT), size)
    face.set_variation_by_axes([weight])
    return face


def wall(size: tuple[int, int], colour: Rgb, light: Rgb, at: tuple[float, float]) -> Image.Image:
    """A plain wall with one soft pool of light around ``at`` (parts of width and height)."""
    w, h = size
    pool = Image.radial_gradient("L").point([255 - i for i in range(256)])
    pool = pool.resize((round(w * 1.7), round(h * 2.0)), Image.Resampling.BICUBIC)
    mask = Image.new("L", size, 0)
    mask.paste(pool, (round(w * at[0] - pool.width / 2), round(h * at[1] - pool.height / 2)))
    grain = Image.effect_noise(size, 5).point([max(0, min(255, i)) for i in range(256)])  # hides colour steps
    im = Image.composite(Image.new("RGB", size, light), Image.new("RGB", size, colour), mask)
    soft = ImageChops.subtract(
        im, Image.merge("RGB", [grain.point([(i - 128) // 2 if i > 128 else 0 for i in range(256)])] * 3)
    )
    return soft.convert("RGBA")


def device(
    img: Image.Image, shot: Path, at: tuple[int, int], width: int, bezel: int, radius: int, shade: int
) -> None:
    """A screen in a plain dark case (no maker's design) with a soft shadow, pasted at ``at``."""
    im = Image.open(shot).convert("RGB")
    im = im.resize((width, round(im.height * width / im.width)), Image.Resampling.LANCZOS)
    w, h = im.width + 2 * bezel, im.height + 2 * bezel

    def rounded(size: tuple[int, int], r: int) -> Image.Image:
        big = Image.new("L", (size[0] * 3, size[1] * 3), 0)
        ImageDraw.Draw(big).rounded_rectangle((0, 0, big.width - 1, big.height - 1), r * 3, fill=255)
        return big.resize(size, Image.Resampling.LANCZOS)

    for blur, down, part in ((46, 34, 0.75), (10, 6, 0.6)):  # a wide shadow and a tight one
        shadow = Image.new("L", img.size, 0)
        shadow.paste(rounded((w, h), radius + bezel), (at[0], at[1] + down))
        shadow = shadow.filter(ImageFilter.GaussianBlur(blur)).point(
            [round(i * shade / 255 * part) for i in range(256)]
        )
        img.paste(Image.new("RGBA", img.size, (4, 8, 14, 255)), (0, 0), shadow)
    img.paste(
        Image.new("RGBA", (w, h), (62, 70, 80, 255)), at, rounded((w, h), radius + bezel)
    )  # a thin lit edge
    img.paste(
        Image.new("RGBA", (w - 4, h - 4), (13, 16, 20, 255)),
        (at[0] + 2, at[1] + 2),
        rounded((w - 4, h - 4), radius + bezel - 2),
    )
    img.paste(im, (at[0] + bezel, at[1] + bezel), rounded(im.size, radius))


WALLS = {
    "dark": ((13, 19, 26), (44, 58, 70), 210),
    "light": ((205, 211, 214), (250, 249, 246), 120),
}
"""GitHub theme -> wall, light on the wall, strength of the shadows."""


def hero(raw: Path, out: Path) -> None:
    """The one strong picture: the kiosk on the wall with the living room, front page and widgets beside."""
    kiosk, front, widgets = (raw / f"{n}.png" for n in ("kiosk-hero", "app-front", "app-widgets"))
    if not (kiosk.is_file() and front.is_file() and widgets.is_file()):
        return
    for theme, (colour, light, shade) in WALLS.items():
        img = wall((1660, 800), colour, light, (0.36, 0.3))
        device(img, kiosk, (40, 84), 938, 18, 14, shade)
        device(img, front, (1036, 84), 280, 9, 24, shade)
        device(img, widgets, (1348, 60), 268, 9, 24, shade)
        name = "hero.webp" if theme == "dark" else "hero-light.webp"
        save(framed(img, img.width, 0.012, edge=False), out / name, 90)


def social(raw: Path, out: Path) -> None:
    """1280x640 PNG for GitHub's Settings > Social preview (uploaded there by hand)."""
    kiosk = raw / "kiosk-hero.png"
    if not kiosk.is_file():
        return
    img = wall((1280, 640), *WALLS["dark"][:2], (0.75, 0.4))
    device(img, kiosk, (560, 74), 900, 18, 12, 210)
    img.alpha_composite(
        Image.open(ICON).convert("RGBA").resize((150, 150), Image.Resampling.LANCZOS), (62, 84)
    )
    draw = ImageDraw.Draw(img)
    draw.text((66, 246), "Jarvis", font=font(118, 700), fill=(240, 246, 252))
    for i, line in enumerate(("Your own assistant,", "on your own", "computer")):
        draw.text((70, 408 + 54 * i), line, font=font(44, 500), fill=(176, 194, 210))
    path = out / "social-preview.png"
    img.convert("RGB").save(path, optimize=True)  # GitHub takes up to 1 MB
    print(f"{path.name:28} 1280x640  {path.stat().st_size // 1024} KB")


def contact_sheet(out: Path, path: Path) -> None:
    """Every published picture on one page, to look at before a commit."""
    files = [p for p in sorted(out.iterdir()) if p.suffix in {".webp", ".png"}]
    cell, gap, cols = 440, 16, 6
    rows = [files[i : i + cols] for i in range(0, len(files), cols)]
    sheet = Image.new("RGB", (cols * (cell + gap) + gap, len(rows) * (cell + 44) + gap), (92, 98, 106))
    draw = ImageDraw.Draw(sheet)
    for i, p in enumerate(files):
        with Image.open(p) as im:
            im.seek(getattr(im, "n_frames", 1) // 2)
            frame = im.convert("RGBA")
        frame.thumbnail((cell, cell), Image.Resampling.LANCZOS)
        x, y = gap + i % cols * (cell + gap), gap + i // cols * (cell + 44)
        sheet.paste(frame, (x, y), frame)
        draw.text((x, y + cell + 4), p.name, font=font(20), fill="white")
    sheet.save(path)


# ---- videos --------------------------------------------------------------------------------------


def steady(times: list[float], start: float, longest: float, fps: int = FPS) -> list[int]:
    """Frame numbers at a steady rate for frames painted at ``times`` (Chrome only paints on changes)."""
    if not times:
        return []
    first = times[0] + start
    count = int(min(longest, max(0.0, times[-1] - first)) * fps) + 1
    picks, i = [], 0
    for n in range(count):
        while i + 1 < len(times) and times[i + 1] <= first + n / fps:
            i += 1
        picks.append(i)
    return picks


def frames_of(src: Path, start: float, longest: float, tmp: Path) -> list[Path]:
    if src.is_dir():
        times = json.loads((src / "frames.json").read_text(encoding="utf-8"))
        return [src / f"f{i:05d}.jpg" for i in steady(times, start, longest)]
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-ss",
        str(start),
        "-t",
        str(longest),
        "-i",
        str(src),
        "-vf",
        f"fps={FPS}",
    ]
    subprocess.run([*cmd, str(tmp / "in%05d.png")], check=True)
    return sorted(tmp.glob("in*.png"))


def runs(frames: list[Image.Image]) -> list[tuple[Image.Image, int]]:
    """(picture, how many frames it stays): equal neighbours become one longer frame."""
    out: list[tuple[Image.Image, int]] = []
    for im in frames:
        if out and ImageChops.difference(out[-1][0].convert("RGB"), im.convert("RGB")).getbbox() is None:
            out[-1] = (out[-1][0], out[-1][1] + 1)
        else:
            out.append((im, 1))
    return out


def video(src: Path, name: str, width: int, start: float, longest: float, out: Path) -> None:
    radius = 0.06 if width < 600 else 0.02
    with tempfile.TemporaryDirectory(dir=src.parent) as folder:
        tmp = Path(folder)
        pics = [framed(Image.open(p), width, radius) for p in frames_of(src, start, longest, tmp)]
        if not pics:
            return
        args: list[str] = []
        for i, (im, count) in enumerate(runs(pics)):
            path = tmp / f"out{i:05d}.png"
            im.save(path)
            args += ["-d", str(round(count * 1000 / FPS)), str(path)]
        target = out / f"{name}.webp"
        for quality in (92, 85, 75, 60, 45):
            head = ["img2webp", "-loop", "0", "-min_size", "-lossy", "-q", str(quality), "-m", "4"]
            subprocess.run([*head, *args, "-o", str(target)], check=True, capture_output=True)
            if target.stat().st_size <= MAX_FILE:
                break
        size = target.stat().st_size // 1024
        print(
            f"{target.name:28} {pics[0].width}x{pics[0].height} {size} KB {len(pics) / FPS:.1f} s q{quality}"
        )
        save(pics[-1], out / f"{name}-still.webp")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--raw", type=Path, required=True)
    ap.add_argument("--out", type=Path, default=ROOT / "docs/images")
    ap.add_argument("--sheet", type=Path, help="also write one PNG with all pictures")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    for name, radius in (dict.fromkeys(PHONES, 0.06) | WIDE).items():
        if (src := args.raw / f"{name}.png").is_file():
            save(
                framed(Image.open(src), WIDE_W if name in WIDE else PHONE_W, radius),
                args.out / f"{name}.webp",
            )
    hero(args.raw, args.out)
    social(args.raw, args.out)
    if shutil.which("ffmpeg") and shutil.which("img2webp"):
        for raw, (name, width, start, longest) in VIDEOS.items():
            if (args.raw / raw).exists():
                video(args.raw / raw, name, width, start, longest, args.out)
    else:
        print("no videos: ffmpeg and img2webp are needed")
    if args.sheet:
        contact_sheet(args.out, args.sheet)
    files = [p for p in args.out.iterdir() if p.suffix in {".webp", ".png"}]
    videos = {args.out / f"{v[0]}.webp" for v in VIDEOS.values()}
    stills = sum(p.stat().st_size for p in files if p not in videos)
    big = [p.name for p in files if p.stat().st_size > MAX_FILE]
    print(
        f"{len(files)} files, stills {stills / 1e6:.1f} MB" + (f"; too big: {', '.join(big)}" if big else "")
    )
    return 1 if big or stills > MAX_STILLS else 0


if __name__ == "__main__":
    raise SystemExit(main())
