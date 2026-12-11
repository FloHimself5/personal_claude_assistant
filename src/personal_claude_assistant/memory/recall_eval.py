"""Recall eval: questions with an expected fact, scored as recall@k against the local fact store.

No model call; the workspace is only read (the index is built in memory). Used by tests/test_recall_eval.py
and scripts/recall_eval.py."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .store import FactStore


@dataclass(frozen=True)
class Question:
    id: str
    question: str
    expect: str
    """A substring (case-insensitive) of the fact that answers the question."""


def evaluate(ws: Path, questions: list[Question], k: int = 5) -> tuple[float, list[str]]:
    """(recall@k, ids of the questions whose fact was not in the top k)."""
    store = FactStore(None)
    try:
        store.sync(ws)
        misses = [
            q.id
            for q in questions
            if not any(q.expect.lower() in f.text.lower() for f in store.search(q.question, k))
        ]
    finally:
        store.close()
    return (1 - len(misses) / len(questions)) if questions else 0.0, misses


def load_questions(path: Path) -> list[Question]:
    """JSON or YAML list of {id, question, expect}."""
    text = path.read_text(encoding="utf-8")
    if path.suffix in (".yaml", ".yml"):
        import yaml

        data = yaml.safe_load(text) or []
    else:
        data = json.loads(text)
    return [Question(str(d["id"]), str(d["question"]), str(d["expect"])) for d in data]
