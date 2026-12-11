"""Report card + text for the security scan. Only path, line and kind: never a value."""

from __future__ import annotations

from collections import defaultdict

from ..core.interfaces import Card, CardSection
from ..diagnostics.redact import hide_home
from .scan import HIGH, LOW, MEDIUM, Finding

_ORDER = (
    (HIGH, "High: secrets and repo leaks"),
    (MEDIUM, "Medium: permissions and symlinks"),
    (LOW, "Low: executables"),
)
MAX_LINES = 15


def _line(f: Finding) -> str:
    where = f"{hide_home(f.path)}:{f.line}" if f.line else hide_home(f.path)
    return f"{where} · {f.kind}"


def sections(findings: list[Finding]) -> list[CardSection]:
    by: dict[str, list[Finding]] = defaultdict(list)
    for f in findings:
        by[f.severity].append(f)
    out = []
    for sev, title in _ORDER:
        items = by.get(sev)
        if not items:
            continue
        lines = [_line(f) for f in items[:MAX_LINES]]
        if len(items) > MAX_LINES:
            lines.append(f"... and {len(items) - MAX_LINES} more")
        out.append(CardSection(f"{title} ({len(items)})", lines))
    return out


def card(findings: list[Finding], files: int, fixed: list[str]) -> Card:
    foot = f"Tightened {len(fixed)} file(s) to 0600." if fixed else "Add known-fine files to security.ignore."
    return Card(
        title="Security check",
        subtitle=f"{len(findings)} new finding(s) in {files} recent file(s)",
        accent="attention" if any(f.severity == HIGH for f in findings) else "warning",
        sections=sections(findings),
        footer=foot,
    )


def text(findings: list[Finding], files: int, fixed: list[str]) -> str:
    if not findings:
        return f"Security check: clean ({files} files)"
    parts = [f"Security check: {len(findings)} new finding(s) in {files} files"]
    for s in sections(findings):
        parts.append(s.heading)
        parts.extend(f"- {ln}" for ln in s.lines)
    if fixed:
        parts.append(f"Tightened {len(fixed)} file(s) to 0600.")
    return "\n".join(parts)
