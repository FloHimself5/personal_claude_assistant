"""Pin features that the slim install switches off by default: add `enabled: true` to a config.yaml.

Usage: slim_config_migrate.py <config.yaml> [--features a,b | --features-file F | --from-diff OLD..NEW]
       [--apply]

Default is a dry run (unified diff). --apply writes a timestamped backup first. A feature that already has an
explicit `enabled` (true or false) is never touched. Edits are text inserts, so comments and layout survive.
A dotted name (`routines.mail_review`) is a section nested one level down.
"""

from __future__ import annotations

import argparse
import ast
import difflib
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import yaml

# Defaults that are on in the pre-slim config.py and off in the slim one (config.py of the slim branch).
DEFAULT_FEATURES = (
    "admin_console birthdays capture care checkups contracts credits device_actions discord_board findphone "
    "health_weekly ideas interests jokes learned library lists mail_auto mail_triage media memo messages "
    "notes overview paperwork travel_auto workouts us routines.mail_review"
).split()

# Extras the slim install moved out of the core dependencies (pyproject optional-dependencies).
EXTRAS_ALL = "uv sync --extra all"
EXTRAS_SPECIFIC = "discord, mail, google, tts, push"

_CONFIG_PY = "src/personal_claude_assistant/config.py"


def _enabled_defaults(source: str) -> tuple[dict[str, bool], dict[str, dict[str, str]]]:
    """class -> default of its `enabled` field; class -> {field: class of that field}."""
    tree = ast.parse(source)
    enabled: dict[str, bool] = {}
    fields: dict[str, dict[str, str]] = {}
    for cls in (n for n in tree.body if isinstance(n, ast.ClassDef)):
        fields[cls.name] = {}
        for st in cls.body:
            if not (isinstance(st, ast.AnnAssign) and isinstance(st.target, ast.Name)):
                continue
            name = st.target.id
            if name == "enabled" and isinstance(st.value, ast.Constant) and isinstance(st.value.value, bool):
                enabled[cls.name] = st.value.value
            elif isinstance(st.annotation, ast.Name):
                fields[cls.name][name] = st.annotation.id
    return enabled, fields


def _paths(source: str, root: str = "Settings") -> dict[str, bool]:
    enabled, fields = _enabled_defaults(source)
    out: dict[str, bool] = {}
    for key, cls in fields.get(root, {}).items():
        if cls in enabled:
            out[key] = enabled[cls]
        for sub, subcls in fields.get(cls, {}).items():
            if subcls in enabled:
                out[f"{key}.{sub}"] = enabled[subcls]
    return out


def features_from_diff(spec: str) -> list[str]:
    """`OLD..NEW` (or `OLD...NEW`) git refs: features whose `enabled` default goes True -> False."""
    old, _, new = re.split(r"(\.\.\.?)", spec, maxsplit=1)
    if not old or not new:
        raise SystemExit("--from-diff expects OLD..NEW")
    srcs = []
    for ref in (old, new):
        r = subprocess.run(
            ["git", "show", f"{ref}:{_CONFIG_PY}"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if r.returncode:
            raise SystemExit(f"git show {ref}:{_CONFIG_PY} failed: {r.stderr.strip()}")
        srcs.append(_paths(r.stdout))
    before, after = srcs
    return sorted(k for k, v in before.items() if v is True and after.get(k) is False)


# ---- text editing ----


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _is_content(line: str) -> bool:
    s = line.strip()
    return bool(s) and not s.startswith("#")


def _find_key(lines: list[str], key: str, start: int, end: int, indent: int | None) -> int | None:
    """Line index of `key:` at the indent (None: least-indented line) within [start, end)."""
    if indent is None:
        ind = [_indent(lines[i]) for i in range(start, end) if _is_content(lines[i])]
        indent = min(ind) if ind else 0
    pat = re.compile(rf"^ {{{indent}}}{re.escape(key)}\s*:(.*)$")
    for i in range(start, end):
        if pat.match(lines[i]):
            return i
    return None


def _block_end(lines: list[str], i: int, end: int) -> int:
    """Index after the last line belonging to the block that starts at lines[i]."""
    base = _indent(lines[i])
    j = i + 1
    last = i + 1
    while j < end:
        if _is_content(lines[j]):
            if _indent(lines[j]) <= base:
                break
            last = j + 1
        j += 1
    return last


def _child_indent(lines: list[str], i: int, end: int) -> int:
    for j in range(i + 1, end):
        if _is_content(lines[j]):
            return _indent(lines[j]) if _indent(lines[j]) > _indent(lines[i]) else _indent(lines[i]) + 2
    return _indent(lines[i]) + 2


def _pin_block(lines: list[str], i: int, end: int, warn: list[str], name: str) -> bool:
    """Insert `enabled: true` as first child of the mapping at lines[i]. False if the shape is unsupported."""
    m = re.match(r"^(\s*[^\s:#][^:]*:)\s*(.*)$", lines[i])
    assert m
    rest = m.group(2).strip()
    comment = ""
    if rest.startswith("#"):
        comment, rest = "  " + rest, ""
    if rest in ("{}", "~", "null", "Null", "NULL"):
        lines[i] = m.group(1) + comment
        rest = ""
    if rest:
        warn.append(f"{name}: inline value {rest!r} not edited, set enabled by hand")
        return False
    pad = " " * _child_indent(lines, i, end)
    lines.insert(i + 1, f"{pad}enabled: true")
    return True


def _append_block(lines: list[str], at: int, indent: int, path: list[str]) -> None:
    new = []
    for depth, key in enumerate(path):
        new.append(f"{' ' * (indent + 2 * depth)}{key}:")
    new.append(f"{' ' * (indent + 2 * len(path))}enabled: true")
    lines[at:at] = new


def migrate_text(text: str, features: list[str]) -> tuple[str, list[str], list[str]]:
    """Return (new text, pinned names, warnings). Only features without an explicit `enabled` are pinned."""
    data = yaml.safe_load(text) or {}
    if not isinstance(data, dict):
        raise SystemExit("top level of the config is not a mapping")
    lines = text.split("\n")
    trailing_nl = text.endswith("\n")
    if trailing_nl:
        lines.pop()
    pinned: list[str] = []
    warn: list[str] = []
    for name in features:
        parts = name.split(".")
        node: object = data
        for p in parts:
            node = node.get(p) if isinstance(node, dict) else None
        if isinstance(node, dict) and "enabled" in node:
            continue  # explicit (true or false): never override
        if node is not None and not isinstance(node, dict):
            warn.append(f"{name}: value {node!r} is not a mapping, not edited")
            continue
        start, end, indent = 0, len(lines), None
        found: int | None = None
        for depth, p in enumerate(parts):
            idx = _find_key(lines, p, start, end, indent)
            if idx is None:
                # not present at this level: append the missing chain here
                at = end if depth == 0 else _block_end(lines, found, end) if found is not None else end
                ind = 0 if depth == 0 else _indent(lines[found]) + 2 if found is not None else 0
                _append_block(lines, at, ind, parts[depth:])
                pinned.append(name)
                break
            found = idx
            if depth == len(parts) - 1:
                bend = _block_end(lines, idx, end)
                if _pin_block(lines, idx, bend, warn, name):
                    pinned.append(name)
            else:
                end = _block_end(lines, idx, end)
                start = idx + 1
                indent = _child_indent(lines, idx, end)
    out = "\n".join(lines)
    if trailing_nl or pinned:
        out += "\n"
    return out, pinned, warn


def _load_features(args: argparse.Namespace) -> list[str]:
    if args.features:
        names = [n.strip() for n in args.features.split(",") if n.strip()]
    elif args.features_file:
        names = [
            ln.split("#")[0].strip()
            for ln in Path(args.features_file).read_text(encoding="utf-8").splitlines()
            if ln.split("#")[0].strip()
        ]
        names = [n for ln in names for n in ln.replace(",", " ").split()]
    elif args.from_diff:
        names = features_from_diff(args.from_diff)
    else:
        names = list(DEFAULT_FEATURES)
    bad = [n for n in names if not re.fullmatch(r"[a-z_][a-z0-9_]*(\.[a-z_][a-z0-9_]*)?", n)]
    if bad:
        raise SystemExit(f"invalid feature name(s): {bad}")
    return names


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("config", type=Path)
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--features", help="comma separated feature names")
    g.add_argument("--features-file", help="file with one feature name per line (# comments allowed)")
    g.add_argument(
        "--from-diff", metavar="OLD..NEW", help="git refs; compute the list from config.py defaults"
    )
    ap.add_argument("--apply", action="store_true", help="write the file (after a timestamped backup)")
    args = ap.parse_args(argv)

    if not args.config.is_file():
        print(f"not a file: {args.config}", file=sys.stderr)
        return 2
    text = args.config.read_text(encoding="utf-8")
    new, pinned, warn = migrate_text(text, _load_features(args))
    for w in warn:
        print(f"warning: {w}", file=sys.stderr)
    diff = "".join(
        difflib.unified_diff(
            text.splitlines(True), new.splitlines(True), str(args.config), f"{args.config} (migrated)"
        )
    )
    print(diff or "# no changes needed")
    print(f"# pinned {len(pinned)}: {', '.join(pinned) or '-'}")
    if pinned:
        print(f"# then install the extras: {EXTRAS_ALL}   (or only what you use: {EXTRAS_SPECIFIC})")
    if not args.apply:
        if pinned:
            print("# dry run; add --apply to write")
        return 0
    if pinned:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        backup = args.config.with_name(f"{args.config.name}.bak-{stamp}")
        shutil.copy2(args.config, backup)
        args.config.write_text(new, encoding="utf-8")
        print(f"# backup: {backup}\n# written: {args.config}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
