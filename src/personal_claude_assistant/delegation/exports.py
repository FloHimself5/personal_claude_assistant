"""Agent exports: read-only CSV data an agent folder offers to Jarvis, injected into other tasks."""

from __future__ import annotations

import csv
import io
import logging

from .items import matches
from .registry import AgentSpec, Export

log = logging.getLogger(__name__)

MAX_CONTEXT_CHARS = 4000
MAX_CELL = 80


class ExportError(ValueError):
    pass


def read_export(spec: AgentSpec, name: str) -> list[dict[str, str]]:
    """Rows of the export (only its columns, filtered by ``where``, at most ``max_rows``).

    The file must be a ``.csv`` that resolves (symlinks too) inside the agent folder and is not larger
    than ``max_kb``."""
    exp = spec.card.exports.get(name) if spec.card is not None else None
    if exp is None:
        raise ExportError(f"agent '{spec.name}' has no export '{name}'")
    root = spec.path.expanduser().resolve()
    try:
        real = (root / exp.file).resolve(strict=True)
    except (OSError, RuntimeError) as e:
        raise ExportError(f"{spec.name}.{name}: file not found") from e
    if not real.is_relative_to(root):
        raise ExportError(f"{spec.name}.{name}: file is outside the agent folder")
    if not real.is_file() or real.suffix.lower() != ".csv":
        raise ExportError(f"{spec.name}.{name}: only CSV files can be exported")
    if real.stat().st_size > exp.max_kb * 1024:
        raise ExportError(f"{spec.name}.{name}: file larger than {exp.max_kb} KB")
    text = real.read_text(encoding="utf-8-sig", errors="replace")
    return _rows(text, exp)


def _rows(text: str, exp: Export) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for raw in csv.DictReader(io.StringIO(text)):
        row = {str(k).strip().lower(): (v or "").strip() for k, v in raw.items() if k is not None}
        try:
            if not matches(row, exp.where):
                continue
        except ValueError as e:
            raise ExportError(str(e)) from e
        out.append({c: " ".join(row.get(c, "").split())[:MAX_CELL] for c in exp.columns})
        if len(out) >= exp.max_rows:
            break
    return out


def format_rows(label: str, rows: list[dict[str, str]], columns: list[str]) -> str:
    """``Label:`` then ``- A — B (c, d)`` per row (first two columns, the rest in parentheses)."""
    lines = [f"{label}:"]
    for r in rows:
        vals = [r.get(c, "") for c in columns]
        head = " — ".join(v for v in vals[:2] if v) or "?"
        rest = ", ".join(v for v in vals[2:] if v)
        lines.append(f"- {head}" + (f" ({rest})" if rest else ""))
    if not rows:
        lines.append("- (none)")
    return "\n".join(lines)


def context_block(registry: dict[str, AgentSpec], refs: list[str]) -> str:
    """Compact text for ``agent.export`` refs; unknown or unreadable ones are skipped (logged)."""
    parts: list[str] = []
    for ref in refs:
        agent, _, name = ref.strip().partition(".")
        spec = registry.get(agent)
        exp = spec.card.exports.get(name) if spec is not None and spec.card is not None else None
        if spec is None or exp is None:
            log.warning("context export %s not found", ref)
            continue
        try:
            rows = read_export(spec, name)
        except (ExportError, OSError) as e:
            log.warning("context export %s unreadable: %s", ref, e)
            continue
        parts.append(format_rows(exp.label or f"{agent}.{name}", rows, exp.columns))
    if not parts:
        return ""
    text = "\n".join(parts)
    if len(text) > MAX_CONTEXT_CHARS:
        text = text[: MAX_CONTEXT_CHARS - 1] + "…"
    return "Context (read-only data from other agents):\n" + text


def with_context(task: str, registry: dict[str, AgentSpec], refs: list[str]) -> str:
    block = context_block(registry, refs) if refs else ""
    return f"{task}\n\n{block}" if block else task
