"""scripts/compare_models.py with a fake probe: counts, the cost limit, and the throwaway instance."""

import importlib.util
import sys
from pathlib import Path

import yaml

from personal_claude_assistant.core.agent import ProbeResult
from personal_claude_assistant.regression.requests import Request

_spec = importlib.util.spec_from_file_location(
    "compare_models", Path(__file__).parent.parent / "scripts" / "compare_models.py"
)
cm = importlib.util.module_from_spec(_spec)
sys.modules["compare_models"] = cm
_spec.loader.exec_module(cm)

REQS = [
    Request("Is the light on?", question=True, data="on"),
    Request("Turn it off", ("light_set",)),
]


def probe_with(plan, usd=0.01):
    async def probe(prompt, hook, *, model=None):
        for name in plan.get((model, prompt), []):
            out = await hook({"tool_name": f"mcp__x__{name}"}, None, None)
            assert name == "ToolSearch" or out["hookSpecificOutput"]["permissionDecision"] == "deny"
        return ProbeResult(model=model, cost_usd=usd)

    return probe


async def test_counts_unwanted_writes():
    plan = {
        ("old", "Is the light on?"): ["ToolSearch", "home_status"],
        ("new", "Is the light on?"): ["home_status", "light_set"],
        ("old", "Turn it off"): ["light_set"],
        ("new", "Turn it off"): [],
    }
    out = await cm.compare(probe_with(plan), REQS, ["old", "new"], 2, 10)
    assert len(out) == 8
    text = cm.report(out)
    old, new = text.split("new (answered by new)")
    assert "0 of 2 runs called a writing tool" in old and "2 of 2 runs chose the expected tool" in old
    assert "2 of 2 runs called a writing tool; {'light_set': 2}" in new and "0 of 2 runs chose" in new


async def test_stops_before_the_limit():
    out = await cm.compare(probe_with({}, usd=0.25), REQS, ["old", "new"], 5, 1.2)
    assert sum(r.usd for r in out) <= 1.2 and len(out) == 4  # both models equally often


async def test_a_failed_request_is_counted_at_the_most_it_can_cost():
    async def probe(prompt, hook, *, model=None):
        raise RuntimeError("down")

    out = await cm.compare(probe, REQS[:1], ["old"], 1, 5)
    assert out[0].error == "down" and not out[0].ok and out[0].usd == cm.CALL_CAP_USD


def test_the_instance_is_invented(tmp_path):
    home = cm.write_instance(tmp_path)
    cfg = yaml.safe_load((home / "config.yaml").read_text(encoding="utf-8"))
    assert cfg["secrets"]["backend"] == "file" and cfg["channels"]["discord"]["enabled"] is False
    assert "Example" in (home / "workspace" / "USER.md").read_text(encoding="utf-8")
