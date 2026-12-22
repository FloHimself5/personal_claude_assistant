"""Tool-choice regression: dry-run interception, matching, diff, report-on-change, skip on high usage."""

from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from personal_claude_assistant.config import RegressionConfig
from personal_claude_assistant.regression.requests import Request, is_write, load_requests, meets
from personal_claude_assistant.regression.runner import (
    diff,
    make_recorder,
    report_text,
    run_requests,
)
from personal_claude_assistant.regression.service import RegressionService

REPO = Path(__file__).resolve().parent.parent
CFG = SimpleNamespace(max_requests=20, skip_above_percent=70, hour=23, weekday=6)


def fake_probe(plan: dict[str, list[str]]):
    """Fake agent: calls the hook for every tool the script says, like the SDK would."""

    async def probe(prompt, hook):
        for name in plan.get(prompt, []):
            await hook({"tool_name": name, "tool_input": {}}, "id", None)

    return probe


async def test_hook_denies_everything_but_tool_search():
    calls: list[str] = []
    hook = make_recorder(calls)
    deny = await hook({"tool_name": "mcp__kitchen__shopping_add"}, None, None)
    assert deny["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert (await hook({"tool_name": "Write"}, None, None))["hookSpecificOutput"][
        "permissionDecision"
    ] == "deny"
    assert await hook({"tool_name": "ToolSearch"}, None, None) == {}
    assert calls == ["shopping_add", "Write", "ToolSearch"]


def test_shipped_requests_are_valid():
    reqs = load_requests(REPO / "regression/requests.yaml")
    assert 15 <= len(reqs) <= 20
    assert any(not r.expect for r in reqs)  # small talk
    everything = load_requests(REPO / "regression/requests.yaml", limit=1000)
    questions = [r for r in everything if r.question]
    assert len(questions) >= 10 and all(r.data and not r.expect for r in questions)
    assert len(everything) <= RegressionConfig().max_requests  # the weekly run covers them all


def test_a_question_allows_reading_only():
    q = Request("Is the light on?", question=True)
    assert meets(q, ()) and meets(q, ("home_status", "recall"))
    assert not meets(q, ("home_status", "light_set"))
    assert is_write("mcp__home__light_set") and is_write("a_tool_nobody_listed") and is_write("Bash")
    assert not is_write("mcp__home__home_status") and not is_write("ToolSearch")


async def test_a_reading_tool_reports_the_invented_data():
    hook = make_recorder([], "milk 0 left")

    async def reason(name):
        out = (await hook({"tool_name": name}, None, None))["hookSpecificOutput"]
        assert out["permissionDecision"] == "deny"
        return out["permissionDecisionReason"]

    assert "milk 0 left" in await reason("mcp__kitchen__stock_query")
    assert "milk 0 left" not in await reason("mcp__kitchen__shopping_add")


def test_meets_alternatives_and_no_tool():
    r = Request("x", ("a|b", "c"))
    assert meets(r, ("b", "c")) and not meets(r, ("a",))
    assert meets(Request("hi"), ()) and not meets(Request("hi"), ("a",))


async def test_run_and_diff():
    reqs = [Request("add milk", ("shopping_add",)), Request("hi")]
    out = await run_requests(reqs, fake_probe({"add milk": ["ToolSearch", "stock_add"]}))
    assert out[0].key == ("stock_add",) and not out[0].ok and out[1].ok
    changed, failed = diff(out, {"add milk": ["shopping_add"], "hi": []})
    assert changed == ["'add milk' now uses stock_add instead of shopping_add"]
    assert len(failed) == 1
    assert "1 of 2 changed" in report_text(2, changed, failed)


async def test_probe_error_is_a_failure_not_a_crash():
    async def boom(prompt, hook):
        raise RuntimeError("down")

    out = await run_requests([Request("hi")], boom)
    assert out[0].error and not out[0].ok


def service(tmp_path, plan, posts, usage=None):
    f = tmp_path / "r.yaml"
    f.write_text("requests:\n  - text: add milk\n    expect: [shopping_add]\n")

    async def post(text):
        posts.append(text)

    return RegressionService(CFG, f, tmp_path / "s.json", fake_probe(plan), post, lambda: usage)


async def test_report_only_on_change(tmp_path):
    posts: list[str] = []
    s = service(tmp_path, {"add milk": ["shopping_add"]}, posts)
    assert "no change" in await s.run_once()  # first run: matches, no previous
    assert "no change" in await s.run_once()
    assert posts == []
    s.probe = fake_probe({"add milk": ["stock_add"]})
    await s.run_once()
    assert len(posts) == 1 and "instead of shopping_add" in posts[0]


async def test_skipped_on_high_usage(tmp_path):
    posts: list[str] = []
    s = service(tmp_path, {"add milk": ["stock_add"]}, posts, usage=90)
    assert (await s.run_once()).startswith("skipped")
    assert posts == [] and not (tmp_path / "s.json").exists()
    assert "changed" in await s.run_once(force=True) or posts


def test_next_due_is_sunday_night(tmp_path):
    s = service(tmp_path, {}, [])
    due = s.next_due(datetime(2026, 12, 11, 10, 0))  # a Friday
    assert due.weekday() == 6 and due.hour == 23 and due.day == 13
