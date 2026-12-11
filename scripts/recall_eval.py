"""Recall eval against a real instance's workspace, read-only.

Builds the fact index in memory from the workspace's memory files (nothing is written there) and scores
recall@k for your own questions. Prints only the score and the ids of missed questions, never content.

    uv run python scripts/recall_eval.py --workspace <instance>/workspace --questions private/recall_eval.yaml

The questions file (keep it in a git-ignored place such as private/) is a YAML or JSON list of
`{id, question, expect}`, where `expect` is a substring of the fact that answers the question.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from personal_claude_assistant.memory.recall_eval import evaluate, load_questions


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--workspace", type=Path, required=True, help="the instance's workspace folder")
    ap.add_argument("--questions", type=Path, required=True, help="YAML/JSON list of {id, question, expect}")
    ap.add_argument("-k", type=int, default=5, help="top k results that count as a hit (default 5)")
    args = ap.parse_args(argv)
    if not (args.workspace / "memory").is_dir() and not (args.workspace / "MEMORY.md").is_file():
        print("no memory files in that workspace", file=sys.stderr)
        return 2
    questions = load_questions(args.questions)
    score, misses = evaluate(args.workspace, questions, args.k)
    print(f"recall@{args.k}: {score:.2f} ({len(questions) - len(misses)}/{len(questions)})")
    print(f"misses: {', '.join(misses) if misses else '-'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
