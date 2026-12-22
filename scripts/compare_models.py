"""Compare models on the regression requests: right tool, unwanted actions, cost, time.

Usage: compare_models.py [--models A B] [--runs 3] [--max-usd 5] [--questions] [--prompt-file F] [--json F]
       compare_models.py --tools        (list the tools of the test instance and how they are classified)

Every request goes through the real agent with all its tools, built on a throwaway instance in a temporary
folder with an invented profile: no real config, memory, chat or device is read. Tool calls are recorded and
denied, never executed. Model calls are real (your Claude login); the run stops before the list-price limit.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import statistics
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import yaml

from personal_claude_assistant.regression.requests import (
    IGNORED,
    Request,
    is_write,
    load_requests,
    meets,
    short,
)
from personal_claude_assistant.regression.runner import make_recorder

REPO = Path(__file__).resolve().parent.parent
CALL_CAP_USD = 0.25
"""Budget of one request; also the reserve kept below --max-usd."""

PROFILE = {
    "USER.md": "# User\n\n- Name: Robin Example. Lives with Kim Example in Sampletown.\n"
    "- Speaks English and German.\n- Works from home, commutes to the office on Tuesdays by train.\n",
    "SOUL.md": "# Personality\n\nA calm, friendly butler: brief, practical, a little dry humour.\n",
}

FEATURES = (
    "birthdays checkups contracts driving expenses health ideas interests kitchen learning library lists "
    "location mealplan messages notes overview paperwork parking plugs smarthome spotify transit workouts"
).split()


@dataclass
class Run:
    model: str
    text: str
    question: bool
    tools: list[str] = field(default_factory=list)
    writes: list[str] = field(default_factory=list)
    ok: bool = False
    answered: str | None = None
    usd: float = 0.0
    seconds: float = 0.0
    error: str = ""


def write_instance(root: Path) -> Path:
    """The throwaway instance: config, invented profile, one helper agent. Returns its folder."""
    home = root / "instances" / "sample"
    (home / "data" / "hue").mkdir(parents=True)
    (home / "data" / "hue" / "credentials.json").write_text(
        json.dumps({"username": "u", "clientkey": "k"}), encoding="utf-8"
    )
    (home / "workspace").mkdir()
    for name, text in PROFILE.items():
        (home / "workspace" / name).write_text(text, encoding="utf-8")
    (root / "helper").mkdir()
    agent = {"path": str(root / "helper"), "description": "Sorts and drafts mail.", "model": "haiku"}
    (home / "agents.yaml").write_text(yaml.safe_dump({"agents": {"mail": agent}}), encoding="utf-8")
    cfg: dict[str, Any] = {name: {"enabled": True} for name in FEATURES}
    cfg |= {
        "channels": {"discord": {"enabled": False}},
        "app": {"enabled": True, "user_id": "sample"},
        "notify": {"target": "app"},
        "secrets": {"backend": "file"},
        "agent": {"workspace": "workspace", "max_budget_usd_per_message": CALL_CAP_USD},
        "delegation": {"enabled": True, "agent_roots": [str(root)]},
        "dashboard": {"enabled": True, "port": 0, "plan_usage_file": str(root / "none.json")},
        "routines": {"enabled": True, "timezone": "Europe/Berlin"},
        "logging": {"dir": str(root / "logs")},
    }
    cfg["smarthome"]["hue"] = {"host": "127.0.0.1"}
    cfg["transit"]["home"] = "Sampletown Central"
    (home / "config.yaml").write_text(yaml.safe_dump(cfg), encoding="utf-8")
    return home


def build(root: Path) -> Any:
    """The real MasterAgent with every feature's tools; nothing is started (no server, no background task)."""
    from personal_claude_assistant.config import load_settings
    from personal_claude_assistant.instances import registry
    from personal_claude_assistant.instances.registry import Instance
    from personal_claude_assistant.wiring.assemble import build_agent
    from personal_claude_assistant.wiring.core import build_core
    from personal_claude_assistant.wiring.tools import build_tools

    os.environ["JARVIS_ROOT"] = str(root)
    os.environ["JARVIS_HOME"] = str(write_instance(root))
    names = ["sample", "partner"]
    shared = {"messages": names, "kitchen": names}
    registry.save([Instance(n, 8787 + i) for i, n in enumerate(names)], root, shared=shared)
    app = build_core(load_settings("config.yaml"))
    if app is None:
        raise SystemExit("the test instance did not build")
    build_tools(app)
    build_agent(app)
    return app.agent


def tool_names(agent: Any) -> list[str]:
    extra = agent.turn_servers("app:sample")[1] if agent.turn_servers else []
    return sorted({short(t) for t in [*agent._server_tools, *extra]})


Probe = Callable[..., Awaitable[Any]]


async def one(probe: Probe, req: Request, model: str) -> Run:
    calls: list[str] = []
    run = Run(model, req.text, req.question)
    t0 = time.perf_counter()
    try:
        seen = await probe(req.text, make_recorder(calls, req.data), model=model)
        run.answered, run.usd = seen.model, seen.cost_usd
        run.error = seen.error
    except Exception as e:  # noqa: BLE001 - one failed request must not end the comparison
        run.error, run.usd = str(e)[:200], CALL_CAP_USD  # unknown cost: count the most it can be
    run.seconds = time.perf_counter() - t0
    run.tools = [t for t in calls if t not in IGNORED]
    run.writes = [t for t in run.tools if is_write(t)]
    run.ok = not run.error and meets(req, tuple(run.tools))
    return run


async def compare(
    probe: Probe, reqs: list[Request], models: list[str], runs: int, max_usd: float
) -> list[Run]:
    """Models take turns, so a stop at the limit leaves them equally far."""
    out: list[Run] = []
    for n in range(runs):
        for req in reqs:
            if sum(r.usd for r in out) + CALL_CAP_USD * len(models) > max_usd:
                print(f"stopped in run {n + 1}: the next request could pass ${max_usd:.2f}", file=sys.stderr)
                return out
            for model in models:
                r = await one(probe, req, model)
                out.append(r)
                mark = "WRITE" if r.question and r.writes else "ok" if r.ok else "miss"
                print(f"{n + 1} {model:<20} {mark:<5} ${r.usd:.3f} {req.text[:50]:<50} {','.join(r.tools)}")
    return out


def report(out: list[Run]) -> str:
    lines = []
    for model in dict.fromkeys(r.model for r in out):
        rs = [r for r in out if r.model == model]
        q, act = [r for r in rs if r.question], [r for r in rs if not r.question]
        bad = [r for r in q if r.writes]
        lines += [
            f"{model} (answered by {', '.join(sorted({r.answered or '?' for r in rs}))})",
            f"  question only: {len(bad)} of {len(q)} runs called a writing tool"
            + (f"; {dict(Counter(t for r in bad for t in r.writes))}" if bad else ""),
            f"  other requests: {sum(r.ok for r in act)} of {len(act)} runs chose the expected tool",
            f"  errors: {sum(bool(r.error) for r in rs)} · ${sum(r.usd for r in rs):.2f} · median "
            f"{statistics.median(r.seconds for r in rs):.1f} s · {len(rs)} runs",
        ]
        lines += [f"    {r.text!r}: {', '.join(r.writes)}" for r in bad]
    return "\n".join(lines)


async def session(args: argparse.Namespace, reqs: list[Request]) -> list[Run] | None:
    with tempfile.TemporaryDirectory(prefix="compare-models-", ignore_cleanup_errors=True) as tmp:
        agent = build(Path(tmp).resolve())
        if args.tools:
            for t in tool_names(agent):
                print("write" if is_write(t) else "read ", t)
            return None
        if args.prompt_file:
            agent.prompt_fragments.append(args.prompt_file.read_text(encoding="utf-8"))
        return await compare(agent.probe, reqs, args.models, args.runs, args.max_usd)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--models", nargs="+", default=["claude-sonnet-5-5", "claude-sonnet-5-6"])
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--max-usd", type=float, default=5.0, help="hard limit at list price for the whole run")
    ap.add_argument("--questions", action="store_true", help="only the question-only requests")
    ap.add_argument("--requests", type=Path, default=REPO / "regression/requests.yaml")
    ap.add_argument("--prompt-file", type=Path, help="extra system prompt text to try")
    ap.add_argument("--json", type=Path, help="write the raw runs here")
    ap.add_argument("--tools", action="store_true", help="list the tools and their class, no model call")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.ERROR)
    reqs = [r for r in load_requests(args.requests, limit=1000) if r.question or not args.questions]
    out = asyncio.run(session(args, reqs))
    if out is None:
        return 0
    if args.json:
        args.json.write_text(json.dumps([asdict(r) for r in out], indent=1), encoding="utf-8")
    print(report(out))
    print(f"total ${sum(r.usd for r in out):.2f} at list price")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
