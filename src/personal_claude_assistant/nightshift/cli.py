"""The headless Claude Code run: argument/permission builder, usage-limit parsing, subprocess runner."""

from __future__ import annotations

import asyncio
import json
import os
import re
import signal
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

ALLOWED_TOOLS = [
    "Read",
    "Edit",
    "Write",
    "Glob",
    "Grep",
    "Bash(uv run pytest:*)",
    "Bash(uv run ruff:*)",
    "Bash(git add:*)",
    "Bash(git commit:*)",
    "Bash(git diff:*)",
    "Bash(git status:*)",
    "Bash(git log:*)",
]
DENIED_TOOLS = [
    "Bash(git push:*)",
    "Bash(git remote:*)",
    "Bash(git checkout:*)",
    "Bash(git switch:*)",
    "Bash(git reset:*)",
    "Bash(git worktree:*)",
    "Bash(git config:*)",
    "Bash(rm:*)",
    "Bash(sudo:*)",
    "Bash(curl:*)",
    "Bash(wget:*)",
    "Bash(ssh:*)",
    "Bash(scp:*)",
    "Bash(nc:*)",
    "Bash(uv add:*)",
    "Bash(uv pip:*)",
    "Bash(pip:*)",
    "WebFetch",
    "WebSearch",
]


def cli_args(model: str, max_turns: int) -> list[str]:
    """Arguments after the binary. The prompt goes in on stdin; cwd is the worktree, so edits stay inside
    it (acceptEdits never auto-allows paths outside the working directory; headless mode denies the rest)."""
    return [
        "-p",
        "--model",
        model,
        "--output-format",
        "json",
        "--max-turns",
        str(max_turns),
        "--permission-mode",
        "acceptEdits",
        "--allowedTools",
        *ALLOWED_TOOLS,
        "--disallowedTools",
        *DENIED_TOOLS,
    ]


@dataclass
class CliResult:
    code: int
    stdout: str = ""
    stderr: str = ""
    interrupted: bool = False
    """Stopped by us (SIGINT after the stop request)."""


class CliRunner(Protocol):
    async def run(
        self, args: list[str], cwd: Path, prompt: str, stop: asyncio.Event, grace: float, timeout: float
    ) -> CliResult: ...


class SubprocessRunner:
    """Runs the bundled Claude CLI. On `stop` (or timeout) it sends SIGINT and gives the CLI `grace` seconds
    to write its summary before terminating it. Uses the subscription login: no API key is passed on."""

    def __init__(self, cli: str | None = None) -> None:
        self.cli = cli

    def _binary(self) -> str:
        from ..doctor.checks import find_claude_cli

        cli = self.cli or find_claude_cli()
        if cli is None:
            raise FileNotFoundError("Claude Code CLI not found (run `uv sync`)")
        return cli

    async def run(
        self, args: list[str], cwd: Path, prompt: str, stop: asyncio.Event, grace: float, timeout: float
    ) -> CliResult:
        env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "VIRTUAL_ENV")}
        proc = await asyncio.create_subprocess_exec(
            self._binary(),
            *args,
            cwd=cwd,
            env=env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        comm = asyncio.ensure_future(proc.communicate(prompt.encode()))
        waiter = asyncio.ensure_future(stop.wait())
        interrupted = False
        try:
            await asyncio.wait({comm, waiter}, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
            if not comm.done():
                interrupted = True
                try:
                    if sys.platform == "win32":
                        proc.terminate()
                    else:
                        proc.send_signal(signal.SIGINT)
                except ProcessLookupError:
                    pass
                done, _ = await asyncio.wait({comm}, timeout=grace)
                if not done:
                    proc.kill()
            out, err = await comm
        finally:
            waiter.cancel()
        return CliResult(
            proc.returncode or 0, out.decode(errors="replace"), err.decode(errors="replace"), interrupted
        )


# -- usage limit ---------------------------------------------------------------------------------
_LIMIT = re.compile(
    r"usage limit|rate[ -]limit|limit reached|hit your limit|5[- ]hour limit|limit will reset|"
    r"out of (?:extra )?usage|too many requests|\b429\b|overloaded_error",
    re.I,
)
_CLOCK = re.compile(r"reset[s]?(?:\s+at)?\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?(?![\w:])", re.I)
_IN = re.compile(r"reset[s]?\s+in\s+(?:(\d+)\s*h\w*)?\s*(?:(\d+)\s*m\w*)?", re.I)
_EPOCH = re.compile(r"limit reached\|(\d{9,11})", re.I)


@dataclass
class LimitHit:
    reset: datetime | None
    """When the limit resets, None when unknown (use the fallback interval)."""
    message: str = ""


def _texts(stdout: str) -> tuple[str, bool]:
    """(text to scan, is_error) from the CLI output (JSON result object or plain text)."""
    try:
        data: Any = json.loads(stdout)
    except ValueError:
        return stdout, False
    if isinstance(data, list):  # stream-json style: the last result object
        data = next((d for d in reversed(data) if isinstance(d, dict) and d.get("type") == "result"), {})
    if not isinstance(data, dict):
        return stdout, False
    return json.dumps(data), bool(data.get("is_error") or str(data.get("subtype", "")).startswith("error"))


def _json_reset(stdout: str, tz: Any) -> datetime | None:
    try:
        data = json.loads(stdout)
    except ValueError:
        return None
    stack: list[Any] = [data]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            for k, v in cur.items():
                if "reset" in k.lower():
                    parsed = _as_time(v, tz)
                    if parsed:
                        return parsed
                stack.append(v)
        elif isinstance(cur, list):
            stack.extend(cur)
    return None


def _as_time(v: Any, tz: Any) -> datetime | None:
    try:
        if isinstance(v, int | float) and v > 1e9:
            return datetime.fromtimestamp(v / 1000 if v > 1e12 else v, tz)
        if isinstance(v, str):
            if v.isdigit() and len(v) >= 9:
                return _as_time(int(v), tz)
            dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
            return dt if dt.tzinfo else dt.replace(tzinfo=tz)
    except (ValueError, OverflowError, OSError):
        return None
    return None


def parse_limit(result: CliResult, now: datetime) -> LimitHit | None:
    """A usage/rate-limit exit of the CLI, with its reset time when it names one ("resets at 3am",
    "resets in 2 hours", `limit reached|<epoch>`, JSON fields containing "reset"); else None."""
    text, is_error = _texts(result.stdout)
    if result.code == 0 and not is_error:
        return None
    blob = f"{text}\n{result.stderr}"
    if not _LIMIT.search(blob):
        return None
    reset = _json_reset(result.stdout, now.tzinfo)
    if reset is None and (m := _EPOCH.search(blob)):
        reset = _as_time(int(m[1]), now.tzinfo)
    if reset is None and (m := _CLOCK.search(blob)):
        hour, minute, ampm = int(m[1]), int(m[2] or 0), (m[3] or "").lower()
        if ampm == "pm" and hour < 12:
            hour += 12
        elif ampm == "am" and hour == 12:
            hour = 0
        if hour < 24 and minute < 60:
            reset = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if reset <= now:
                reset += timedelta(days=1)
    if reset is None and (m := _IN.search(blob)) and (m[1] or m[2]):
        reset = now + timedelta(hours=int(m[1] or 0), minutes=int(m[2] or 0))
    if reset is not None and reset <= now:
        reset = None
    return LimitHit(reset, " ".join(blob.split())[:200])


def is_max_turns(result: CliResult) -> bool:
    """The CLI stopped because it used up `--max-turns` (`subtype: error_max_turns`): a normal session end."""
    try:
        data: Any = json.loads(result.stdout)
    except ValueError:
        return "error_max_turns" in result.stdout
    if isinstance(data, list):
        data = next((d for d in reversed(data) if isinstance(d, dict) and d.get("type") == "result"), {})
    return isinstance(data, dict) and data.get("subtype") == "error_max_turns"


def result_text(result: CliResult) -> str:
    """The model's final text (JSON `result`), else the raw output."""
    try:
        data = json.loads(result.stdout)
        if isinstance(data, dict) and isinstance(data.get("result"), str):
            return data["result"]
    except ValueError:
        pass
    return result.stdout
