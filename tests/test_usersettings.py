"""Settings from chat (usersettings/): catalog tiers, server set + overlay + restart hint, the phone command
round-trip, user-role limits, Undo, deep links, the fast path and the tools."""

from __future__ import annotations

import json

import pytest
from fakes import FakeChannel

from personal_claude_assistant.config import Settings, load_settings
from personal_claude_assistant.connections.commands import DONE, FAILED, UNREACHABLE, Outcome
from personal_claude_assistant.core.actions import ActionRegistry, set_registry
from personal_claude_assistant.fastpath import settings_intent
from personal_claude_assistant.fastpath.service import FastPath
from personal_claude_assistant.instances import overrides
from personal_claude_assistant.usersettings import catalog
from personal_claude_assistant.usersettings.feature import overview
from personal_claude_assistant.usersettings.reply import register_handlers
from personal_claude_assistant.usersettings.service import OFFLINE, OK, REFUSED, SettingsService


@pytest.fixture(autouse=True)
def actions_registry():
    set_registry(ActionRegistry())
    yield
    set_registry(None)


class FakeTts:
    def __init__(self) -> None:
        self.modes: dict[str, str] = {}

    def mode(self, chat: str) -> str:
        return self.modes.get(chat, "voice")

    def set_mode(self, chat: str, mode: str) -> None:
        self.modes[chat] = mode


class FakePhone:
    """CommandQueue stand-in: applies `settings.set` to `values` like the app does and acks."""

    def __init__(self, online: bool = True) -> None:
        self.online = online
        self.values: dict[str, object] = {"voice.autoplay": True, "theme.mode": "system"}
        self.sent: list[tuple[str, dict]] = []

    async def send(self, kind, payload, *, timeout, persist=False):
        self.sent.append((kind, payload))
        if not self.online:
            return Outcome(UNREACHABLE, "c1")
        if kind == "settings.get":
            return Outcome(
                DONE, "c1", {"ok": True, "values": {k: self.values.get(k) for k in payload["keys"]}}
            )
        if payload["key"] == "bad":
            return Outcome(FAILED, "c1", {"ok": False, "error": "not allowed"})
        old = self.values.get(payload["key"])
        self.values[payload["key"]] = payload["value"]
        return Outcome(DONE, "c1", {"ok": True, "key": payload["key"], "value": payload["value"], "old": old})


class FakeAudit:
    def __init__(self) -> None:
        self.rows: list[tuple] = []

    def record(self, actor, action, target="", detail=None, result=""):
        self.rows.append((actor, action, target, detail, result))


def make(tmp_path, role="admin", phone=None, restart=None, active=("tts", "notes", "learning")):
    s = Settings()
    s.base_dir = tmp_path
    s.instance.role = role
    s.instance.admin_name = "Alex"
    return SettingsService(
        s,
        active=set(active),
        tts=FakeTts(),
        commands=phone if phone is not None else FakePhone(),
        notice_file=tmp_path / "app_settings.json",
        audit=FakeAudit(),
        restart=restart,
    )


# ---- catalog --------------------------------------------------------------------------------------


def test_catalog_tiers_and_schema():
    c = catalog.counts()
    assert c["change"] >= 15 and c["ask"] >= 5 and c["refer"] >= 15
    for s in catalog.CATALOG.values():
        assert s.tier in ("change", "ask", "refer") and s.side in ("app", "server")
        if s.tier == "refer":
            assert s.kind == "none" or s.reason or s.admin_only
        if s.store == "overlay":
            assert s.target and (s.restart or s.key == "interests.small_talk")  # that one applies live
    # security / privacy settings are never changeable
    for key in ("pairing", "location.sharing", "health.connect", "connections.mail", "agent.budget",
                "us.partner_location", "notifications.permission"):  # fmt: skip
        assert catalog.get(key).tier == "refer"
    assert catalog.get("voice.replies").tier == "change"
    assert catalog.get("app.language").tier == "ask"


def test_check_values():
    g = catalog.get
    assert catalog.check(g("voice.autoplay"), "aus") is False
    assert catalog.check(g("voice.replies"), "OFF") == "off"
    assert catalog.check(g("notifications.quiet"), "22:00 - 7:00".replace(" ", "")) == "22:00-07:00"
    assert catalog.check(g("notifications.quiet"), "off") == ""
    assert catalog.check(g("notifications.digests"), "18:30, 12:30") == ["12:30", "18:30"]
    assert catalog.check(g("briefing.weekdays"), "7.30") == "07:30"
    assert catalog.check(g("learning.quiz_per_day"), "3") == 3
    for key, bad in (("theme.mode", "pink"), ("briefing.weekdays", "25:00"), ("learning.quiz_per_day", 9),
                     ("voice.speed", "fast"), ("pairing", "x")):  # fmt: skip
        with pytest.raises(ValueError):
            catalog.check(g(key), bad)


def test_find_by_name():
    assert catalog.find("Sprachausgabe")[0].key == "voice.replies"
    assert catalog.find("dark mode")[0].key == "theme.mode"
    assert catalog.find("text-to-speech")[0].key == "voice.replies"
    assert catalog.find("zzz") == []


def test_deep_links_and_paths():
    s = catalog.get("voice.replies")
    assert s.link == "jarvis://open/notifications/voice"
    assert s.path("de") == "Mehr → Einstellungen → Benachrichtigungen → Gesprochene Antworten"
    assert catalog.get("connections.calendar").link == "jarvis://open/connections/calendar"
    assert catalog.get("health.write_workouts").link == "jarvis://open/health/training"
    assert catalog.get("theme.mode").link == "jarvis://open/appearance/theme"


def test_overlay_validator_accepts_catalog_keys(tmp_path):
    vals = overrides.set_values(
        tmp_path, {"routines.briefing.weekdays": "7:15", "fastpath.intents.settings": False}
    )
    assert vals == {"fastpath.intents.settings": False, "routines.briefing.weekdays": "07:15"}
    with pytest.raises(ValueError):
        overrides.set_values(tmp_path, {"agent.workspace": "/tmp"})
    # merged at load
    (tmp_path / "config.yaml").write_text("routines:\n  briefing:\n    weekdays: '08:00'\n")
    loaded = load_settings(tmp_path / "config.yaml")
    assert loaded.routines.briefing.weekdays == "07:15" and loaded.fastpath.intents.settings is False


# ---- service --------------------------------------------------------------------------------------


async def test_server_live_tts_and_notice(tmp_path):
    svc = make(tmp_path)
    ch = await svc.set(catalog.get("voice.replies"), "off", "app:u1")
    assert ch.ok and ch.old == "voice" and ch.new == "off" and not ch.restart
    assert svc.tts.mode("app:u1") == "off"
    ch = await svc.set(catalog.get("notifications.quiet"), "22:00-07:00")
    assert ch.ok and ch.old == "" and ch.new == "22:00-07:00"
    ch = await svc.set(catalog.get("notifications.digests"), "18:30")
    assert ch.new == ["18:30"]
    data = json.loads((tmp_path / "app_settings.json").read_text())
    assert data["quiet"] == "22:00-07:00" and data["digests"] == ["18:30"]
    assert svc.audit.rows == []  # live, not admin-visible


async def test_server_overlay_restart_and_audit(tmp_path):
    svc = make(tmp_path)
    ch = await svc.set(catalog.get("journal.enabled"), "on")
    assert ch.ok and ch.old is False and ch.new is True and ch.restart and not ch.had_override
    assert overrides.load(tmp_path) == {"notes.journal_enabled": True}
    assert svc.audit.rows[0][1] == "settings.set" and svc.audit.rows[0][3] == {
        "key": "notes.journal_enabled",
        "value": True,
    }
    ch = await svc.set(catalog.get("journal.enabled"), "off", remove_override=True, actor="undo")
    assert ch.ok and overrides.load(tmp_path) == {} and not ch.restart


async def test_tiers_enforced(tmp_path):
    svc = make(tmp_path)
    assert (await svc.set(catalog.get("pairing"), "x")).state == REFUSED
    assert (await svc.set(catalog.get("app.language"), "de")).state == REFUSED  # ask: needs confirmation
    assert (await svc.set(catalog.get("app.language"), "de", confirmed=True)).ok
    assert (await svc.set(catalog.get("theme.mode"), "pink")).state == "invalid"
    off = make(tmp_path, active=())
    assert (await off.set(catalog.get("voice.replies"), "off")).state == "unavailable"


async def test_user_role_restrictions(tmp_path):
    svc = make(tmp_path, role="user")
    s = catalog.get("feature.jokes")
    assert svc.effective_tier(s) == "refer"
    ch = await svc.set(s, "off", confirmed=True)
    assert ch.state == REFUSED and "Alex" in ch.message
    assert (await svc.set(catalog.get("briefing.weekdays"), "07:00")).ok  # user-level
    admin = make(tmp_path)
    assert admin.effective_tier(s) == "ask"
    assert "jokes" in overview(admin) and "Only you" in overview(svc)


async def test_app_command_round_trip(tmp_path):
    phone = FakePhone()
    svc = make(tmp_path, phone=phone)
    ch = await svc.set(catalog.get("voice.autoplay"), "off")
    assert ch.ok and ch.old is True and ch.new is False
    assert phone.sent[-1] == ("settings.set", {"key": "voice.autoplay", "value": False})
    got = await svc.get(catalog.get("theme.mode"))
    assert got.ok and got.new == "system" and phone.sent[-1][0] == "settings.get"
    phone.online = False
    ch = await svc.set(catalog.get("theme.mode"), "dark")
    assert ch.state == OFFLINE
    nolink = make(tmp_path)
    nolink.commands = None
    assert (await nolink.set(catalog.get("theme.mode"), "dark")).state == OFFLINE


# ---- replies, Undo, ask, restart ---------------------------------------------------------------


async def test_change_card_with_undo(tmp_path):
    svc = make(tmp_path)
    ch_ = FakeChannel("app")
    register_handlers(svc, {"app": ch_})
    from personal_claude_assistant.usersettings.reply import post_change

    change = await svc.set(catalog.get("voice.replies"), "off", "app:u1")
    text = await post_change(svc, ch_, "u1", change, "en", "app:u1")
    assert text.startswith("⚙ Set Spoken replies (text-to-speech) to off; undo?")
    _, labels, card, _ = ch_.actions[-1]
    assert labels == ["undo"]
    assert card.buttons[-1].url == "jarvis://open/notifications/voice"
    await ch_.on_action("undo")
    assert svc.tts.mode("app:u1") == "voice"
    assert "again" in ch_.sent[-1].text


async def test_discord_gets_path_not_link(tmp_path):
    from personal_claude_assistant.usersettings.reply import post_change

    svc = make(tmp_path)
    d = FakeChannel("discord")
    change = await svc.set(catalog.get("voice.replies"), "off", "discord:c")
    text = await post_change(svc, d, "c", change, "de", "discord:c")
    assert "Mehr → Einstellungen → Benachrichtigungen" in text
    assert all(not b.url for b in d.actions[-1][2].buttons)


async def test_overlay_undo_and_restart_button(tmp_path):
    from personal_claude_assistant.usersettings.reply import post_change

    restarts = []
    svc = make(tmp_path, restart=lambda: restarts.append(1) or "Restarting…")
    ch_ = FakeChannel("app")
    register_handlers(svc, {"app": ch_})
    change = await svc.set(catalog.get("briefing.weekdays"), "07:00")
    text = await post_change(svc, ch_, "u1", change, "en", "app:u1")
    assert "after a restart" in text
    assert ch_.actions[-1][1] == ["undo", "restart"]
    await ch_.on_action("restart")
    assert restarts == [1]
    # a user-role instance gets no restart button
    user = make(tmp_path, role="user", restart=lambda: "x")
    change = await user.set(catalog.get("briefing.weekends"), "09:00")
    await post_change(user, ch_, "u1", change, "en", "app:u1")
    assert ch_.actions[-1][1] == ["undo"]


async def test_ask_card_yes_applies(tmp_path):
    from personal_claude_assistant.usersettings.reply import post_ask

    phone = FakePhone()
    svc = make(tmp_path, phone=phone)
    ch_ = FakeChannel("app")
    register_handlers(svc, {"app": ch_})
    await post_ask(ch_, "u1", catalog.get("app.language"), "de", "en", "app:u1")
    assert ch_.actions[-1][1] == ["yes", "no"]
    await ch_.on_action("yes")
    assert phone.values["app.language"] == "de"


# ---- tools ----------------------------------------------------------------------------------------


async def test_tools(tmp_path):
    from personal_claude_assistant.usersettings.tools import NAMES, settings_tools

    svc = make(tmp_path)
    ch_ = FakeChannel("app")
    tools = {t.name: t for t in settings_tools(svc, ch_, "u1", "app:u1")}
    assert sorted(f"mcp__settings__{n}" for n in tools) == sorted(NAMES)
    listing = (await tools["settings_get"].handler({}))["content"][0]["text"]
    assert "voice.replies [server, change" in listing
    out = (await tools["settings_set"].handler({"key": "text-to-speech", "value": "off"}))["content"][0][
        "text"
    ]
    assert out.startswith("Done") and svc.tts.mode("app:u1") == "off"
    out = (await tools["settings_set"].handler({"key": "pairing", "value": "x"}))["content"][0]["text"]
    assert "Refer-only" in out and ch_.sent[-1].card.buttons[0].url == "jarvis://open/connections"
    out = (await tools["settings_where"].handler({"key": "location"}))["content"][0]["text"]
    assert "Connections → Location" in out
    out = (await tools["settings_set"].handler({"key": "nope", "value": "1"}))["content"][0]["text"]
    assert "Unknown setting" in out


# ---- fast path ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("Sprachausgabe aus", ("Sprachausgabe", False)),
        ("turn off voice replies", ("voice replies", False)),
        ("dark mode on", ("dark mode", True)),
        ("Schalte den Dunkelmodus an", ("Dunkelmodus", True)),
        ("enable the journal prompt", ("journal prompt", True)),
        ("is dark mode on?", None),
        ("what is the weather", None),
    ],
)
def test_fastpath_match(text, want):
    assert settings_intent.match(text) == want


async def test_fastpath_runs(tmp_path):
    svc = make(tmp_path)
    phone = svc.commands
    ch_ = FakeChannel("app")
    fp = FastPath({"settings", "lights"}, settings=svc, channels={"app": ch_})
    p = await fp.plan("Sprachausgabe aus", "app", "u1")
    assert p is not None and p.intent == "settings" and p.lang == "de"
    assert await p.run() == ""
    assert svc.tts.mode("app:u1") == "off" and ch_.actions[-1][1] == ["undo"]
    p = await fp.plan("dark mode on", "app", "u1")
    await p.run()
    assert phone.values["theme.mode"] == "dark"
    p = await fp.plan("light mode on", "app", "u1")
    await p.run()
    assert phone.values["theme.mode"] == "light"
    # unknown names, refer-only settings and chatter go to Claude
    assert await fp.plan("kitchen light off", "app", "u1") is None
    assert await fp.plan("location sharing off", "app", "u1") is None
    assert OK == "ok"
