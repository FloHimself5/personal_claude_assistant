"""Model names: aliases resolve to full IDs on every path that starts a model run."""

from types import SimpleNamespace

import pytest
from claude_agent_sdk import AssistantMessage, ResultMessage, TextBlock
from fakes import FakeSDKClient

import personal_claude_assistant.core.agent as agent_mod
from personal_claude_assistant.config import AgentConfig, DelegationConfig, NightShiftConfig
from personal_claude_assistant.core.agent import MasterAgent
from personal_claude_assistant.core.models import newer_default, parse_model, resolve_model
from personal_claude_assistant.core.sessions import SessionStore
from personal_claude_assistant.delegation.manager import DelegationLimits, JobManager, RunHooks
from personal_claude_assistant.delegation.registry import AgentSpec, model_for
from personal_claude_assistant.delegation.store import JobStore

TABLE = {"sonnet": "claude-sonnet-9-1"}


def result(**kw):
    base = dict(
        subtype="success",
        duration_ms=1,
        duration_api_ms=1,
        is_error=False,
        num_turns=1,
        session_id="sid",
        total_cost_usd=0.01,
        usage={"input_tokens": 1, "output_tokens": 1},
        result="ok",
    )
    return ResultMessage(**{**base, **kw})


def fake_client(answered: str | None = None):
    """A client class that records its options and answers as `answered`."""

    class Client(FakeSDKClient):
        seen: list = []

        def __init__(self, options=None):
            super().__init__(options)
            type(self).seen.append(options)

        async def receive_response(self):
            if answered:
                yield AssistantMessage(content=[TextBlock("ok")], model=answered)
            yield result()

    return Client


def test_resolve_model():
    assert resolve_model("sonnet") == "claude-sonnet-5-6" and resolve_model("opus") == "claude-opus-5-6"
    assert resolve_model(" Sonnet ", TABLE) == "claude-sonnet-9-1"  # the config's table wins
    assert resolve_model("opus", TABLE) == "claude-opus-5-6"  # not in the table: the default, not the CLI's
    assert resolve_model("sonnet[1m]") == "claude-sonnet-5-6[1m]"
    assert resolve_model("claude-sonnet-5-5", TABLE) == "claude-sonnet-5-5"  # a pinned ID stays
    assert resolve_model(None) is None and resolve_model("") is None


def test_generations():
    assert parse_model("claude-haiku-5-5-20260901") == ("haiku", (5, 5))
    assert parse_model("claude-opus-5-20260901") == ("opus", (5, 0))
    assert parse_model("sonnet") is None
    assert newer_default("claude-sonnet-5-5") == "claude-sonnet-5-6"
    assert newer_default("claude-opus-5-5[1m]") == "claude-opus-5-6"
    assert newer_default("claude-sonnet-5-6") is None and newer_default("claude-sonnet-9-0") is None
    assert newer_default("other") is None and newer_default(None) is None


@pytest.mark.parametrize("name", ["sonnet", "opus", "haiku"])
def test_delegated_agents_get_full_ids(tmp_path, name):
    spec = AgentSpec(name="a", path=tmp_path, model=name, models={"deep": "opus"})
    mgr = JobManager(
        {"a": spec}, JobStore(tmp_path / "s.db"), DelegationLimits(models=DelegationConfig().models), None
    )
    for mode, want in ((None, resolve_model(name)), ("deep", "claude-opus-5-6")):
        opts = mgr._build_options(
            SimpleNamespace(id="1", mode=mode, sdk_session_id=None), spec, RunHooks(None, None)
        )
        assert opts.model == want and opts.model.startswith("claude-")
    assert model_for(spec, "deep", {"opus": "claude-opus-9-1"}) == "claude-opus-9-1"


async def test_chat_oneshot_and_summary_get_full_ids(tmp_path, monkeypatch):
    client = fake_client()
    monkeypatch.setattr(agent_mod, "ClaudeSDKClient", client)
    cfg = AgentConfig(workspace=tmp_path / "ws", model="sonnet", models=TABLE)
    agent = MasterAgent(cfg, SessionStore(tmp_path / "s.db"))
    await agent.run("k", "hi")
    await agent.oneshot("x", source="s", ref="r", model="opus", minimal=True)
    await agent.oneshot("x", source="s", ref="r", minimal=True)
    assert [o.model for o in client.seen] == ["claude-sonnet-9-1", "claude-opus-5-6", "claude-sonnet-9-1"]
    assert agent._summary_model("k") == "claude-haiku-5-5"


def test_a_chat_choice_follows_the_config(tmp_path):
    store = SessionStore(tmp_path / "s.db")
    old = MasterAgent(AgentConfig(workspace=tmp_path, models={"sonnet": "claude-sonnet-5-5"}), store)
    assert old.set_model("k", "Sonnet") == "claude-sonnet-5-5"
    assert MasterAgent(AgentConfig(workspace=tmp_path), store).current_model("k") == "claude-sonnet-5-6"


async def test_memo_passes_a_full_id_on(tmp_path):
    from personal_claude_assistant.memo.feature import MemoFeature

    seen = []

    async def oneshot(prompt, **kw):
        seen.append(kw["model"])

    feat = MemoFeature()
    feat.ctx = SimpleNamespace(agent=SimpleNamespace(oneshot=oneshot))
    for name in ("claude-opus-5-6", "sonnet", ""):
        feat.cfg = SimpleNamespace(model=name)
        await feat._ask("x")
    assert seen == ["claude-opus-5-6", "sonnet", None]  # the agent resolves the alias


def test_night_shift_model(tmp_path):
    from personal_claude_assistant.nightshift.feature import NightShiftFeature

    async def send(*a, **k): ...

    settings = SimpleNamespace(
        delegation=DelegationConfig(),
        base_dir=tmp_path,
        data_dir=tmp_path,
        logging=SimpleNamespace(dir=tmp_path),
        dashboard=SimpleNamespace(public_url=""),
    )
    cfg = NightShiftConfig(model="opus")
    svc = NightShiftFeature().build(
        SimpleNamespace(settings=settings, notify=SimpleNamespace(send=send)), cfg
    )
    assert svc.cfg.model == "claude-opus-5-6"
