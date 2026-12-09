"""Build Jarvis.app into ~/Applications and put an alias on the Desktop (macOS).

Usage: uv run --extra desktop python scripts/install_desktop_app.py
"""

from __future__ import annotations

import plistlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

APP_NAME = "Jarvis"
BUNDLE_ID = "local.personal-claude-assistant.jarvis"
ICON_SIZES = [16, 32, 128, 256, 512]  # each also as @2x


def plist_dict() -> dict:
    return {
        "CFBundleName": APP_NAME,
        "CFBundleDisplayName": APP_NAME,
        "CFBundleIdentifier": BUNDLE_ID,
        "CFBundleExecutable": APP_NAME,
        "CFBundleIconFile": f"{APP_NAME}.icns",
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": "1.0",
        "LSUIElement": False,
        "NSHighResolutionCapable": True,
    }


def launcher_text(repo: Path, python: Path, uv_dir: str | None) -> str:
    path = ":".join(p for p in (uv_dir, "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin") if p)
    return (
        "#!/bin/bash\n"
        f'export PATH="{path}:$PATH"\n'
        f'cd "{repo}" || exit 1\n'
        f'exec "{python}" -m personal_claude_assistant.desktop\n'
    )


def draw_icon(size: int = 1024):
    from PIL import Image, ImageDraw, ImageFont

    top, bottom = (88, 101, 242), (24, 28, 60)
    grad = Image.new("RGB", (size, size))
    px = grad.load()
    for y in range(size):
        t = y / (size - 1)
        c = tuple(round(a + (b - a) * t) for a, b in zip(top, bottom, strict=True))
        for x in range(size):
            px[x, y] = c
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (size * 0.05, size * 0.05, size * 0.95, size * 0.95), radius=size * 0.22, fill=255
    )
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    img.paste(grad, (0, 0), mask)
    d = ImageDraw.Draw(img)
    font = None
    for cand in ("/System/Library/Fonts/Helvetica.ttc", "/System/Library/Fonts/SFNS.ttf"):
        try:
            font = ImageFont.truetype(cand, int(size * 0.62))
            break
        except OSError:
            continue
    font = font or ImageFont.load_default(int(size * 0.62))
    try:
        font.set_variation_by_name("Bold")
    except Exception:  # noqa: BLE001 - not a variable font
        pass
    d.text((size / 2, size * 0.52), "J", font=font, fill=(255, 255, 255, 255), anchor="mm")
    return img


def build_icns(dest: Path) -> None:
    img = draw_icon(1024)
    with tempfile.TemporaryDirectory() as tmp:
        iconset = Path(tmp) / f"{APP_NAME}.iconset"
        iconset.mkdir()
        for s in ICON_SIZES:
            img.resize((s, s)).save(iconset / f"icon_{s}x{s}.png")
            img.resize((s * 2, s * 2)).save(iconset / f"icon_{s}x{s}@2x.png")
        subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(dest)], check=True)


def build_app(app_dir: Path, repo: Path, python: Path, uv_dir: str | None, icon: bool = True) -> Path:
    if app_dir.exists():
        shutil.rmtree(app_dir)
    macos, res = app_dir / "Contents" / "MacOS", app_dir / "Contents" / "Resources"
    macos.mkdir(parents=True)
    res.mkdir(parents=True)
    with open(app_dir / "Contents" / "Info.plist", "wb") as f:
        plistlib.dump(plist_dict(), f)
    launcher = macos / APP_NAME
    launcher.write_text(launcher_text(repo, python, uv_dir))
    launcher.chmod(0o755)
    if icon:
        build_icns(res / f"{APP_NAME}.icns")
    return app_dir


def make_desktop_alias(app_dir: Path, desktop: Path) -> Path:
    """Finder alias (so it looks like a normal app icon); falls back to a symlink."""
    link = desktop / APP_NAME
    for old in (link, desktop / f"{APP_NAME}.app"):
        if old.is_symlink() or old.exists():
            old.unlink() if old.is_symlink() or old.is_file() else shutil.rmtree(old)
    script = (
        f'tell application "Finder" to make alias file to POSIX file "{app_dir}" '
        f'at POSIX file "{desktop}" with properties {{name:"{APP_NAME}"}}'
    )
    r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
    if r.returncode == 0:
        return link
    link.symlink_to(app_dir)
    return link


def main() -> None:
    repo = Path(__file__).resolve().parents[1]
    python = repo / ".venv" / "bin" / "python"
    if not python.exists():
        sys.exit(f"{python} not found: run `uv sync --extra desktop` first")
    uv = shutil.which("uv")
    uv_dir = str(Path(uv).parent) if uv else None
    app = build_app(Path.home() / "Applications" / f"{APP_NAME}.app", repo, python, uv_dir)
    alias = make_desktop_alias(app, Path.home() / "Desktop")
    print(f"Installed app:  {app}\nDesktop alias:  {alias}\nRepo:           {repo}\nuv dir on PATH: {uv_dir}")


if __name__ == "__main__":
    main()
