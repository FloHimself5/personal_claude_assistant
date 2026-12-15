"""Entry point: `uv run assistant [--instance NAME|DIR] [--config config.yaml] [-v]`.
Wiring lives in `wiring/`."""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
import warnings

warnings.filterwarnings("ignore", message="SOCKS support in urllib3")  # noisy, harmless

# ruff: noqa: E402

from .config import load_settings
from .core.instance import acquire_single_instance
from .wiring.assemble import build_agent
from .wiring.core import build_core
from .wiring.ops import _alert_sender, _make_notify, slash_suggestions
from .wiring.run import run_app
from .wiring.tools import build_tools

__all__ = ["_alert_sender", "_make_notify", "amain", "run", "slash_suggestions"]  # re-exports for callers

log = logging.getLogger("assistant")


def select_instance(spec: str | None) -> None:
    """``--instance`` or ``JARVIS_HOME``: change into that instance folder (config, .env, data from there)."""
    from .instances.home import activate, active_home, resolve_instance

    home = resolve_instance(spec) if spec else active_home()
    if home is None:
        return
    try:
        activate(home)
    except FileNotFoundError as e:
        sys.exit(str(e))


async def amain(config_path: str, verbose: bool = False) -> int:
    settings = load_settings(config_path)
    from .diagnostics.logsetup import setup_logging

    setup_logging(settings.logging, verbose)
    lock = acquire_single_instance(settings.data_dir / "bot.lock")  # held until the process exits
    if lock is None:
        log.error("Another assistant is already running (lock: %s).", settings.data_dir / "bot.lock")
        return 1
    app = build_core(settings)  # channels, notify, stores
    if app is None:
        return 1
    build_tools(app)  # delegation + per-turn MCP servers
    build_agent(app)  # features, MasterAgent, routines, Router + commands
    from .util.sdnotify import watchdog_loop

    beat = asyncio.create_task(
        watchdog_loop()
    )  # pings only while the loop is not starved; systemd READY + watchdog pings (no-op elsewhere)
    try:
        return await run_app(app)  # background services, wait, shutdown
    finally:
        beat.cancel()


def run() -> None:
    if sys.argv[1:2] == ["kiosk"]:  # `assistant kiosk create|list|revoke`: no server start
        from .app_api.kiosk_cli import main as kiosk_main

        kiosk_main(sys.argv[2:])
        return
    from .util.console import tolerant_stdout

    tolerant_stdout()  # log lines on stdout carry message text (any character)
    parser = argparse.ArgumentParser(description="Personal Claude assistant")
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument(
        "--instance",
        metavar="NAME|DIR",
        help="run this instance (a name under $JARVIS_ROOT/instances, default ~/Jarvis, or a folder); "
        "default: $JARVIS_HOME, else the working directory",
    )
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args()
    select_instance(args.instance)

    from . import bootguard

    bootguard.run()  # no-op when the launchd entry already ran it before importing the app

    # bootstrap until amain() applies config `logging` (daily file + errors.log, redacted, quiet stdout)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.WARNING,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )
    from .dashboard.health import install_log_buffer

    install_log_buffer()
    sys.exit(asyncio.run(amain(args.config, args.verbose)))


if __name__ == "__main__":
    run()
