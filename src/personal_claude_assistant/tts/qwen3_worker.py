"""Qwen3 voice worker process: `python -m personal_claude_assistant.tts.qwen3_worker`.

One JSON request per stdin line, one JSON reply per line on the original stdout (library prints go to
stderr). Request: {"op": "design"|"clone", "out": <file for the PCM>, ...Qwen3Runtime kwargs}.
Reply: {"ok": true, "rate": 24000} or {"ok": false, "error": "..."}. Models stay loaded until the
parent closes stdin (idle unload = the parent ends the process, which frees all its memory)."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def main() -> None:
    reply = os.fdopen(os.dup(sys.stdout.fileno()), "w", buffering=1, encoding="utf-8")
    sys.stdout = sys.stderr  # keep model/library chatter off the reply channel
    from .qwen3_runtime import Qwen3Runtime

    rt = Qwen3Runtime()
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            req = json.loads(line)
            op, out = req.pop("op"), Path(req.pop("out"))
            if op not in ("design", "clone"):
                raise ValueError(f"unknown op {op!r}")
            pcm, rate = getattr(rt, op)(**req)
            out.write_bytes(pcm)
            msg = {"ok": True, "rate": rate}
        except Exception as e:  # noqa: BLE001 - every failure goes back to the parent
            msg = {"ok": False, "error": f"{e.__class__.__name__}: {e}"[:500]}
        reply.write(json.dumps(msg) + "\n")


if __name__ == "__main__":
    main()
