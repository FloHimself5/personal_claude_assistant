#!/usr/bin/env python3
"""External watchdog for a Jarvis server (stdlib only). Run it on ANOTHER machine, e.g. the laptop.

Polls ``<server>/healthz`` over the tailnet. After N consecutive failures it alerts once (edge-triggered);
when the server answers again it sends one recovery message. Sinks (all optional, any combination):

* macOS notification (``osascript``; skipped on other platforms)
* ntfy-compatible HTTP POST to a topic URL (``--ntfy-url`` / ``JARVIS_WATCH_NTFY_URL``)
* generic webhook, JSON ``{"title", "message", "status"}`` (``--webhook-url`` / ``JARVIS_WATCH_WEBHOOK_URL``)

State (failure count, alerted flag) lives in a small JSON file so a cron / launchd / systemd timer can call
the script once a minute (``--once``, the default); ``--loop`` keeps polling by itself.
Sink URLs may carry a secret (a topic name): they are never printed, only their host.
See docs/monitoring.md.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

DEFAULT_STATE = Path.home() / ".cache" / "jarvis_watch.json"

Poster = Callable[[str, bytes, dict[str, str]], None]  # url, body, headers
Runner = Callable[[list[str]], None]


def check(url: str, timeout: float = 8.0, require_ready: bool = False) -> bool:
    """True when ``<url>/healthz`` answers 200 (``?ready=1``: and the agent is ready)."""
    target = url.rstrip("/") + "/healthz" + ("?ready=1" if require_ready else "")
    try:
        with urllib.request.urlopen(target, timeout=timeout) as r:  # noqa: S310 (user-configured URL)
            return 200 <= r.status < 300
    except (OSError, ValueError):  # URLError/HTTPError/timeouts are OSError subclasses
        return False


@dataclass
class State:
    failures: int = 0
    alerted: bool = False
    since: float | None = None  # epoch of the first failure of the current outage


def step(state: State, ok: bool, threshold: int, now: float) -> tuple[State, str | None]:
    """Pure transition: returns the new state and ``"down"`` / ``"up"`` exactly on the edge, else None."""
    if ok:
        event = "up" if state.alerted else None
        return State(), event
    failures = state.failures + 1
    since = state.since if state.since is not None else now
    if failures >= threshold and not state.alerted:
        return State(failures, True, since), "down"
    return State(failures, state.alerted, since), None


def load_state(path: Path) -> State:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        return State(int(d.get("failures", 0)), bool(d.get("alerted", False)), d.get("since"))
    except (OSError, ValueError, TypeError):
        return State()


def save_state(path: Path, state: State) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"failures": state.failures, "alerted": state.alerted, "since": state.since}),
            encoding="utf-8",
        )
    except OSError as e:
        print(f"jarvis_watch: cannot save state: {type(e).__name__}", file=sys.stderr)


def _default_post(url: str, body: bytes, headers: dict[str, str]) -> None:
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")  # noqa: S310
    with urllib.request.urlopen(req, timeout=10):  # noqa: S310
        pass


def _default_run(cmd: list[str]) -> None:
    subprocess.run(cmd, check=False, timeout=10, capture_output=True)


def _ascii(s: str) -> str:
    return s.encode("ascii", "replace").decode()


def _applescript_quote(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def send_macos(title: str, message: str, run: Runner = _default_run, platform: str = sys.platform) -> bool:
    if platform != "darwin":
        return False
    script = f"display notification {_applescript_quote(message)} with title {_applescript_quote(title)}"
    run(["osascript", "-e", script])
    return True


def send_ntfy(
    url: str, title: str, message: str, down: bool, token: str = "", post: Poster = _default_post
) -> bool:
    headers = {
        "Title": _ascii(title),
        "Priority": "urgent" if down else "default",
        "Tags": "rotating_light" if down else "white_check_mark",
    }
    if token:
        headers["Authorization"] = "Bearer " + token
    post(url, message.encode(), headers)
    return True


def send_webhook(url: str, title: str, message: str, down: bool, post: Poster = _default_post) -> bool:
    body = json.dumps({"title": title, "message": message, "status": "down" if down else "up"}).encode()
    post(url, body, {"Content-Type": "application/json"})
    return True


def host_of(url: str) -> str:
    return urllib.parse.urlsplit(url).hostname or "?"


def message_for(event: str, server: str, state: State, now: float) -> tuple[str, str]:
    host = host_of(server)
    mins = int((now - state.since) // 60) if state.since else 0
    if event == "down":
        return "Jarvis is down", f"{host} did not answer {state.failures} checks in a row."
    return "Jarvis is back", f"{host} answers again after about {mins} min."


def notify_all(
    event: str,
    server: str,
    state: State,
    now: float,
    cfg: dict,
    post: Poster = _default_post,
    run: Runner = _default_run,
    platform: str = sys.platform,
) -> list[str]:
    """Send to every configured sink (a failing one never blocks the rest); returns those that worked."""
    title, text = message_for(event, server, state, now)
    down = event == "down"
    done: list[str] = []
    sinks: list[tuple[str, Callable[[], bool]]] = []
    if cfg.get("macos", True):
        sinks.append(("macos", lambda: send_macos(title, text, run, platform)))
    if cfg.get("ntfy_url"):
        sinks.append(
            ("ntfy", lambda: send_ntfy(cfg["ntfy_url"], title, text, down, cfg.get("ntfy_token", ""), post))
        )
    if cfg.get("webhook_url"):
        sinks.append(("webhook", lambda: send_webhook(cfg["webhook_url"], title, text, down, post)))
    for name, fn in sinks:
        try:
            if fn():
                done.append(name)
        except Exception as e:  # noqa: BLE001 - report the type only, never the URL/headers
            print(f"jarvis_watch: sink {name} failed: {type(e).__name__}", file=sys.stderr)
    return done


def run_once(
    cfg: dict,
    state_path: Path,
    probe: Callable[[], bool] | None = None,
    now: Callable[[], float] = time.time,
    post: Poster = _default_post,
    run: Runner = _default_run,
    platform: str = sys.platform,
) -> str | None:
    """One poll: check, step the state, alert on an edge. Returns the event (``down``/``up``) or None."""
    probe = probe or (lambda: check(cfg["server"], cfg.get("timeout", 8.0), cfg.get("require_ready", False)))
    state = load_state(state_path)
    t = now()
    new, event = step(state, probe(), int(cfg.get("failures", 3)), t)
    if event:
        notify_all(event, cfg["server"], new if event == "down" else state, t, cfg, post, run, platform)
    save_state(state_path, new)
    return event


def build_config(args: argparse.Namespace, env: dict[str, str] | None = None) -> dict:
    env = os.environ if env is None else env
    cfg: dict = {}
    if args.config:
        cfg.update(json.loads(Path(args.config).read_text(encoding="utf-8")))
    for key, flag in (
        ("server", args.server),
        ("ntfy_url", args.ntfy_url),
        ("webhook_url", args.webhook_url),
        ("failures", args.failures),
        ("timeout", args.timeout),
    ):
        if flag is not None:
            cfg[key] = flag
    cfg.setdefault("server", env.get("JARVIS_WATCH_SERVER", ""))
    cfg.setdefault("ntfy_url", env.get("JARVIS_WATCH_NTFY_URL", ""))
    cfg.setdefault("ntfy_token", env.get("JARVIS_WATCH_NTFY_TOKEN", ""))
    cfg.setdefault("webhook_url", env.get("JARVIS_WATCH_WEBHOOK_URL", ""))
    if args.no_macos:
        cfg["macos"] = False
    if args.require_ready:
        cfg["require_ready"] = True
    return cfg


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="External health watchdog for a Jarvis server.")
    ap.add_argument("--server", help="server base URL, e.g. https://<host>.<tailnet>.ts.net (no /healthz)")
    ap.add_argument(
        "--config", help="optional JSON file with the same keys (server, ntfy_url, webhook_url, ...)"
    )
    ap.add_argument("--failures", type=int, help="consecutive failures before alerting (default 3)")
    ap.add_argument("--timeout", type=float, help="seconds per check (default 8)")
    ap.add_argument("--require-ready", action="store_true", help="also fail while the agent is not ready")
    ap.add_argument(
        "--ntfy-url", help="ntfy topic URL (or env JARVIS_WATCH_NTFY_URL; token: JARVIS_WATCH_NTFY_TOKEN)"
    )
    ap.add_argument("--webhook-url", help="generic webhook URL (or env JARVIS_WATCH_WEBHOOK_URL)")
    ap.add_argument("--no-macos", action="store_true", help="no macOS notification")
    ap.add_argument(
        "--state", default=str(DEFAULT_STATE), help="state file (default ~/.cache/jarvis_watch.json)"
    )
    ap.add_argument(
        "--loop", type=float, metavar="SECONDS", help="keep polling every SECONDS instead of one check"
    )
    args = ap.parse_args(argv)
    cfg = build_config(args)
    if not cfg["server"]:
        ap.error("no server: pass --server, --config or JARVIS_WATCH_SERVER")
    state_path = Path(args.state)
    while True:
        event = run_once(cfg, state_path)
        if event:
            print(f"jarvis_watch: {event} ({host_of(cfg['server'])})")
        if not args.loop:
            return 0
        time.sleep(args.loop)


if __name__ == "__main__":
    sys.exit(main())
