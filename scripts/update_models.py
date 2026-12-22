"""List old model IDs in an instance's config.yaml and agents.yaml; `--apply` changes them.

Usage: update_models.py <instance folder | yaml file> ... [--apply]

A folder means its config.yaml plus the agent registry that config names (default agents.yaml). Default is a
dry run (diff). --apply first writes a timestamped backup next to each changed file. Only full IDs in model
settings (`model`, `*_model`, `models`) that are older than the defaults in core/models.py change; aliases,
comments and layout stay as they are. Agents created in chat live in data/agents_dynamic.yaml: stop the
instance and name that file to change it too.
"""

from __future__ import annotations

import argparse
import difflib
import re
import shutil
import sys
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

import yaml

from personal_claude_assistant.core.models import newer_default

_VERSION = re.compile(r"claude-[a-z]+-\d+(?:-\d+)*")
"""The ID without a suffix such as ``[1m]``; a release date belongs to the old version and goes with it."""


def _is_model_key(key: str) -> bool:
    return key in ("model", "models") or key.endswith("_model")


def _model_scalars(node: yaml.Node | None, inside: bool = False) -> Iterator[yaml.ScalarNode]:
    """The scalar values of model settings, with their position in the text."""
    if isinstance(node, yaml.MappingNode):
        for key, value in node.value:
            name = key.value if isinstance(key, yaml.ScalarNode) else ""
            yield from _model_scalars(value, inside or _is_model_key(name))
    elif isinstance(node, yaml.SequenceNode):
        for item in node.value:
            yield from _model_scalars(item, inside)
    elif isinstance(node, yaml.ScalarNode) and inside:
        yield node


def update_text(text: str) -> tuple[str, list[str]]:
    """(new text, ``line N: old -> new``). Edits only the characters of the IDs."""
    edits: dict[int, tuple[int, str, str]] = {}  # by position: an anchor used twice is one edit
    for node in _model_scalars(yaml.compose(text, Loader=yaml.SafeLoader)):
        new = newer_default(node.value)
        start = node.start_mark.index
        m = _VERSION.search(text, start, node.end_mark.index)
        if new and m:
            edits[m.start()] = (m.end(), new, f"line {node.start_mark.line + 1}: {m.group(0)} -> {new}")
    for start in sorted(edits, reverse=True):
        end, new, _ = edits[start]
        text = text[:start] + new + text[end:]
    return text, [edits[s][2] for s in sorted(edits)]


def files_of(target: Path) -> list[Path]:
    if not target.is_dir():
        return [target]
    config = target / "config.yaml"
    data = yaml.safe_load(config.read_text(encoding="utf-8")) if config.is_file() else {}
    registry = ((data or {}).get("delegation") or {}).get("registry") or "agents.yaml"
    agents = target / Path(registry).expanduser()
    return [config, *([agents] if agents.is_file() else [])]


def _read(path: Path) -> str:
    with path.open(encoding="utf-8", newline="") as f:  # keep the line endings
        return f.read()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("targets", nargs="+", type=Path, metavar="FOLDER|FILE")
    ap.add_argument("--apply", action="store_true", help="write the files (after a timestamped backup)")
    args = ap.parse_args(argv)
    files = [f for t in args.targets for f in files_of(t.expanduser())]
    if missing := [f for f in files if not f.is_file()]:
        print(f"not a file: {', '.join(map(str, missing))}", file=sys.stderr)
        return 2
    plans = [(f, old, *update_text(old)) for f in files for old in [_read(f)]]  # all parsed before any write
    total = 0
    for path, old, new, changes in plans:
        total += len(changes)
        print(f"# {path}: {len(changes)} old model ID(s)")
        for line in changes:
            print(f"#   {line}")
        diff = difflib.unified_diff(
            old.splitlines(), new.splitlines(), str(path), f"{path} (new)", "", "", 0, ""
        )
        print("\n".join(diff), end="\n" if changes else "")
        if args.apply and changes:
            backup = path.with_name(f"{path.name}.bak-{datetime.now():%Y%m%d-%H%M%S}")
            shutil.copy2(path, backup)
            with path.open("w", encoding="utf-8", newline="") as f:
                f.write(new)
            print(f"# written; backup: {backup}")
    if total and not args.apply:
        print("# dry run; add --apply to write")
    elif total:
        print("# restart the instance to use the new models")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
