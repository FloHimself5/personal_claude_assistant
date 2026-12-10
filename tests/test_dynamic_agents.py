import os

import pytest
import yaml

from personal_claude_assistant.delegation.dynamic import (
    DAY,
    AgentSetupError,
    DynamicAgents,
    Limits,
    check_files,
    check_folder,
    preset,
)
from personal_claude_assistant.delegation.registry import AgentSpec, decide, load_registry
from personal_claude_assistant.tools.agents import create_agent_tools
from personal_claude_assistant.tools.tasks import agents_prompt

MODELS = {"haiku": "claude-haiku-5-5", "sonnet": "claude-sonnet-5-5", "opus": "claude-opus-5-5"}


@pytest.fixture
def env(tmp_path):
    root = tmp_path / "docs"
    (root / "thesis").mkdir(parents=True)
    repo = root / "assistant"
    data = repo / "data"
    (data / "inbox").mkdir(parents=True)
    lim = Limits(
        models=MODELS,
        roots=[root],
        repo_dir=repo,
        data_dir=data,
        max_turns={"opus": 20},
        max_budget_usd={"opus": 3.0},
        max_files=2,
        max_file_mb=0.001,
        max_total_mb=0.0015,
    )
    return tmp_path, root, data, lim


class Clock:
    def __init__(self) -> None:
        self.t = 1_000_000.0

    def __call__(self) -> float:
        return self.t


def make(env, registry=None, clock=None):
    _, _, data, lim = env
    reg = {} if registry is None else registry
    return DynamicAgents(data / "agents_dynamic.yaml", reg, lim, clock=clock or Clock()), reg


def test_folder_containment(env, tmp_path):
    _, root, data, lim = env
    assert check_folder(str(root / "thesis"), lim) == (root / "thesis").resolve()
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    for bad in (outside, root / "assistant", data, root, root / "missing"):
        with pytest.raises(AgentSetupError):
            check_folder(str(bad), lim)
    link = root / "link"
    os.symlink(outside, link)
    with pytest.raises(AgentSetupError):
        check_folder(str(link), lim)


def test_inbox_files_limits(env, tmp_path):
    _, root, data, lim = env
    inbox = data / "inbox"
    (inbox / "a.pdf").write_bytes(b"x" * 800)
    (inbox / "b.pdf").write_bytes(b"x" * 800)
    (inbox / "big.pdf").write_bytes(b"x" * 2000)
    (tmp_path / "secret.txt").write_text("s")
    os.symlink(tmp_path / "secret.txt", inbox / "sneaky.txt")
    assert [p.name for p in check_files(["a.pdf", str(inbox / "a.pdf")], lim)] == ["a.pdf"]
    for bad in (
        ["big.pdf"],
        ["a.pdf", "b.pdf"],
        ["a.pdf"] * 3,
        ["sneaky.txt"],
        [str(tmp_path / "secret.txt")],
    ):
        with pytest.raises(AgentSetupError):
            check_files(bad, lim)
    with pytest.raises(AgentSetupError):
        check_files(["../../../secret.txt"], lim)  # name-only lookup in the inbox: not found


def test_tool_presets(tmp_path):
    spec = AgentSpec(path=tmp_path, rules=preset("read", False)[1])
    tools, _ = preset("read", False)
    assert tools == ["Read", "Glob", "Grep"]
    inside = {"file_path": str(tmp_path / "x.md")}
    assert decide(spec, "Read", inside) == "allow"
    assert decide(spec, "Read", {"file_path": "/etc/passwd"}) == "deny"
    assert decide(spec, "Write", inside) == "deny"
    assert decide(spec, "Bash", {"command": "ls"}) == "deny"
    assert decide(spec, "mcp__x__y", {}) == "deny"
    tools, rules = preset("edit", True)
    spec = AgentSpec(path=tmp_path, rules=rules)
    assert tools == ["Read", "Glob", "Grep", "Edit", "Write", "WebSearch", "WebFetch"]
    assert decide(spec, "Edit", inside) == "allow"
    assert decide(spec, "Edit", {"file_path": "../out.md"}) == "deny"
    assert decide(spec, "WebFetch", {"url": "https://x"}) == "confirm"


def test_validate_and_collision(env):
    _, root, _, _ = env
    static = {"mail": AgentSpec(name="mail", path=root)}
    dyn, _ = make(env, static)
    for args in (
        {"name": "mail", "purpose": "p", "model": "opus"},
        {"name": "Bad Name!", "purpose": "p", "model": "opus"},
        {"name": "ok", "purpose": "p", "model": "claude-opus-5-5"},
        {"name": "ok", "purpose": "", "model": "opus"},
        {"name": "ok", "purpose": "p", "model": "opus", "folder": str(root / "thesis"), "files": ["a.pdf"]},
    ):
        with pytest.raises(AgentSetupError):
            dyn.validate(args)
    req = dyn.validate({"name": "proof", "purpose": "p", "model": "opus", "folder": str(root / "thesis")})
    assert req.model == "claude-opus-5-5" and not req.managed and "proof" in req.card()


async def test_confirm_required_and_create(env):
    _, root, data, _ = env
    (data / "inbox" / "thesis.pdf").write_bytes(b"pdf")
    dyn, reg = make(env)
    changes = []
    dyn.on_change = lambda: changes.append(1)
    asked = []

    async def cancel(text, options):
        asked.append((text, options))
        assert "proof" not in reg  # nothing registered while the card is pending
        return "Cancel"

    handlers = {t.name: t.handler for t in create_agent_tools(dyn, cancel)}
    args = {
        "name": "proof",
        "purpose": "Proofread the thesis",
        "instructions": "Check citations",
        "model": "opus",
        "files": ["thesis.pdf"],
    }
    out = await handlers["create_agent"](args)
    assert "Not created" in out["content"][0]["text"] and asked[0][1] == ["Create", "Cancel"]
    assert reg == {} and not (data / "agents" / "proof").exists() and not changes

    no_ui = {t.name: t.handler for t in create_agent_tools(dyn, None)}
    await no_ui["create_agent"](args)
    assert reg == {}

    async def accept(text, options):
        return "Create"

    handlers = {t.name: t.handler for t in create_agent_tools(dyn, accept)}
    out = await handlers["create_agent"](args)
    assert "Created" in out["content"][0]["text"]
    spec = reg["proof"]
    assert spec.model == "claude-opus-5-5" and spec.max_turns == 20 and spec.max_budget_usd == 3.0
    assert spec.mcp_servers == [] and spec.tools == ["Read", "Glob", "Grep"]
    assert (spec.path / "thesis.pdf").read_bytes() == b"pdf" and "Check citations" in spec.instructions
    assert changes == [1]
    assert "proof" in agents_prompt(reg, can_create=True) and "create_agent" in agents_prompt(reg, True)
    listed = await handlers["list_agents"]({})
    assert "proof (created" in listed["content"][0]["text"]


async def test_persistence_merge_and_expiry(env):
    _, root, data, _ = env
    clock = Clock()
    dyn, reg = make(env, clock=clock)
    dyn.create(dyn.validate({"name": "temp", "purpose": "t", "model": "haiku"}))
    dyn.create(
        dyn.validate(
            {
                "name": "keep",
                "purpose": "k",
                "model": "sonnet",
                "folder": str(root / "thesis"),
                "persist": True,
            }
        )
    )
    saved = yaml.safe_load((data / "agents_dynamic.yaml").read_text())
    assert set(saved["agents"]) == {"temp", "keep"}

    # Reload merges with static agents (static wins on a clash)
    agents_yaml = root / "agents.yaml"
    agents_yaml.write_text(f"agents:\n  keep:\n    path: {root}\n    description: static\n")
    static = load_registry(agents_yaml)
    dyn2, reg2 = make(env, static, clock)
    dyn2.load()
    assert reg2["keep"].description == "static" and reg2["temp"].model == "claude-haiku-5-5"
    assert reg2["temp"].rules and reg2["temp"].instructions

    # Use keeps it alive; then a week unused expires it (persistent ones stay)
    dyn3, reg3 = make(env, clock=clock)
    dyn3.load()
    clock.t += 6 * DAY
    dyn3.touch("temp")
    clock.t += 6 * DAY
    assert dyn3.prune() == []
    clock.t += 2 * DAY
    assert dyn3.prune() == ["temp"]
    assert "temp" not in reg3 and "keep" in reg3 and not (data / "agents" / "temp").exists()
    assert "temp" not in yaml.safe_load((data / "agents_dynamic.yaml").read_text())["agents"]


async def test_remove_dynamic_only(env):
    _, root, data, _ = env
    dyn, reg = make(env, {"mail": AgentSpec(name="mail", path=root)})
    dyn.create(dyn.validate({"name": "temp", "purpose": "t", "model": "haiku"}))

    async def accept(text, options):
        return options[0]

    h = {t.name: t.handler for t in create_agent_tools(dyn, accept)}
    out = await h["remove_agent"]({"name": "mail"})
    assert "only those" in out["content"][0]["text"] and "mail" in reg
    out = await h["remove_agent"]({"name": "temp"})
    assert "Removed" in out["content"][0]["text"] and "temp" not in reg
    assert not (data / "agents" / "temp").exists()


async def test_instructions_in_brief(env):
    from personal_claude_assistant.delegation.manager import DelegationLimits, JobManager
    from personal_claude_assistant.delegation.store import JobStore

    _, root, data, _ = env
    dyn, reg = make(env)
    dyn.create(dyn.validate({"name": "proof", "purpose": "p", "model": "opus", "instructions": "Criteria X"}))
    prompts = []

    class Events:
        def __getattr__(self, name):
            async def noop(*a, **k):
                return None

            return noop

    mgr = JobManager(reg, JobStore(data / "state.db"), DelegationLimits(), Events())
    mgr._spawn = lambda job_id, prompt: prompts.append(prompt)
    await mgr.start("proof", "Proofread chapter 2", "fake", "D1")
    assert "Proofread chapter 2" in prompts[0] and "Criteria X" in prompts[0]


async def test_created_agent_gets_pdf_text_and_note(env):
    from test_pdf_text import make_pdf

    _, _, data, lim = env
    lim.max_file_mb = lim.max_total_mb = 5
    make_pdf(data / "inbox" / "thesis.pdf", ["Intro text", "Results"])
    make_pdf(data / "inbox" / "scan.pdf", [None])
    dyn, reg = make(env)
    req = dyn.validate({"name": "exam", "purpose": "p", "model": "opus", "files": ["thesis.pdf", "scan.pdf"]})
    spec = dyn.create(req)
    txt = (spec.path / "thesis.txt").read_text()
    assert "--- page 2 ---\nResults" in txt and not (spec.path / "scan.txt").exists()
    assert ".txt" in spec.instructions and "at most 5 pages" in spec.instructions
    assert "scanned" in spec.instructions and "scan.pdf" in spec.instructions
