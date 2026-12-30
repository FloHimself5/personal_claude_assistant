#!/usr/bin/env python3
"""Redo every README picture and video from the fictional demo with one command.

    uv run python scripts/screenshots/make_media.py                 # everything, into docs/images/
    uv run python scripts/screenshots/make_media.py --skip-app      # only kiosk and dashboard (no emulator)
    uv run python scripts/screenshots/make_media.py --only chat     # single app steps, see capture_app.py

Seeds a demo instance in a temporary folder, starts it without a model and without network (demo_server.py),
boots a throwaway emulator, takes the captures and writes docs/images/ (compose.py). Server, emulator and
folder are removed at the end, also after an error; ``--keep DIR`` keeps the raw captures there.

Needs Google Chrome, ffmpeg and img2webp; for the app also the Android SDK with one installed system image and
``android/local.properties`` (the debug APK is built). Look at every picture before you commit it."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

from capture_app import APK, OLDER_APK
from demo_time import zone_for_hour
from phone import Phone

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def healthy(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=2) as r:
            return r.status == 200
    except OSError:
        return False


def start_server(root: Path, port: int, env: dict[str, str], *args: str) -> subprocess.Popen[bytes]:
    log_file = root / f"server-{port}.log"
    with log_file.open("wb") as log:
        cmd = [sys.executable, HERE / "demo_server.py", *args]
        server = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=log, stderr=log)
    for _ in range(60):
        if healthy(port):
            return server
        if server.poll() is not None:
            break
        time.sleep(1)
    server.kill()
    print(log_file.read_text(encoding="utf-8", errors="replace")[-3000:], file=sys.stderr)
    raise SystemExit("the demo server did not start")


def seed(root: Path, env: dict[str, str]) -> None:
    subprocess.run([sys.executable, HERE / "seed_demo.py", "--root", root], check=True, env=env)
    config = root / "instances/demo/config.yaml"
    subprocess.run([sys.executable, HERE / "kiosk_demo_config.py", config], check=True, env=env)


def stop_server(server: subprocess.Popen[bytes]) -> None:
    server.terminate()
    try:
        server.wait(timeout=20)
    except subprocess.TimeoutExpired:
        server.kill()


def older_version() -> str:
    """One patch release below VERSION ("0.8.17" -> "0.8.16"; "0.9.0" stays, only the code is lower)."""
    major, minor, patch = (ROOT / "VERSION").read_text(encoding="utf-8").strip().split(".")
    return f"{major}.{minor}.{max(int(patch) - 1, 0)}"


def build_apk() -> None:
    """Today's app, and before it the same app one version lower: the update video starts from that one."""
    gradle = ["gradlew.bat"] if os.name == "nt" else ["nice", "-n", "15", "./gradlew"]
    older = ["-I", str(HERE / "older_app.gradle"), f"-PolderName={older_version()}"]
    for extra in (older, []):
        subprocess.run([*gradle, "-q", *extra, ":app:assembleDebug"], cwd=ROOT / "android", check=True)
        if extra:
            OLDER_APK.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(APK, OLDER_APK)


def parse(argv: list[str] | None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--skip-app", action="store_true", help="no emulator: kiosk and dashboard only")
    ap.add_argument("--skip-web", action="store_true", help="app only")
    ap.add_argument("--skip-build", action="store_true", help="use the APK that is already built")
    ap.add_argument("--web-steps", default="", help="comma separated web steps, see capture_web.py")
    ap.add_argument("--only", default="", help="comma separated app steps (implies --skip-web)")
    ap.add_argument("--window", action="store_true", help="show the emulator window")
    ap.add_argument("--port", type=int, default=8817, help="port of the demo server")
    ap.add_argument("--emulator-port", type=int, default=5592)
    ap.add_argument("--keep", type=Path, help="copy the raw captures into this folder")
    ap.add_argument("--sheet", type=Path, help="also write one PNG with all pictures")
    ap.add_argument("--out", type=Path, default=ROOT / "docs/images")
    return ap.parse_args(argv)


def capture_app(args: argparse.Namespace, tmp: Path, raw: Path, zone: str, env: dict[str, str]) -> int:
    phone = Phone(f"emulator-{args.emulator_port}")
    if phone.run("get-state").strip():
        raise SystemExit(f"{phone.serial} is already running; choose another --emulator-port")
    try:
        phone.boot(tmp, window=args.window)
        phone.prepare(zone)
        phone.dark(True)
        phone.run("install", "-r", str(APK), check=True)
        cmd = [sys.executable, HERE / "capture_app.py", "--root", tmp / "root", "--out", raw]
        cmd += ["--serial", phone.serial, "--port", str(args.port), "--steps", args.only]
        return subprocess.run(cmd, env=env, check=False).returncode
    finally:
        phone.stop()


def main(argv: list[str] | None = None) -> int:
    args = parse(argv)
    if healthy(args.port) or healthy(args.port + 1):
        raise SystemExit(
            f"something already answers on port {args.port} or {args.port + 1}; choose another --port"
        )
    if not args.skip_app and not args.skip_build:
        build_apk()
    tmp = Path(tempfile.mkdtemp(prefix="jarvis-media-"))
    raw = tmp / "raw"
    raw.mkdir()
    zone, _ = zone_for_hour(datetime.now(UTC), 9)
    env = {**os.environ, "TZ": zone, "JARVIS_DEMO_PORT": str(args.port), "JARVIS_ROOT": str(tmp / "root")}
    servers: list[subprocess.Popen[bytes]] = []
    failed = 0
    try:
        (tmp / "root").mkdir()
        seed(tmp / "root", env)
        servers.append(start_server(tmp / "root", args.port, env))
        servers.append(start_server(tmp / "root", args.port + 1, env, "--partner"))
        if not args.skip_web and not args.only:
            cmd = ["uv", "run", "--with", "playwright", "python", HERE / "capture_web.py"]
            cmd += ["--root", tmp / "root", "--out", raw, "--port", str(args.port), "--steps", args.web_steps]
            failed |= subprocess.run(cmd, cwd=ROOT, env=env, check=False).returncode
        if not args.skip_app:
            failed |= capture_app(args, tmp, raw, zone, env)
        if args.keep:
            shutil.copytree(raw, args.keep, dirs_exist_ok=True)
        compose = [sys.executable, HERE / "compose.py", "--raw", raw, "--out", args.out]
        compose += ["--sheet", args.sheet] if args.sheet else []
        failed |= subprocess.run(compose, check=False).returncode
    finally:
        for server in servers:
            stop_server(server)
        shutil.rmtree(tmp, ignore_errors=True)
    if failed:
        print(
            "some captures failed (see above); their old files in docs/images/ are unchanged", file=sys.stderr
        )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
