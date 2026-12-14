"""agents.example.yaml: the jobhunt entry allows read-only mail lookup and log_job.py only."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from personal_claude_assistant.delegation.registry import AgentSpec, decide

EXAMPLE = Path(__file__).resolve().parent.parent / "agents.example.yaml"


@pytest.fixture
def spec(tmp_path) -> AgentSpec:
    data = yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))["agents"]["jobhunt"]
    return AgentSpec.model_validate({**data, "path": tmp_path, "name": "jobhunt"})


@pytest.mark.parametrize(
    "tool,inp,want",
    [
        ("mcp__mail__search_messages", {"query": "x"}, "allow"),
        ("mcp__mail__get_message", {"id": "1"}, "allow"),
        ("mcp__mail__send_message", {}, "deny"),
        ("mcp__mail__delete_messages", {}, "deny"),
        ("mcp__mail__move_messages", {}, "deny"),
        ("Bash", {"command": "python3 scripts/log_job.py --id 1"}, "allow"),
        ("Bash", {"command": "python3 scripts/log_job.py --id 1; cat .env"}, "confirm"),
        ("Bash", {"command": "ls"}, "confirm"),
        ("Bash", {"command": "python3 scripts/other.py"}, "confirm"),
        ("WebFetch", {"url": "https://example.com"}, "confirm"),
    ],
)
def test_jobhunt_example_rules(spec, tool, inp, want):
    assert decide(spec, tool, inp, "confirm") == want
