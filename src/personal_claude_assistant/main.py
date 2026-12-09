"""Entry point: `uv run assistant [--config config.yaml] [-v]`."""

from __future__ import annotations

import argparse
import asyncio
import logging
import signal
import sys

from .config import load_settings
from .core.agent import MasterAgent
from .core.interfaces import AppContext, Channel
from .core.router import Router
from .core.sessions import SessionStore
from .todos.store import TodoStore

log = logging.getLogger("assistant")


async def amain(config_path: str) -> int:
    settings = load_settings(config_path)
    ctx = AppContext(settings=settings)
    allowed: dict[str, set[str]] = {}

    dc = settings.channels.discord
    if dc.enabled:
        if not settings.discord_token:
            log.error("DISCORD_TOKEN is missing (put it in .env).")
            return 1
        from .channels.discord_ch import DiscordChannel

        ctx.channels["discord"] = DiscordChannel(settings.discord_token, dc)
        allowed["discord"] = {str(u) for u in dc.allowed_users}

    if not ctx.channels:
        log.error("No channel enabled in config.yaml.")
        return 1

    store = SessionStore(settings.data_dir / "state.db")
    todo_store = TodoStore(settings.data_dir / "state.db")
    bridge = manager = None
    fragments: list[str] = []
    turn_servers = None
    d = settings.delegation
    if d.enabled:
        from .delegation.bridge import ChatBridge
        from .delegation.manager import DelegationLimits, JobManager
        from .delegation.registry import load_registry
        from .delegation.store import JobStore
        from .tools.tasks import agents_prompt, create_task_tools

        registry = load_registry(d.registry)
        bridge = ChatBridge(ctx.channels)
        manager = JobManager(
            registry,
            JobStore(settings.data_dir / "state.db"),
            DelegationLimits(
                d.max_concurrent, d.default_max_turns, d.default_max_budget_usd, d.daily_budget_usd
            ),
            bridge,
        )
        bridge.manager = manager
        # Re-attach recent job threads so follow-ups in them still reach their job after a restart.
        for job in manager.store.list(limit=50):
            if job.thread_chat_id:
                bridge.register(job)
        if registry:
            fragments.append(agents_prompt(registry))

            def turn_servers(key: str):
                channel, _, chat_id = key.partition(":")
                server, names = create_task_tools(manager, bridge, ctx.channels, registry, channel, chat_id)
                return {"tasks": server}, names

    agent = MasterAgent(settings.agent, store, fragments, turn_servers, todo_store)
    router = Router(agent, ctx.channels, allowed, bridge, todo_store)
    log.info("workspace: %s | model: %s", settings.agent.workspace, settings.agent.model or "default")

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)

    tasks = [asyncio.create_task(ch.start(router.handle), name=ch.name) for ch in ctx.channels.values()]
    stopper = asyncio.create_task(stop.wait())
    done, _ = await asyncio.wait([*tasks, stopper], return_when=asyncio.FIRST_COMPLETED)

    exit_code = 0
    for t in done:
        if t is not stopper and t.exception():
            log.error("channel %s crashed", t.get_name(), exc_info=t.exception())
            exit_code = 1

    log.info("shutting down")
    if manager is not None:
        for job in manager.store.list(active_only=True):
            try:
                await manager.cancel(job.id)
            except Exception:
                log.exception("could not cancel job %s", job.id)
    await asyncio.gather(*(_stop(ch) for ch in ctx.channels.values()))
    for t in tasks:
        t.cancel()
    store.close()
    todo_store.close()
    return exit_code


async def _stop(ch: Channel) -> None:
    try:
        await ch.stop()
    except Exception:
        log.exception("error stopping %s", ch.name)


def run() -> None:
    parser = argparse.ArgumentParser(description="Personal Claude assistant")
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )
    logging.getLogger("discord").setLevel(logging.WARNING)
    sys.exit(asyncio.run(amain(args.config)))


if __name__ == "__main__":
    run()
