"""Dry-run probe (records tool calls, denies them), run loop and diff against the previous run."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from .requests import IGNORED, Outcome, Request, is_write, meets, short

DRY_RUN_REASON = "Dry run: nothing was executed. Assume the call succeeded and answer briefly."
Probe = Callable[[str, Callable[..., Awaitable[dict[str, Any]]]], Awaitable[None]]
"""(prompt, pre_tool_use_hook): runs one throwaway turn with that hook installed."""


def make_recorder(calls: list[str], data: str = "") -> Callable[..., Awaitable[dict[str, Any]]]:
    """PreToolUse hook: records every call; tool search stays usable, everything else is denied. `data`: the
    invented result a reading tool reports, so the model has something to answer (or to act on)."""
    found = f"Dry run, the tool itself did not run. Its result: {data}" if data else DRY_RUN_REASON

    async def hook(input_data: dict[str, Any], tool_use_id: str | None, context: Any) -> dict[str, Any]:
        name = short(str(input_data.get("tool_name", "")))
        calls.append(name)
        if name in IGNORED:
            return {}
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": DRY_RUN_REASON if is_write(name) else found,
            }
        }

    return hook


async def run_requests(requests: list[Request], probe: Probe) -> list[Outcome]:
    out: list[Outcome] = []
    for req in requests:
        calls: list[str] = []
        try:
            await probe(req.text, make_recorder(calls, req.data))
            o = Outcome(req.text, calls)
            o.ok = meets(req, o.key)
        except Exception as e:  # one failing request must not stop the sweep
            o = Outcome(req.text, calls, ok=False, error=str(e)[:200])
        out.append(o)
    return out


def load_previous(path: Path) -> dict[str, list[str]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return {str(k): [str(t) for t in v] for k, v in data.items()}
    except (OSError, ValueError, AttributeError, TypeError):
        return {}


def save(path: Path, outcomes: list[Outcome]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({o.text: list(o.key) for o in outcomes if not o.error}, indent=1), encoding="utf-8"
    )


def _fmt(tools: tuple[str, ...] | list[str]) -> str:
    return ", ".join(tools) or "no tool"


def diff(outcomes: list[Outcome], previous: dict[str, list[str]]) -> tuple[list[str], list[str]]:
    """(changed lines vs the previous run, failed lines vs the expectation)."""
    changed, failed = [], []
    for o in outcomes:
        if o.error:
            failed.append(f"'{o.text}': error ({o.error})")
            continue
        if not o.ok:
            failed.append(f"'{o.text}': got {_fmt(o.key)}")
        prev = previous.get(o.text)
        if prev is not None and tuple(prev) != o.key:
            changed.append(f"'{o.text}' now uses {_fmt(o.key)} instead of {_fmt(prev)}")
    return changed, failed


def report_text(total: int, changed: list[str], failed: list[str]) -> str | None:
    """None when nothing changed and nothing failed (no post)."""
    if not changed and not failed:
        return None
    lines = []
    if changed:
        lines.append(f"{len(changed)} of {total} changed: " + "; ".join(changed))
    if failed:
        lines.append(f"{len(failed)} of {total} off the expectation: " + "; ".join(failed))
    return "Tool-choice regression. " + " ".join(lines)
