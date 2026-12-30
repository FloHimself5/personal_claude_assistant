"""`python -m personal_claude_assistant.kiosk_screen install|pair|run|browser|check` on the screen machine."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import aiohttp
import yaml
from pydantic import ValidationError

from ..instances.systemd import quote
from ..kiosk.display import KioskDisplay
from ..kiosk.wake import ensure_model, unavailable_reason
from ..kiosk.wifi import current_wifi
from .agent import new_session, run
from .config import ScreenConfig, default_dir, load, read_token, save_token
from .link import API, CALL, FAILURES, NotPaired, check_token

UNIT = "jarvis-kiosk-screen.service"
AUTOSTART = "jarvis-kiosk-browser.desktop"
MODULE = "personal_claude_assistant.kiosk_screen"


def unit_text(python: str) -> str:
    return f"""[Unit]
Description=Jarvis kiosk screen agent
StartLimitIntervalSec=0

[Service]
ExecStart={quote(python)} -m {MODULE} run
Restart=always
RestartSec=5
UMask=0077
NoNewPrivileges=true

[Install]
WantedBy=default.target
"""


def desktop_text(python: str) -> str:
    # Desktop Entry spec: quoted argument, then the string escape (a backslash is written twice); %% = %
    word = "".join("\\\\" + c if c in '"`$\\' else c for c in python).replace("%", "%%")
    return f"""[Desktop Entry]
Type=Application
Name=Jarvis kiosk
Exec="{word}" -m {MODULE} browser
X-KDE-autostart-after=panel
"""


def install(folder: Path, server: str | None, allow_http: bool, browser: bool, python: str) -> list[str]:
    """Writes config (an existing one stays), service and autostart entry; returns the next steps."""
    path = folder / "config.yaml"
    if server:
        old = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else None
        data = {**(old or {}), "server": server, **({"allow_http": True} if allow_http else {})}
        ScreenConfig.model_validate(data)
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    load(folder)
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    files = {base / "systemd" / "user" / UNIT: unit_text(python)}
    if browser:
        files[base / "autostart" / AUTOSTART] = desktop_text(python)
    for f, text in files.items():
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")
    return [f"wrote {f}" for f in (path, *files)] + [
        "next:",
        f"  {python} -m {MODULE} pair",
        f"  systemctl --user daemon-reload && systemctl --user enable --now {UNIT}",
        f"  {python} -m {MODULE} check",
    ]


async def pair(cfg: ScreenConfig, folder: Path, code: str, name: str) -> str:
    """Redeem a code from `assistant kiosk create`; keeps the token only if it is a kiosk's."""
    async with new_session() as http:
        async with http.post(
            cfg.server + API + "/pair",
            json={"code": code.strip(), "device_name": name},
            timeout=CALL,
            allow_redirects=False,
        ) as r:
            if r.status == 401:
                raise NotPaired("wrong, used or expired code")
            if r.status != 200:
                raise NotPaired(f"the server answered {r.status}")
            answer = await r.json()
        try:
            await check_token(http, cfg.server, answer["token"])
        except NotPaired as e:
            device = answer["device"]["name"]
            raise NotPaired(f"{e}. Not stored; revoke the device {device!r} on the server.") from None
    save_token(folder, answer["token"])
    return answer["device"]["name"]


async def check(cfg: ScreenConfig, folder: Path) -> list[str]:
    out = [f"server     {cfg.server}"]
    token = read_token(folder)
    async with new_session() as http:
        try:
            if token is None:
                raise NotPaired("no token")
            await check_token(http, cfg.server, token)
            out.append("connection ok, paired as a kiosk")
        except NotPaired as e:
            out.append(f"connection NOT PAIRED: {e}")
        except FAILURES as e:
            out.append(f"connection FAILED: {type(e).__name__}")
        try:
            timeout = aiohttp.ClientTimeout(total=10)
            async with http.get(cfg.page, timeout=timeout) as r:
                out.append(f"local page {'ok' if r.status == 200 else 'up, waiting for the server'}")
        except FAILURES:
            out.append("local page NOT RUNNING (start the service)")
    why = unavailable_reason(cfg.wake_word) if cfg.wake_word.enabled else "switched off in the config"
    out.append(f"wake word  {'ok' if why is None else 'OFF: ' + why}")
    percent = await KioskDisplay(cfg.display_control).get_percent()
    out.append(f"display    {'no brightness control' if percent is None else f'{percent} %'}")
    wifi = await current_wifi()
    out.append(f"wi-fi      {wifi.ssid if wifi else 'none, or its password is not readable'}")
    return out


def browser(cfg: ScreenConfig) -> None:
    """Wait for the local page (the agent answers also while the server is away), then become the browser."""
    while True:
        try:
            urllib.request.urlopen(cfg.page, timeout=10).close()  # noqa: S310 - fixed loopback address
            break
        except urllib.error.HTTPError:
            break  # the waiting page: the browser refreshes it by itself
        except OSError:
            time.sleep(1)
    argv = [a.replace("{url}", cfg.page) for a in cfg.browser]
    os.execvp(argv[0], argv)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog=f"python -m {MODULE}", description=__doc__)
    parser.add_argument("--dir", type=Path, default=default_dir(), help="folder with config.yaml and token")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("install", help="write the config, the systemd user service and the browser autostart")
    p.add_argument("--server", help="address of the Jarvis server, e.g. https://jarvis.example.net")
    p.add_argument("--allow-http", action="store_true", help="accept plain http (only inside a VPN)")
    p.add_argument("--no-browser", action="store_true", help="no autostart entry for the browser")
    p = sub.add_parser("pair", help="store a kiosk token; asks for a code from `assistant kiosk create`")
    p.add_argument("--name", default="kiosk screen agent")
    sub.add_parser("wake-setup", help="download the wake word model")
    sub.add_parser("run", help="the agent itself (the service runs this)")
    sub.add_parser("browser", help="open the kiosk page")
    sub.add_parser("check", help="what works on this machine")
    args = parser.parse_args(argv)
    # aiohttp and asyncio stay at WARNING; nothing here logs a header, a token or a file link
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    logging.getLogger("personal_claude_assistant").setLevel(logging.INFO)
    folder: Path = args.dir
    try:
        if args.cmd == "install":
            steps = install(folder, args.server, args.allow_http, not args.no_browser, sys.executable)
            print("\n".join(steps))
            return 0
        cfg = load(folder)
        if args.cmd == "run":
            asyncio.run(run(cfg, folder))
        elif args.cmd == "browser":
            browser(cfg)
        elif args.cmd == "check":
            print("\n".join(asyncio.run(check(cfg, folder))))
        elif args.cmd == "wake-setup":
            print(asyncio.run(ensure_model(cfg.wake_word)))
        else:
            name = asyncio.run(pair(cfg, folder, input("Pairing code: "), args.name))
            print(f"Paired as {name!r}. A running agent connects within a minute.")
    except FileNotFoundError as e:
        print(f"{e.filename} is missing; run `install --server https://...` first", file=sys.stderr)
        return 1
    except ValidationError as e:
        lines = (f"{'.'.join(map(str, x['loc'])) or 'config'}: {x['msg']}" for x in e.errors())
        print("config.yaml: " + "; ".join(lines), file=sys.stderr)
        return 1
    except NotPaired as e:
        print(f"Not paired: {e}", file=sys.stderr)
        return 1
    except OSError as e:
        hint = " (is a Jarvis server still running here?)" if args.cmd == "run" else ""
        print(f"{type(e).__name__}: {e.strerror or e}{hint}", file=sys.stderr)
        return 1
    except Exception as e:  # noqa: BLE001 - offline, TLS, missing extra: a line, not a traceback
        if args.cmd == "run":
            raise
        print(f"Failed: {type(e).__name__}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
