"""Feature framework: registry (order, cycles, entry points, config) and every wiring slot, with a fake."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import APIRouter, Depends
from pydantic import BaseModel

from personal_claude_assistant.core import features_registry as reg
from personal_claude_assistant.core.feature import (
    ApiDeps,
    ChatRef,
    DashboardPanel,
    Feature,
    overrides,
)
from personal_claude_assistant.wiring import features_loop as loop
from personal_claude_assistant.wiring.state import App


class Cfg(BaseModel):
    enabled: bool = False
    word: str = "hi"


class Fake(Feature):
    name = "fake"
    config_model = Cfg
    app_capability = "fake_cap"
    share_point = "fake"

    def __init__(self) -> None:
        self.closed = False
        self.started_with = None
        self.ran = asyncio.Event()

    def build(self, ctx, cfg):
        return {"word": cfg.word}

    def started(self, ctx):
        self.started_with = ctx.agent

    def prompt(self):
        return "FAKE PROMPT"

    def mcp_servers(self):
        return {"fake": ("srv", ["mcp__fake__t"])}

    def turn_servers(self, chat: ChatRef):
        return {"fake_turn": (chat.key, ["mcp__fake_turn__t"])}

    def commands(self):
        async def cmd(msg, arg):
            return "pong"

        return {"fake": cmd}

    def api_routes(self, router: APIRouter, deps: ApiDeps) -> None:
        @router.get("/fake")
        async def fake(device=Depends(deps.auth)):  # noqa: B008
            return {}

    def dashboard_panels(self):
        return [DashboardPanel("Fake", lambda: "<p>x</p>")]

    def collectors(self):
        async def col(ctx, kind):
            return "line"

        return {"fake_line": col}

    def background(self):
        async def run(stop: asyncio.Event) -> None:
            self.ran.set()
            await stop.wait()

        return [run]

    def doctor_checks(self):
        async def check():
            return None

        return {"Fake": check}

    def incoming_hooks(self):
        async def hook(msg):
            return None

        return [hook]

    def reply_hooks(self):
        async def hook(*a):
            return None

        return [hook]

    async def close(self) -> None:
        self.closed = True


@pytest.fixture(autouse=True)
def clean_registry(monkeypatch):
    monkeypatch.setattr(reg, "_REGISTERED", [])
    monkeypatch.setattr(reg, "BUILTIN", [])
    monkeypatch.setattr(reg, "_load_entry_points", lambda: [])


def named(n: str, *after: str) -> Feature:
    cls = type(n, (Feature,), {"name": n, "after": after})
    return cls()


def test_sort_orders_by_after_and_keeps_registration_order():
    a, b, c = named("a", "c"), named("b"), named("c")
    assert [f.name for f in reg.sort_features([a, b, c])] == ["c", "a", "b"]
    assert [f.name for f in reg.sort_features([named("x", "missing")])] == ["x"]


def test_sort_cycle_is_an_error_and_duplicates_keep_first():
    with pytest.raises(reg.FeatureOrderError, match="a -> b -> a"):
        reg.sort_features([named("a", "b"), named("b", "a")])
    first, second = named("d"), named("d")
    assert reg.sort_features([first, second]) == [first]


def test_register_and_load_features():
    inst = reg.register(Fake)
    assert reg.load_features() == [inst] and reg.share_points() == ["fake"]


def test_entry_point_discovery_with_fake_entry_point(monkeypatch):
    class EP:
        def __init__(self, name, obj):
            self.name, self._obj = name, obj

        def load(self):
            if isinstance(self._obj, Exception):
                raise self._obj
            return self._obj

    monkeypatch.undo()  # keep the real _load_entry_points, fake only importlib's lookup
    seen = {}

    def fake_entry_points(group):
        seen["group"] = group
        return [EP("good", Fake), EP("broken", ImportError("boom")), EP("junk", object())]

    monkeypatch.setattr(reg, "entry_points", fake_entry_points)
    monkeypatch.setattr(reg, "_REGISTERED", [])
    monkeypatch.setattr(reg, "BUILTIN", [])
    feats = reg.load_features()
    assert seen["group"] == "personal_claude_assistant.features"
    assert [f.name for f in feats] == ["fake"]  # broken + non-feature plugins are skipped, not fatal


def test_builtin_spec_is_imported():
    reg.BUILTIN.append("core.feature:Feature")  # a Feature without a name is rejected
    with pytest.raises(TypeError):
        reg.load_features()


def test_feature_config_plugins_section_and_builtin_section():
    f = Fake()
    s = SimpleNamespace(plugins={"fake": {"enabled": True, "word": "yo"}})
    cfg = reg.feature_config(s, f)
    assert cfg.word == "yo" and f.enabled(cfg)
    assert not f.enabled(reg.feature_config(SimpleNamespace(plugins={}), f))
    raw = named("raw")
    assert reg.feature_config(SimpleNamespace(plugins={"raw": {"enabled": True}}), raw) == {"enabled": True}
    assert raw.enabled({"enabled": True}) and not raw.enabled({})

    class Sec(Feature):
        name = "sec"
        config_section = "sec"

    assert reg.feature_config(SimpleNamespace(sec=Cfg(enabled=True)), Sec()).enabled
    with pytest.raises(ValueError):
        reg.feature_config(SimpleNamespace(plugins={"fake": {"enabled": "maybe-not"}}), f)


def test_overrides_detects_defaults():
    assert overrides(Fake(), "commands") and not overrides(named("n"), "commands")


# --- wiring slots ------------------------------------------------------------------------------


def make_app(plugins=None, tmp_path=None) -> App:
    settings = SimpleNamespace(
        plugins=plugins if plugins is not None else {"fake": {"enabled": True, "word": "yo"}},
        routines=SimpleNamespace(timezone="Europe/Berlin"),
        data_dir=tmp_path,
    )
    return App(settings, SimpleNamespace(channels={}), {})


def test_build_skips_disabled_unavailable_and_broken():
    class Off(Fake):
        name = "off"

    class Gone(Fake):
        name = "gone"

        def build(self, ctx, cfg):
            return None

    class Bad(Fake):
        name = "bad"

        def build(self, ctx, cfg):
            raise RuntimeError("x")

    for cls in (Fake, Off, Gone, Bad):
        reg.register(cls)
    plugins = {n: {"enabled": True, "word": "hi"} for n in ("fake", "gone", "bad")}
    app = make_app({**plugins, "off": {"enabled": False}})
    loop.build_features(app)
    assert [a.feature.name for a in app.features] == ["fake"]
    assert app.features[0].service == {"word": "hi"} and app.fragments == ["FAKE PROMPT"]
    assert app.feature_ctx.get("fake") == {"word": "hi"} and app.feature_ctx.get("gone") is None


def test_no_features_changes_nothing():
    app = make_app({})
    loop.build_features(app)
    inner = lambda key: ({}, [])  # noqa: E731
    assert app.features == [] and app.fragments == []
    assert loop.chain_turn_servers(app, inner) is inner
    assert loop.feature_servers(app, {"a": 1}) == {"a": 1}


def built(tmp_path=None) -> tuple[App, Fake]:
    f = reg.register(Fake)
    app = make_app()
    loop.build_features(app)
    return app, f


def test_servers_and_turn_chain():
    app, _ = built()
    assert loop.feature_servers(app, {"fake": "builtin"}) == {"fake": "builtin"}  # clash keeps built-in
    assert loop.feature_servers(app, {})["fake"] == ("srv", ["mcp__fake__t"])
    app.own_key = lambda key: ("app", "owner")
    chained = loop.chain_turn_servers(app, lambda key: ({"tasks": 1}, ["t"]))
    servers, names = chained("routine:x")
    assert servers == {"tasks": 1, "fake_turn": "routine:x"} and names == ["t", "mcp__fake_turn__t"]
    assert loop.chain_turn_servers(app, None)("app:1")[0] == {"fake_turn": "app:1"}


def test_router_collectors_doctor_and_started(monkeypatch):
    from personal_claude_assistant.routines import collectors

    monkeypatch.setattr(collectors, "REGISTRY", dict(collectors.REGISTRY))
    app, f = built()
    router = SimpleNamespace(commands={}, incoming_hooks=[], reply_hooks=[])
    loop.router_contributions(app, router)
    assert "fake" in router.commands and len(router.incoming_hooks) == len(router.reply_hooks) == 1
    router.commands["fake"] = "mine"
    loop.router_contributions(app, router)
    assert router.commands["fake"] == "mine"  # a clash keeps the existing command
    routines = SimpleNamespace(base_ctx=SimpleNamespace(extra={}))
    loop.collector_extras(app, routines)
    assert routines.base_ctx.extra["fake"] == {"word": "yo"} and "fake_line" in collectors.REGISTRY
    doctor = SimpleNamespace(checks={})
    loop.doctor_contributions(app, doctor)
    assert "Fake" in doctor.checks
    app.agent = "agent"
    loop.started_features(app)
    assert f.started_with == "agent"


async def test_background_and_close_order():
    app, f = built()
    order: list[str] = []

    class Second(Fake):
        name = "second"

        async def close(self):
            order.append("second")

    first_close = f.close

    async def close_first():
        order.append("fake")
        await first_close()

    f.close = close_first
    second = Second()
    app.features.append(loop.ActiveFeature(second, None))
    app.stop = asyncio.Event()
    started = []

    def bg(app_, coro, name):
        started.append(name)
        app_.background.append(asyncio.create_task(coro, name=name))

    loop.start_feature_tasks(app, bg)
    await asyncio.sleep(0.01)
    assert started == ["fake-0", "second-0"] and f.ran.is_set()
    app.stop.set()
    await asyncio.gather(*app.background)
    await loop.close_features(app)
    assert order == ["second", "fake"] and f.closed  # reverse build order


async def test_api_routes_mount_with_auth(tmp_path):
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from personal_claude_assistant.app_api.api import app_api_router
    from personal_claude_assistant.app_api.devices import DeviceStore

    f = Fake()
    api = FastAPI()
    channel = SimpleNamespace(user_id="u", ready=True, log=SimpleNamespace(secret=lambda: b"k"))
    devices = DeviceStore(tmp_path / "app.db")
    router = app_api_router(channel, devices, extra_routes=[f.api_routes])
    api.include_router(router)
    assert "/api/v1/fake" in {r.path for r in router.routes}
    async with AsyncClient(transport=ASGITransport(app=api), base_url="http://t") as c:
        assert (await c.get("/api/v1/fake")).status_code == 401  # same device auth as the built-in routes


def test_core_does_not_import_tts_package():
    """Core is feature-agnostic: no module under core/ may import a feature package such as tts."""
    import pathlib
    import re

    core = pathlib.Path(__file__).parents[1] / "src" / "personal_claude_assistant" / "core"
    pat = re.compile(
        r"^\s*(from\s+(\.\.|personal_claude_assistant\.)tts\b|import\s+personal_claude_assistant\.tts)", re.M
    )
    bad = [p.name for p in core.glob("*.py") if pat.search(p.read_text())]
    assert not bad, bad


@pytest.mark.parametrize(
    ("name", "shared"),
    [("expenses", 1), ("jokes", 1), ("parking", 0), ("us", 1), ("connections", 0), ("backup", 0)],
)
def test_builtin_feature_registered(name, shared, monkeypatch):
    monkeypatch.undo()  # the autouse fixture emptied the registry; use the real one
    from personal_claude_assistant.instances.shared import FEATURES

    features = reg.load_features()
    assert name in [f.name for f in features] or name in reg.share_points(features)
    if shared:
        assert name in reg.share_points(features) and name in FEATURES


def test_every_builtin_feature_closes_asynchronously(monkeypatch):
    """Shutdown awaits `close()`: a plain method still runs, but the await then fails and every stop logs
    "close failed" with a traceback."""
    import inspect

    monkeypatch.undo()  # the real registry
    plain = [f.name for f in reg.load_features() if not inspect.iscoroutinefunction(f.close)]
    assert plain == []
