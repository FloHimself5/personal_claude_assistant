"""Read Claude Code's local session logs (like ccusage). Tokens only, no cost."""

from __future__ import annotations

import asyncio
import json
import time
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, tzinfo
from pathlib import Path

BLOCK = timedelta(hours=5)
TOKEN_TYPES = ("input", "cache_creation", "cache_read", "output")


@dataclass(frozen=True)
class Entry:
    ts: datetime
    cwd: str
    source: str
    model: str
    input: int
    cache_creation: int
    cache_read: int
    output: int
    cache_creation_1h: int = 0  # part of cache_creation written with the 1h TTL (priced higher)

    @property
    def total(self) -> int:
        return self.input + self.cache_creation + self.cache_read + self.output


@dataclass
class Block:
    start: datetime
    end: datetime
    totals: dict[str, int] = field(default_factory=lambda: dict.fromkeys(TOKEN_TYPES, 0))
    entries: int = 0
    is_active: bool = False


def _parse_ts(value: str) -> datetime | None:
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return None


def _int(v: object) -> int:
    return v if isinstance(v, int) else 0


def scan(projects_dir: Path, since: datetime, classify: Callable[[str], str]) -> list[Entry]:
    if not projects_dir.is_dir():
        return []
    since_ts = since.timestamp()
    found: dict[tuple[str, str] | int, Entry] = {}
    anon = 0
    for path in projects_dir.rglob("*.jsonl"):
        try:
            if path.stat().st_mtime < since_ts:
                continue
            with path.open(encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if '"usage"' not in line:
                        continue
                    try:
                        obj = json.loads(line)
                        if obj.get("type") != "assistant":
                            continue
                        msg = obj["message"]
                        usage = msg["usage"]
                        ts = _parse_ts(obj["timestamp"])
                        if ts is None or not isinstance(usage, dict):
                            continue
                        if ts.tzinfo is None:
                            ts = ts.replace(tzinfo=since.tzinfo)
                        if ts < since:
                            continue
                        cwd = str(obj.get("cwd") or "")
                        entry = Entry(
                            ts=ts,
                            cwd=cwd,
                            source=classify(cwd),
                            model=str(msg.get("model") or "unknown"),
                            input=_int(usage.get("input_tokens")),
                            cache_creation=_int(usage.get("cache_creation_input_tokens")),
                            cache_read=_int(usage.get("cache_read_input_tokens")),
                            output=_int(usage.get("output_tokens")),
                        )
                        cc = usage.get("cache_creation")
                        if isinstance(cc, dict):
                            entry = replace(
                                entry, cache_creation_1h=_int(cc.get("ephemeral_1h_input_tokens"))
                            )
                        mid, rid = msg.get("id"), obj.get("requestId")
                        if mid and rid:
                            found[(mid, rid)] = entry
                        else:
                            anon += 1
                            found[anon] = entry
                    except (ValueError, KeyError, TypeError, AttributeError):
                        continue
        except OSError:
            continue
    return sorted(found.values(), key=lambda e: e.ts)


def make_classifier(bot_workspace: Path, agent_paths: dict[str, Path]) -> Callable[[str], str]:
    def norm(p: Path) -> Path:
        try:
            return p.expanduser().resolve()
        except OSError:
            return p

    bot = norm(bot_workspace)
    agents = {name: norm(p) for name, p in agent_paths.items()}

    def classify(cwd: str) -> str:
        if not cwd:
            return "Claude Code (you)"
        p = norm(Path(cwd))
        if p == bot or p.is_relative_to(bot):
            return "Jarvis"
        for name, ap in agents.items():
            if p == ap or p.is_relative_to(ap):
                return f"agent:{name}"
        return "Claude Code (you)"

    return classify


def _sum(entries: list[Entry]) -> dict[str, int]:
    out = dict.fromkeys(TOKEN_TYPES, 0)
    for e in entries:
        out["input"] += e.input
        out["cache_creation"] += e.cache_creation
        out["cache_read"] += e.cache_read
        out["output"] += e.output
    return out


def daily(entries: list[Entry], tz: tzinfo) -> dict[object, dict[str, dict[str, int]]]:
    groups: dict[tuple, list[Entry]] = defaultdict(list)
    for e in entries:
        groups[(e.ts.astimezone(tz).date(), e.source)].append(e)
    result: dict[object, dict[str, dict[str, int]]] = {}
    for (day, label), es in sorted(groups.items(), key=lambda kv: kv[0][0]):
        result.setdefault(day, {})[label] = _sum(es)
    return result


def by_model(entries: list[Entry]) -> dict[str, dict[str, int]]:
    groups: dict[str, list[Entry]] = defaultdict(list)
    for e in entries:
        groups[e.model].append(e)
    return {m: _sum(es) for m, es in sorted(groups.items())}


def five_hour_blocks(entries: list[Entry], now: datetime) -> list[Block]:
    blocks: list[Block] = []
    cur: Block | None = None
    for e in sorted(entries, key=lambda x: x.ts):
        if cur is None or e.ts >= cur.end:
            start = e.ts.replace(minute=0, second=0, microsecond=0)
            cur = Block(start=start, end=start + BLOCK)
            blocks.append(cur)
        for k in TOKEN_TYPES:
            cur.totals[k] += getattr(e, k)
        cur.entries += 1
    for b in blocks:
        b.is_active = b.start <= now < b.end
    return blocks


class CachedScanner:
    def __init__(self, projects_dir: Path, classify: Callable[[str], str], ttl_seconds: float = 60) -> None:
        self.projects_dir = projects_dir
        self.classify = classify
        self.ttl = ttl_seconds
        self._cache: dict[datetime, tuple[float, list[Entry]]] = {}

    async def get(self, since: datetime) -> list[Entry]:
        hit = self._cache.get(since)
        if hit and time.monotonic() - hit[0] < self.ttl:
            return hit[1]
        entries = await asyncio.to_thread(scan, self.projects_dir, since, self.classify)
        self._cache[since] = (time.monotonic(), entries)
        return entries
