#!/usr/bin/env python3
"""Claude Code status line that also saves the account's plan usage for the dashboard.

Claude Code pipes a JSON object to this script on stdin. For Pro/Max plans it contains
`rate_limits.five_hour` / `rate_limits.seven_day` with `used_percentage` (0-100) and
`resets_at` (Unix seconds). These are account-wide numbers from Anthropic, so they include
usage on other devices. The script writes them to PLAN_USAGE_FILE (default
~/.claude/plan-usage.json) and prints a one-line status. Stdlib only; must stay fast.

Setup (in ~/.claude/settings.json):
  "statusLine": {"type": "command", "command": "python3 /path/to/scripts/statusline.py"}
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

OUT = Path(os.environ.get("PLAN_USAGE_FILE", "~/.claude/plan-usage.json")).expanduser()


def _window(data: dict, name: str) -> dict | None:
    w = (data.get("rate_limits") or {}).get(name)
    if not isinstance(w, dict) or w.get("used_percentage") is None:
        return None
    return {"used_percentage": float(w["used_percentage"]), "resets_at": w.get("resets_at")}


def save(data: dict) -> dict | None:
    windows = {k: v for k in ("five_hour", "seven_day") if (v := _window(data, k))}
    if not windows:
        return None
    record = {"updated_at": int(time.time()), **windows}
    # Keep the raw object too: it may carry extra-usage / credit fields that are not parsed yet.
    raw = data.get("rate_limits")
    if isinstance(raw, dict):
        record["raw_rate_limits"] = raw
    extra = {
        k: v
        for k, v in data.items()
        if any(w in k.lower() for w in ("overage", "credit", "extra", "billing"))
    }
    if extra:
        record["raw_extra"] = extra
    OUT.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=OUT.parent, prefix=".plan-usage-")
    with os.fdopen(fd, "w") as f:
        json.dump(record, f)
    os.replace(tmp, OUT)  # atomic: the dashboard never reads a half-written file
    return record


def _fmt(w: dict | None, label: str, fmt: str) -> str | None:
    if not w:
        return None
    text = f"{label} {w['used_percentage']:.0f}%"
    if w.get("resets_at"):
        text += f" ({datetime.fromtimestamp(int(w['resets_at'])).strftime(fmt)})"
    return text


def _running_helpers() -> int | None:
    """Running helpers from an optional markdown board (env JARVIS_HELPER_BOARD): lines starting
    with "- 🟡". None when the variable is unset or the file can't be read."""
    path = os.environ.get("JARVIS_HELPER_BOARD")
    if not path:
        return None
    try:
        text = Path(path).expanduser().read_text(encoding="utf-8")
    except OSError:
        return None
    return sum(1 for line in text.splitlines() if line.startswith("- 🟡"))


def main() -> None:
    try:
        data = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError:
        data = {}
    record = None
    try:
        record = save(data)
    except OSError:
        pass
    parts = [((data.get("model") or {}).get("display_name")) or "Claude"]
    ctx = (data.get("context_window") or {}).get("used_percentage")
    if isinstance(ctx, (int, float)):
        parts.append(f"ctx {ctx:.0f}%")
    helpers = _running_helpers()
    if helpers is not None:
        parts.append(f"helpers {helpers}")
    if record:
        parts += [
            p
            for p in (
                _fmt(record.get("five_hour"), "5h", "%H:%M"),
                _fmt(record.get("seven_day"), "7d", "%a %H:%M"),
            )
            if p
        ]
    print(" · ".join(parts))


if __name__ == "__main__":
    main()
