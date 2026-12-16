"""Aggregate runtime tool usage from assistant logs: `python usage.py --out usage.json <logfile|dir>...`.

Reads only the `tools=name[:n],...` field of "turn done" lines (and `then_used=` of tool-search lines)
and the date prefix. Output: {"tool": count, ..., "_last_seen": {"tool": "YYYY-MM-DD"}, "_routes": {...}}.
No message text is read or printed. `--ssh host:dir` additionally reads *.log from a remote dir (read-only).
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections.abc import Iterable
from pathlib import Path

DATE = re.compile(r"^(\d{4}-\d{2}-\d{2}) ")
TOOLS = re.compile(r"turn done .*? tools=(\S+)")
FOUND = re.compile(r"tool search: .*?then_used=(\S+)")
ROUTE = re.compile(r'"(?:GET|POST|PUT|PATCH|DELETE) (/[^\s?"]*)[^"]*" \d{3}')
SKIP = {"-", ""}


def aggregate(lines: Iterable[str]) -> dict:
    counts: dict[str, int] = {}
    last: dict[str, str] = {}
    routes: dict[str, int] = {}
    day = ""
    for line in lines:
        m = DATE.match(line)
        if m:
            day = m.group(1)
        m = TOOLS.search(line)
        if m:
            for part in m.group(1).split(","):
                name, _, n = part.partition(":")
                if name in SKIP:
                    continue
                counts[name] = counts.get(name, 0) + (int(n) if n.isdigit() else 1)
                if day > last.get(name, ""):
                    last[name] = day
            continue
        if FOUND.search(line):
            continue  # a search hit is not a call; the call shows up in the turn line
        r = ROUTE.search(line)
        if r:
            routes[r.group(1)] = routes.get(r.group(1), 0) + 1
    out: dict = dict(sorted(counts.items()))
    out["_last_seen"] = dict(sorted(last.items()))
    if routes:
        out["_routes"] = dict(sorted(routes.items()))
    return out


def _merge(a: dict, b: dict) -> dict:
    out = {k: v for k, v in a.items() if not k.startswith("_")}
    for k, v in b.items():
        if not k.startswith("_"):
            out[k] = out.get(k, 0) + v
    ls = dict(a.get("_last_seen", {}))
    for k, v in b.get("_last_seen", {}).items():
        ls[k] = max(ls.get(k, ""), v)
    out["_last_seen"] = dict(sorted(ls.items()))
    rt = dict(a.get("_routes", {}))
    for k, v in b.get("_routes", {}).items():
        rt[k] = rt.get(k, 0) + v
    if rt:
        out["_routes"] = rt
    return dict(sorted(out.items(), key=lambda kv: (kv[0].startswith("_"), kv[0])))


def read_files(paths: list[Path]) -> dict:
    total: dict = {}
    for p in paths:
        files = sorted(p.glob("*.log")) if p.is_dir() else [p]
        for f in files:
            try:
                with f.open(encoding="utf-8", errors="replace") as fh:
                    total = _merge(total, aggregate(fh))
            except OSError:
                continue
    return total


def read_ssh(spec: str) -> dict:
    host, _, d = spec.partition(":")
    cmd = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", host, f"cat {d}/assistant-*.log"]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=120, errors="replace")
    except (OSError, subprocess.TimeoutExpired):
        return {}
    return aggregate(res.stdout.splitlines()) if res.returncode == 0 else {}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("paths", nargs="*", type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--ssh", action="append", default=[], help="host:dir with assistant-*.log")
    a = ap.parse_args(argv)
    total = read_files(a.paths)
    for spec in a.ssh:
        total = _merge(total, read_ssh(spec))
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(total, indent=1), encoding="utf-8")
    n = [k for k in total if not k.startswith("_")]
    print(f"{len(n)} tools, {sum(total[k] for k in n)} calls", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
