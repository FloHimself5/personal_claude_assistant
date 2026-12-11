"""Package changes between two `uv.lock` files and the result headline (pure)."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass

FAILED = re.compile(r"^FAILED\s+(\S+)", re.M)


@dataclass(frozen=True)
class Change:
    name: str
    old: str
    new: str
    kind: str  # major | minor | patch | other

    def line(self) -> str:
        return f"{self.name} {self.old} -> {self.new}"


def versions(lock_text: str) -> dict[str, str]:
    """name -> version of every package in a uv.lock."""
    try:
        data = tomllib.loads(lock_text)
    except tomllib.TOMLDecodeError:
        return {}
    return {str(p["name"]): str(p.get("version", "")) for p in data.get("package", []) if "name" in p}


def _nums(v: str) -> list[int]:
    return [int(m) for m in re.findall(r"\d+", v.split("+")[0])[:3]]


def classify(old: str, new: str) -> str:
    a, b = _nums(old), _nums(new)
    if not a or not b:
        return "other"
    a, b = a + [0] * (3 - len(a)), b + [0] * (3 - len(b))
    if a[0] != b[0]:
        return "major"
    return "minor" if a[1] != b[1] else "patch"


def changes(old_lock: str, new_lock: str) -> list[Change]:
    """Packages whose version differs (added/removed ones are not counted), sorted by name."""
    old, new = versions(old_lock), versions(new_lock)
    return [
        Change(n, old[n], new[n], classify(old[n], new[n]))
        for n in sorted(old.keys() & new.keys())
        if old[n] != new[n]
    ]


def breakdown(cs: list[Change]) -> str:
    parts = [f"{n} {k}" for k in ("major", "minor", "patch", "other") if (n := sum(c.kind == k for c in cs))]
    return ", ".join(parts)


def headline(cs: list[Change], tests_ok: bool) -> str:
    tail = "tests green" if tests_ok else "tests FAILING"
    if not cs:
        return f"Updates: nothing to update · {tail}"
    n = len(cs)
    return f"Updates: {n} package{'s' if n != 1 else ''} ({breakdown(cs)}) · {tail}"


def failed_tests(output: str, limit: int = 15) -> list[str]:
    seen: list[str] = []
    for m in FAILED.finditer(output):
        if m.group(1) not in seen:
            seen.append(m.group(1))
    return seen[:limit]
