"""Build Jarvis.app into ~/Applications and put an alias on the Desktop (macOS).

Usage: uv run --extra desktop python scripts/install_desktop_app.py
"""

from __future__ import annotations

import os
import plistlib
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from personal_claude_assistant.icon import draw_icon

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


def launcher_text(repo: Path, python: Path, uv_dir: str | None, home: Path | None = None) -> str:
    """Shell launcher; `home` (an instance folder) is exported as JARVIS_HOME so the app opens it."""
    path = ":".join(p for p in (uv_dir, "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin") if p)
    q = shlex.quote  # a folder name with a space, $, quote or backtick must reach bash as one plain word
    env = f"export JARVIS_HOME={q(str(home))}\n" if home else ""
    return (
        "#!/bin/bash\n"
        f'export PATH={q(path)}:"$PATH"\n'
        f"{env}"
        f"cd {q(str(repo))} || exit 1\n"
        f"exec {q(str(python))} -m personal_claude_assistant.desktop\n"
    )


def build_icns(dest: Path) -> None:
    ready = Path(__file__).resolve().parents[1] / "assets" / "icons" / "jarvis.icns"  # scripts/make_icons.py
    if ready.exists():
        shutil.copyfile(ready, dest)
        return
    with tempfile.TemporaryDirectory() as tmp:
        iconset = Path(tmp) / f"{APP_NAME}.iconset"
        iconset.mkdir()
        for s in ICON_SIZES:
            draw_icon(s).save(iconset / f"icon_{s}x{s}.png")
            draw_icon(s * 2).save(iconset / f"icon_{s}x{s}@2x.png")
        subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(dest)], check=True)


def build_app(
    app_dir: Path, repo: Path, python: Path, uv_dir: str | None, icon: bool = True, home: Path | None = None
) -> Path:
    if app_dir.exists():
        shutil.rmtree(app_dir)
    macos, res = app_dir / "Contents" / "MacOS", app_dir / "Contents" / "Resources"
    macos.mkdir(parents=True)
    res.mkdir(parents=True)
    with open(app_dir / "Contents" / "Info.plist", "wb") as f:
        plistlib.dump(plist_dict(), f)
    launcher = macos / APP_NAME
    launcher.write_text(launcher_text(repo, python, uv_dir, home), encoding="utf-8")
    launcher.chmod(0o755)
    if icon:
        build_icns(res / f"{APP_NAME}.icns")
        icons = repo / "assets" / "icons"
        for f in icons.glob("jarvisMenu*Template*.png"):  # menu-bar templates
            shutil.copyfile(f, res / f.name)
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
    r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, errors="replace")
    if r.returncode == 0:
        return link
    link.symlink_to(app_dir)
    return link


def main(platform: str = sys.platform) -> None:
    if platform != "darwin":
        sys.exit(
            "This builds a macOS .app bundle; on this OS start the window with "
            "`uv run --extra desktop jarvis-desktop` (docs/platforms.md)."
        )
    repo = Path(__file__).resolve().parents[1]
    python = repo / ".venv" / "bin" / "python"
    if not python.exists():
        sys.exit(f"{python} not found: run `uv sync --extra desktop` first")
    uv = shutil.which("uv")
    uv_dir = str(Path(uv).parent) if uv else None
    # which Jarvis instance the app opens: --instance NAME|DIR, else $JARVIS_HOME, else the repo-root config
    home = None
    if "--instance" in sys.argv:
        from personal_claude_assistant.instances.home import instance_dir

        home = instance_dir(sys.argv[sys.argv.index("--instance") + 1])
    elif os.environ.get("JARVIS_HOME"):
        home = Path(os.environ["JARVIS_HOME"]).expanduser()
    if home is not None and not (home / "config.yaml").exists():
        sys.exit(f"{home} has no config.yaml")
    app = build_app(Path.home() / "Applications" / f"{APP_NAME}.app", repo, python, uv_dir, home=home)
    alias = make_desktop_alias(app, Path.home() / "Desktop")
    print(f"Installed app:  {app}\nDesktop alias:  {alias}\nRepo:           {repo}")
    print(f"Instance:       {home or '(repo root)'}\nuv dir on PATH: {uv_dir}")


if __name__ == "__main__":
    main()
