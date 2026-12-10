"""Entry point: `uv run assistant [--config config.yaml] [-v]`. Wiring lives in `wiring/`."""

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
    return await run_app(app)  # background services, wait, shutdown


def run() -> None:
    from . import bootguard

    bootguard.run()  # no-op when the launchd entry already ran it before importing the app
    parser = argparse.ArgumentParser(description="Personal Claude assistant")
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args()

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
