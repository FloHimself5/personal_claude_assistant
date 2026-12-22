"""Check the tool-choice request set: `uv run python scripts/regression_run.py [file]`.

The sweep itself runs inside the assistant (weekly job of the `regression` feature, or `/regression` in
chat), because it needs the real agent with all tools. This script validates the YAML and lists the requests.
"""

from __future__ import annotations

import sys
from pathlib import Path

from personal_claude_assistant.regression.requests import load_requests


def main(argv: list[str]) -> int:
    path = (
        Path(argv[1])
        if len(argv) > 1
        else Path(__file__).resolve().parent.parent / "regression/requests.yaml"
    )
    reqs = load_requests(path, limit=1000)
    for r in reqs:
        print(f"{'only reading' if r.question else ' + '.join(r.expect) or 'no tool':<28} {r.text}")
    print(f"{len(reqs)} requests")
    return 0 if reqs else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
