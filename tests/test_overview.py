# ruff: noqa: E501
"""On/off overview (`/status all`, overview_get) and automation_set_level (overview/)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fakes import FakeChannel

from personal_claude_assistant.core import actions as act
from personal_claude_assistant.core import autonomy as au
from personal_claude_assistant.core.autonomy import ActionKind, Policy, register_kind
from personal_claude_assistant.core.feature_labels import feature_group, feature_label
from personal_claude_assistant.core.usage_gate import UsageGate, set_usage_gate
from personal_claude_assistant.instances import overrides
from personal_claude_assistant.overview import service
from personal_claude_assistant.overview.levels_chat import LevelChanger, parse_level, resolve_kind
from personal_claude_assistant.overview.service import Sources


def nop(p):
    return None


@pytest.fixture(autouse=True)
def clean():
    saved = dict(au._KINDS)
    au._KINDS.clear()
    act.set_registry(act.ActionRegistry())
    set_usage_gate(UsageGate(lambda: (None, None), 90))
    register_kind(
        ActionKind("kitchen.shopping_add", True, "silent", "tell", "Add to shopping list"), nop, nop
    )
    register_kind(ActionKind("todos.tidy", True, "tell", "ask", "Tidy old todos"), nop, nop)
    register_kind(ActionKind("money.pay_bill", True, "silent", "ask", "Pay a bill"), nop, nop)
    register_kind(
        ActionKind("mail.reply", True, "silent", "ask", "Send a reply", risks=("send_external",)), nop, nop
    )
    register_kind(ActionKind("kitchen.merge", False, "tell", "ask", "Merge stock"))
    yield
    au._KINDS.clear()
    au._KINDS.update(saved)
    act.set_registry(None)
    set_usage_gate(None)


class Audit:
    def __init__(self) -> None:
        self.rows: list = []

    def record(self, actor, action, target="", detail=None, result=""):
        self.rows.append((actor, action, target, detail))


def autonomy(**kw):
    return SimpleNamespace(policy=Policy(**kw), log=SimpleNamespace(audit=Audit()))


def sources(svc=None, active=("kitchen", "todos"), location=None, us=None, settings_svc=None):
    return Sources(
        all_features=lambda: ["kitchen", "todos", "smarthome", "routines", "backup"],
        active_features=lambda: set(active),
        autonomy=lambda: svc,
        settings_svc=lambda: settings_svc,
        location=lambda: location,
        us=lambda: us,
        instance="alex",
    )


# ---- labels ----------------------------------------------------------------------------------------


def test_shared_labels_and_groups():
    assert feature_label("smarthome") == "Smart home"
    assert feature_label("smarthome", "de") == "Smart Home"
    assert feature_label("plugins.my_thing") == "Plugin: my thing"
    assert feature_group("kitchen") == "Daily life" and feature_group("backup") == "System"
    from personal_claude_assistant.admin_console import views

    assert views.feature_label("kitchen") == "Kitchen and shopping"  # the admin console uses the shared map


# ---- features grouping -----------------------------------------------------------------------------


def test_features_grouped_with_counts():
    g = service.features_group(sources(), "en")
    assert g.summary == "2 on, 3 off"
    assert g.data["areas"]["Daily life"] == {"on": ["Kitchen and shopping"], "off": ["Morning briefing"]}
    assert g.data["areas"]["Home and travel"]["off"] == ["Smart home"]
    text = service.render_group(service.features_group(sources(), "de"), "de")
    assert "Alltag (1/2)" in text and "aus: Morgenbriefing" in text and "Funktionen: 2 an, 3 aus" in text


def test_short_overview_and_details():
    svc = autonomy()
    out = service.answer(sources(svc), "en")
    assert out.splitlines()[0] == "On/off overview · alex"
    assert "• Features: 2 on, 3 off" in out and "• Automations:" in out and "• Sharing:" in out
    assert "/status all <features" in out
    assert service.answer(sources(svc), "en", "automations").startswith("Automations:")
    assert "Unknown group" in service.answer(sources(svc), "en", "nope")
    assert service.answer(sources(svc), "de").startswith("An/Aus-Übersicht")
    assert service.answer(sources(svc), "de", "funktionen").startswith("Funktionen:")


# ---- automations -----------------------------------------------------------------------------------


def test_automation_levels_caps_and_state():
    svc = autonomy(levels={"kitchen.shopping_add": "silent", "todos.tidy": "off"})
    g = service.automations_group(sources(svc), "en")
    by = {k["name"]: k for k in g.data["kinds"]}
    assert by["kitchen.shopping_add"]["level"] == "silent"
    assert by["todos.tidy"]["level"] == "off"
    assert by["money.pay_bill"]["level"] == "off" and by["money.pay_bill"]["cap"] == "off"  # hard-never
    assert by["mail.reply"]["level"] == "ask" and by["mail.reply"]["cap"] == "ask"
    assert by["kitchen.merge"]["cap"] == "ask"  # no inverse
    assert "Add to shopping list (kitchen.shopping_add): silent" in g.lines
    assert any("Pay a bill" in line and "max off" in line for line in g.lines)
    assert not g.data["paused"] and g.summary.startswith("3 of 5 active, 2 off")


def test_kill_switch_usage_deferral_and_lowered():
    class Log:
        def count(self, *a):
            return 3

        def approval_streak(self, *a):
            return 0

    svc = autonomy(kill_switch=True, log=Log())
    set_usage_gate(UsageGate(lambda: (93.0, None), 90))
    g = service.automations_group(sources(svc), "en")
    assert g.data["paused"] and g.data["usage"]["deferring"]
    assert g.lines[0].startswith("PAUSED") and "5-hour window at 93.0%" in g.lines[1]
    assert "paused" in g.summary and "waiting for 5h reset" in g.summary
    assert any("lowered after undos" in line for line in g.lines)
    de = service.automations_group(sources(svc), "de")
    assert "PAUSIERT" in de.lines[0] and "wartet auf 5h-Reset" in de.summary


def test_automations_unavailable_without_autonomy():
    assert service.automations_group(sources(None), "en").summary == "not available"


# ---- settings and sharing --------------------------------------------------------------------------


def test_settings_group_only_server_bools(tmp_path):
    from personal_claude_assistant.config import Settings
    from personal_claude_assistant.usersettings.service import SettingsService

    s = Settings()
    s.base_dir = tmp_path
    svc = SettingsService(s, active={"notes", "learning"})
    g = service.settings_group(sources(settings_svc=svc), "en")
    assert g.data["available"] and g.data["on"] + g.data["off"] >= 3
    assert any(line.startswith("Daily journal prompt:") for line in g.lines)
    assert not any("Spoken replies" in line for line in g.lines)  # not an on/off kind
    assert not any(line.startswith("Jokes") for line in g.lines)  # feature toggles live in Features
    assert service.settings_group(sources(), "de").summary == "nicht verfügbar"


class FakePresence:
    def __init__(self, share=True, paused=False, state="home", eta=None):
        self._a = {"share": share, "me": {"state": state, "eta_min": eta, "paused": paused}, "partner": None}

    def api(self):
        return self._a


def test_sharing_states():
    loc = SimpleNamespace(is_paused=lambda: False)
    us = SimpleNamespace(presence=FakePresence(eta=20, state="on_the_way"))
    g = service.sharing_group(sources(location=loc, us=us), "en")
    assert g.data == {"location": "on", "presence": "on", "partner_sees": "on_the_way"}
    assert g.summary == "location on, presence on"
    assert "partner sees: on the way · ~20 min; never places" in g.lines[1]
    paused = SimpleNamespace(presence=FakePresence(paused=True))
    g = service.sharing_group(sources(location=SimpleNamespace(is_paused=lambda: True), us=paused), "de")
    assert g.summary == "Standort pausiert, Anwesenheit pausiert" and "sieht 'pausiert'" in g.lines[1]
    g = service.sharing_group(sources(us=SimpleNamespace(presence=FakePresence(share=False))), "en")
    assert g.data["location"] == "off" and g.data["presence"] == "off" and g.data["partner_sees"] is None
    assert service.sharing_group(sources(), "en").data["presence"] == "off"


# ---- automation_set_level --------------------------------------------------------------------------


def changer(tmp_path, svc, ch=None):
    return LevelChanger(lambda: svc, tmp_path, "alex", {"app": ch} if ch else {}, "Sam")


def test_parse_level_and_resolve_kind():
    assert parse_level("Aus") == "off" and parse_level("nachfragen") == "ask" and parse_level("bogus") == ""
    assert resolve_kind("kitchen.shopping_add")[0].name == "kitchen.shopping_add"
    assert resolve_kind("shopping list")[0].name == "kitchen.shopping_add"
    k, cands = resolve_kind("kitchen")
    assert k is None and {c.name for c in cands} == {"kitchen.shopping_add", "kitchen.merge"}
    assert resolve_kind("zzz") == (None, [])


async def test_set_level_applies_persists_and_undo(tmp_path):
    svc = autonomy()
    ch = FakeChannel("app")
    c = changer(tmp_path, svc, ch)
    text = await c.set_level("shopping list", "silent", channel=ch, chat_id="u1")
    assert "now silent (was do + tell)" in text
    assert svc.policy.level_of("kitchen.shopping_add") == "silent"
    assert overrides.load(tmp_path)["autonomy.levels"] == {"kitchen.shopping_add": "silent"}
    assert svc.log.audit.rows[-1][1:3] == ("autonomy.levels", "alex")
    _, labels, card, _ = ch.actions[-1]
    assert labels == ["undo"] and card.buttons[0].label == "Undo"
    await ch.on_action("undo")  # the durable Undo restores "no override"
    assert svc.policy.level_of("kitchen.shopping_add") == "tell"
    assert "autonomy.levels" not in overrides.load(tmp_path)
    assert ch.sent[-1].text == "Level restored."
    assert "now do + tell" in await c.set_level("kitchen.shopping_add", "tell")  # explicit override differs
    assert "already" in await c.set_level("kitchen.shopping_add", "tell")


async def test_set_level_german_words(tmp_path):
    svc = autonomy()
    text = await changer(tmp_path, svc).set_level("todos.tidy", "aus", lang="de")
    assert "jetzt aus (vorher fragen)" in text and svc.policy.level_of("todos.tidy") == "off"


async def test_set_level_respects_caps_and_hard_never(tmp_path):
    svc = autonomy()
    c = changer(tmp_path, svc)
    pay = await c.set_level("money.pay_bill", "ask")
    assert "can't go above off" in pay and "paying is never fully automatic" in pay
    assert "money.pay_bill" not in svc.policy.levels
    mail = await c.set_level("mail.reply", "silent")
    assert "can't go above ask first" in mail and "sending to other people" in mail
    assert "can't be undone" in await c.set_level("kitchen.merge", "tell")
    assert "can't go above do + tell" in await c.set_level("todos.tidy", "silent")
    assert svc.policy.levels == {} and "autonomy.levels" not in overrides.load(tmp_path)
    assert "Unknown level" in await c.set_level("todos.tidy", "loud")
    assert (await c.set_level("kitchen", "off")).startswith("Which one?")


async def test_refusals_point_to_admin_app(tmp_path):
    svc = autonomy()
    ch = FakeChannel("app")
    c = changer(tmp_path, svc, ch)
    other = await c.set_level("todos.tidy", "off", instance="sam", channel=ch, chat_id="u1")
    assert "admin app: People -> sam" in other and "Ask Sam" in other
    assert svc.policy.levels == {} and ch.sent[-1].text == other
    feat = await c.set_level("mail triage", "off", channel=ch, chat_id="u1")
    assert "admin only" in feat and "People" in feat and svc.policy.levels == {}
    de = await c.set_level("mail_triage", "off", lang="de")
    assert "Admin" in de and "Funktionen" in de
    assert "not available" in await changer(tmp_path, None).set_level("todos.tidy", "off")


async def test_feature_command(tmp_path):
    from personal_claude_assistant.config import Settings
    from personal_claude_assistant.overview.feature import OverviewFeature

    f = OverviewFeature()
    s = Settings()
    s.base_dir = tmp_path
    ctx = SimpleNamespace(settings=s, channels={}, active=[], get=lambda n: None)
    f.build(ctx, s.overview)
    f._all = ["kitchen", "backup"]
    f.lang = lambda: "en"
    out = await f.commands()["overview"](None, "features")
    assert out.startswith("Features: 1 on, 2 off") and "Kitchen and shopping" in out


async def test_status_all_routes_to_overview():
    from personal_claude_assistant.core.router import Router

    calls = []

    async def overview(msg, arg):
        calls.append(arg)
        return "OV"

    r = Router.__new__(Router)
    r.commands = {"overview": overview}
    r.agent = SimpleNamespace(status=lambda key: "AGENT")
    msg = SimpleNamespace(session_key="k")
    assert await r._cmd_status(msg, "all sharing") == "OV" and calls == ["sharing"]
    assert await r._cmd_status(msg, "alles") == "OV"
    assert await r._cmd_status(msg, "") == "AGENT"
