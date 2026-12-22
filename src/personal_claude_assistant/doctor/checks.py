"""One async self-check per integration. No model calls; each returns a `Check`.

Checks take plain callables / small objects so tests can use fakes; `doctor.setup` wires the real ones.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import shutil
import time
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..core.models import newer_default, same_model
from ..diagnostics.redact import hide_personal

CAL_HINT = "run `uv run calendar-auth`"
ZEPP_HINT = "check ZEPP_EMAIL / ZEPP_PASSWORD in .env and the Zepp app login"
CLAUDE_HINT = "run `claude` in a terminal and /login"
PATH_HINT = "install it or add its folder to the service's PATH (LaunchAgent), then restart"
MODELS_HINT = "scripts/update_models.py lists and changes the old IDs; in a chat: /model"
MB = 1024 * 1024
GB = 1024 * MB


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    detail: str = ""
    fix_hint: str = ""
    seconds: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "ok": self.ok,
            "detail": self.detail,
            "fix_hint": self.fix_hint,
            "seconds": round(self.seconds, 2),
        }


CheckFn = Callable[[], Awaitable[Check]]


def _err(e: BaseException) -> str:
    text = str(e).strip().splitlines()[0][:160] if str(e).strip() else ""
    return f"{type(e).__name__}: {text}" if text else type(e).__name__


async def run_check(name: str, fn: CheckFn, timeout: float = 20) -> Check:
    """Runs one check with a timeout; exceptions become a failed Check. Sets name and timing. The
    detail is posted to chat and often quotes an error from outside (a server, a library): secrets,
    addresses, home folders and coordinates in it are masked."""
    start = time.monotonic()
    try:
        c = await asyncio.wait_for(fn(), timeout)
    except TimeoutError:
        c = Check(name, False, f"timed out after {timeout:.0f} s")
    except Exception as e:
        c = Check(name, False, _err(e))
    return replace(c, name=name, detail=hide_personal(c.detail), seconds=time.monotonic() - start)


async def run_all(checks: Mapping[str, CheckFn], timeout: float = 20) -> list[Check]:
    return list(await asyncio.gather(*(run_check(n, f, timeout) for n, f in checks.items())))


def _ago(seconds: float) -> str:
    if seconds < 3600:
        return f"{int(seconds // 60)} min ago"
    if seconds < 172800:
        return f"{seconds / 3600:.0f} h ago"
    return f"{seconds / 86400:.0f} d ago"


# --- Google Calendar --------------------------------------------------------------------------


async def check_calendar(available: Callable[[], bool], ping: Callable[[], Awaitable[Any]]) -> Check:
    """`ping`: a cheap API call (calendarList, maxResults=1) that refreshes the token if needed."""
    name = "Google Calendar"
    if not available():
        return Check(name, False, "not authorized (no token)", CAL_HINT)
    try:
        await ping()
    except Exception as e:
        msg = str(e)
        auth = type(e).__name__ == "CalendarAuthError" or re.search(r"\b(401|403)\b", msg)
        if auth:
            reason = "token expired or revoked" if "refresh" in msg or "expired" in msg else "not authorized"
            return Check(name, False, f"{reason} ({msg[:100]})", CAL_HINT)
        return Check(name, False, _err(e))
    return Check(name, True, "token valid, API reachable")


# --- Zepp ---------------------------------------------------------------------------------------


async def check_zepp(token_cached: bool, fetch_today: Callable[[], Awaitable[list[Any]]]) -> Check:
    name = "Zepp"
    try:
        days = await fetch_today()
    except Exception as e:
        return Check(name, False, _err(e), ZEPP_HINT)
    cache = "token cached" if token_cached else "fresh login"
    steps = next((getattr(d, "steps", None) for d in days), None)
    data = f"today {steps} steps" if steps is not None else "no data for today yet"
    return Check(name, True, f"{cache}, {data}")


async def check_zepp_unused() -> Check:
    """Only registered when health.provider is app and ZEPP_PASSWORD is still set."""
    return Check(
        "Zepp credentials",
        False,
        "ZEPP_PASSWORD is set but health.provider is app (Zepp is not used)",
        "remove ZEPP_EMAIL / ZEPP_PASSWORD from .env",
    )


# --- MCP servers of delegated agents -------------------------------------------------------------

INIT = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "assistant-doctor", "version": "1"},
    },
}
_VAR = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")


def expand(value: str, env: Mapping[str, str]) -> str:
    """`${VAR}` / `${VAR:-default}` like Claude Code does in .mcp.json."""
    return _VAR.sub(lambda m: env.get(m[1], m[2] if m[2] is not None else ""), value)


def _first_line(data: bytes) -> str:
    for line in data.decode(errors="replace").splitlines():
        if line.strip():
            return line.strip()[:200]
    return ""


async def check_mcp(
    label: str,
    cfg: Mapping[str, Any],
    cwd: Path | None,
    env: Mapping[str, str] | None = None,
    timeout: float = 18,
) -> Check:
    """Spawns a stdio MCP server with the service's environment, sends `initialize`, expects a result."""
    kind = str(cfg.get("type") or "stdio")
    if kind != "stdio":
        return Check(label, True, f"{kind} server, not probed")
    base = dict(os.environ if env is None else env)
    full_env = {**base, **{str(k): expand(str(v), base) for k, v in (cfg.get("env") or {}).items()}}
    cmd = expand(str(cfg.get("command") or ""), full_env)
    args = [expand(str(a), full_env) for a in cfg.get("args") or []]
    if not cmd:
        return Check(label, False, "no command in server definition")
    exe = cmd if os.path.isabs(cmd) else shutil.which(cmd, path=full_env.get("PATH", ""))
    if exe is None or not os.path.exists(exe):
        return Check(label, False, f"`{cmd}` not found on the service's PATH", PATH_HINT)
    proc = await asyncio.create_subprocess_exec(
        exe,
        *args,
        cwd=str(cwd) if cwd and Path(cwd).is_dir() else None,
        env=full_env,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    assert proc.stdin and proc.stdout and proc.stderr
    stderr_task = asyncio.create_task(proc.stderr.read(64 * 1024))
    try:
        proc.stdin.write(json.dumps(INIT).encode() + b"\n")
        await proc.stdin.drain()
        result = await asyncio.wait_for(_await_init(proc.stdout), timeout)
    except TimeoutError:
        result = ("timeout", None)
    except (BrokenPipeError, ConnectionResetError):
        result = ("eof", None)
    finally:
        await _stop(proc)
    err = ""
    with contextlib.suppress(Exception):
        err = _first_line(await asyncio.wait_for(stderr_task, 2))
    if not stderr_task.done():
        stderr_task.cancel()
    status, msg = result
    if status == "ok":
        info = (msg or {}).get("serverInfo") or {}
        ident = " ".join(str(x) for x in (info.get("name"), info.get("version")) if x)
        return Check(label, True, f"initialize ok{f' ({ident})' if ident else ''}")
    if status == "error":
        return Check(label, False, f"initialize error: {str(msg)[:120]}", err)
    what = f"no initialize reply within {timeout:.0f} s" if status == "timeout" else "exited before replying"
    if status == "eof" and proc.returncode is not None:
        what += f" (exit {proc.returncode})"
    return Check(label, False, what, err or "run the server command by hand to see why")


async def _await_init(stdout: asyncio.StreamReader) -> tuple[str, Any]:
    while True:
        line = await stdout.readline()
        if not line:
            return ("eof", None)
        try:
            msg = json.loads(line)
        except ValueError:
            continue  # servers sometimes log to stdout
        if isinstance(msg, dict) and msg.get("id") == 1:
            if "result" in msg:
                return ("ok", msg["result"])
            return ("error", (msg.get("error") or {}).get("message", msg.get("error")))


async def _stop(proc: asyncio.subprocess.Process) -> None:
    if proc.returncode is not None:
        return
    with contextlib.suppress(ProcessLookupError):
        proc.terminate()
    try:
        await asyncio.wait_for(proc.wait(), 3)
    except TimeoutError:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        await proc.wait()


# --- Claude CLI / plan ------------------------------------------------------------------------


def find_claude_cli() -> str | None:
    """The CLI the Agent SDK uses: its bundled binary, else `claude` on PATH."""
    try:
        import claude_agent_sdk

        for name in ("claude", "claude.exe"):  # .exe: the Windows wheel
            bundled = Path(claude_agent_sdk.__file__).parent / "_bundled" / name
            if bundled.is_file():
                return str(bundled)
    except ImportError:
        pass
    return shutil.which("claude")


async def cli_version(path: str) -> str:
    proc = await asyncio.create_subprocess_exec(
        path, "--version", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), 15)
    except TimeoutError:
        await _stop(proc)
        raise
    if proc.returncode != 0:
        raise RuntimeError(_first_line(err) or f"exit {proc.returncode}")
    return _first_line(out)


async def check_claude(
    last_event: Callable[[], datetime | None],
    cli: Callable[[], str | None] = find_claude_cli,
    version: Callable[[str], Awaitable[str]] = cli_version,
    stale_days: float = 7,
    now: datetime | None = None,
) -> Check:
    """CLI present and runnable (`--version`, no model call) + age of the last usage/rate-limit event."""
    name = "Claude"
    path = cli()
    if path is None:
        return Check(name, False, "Claude CLI not found", "reinstall claude-agent-sdk (`uv sync`)")
    try:
        ver = await version(path)
    except Exception as e:
        return Check(name, False, f"CLI not runnable: {_err(e)}", "reinstall claude-agent-sdk (`uv sync`)")
    last = last_event()
    if last is None:
        return Check(name, True, f"CLI {ver}; no usage recorded yet")
    age = ((now or datetime.now(UTC)) - last).total_seconds()
    detail = f"CLI {ver}; last usage {_ago(age)}"
    if age > stale_days * 86400:
        return Check(name, False, detail + " (stale)", CLAUDE_HINT)
    return Check(name, True, detail)


async def check_models(outdated: Callable[[], list[str]], runs: Callable[[], list[dict[str, Any]]]) -> Check:
    """Config names an older model generation than the defaults, or another model answered than configured."""
    name = "Models"
    problems = outdated()
    used: set[str] = set()
    for r in runs():
        job, configured, model = r["agent"] or r["source"], r["configured_model"], r["model"]
        used.add(str(model))
        if configured and not same_model(configured, model):
            problems.append(f"{job}: configured {configured}, answered by {model}")
        elif not configured and (new := newer_default(model)):
            problems.append(f"{job}: no model set, Claude Code picked {model} (now {new})")
    if problems:
        more = f" (+{len(problems) - 6} more)" if len(problems) > 6 else ""
        return Check(name, False, "; ".join(problems[:6]) + more, MODELS_HINT)
    return Check(name, True, f"answering: {', '.join(sorted(used))}" if used else "no runs recorded yet")


def latest_event(rate_limits: Any, usage_store: Any) -> datetime | None:
    """Newest timestamp from RateLimitStore.all() and UsageStore.recent(1) (UTC-aware)."""
    stamps: list[str] = []
    if rate_limits is not None:
        stamps += [r.updated_at for r in rate_limits.all()]
    if usage_store is not None:
        stamps += [r["ts"] for r in usage_store.recent(1)]
    best: datetime | None = None
    for s in stamps:
        try:
            dt = datetime.fromisoformat(s)
        except (TypeError, ValueError):
            continue
        dt = dt if dt.tzinfo else dt.replace(tzinfo=UTC)
        best = dt if best is None or dt > best else best
    return best


# --- credits ------------------------------------------------------------------------------------


async def check_credits(estimate: Callable[[], Awaitable[dict[str, Any]]], warn_below: float) -> Check:
    name = "Credits"
    est = await estimate()
    cur = est.get("currency", "")
    if est.get("calibration") is None and not est.get("topups"):
        return Check(name, True, "not tracked (no /credits set or top-up)")
    left = float(est.get("remaining_estimate") or 0.0)
    detail = f"≈ {left:.2f} {cur} left"
    if left < warn_below:
        return Check(
            name,
            False,
            f"{detail} (below {warn_below:.2f})",
            "top up on claude.ai, then /credits add <amount>",
        )
    return Check(name, True, detail)


# --- quotes / weather -------------------------------------------------------------------------


async def check_quotes(fetch: Callable[[str], Awaitable[Any]], symbol: str) -> Check:
    name = "Quotes (Yahoo)"
    try:
        q = await fetch(symbol)
    except Exception as e:
        return Check(
            name, False, f"{symbol}: {_err(e)}", "Yahoo Finance may be down or blocking; retry later"
        )
    price = getattr(q, "price", None)
    return Check(name, True, f"{symbol} {price}" if price is not None else f"{symbol} ok")


async def check_weather(fetch: Callable[[], Awaitable[dict[str, Any] | None]]) -> Check:
    name = "Weather"
    data = await fetch()
    if not data:
        return Check(
            name, False, "no forecast (see log)", "check routines.weather city/lat/lon; Open-Meteo reachable?"
        )
    return Check(name, True, f"{data.get('city') or 'forecast'} {data.get('min')}–{data.get('max')}°")


# --- Discord ----------------------------------------------------------------------------------


async def check_discord(channel: Any, chat_ids: Iterable[str], text_channels: Iterable[str]) -> Check:
    """Bot connected, configured chat ids resolvable, named text channels exist next to the main chat."""
    name = "Discord"
    client = getattr(channel, "client", None)
    if client is None or not client.is_ready():
        return Check(name, False, "bot not connected", "check DISCORD_TOKEN and the network")
    ids = list(chat_ids)
    bad: list[str] = []
    for cid in ids:
        try:
            ch = client.get_channel(int(cid)) or await client.fetch_channel(int(cid))
        except Exception:
            ch = None
        if ch is None:
            bad.append(f"channel {cid} not accessible")
    if ids and not bad:
        for tname in text_channels:
            if await channel.find_text_channel(ids[0], tname) is None:
                bad.append(f"#{tname} missing")
    if bad:
        return Check(
            name, False, "; ".join(bad), "check config.yaml channel ids/names and the bot's permissions"
        )
    return Check(name, True, f"connected, {len(ids)} channel(s) ok")


# --- disk ---------------------------------------------------------------------------------------


def _size(p: Path) -> int:
    try:
        return p.stat().st_size
    except OSError:
        return 0


async def check_disk(
    db: Path,
    logs: Iterable[Path],
    free_min_gb: float = 2,
    db_max_mb: float = 1024,
    log_max_mb: float = 200,
) -> Check:
    name = "Disk"
    db_size = sum(_size(db.with_name(db.name + s)) for s in ("", "-wal", "-shm"))
    free = shutil.disk_usage(db.parent if db.parent.exists() else Path.home()).free
    log_sizes = {p: _size(p) for p in logs}
    detail = (
        f"db {db_size / MB:.1f} MB · free {free / GB:.1f} GB · logs {sum(log_sizes.values()) / MB:.1f} MB"
    )
    problems: list[str] = []
    if free < free_min_gb * GB:
        problems.append(f"only {free / GB:.1f} GB free")
    if db_size > db_max_mb * MB:
        problems.append(f"state.db {db_size / MB:.0f} MB")
    problems += [f"{p.name} {s / MB:.0f} MB" for p, s in log_sizes.items() if s > log_max_mb * MB]
    if problems:
        return Check(
            name, False, "; ".join(problems) + f" ({detail})", "free disk space / truncate the log files"
        )
    return Check(name, True, detail)
