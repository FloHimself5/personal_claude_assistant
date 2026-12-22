"""Notifications v2: kinds and tiers, quiet hours and digests, progress entries, plain-words approvals,
silent Discord copies, deep links and language tables."""

from datetime import UTC, datetime

import pytest
from fakes import DtClock as Clock

from personal_claude_assistant.channels.app_ch import AppChannel
from personal_claude_assistant.channels.app_log import AppLog
from personal_claude_assistant.config import NoticeConfig, Settings
from personal_claude_assistant.core.interfaces import AppContext, Notice, OutgoingMessage
from personal_claude_assistant.core.notice import (
    DEFAULT_TIER,
    KINDS,
    LANGUAGES,
    OPEN_TARGETS,
    TEXTS,
    importance_of,
    ladder,
    make_notice,
    t,
    tagged,
    valid_open,
)
from personal_claude_assistant.core.noticegate import NoticeGate
from personal_claude_assistant.core.notify import Notify
from personal_claude_assistant.delegation.phrasing import (
    approval_detail,
    approval_options,
    approval_text,
    clean,
    decision_for,
    progress_state,
    result_title,
)
from personal_claude_assistant.main import _make_notify
from personal_claude_assistant.warnings.service import WarningsService

UTC = UTC


def at(hhmm: str, day: int = 10) -> datetime:
    h, m = hhmm.split(":")
    return datetime(2026, 12, day, int(h), int(m), tzinfo=UTC)


class Fake:
    """A channel that records messages (and the notice of each)."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.message_limit = 2000
        self.sent: list[OutgoingMessage] = []
        self.actions: list[tuple[str, list[str], Notice | None]] = []
        self.progress_calls: list[tuple] = []

    async def send(self, msg):
        self.sent.append(msg)
        return [f"{self.name}{len(self.sent)}"]

    async def send_actions(
        self, chat_id, text, actions, on_action, timeout=86400, once=False, notice=None, **kw
    ):
        self.actions.append((text, list(actions), notice))
        return [f"{self.name}a{len(self.actions)}"]

    async def wait_ready(self):
        return None


# ---- kinds, tiers, ladder, deep links ---------------------------------------------------------------


def test_every_kind_has_a_default_tier():
    assert set(DEFAULT_TIER) == set(KINDS)
    assert DEFAULT_TIER["needs_you"] == DEFAULT_TIER["time_critical"] == DEFAULT_TIER["safety"] == "act_now"
    assert DEFAULT_TIER["conversation"] == "for_you"
    assert {DEFAULT_TIER[k] for k in ("report", "nudge", "progress")} == {"whenever"}


def test_make_notice_validates_and_defaults():
    n = make_notice("time_critical", open="today")
    assert (n.kind, n.tier, n.open) == ("time_critical", "act_now", "today")
    assert make_notice("report", "for_you").tier == "for_you"
    assert make_notice() is None  # legacy callers: nothing to say
    with pytest.raises(ValueError):
        make_notice("alert")
    assert importance_of(n) == "alert" and importance_of(make_notice("nudge")) == "normal"
    assert importance_of(make_notice("progress")) == "low" and importance_of(None) is None


def test_severity_ladder():
    assert ladder("safety") == ("safety", "act_now")
    assert ladder("error", actionable=True) == ("time_critical", "act_now")
    for level, actionable in (("error", False), ("limit", False), ("minor", False), ("selfcheck", True)):
        assert ladder(level, actionable=actionable) == ("report", "whenever")


def test_open_targets():
    assert all(valid_open(o) for o in (*OPEN_TARGETS, "task:j1"))
    assert not valid_open("task:") and not valid_open("settings")
    assert {"today", "learn", "money", "chat", "route"} <= set(OPEN_TARGETS)


async def test_tagged_alert_carries_kind_and_open():
    seen = []

    async def alert(text, actions=None, notice=None, **kw):
        seen.append((text, notice))

    await tagged(alert, "time_critical", open="today")("Dentist in 60 min")
    await tagged(alert, "nudge", open="learn")("Quiz")
    assert [(n.kind, n.tier, n.open) for _, n in seen] == [
        ("time_critical", "act_now", "today"),
        ("nudge", "whenever", "learn"),
    ]
    assert tagged(None, "nudge") is None

    async def old(text, actions=None):  # a sender that knows no notice keyword
        seen.append((text, None))

    await tagged(old, "nudge")("still works")
    assert seen[-1] == ("still works", None)


async def test_producers_set_their_kind(tmp_path):
    # brief: the briefing is a report that is for you and opens Today
    from personal_claude_assistant.routines.brief_service import BRIEF

    assert (BRIEF.kind, BRIEF.tier, BRIEF.open) == ("report", "for_you", "today")

    # security findings are safety
    from personal_claude_assistant.config import SecurityCheckConfig
    from personal_claude_assistant.core.feature import FeatureContext
    from personal_claude_assistant.security.feature import SecurityFeature

    class N:
        def __init__(self):
            self.calls = []

        async def send(self, text, actions=None, **kw):
            self.calls.append(kw)

    n = N()
    ctx = FeatureContext(settings=Settings(), channels={}, data_dir=tmp_path, notify=n)
    svc = SecurityFeature().build(ctx, SecurityCheckConfig())
    from personal_claude_assistant.core.interfaces import Card

    await svc.post("finding", {}, Card(title="x"))
    assert n.calls[0]["kind"] == "safety" and n.calls[0]["open"] == "chat"

    # partner messages are conversation, night shift / mail reports are report
    from personal_claude_assistant.messages.service import MessageService
    from personal_claude_assistant.messages.store import MessageStore

    posts = []

    async def post(text, actions=None, **kw):
        posts.append(kw)
        return ["1"]

    a = MessageService(MessageStore(tmp_path / "m.db"), "alex", {"alex": "Alex", "sam": "Sam"}, post)
    b = MessageService(MessageStore(tmp_path / "m.db"), "sam", {"alex": "Alex", "sam": "Sam"}, post)
    a.send("sam", "Dinner at 7?")
    await b.poll_once()
    assert posts and posts[0]["kind"] == "conversation" and posts[0]["open"] == "chat"


async def test_warnings_route_by_severity(tmp_path):
    from personal_claude_assistant.config import WarningsConfig
    from personal_claude_assistant.warnings.service import Alert

    sent: list[str] = []

    async def severe(text):
        sent.append("safety:" + text[:3])

    async def minor(text):
        sent.append("report:" + text[:3])

    class KV:
        d: dict = {}

        def get(self, k):
            return self.d.get(k)

        def set(self, k, v):
            self.d[k] = v

    svc = WarningsService(WarningsConfig(notify_severity="minor"), KV(), None, severe)
    svc.send_minor = minor
    now = datetime.now(UTC)

    async def fetch():
        return [
            Alert("a1", "wind", "severe", "Storm", now, None),
            Alert("a2", "wind", "minor", "Breeze", now, None),
        ]

    svc.fetch = fetch
    svc._now = lambda: now
    await svc.tick()
    assert sorted(x.split(":")[0] for x in sent) == ["report", "safety"]


# ---- quiet hours, digests, morning hook -------------------------------------------------------------


def gate(tmp_path, now="12:00", quiet="22:00-07:00", digests=("12:30", "18:30")):
    clock = Clock(at(now))
    g = NoticeGate(tmp_path / "notices.db", quiet, list(digests), UTC, "de", clock)
    return g, clock


def test_quiet_hours_hold_everything_but_safety_and_approvals(tmp_path):
    g, clock = gate(tmp_path, "23:10")
    held = {
        k: g.consider(f"{k} text", make_notice(k))
        for k in ("time_critical", "conversation", "report", "nudge", "safety", "needs_you")
    }
    assert held == {
        "time_critical": True,
        "conversation": True,
        "report": True,
        "nudge": True,
        "safety": False,
        "needs_you": False,
    }
    assert not g.consider("job 1: reading", make_notice("progress"))  # progress never buzzes, never waits
    assert not g.consider("old style", None)  # legacy callers pass through
    clock.now = at("12:00", 11)
    assert not g.consider("daytime reminder", make_notice("time_critical"))


def test_digest_collects_whenever_items_not_urgent_ones(tmp_path):
    g, _ = gate(tmp_path, "10:00")
    assert g.consider("Quiz: 1 word", make_notice("nudge"))
    assert g.consider("Mail: 3 new", make_notice("report"))
    assert not g.consider("Briefing", make_notice("report", "for_you"))  # for_you is not digested
    assert not g.consider("Reminder", make_notice("time_critical"))
    assert not g.consider("Quiz with buttons", make_notice("nudge"), has_actions=True)
    assert [line for _, line, _ in g.pending()] == ["Quiz: 1 word", "Mail: 3 new"]


async def test_digest_is_one_message_and_empty_digest_sends_nothing(tmp_path):
    g, clock = gate(tmp_path, "10:00")
    sent = []

    async def send(text, notice=None):
        sent.append((text, notice))

    clock.now = at("12:31")
    assert not await g.release(send)  # a digest time passed, nothing collected: nothing posted
    assert sent == []
    clock.now = at("13:00")
    g.consider("Quiz: 1 word", make_notice("nudge"))
    g.consider("Jokes: new one", make_notice("nudge"))
    assert not await g.release(send)  # same digest slot as before: wait for the next one
    clock.now = at("18:31")
    assert await g.release(send)
    text, notice = sent[0]
    assert len(sent) == 1 and "2 neue Meldungen" in text and "• Quiz: 1 word" in text
    assert notice.title == "Zusammenfassung" and notice.kind == "report" and notice.tier == "for_you"
    clock.now = at("18:45")
    assert not await g.release(send) and len(sent) == 1  # released items are gone


async def test_digest_language_and_overflow(tmp_path):
    g = NoticeGate(tmp_path / "n.db", "", ["12:30"], UTC, "en", Clock(at("09:00")))
    for i in range(14):
        g.consider(f"item {i}", make_notice("nudge"))
    title, body = g.digest_text(g.pending())
    assert title == "Digest" and body.startswith("14 new items") and "… and 2 more" in body
    assert g.digest_text([]) is None


async def test_held_night_items_reach_the_briefing_hook_not_the_digest(tmp_path):
    g, clock = gate(tmp_path, "23:00")
    g.consider("Reminder: call Sam", make_notice("time_critical"))
    g.consider("Night shift: 3 commits", make_notice("report"))
    sent = []

    async def send(text, notice=None):
        sent.append(text)

    clock.now = at("06:00", 11)
    assert not await g.release(send)  # still quiet
    clock.now = at("07:05", 11)  # the briefing runs before the grace period ends
    assert g.morning_info() == ["Reminder: call Sam", "Night shift: 3 commits"]
    assert g.morning_info() == ["Reminder: call Sam", "Night shift: 3 commits"]  # a rerun shows them again
    clock.now = at("07:40", 11)
    assert not await g.release(send) and sent == []  # shown in the briefing: not repeated


async def test_unclaimed_night_items_are_released_after_quiet_hours(tmp_path):
    g, clock = gate(tmp_path, "23:00", digests=())
    g.consider("Reminder: call Sam", make_notice("time_critical"))
    sent = []

    async def send(text, notice=None):
        sent.append(text)

    clock.now = at("07:10", 11)
    assert not await g.release(send)
    clock.now = at("07:35", 11)
    assert await g.release(send) and "Reminder: call Sam" in sent[0]
    assert g.morning_info() is None


def test_gate_off_without_config(tmp_path):
    g = NoticeGate(tmp_path / "n.db", "", [], UTC, "de", Clock(at("23:30")))
    assert not g.active and not g.consider("x", make_notice("nudge"))


async def test_notify_send_holds_through_the_gate(tmp_path):
    d = Fake("discord")
    n = Notify({"discord": d}, "discord", lambda: {"discord": "1"})
    n.gate = NoticeGate(tmp_path / "n.db", "22:00-07:00", [], UTC, "de", Clock(at("23:00")))
    assert await n.send("Quiz", kind="nudge", open="learn") == []
    assert await n.send("Wasser!", kind="safety", open="today") != []
    assert [m.text for m in d.sent] == ["Wasser!"]
    assert d.sent[0].notice.kind == "safety" and d.sent[0].importance == "alert"
    assert d.sent[0].notice.open == "today"


def test_notice_config_defaults_and_validation():
    c = NoticeConfig()
    assert c.quiet == "" and c.digests == [] and c.language == "de" and c.vapid_subject
    assert NoticeConfig(quiet="22:00-07:00", digests=["12:30"]).quiet == "22:00-07:00"
    with pytest.raises(ValueError):
        NoticeConfig(quiet="late")
    with pytest.raises(ValueError):
        NoticeConfig(language="fr")


# ---- progress entries --------------------------------------------------------------------------------


async def test_progress_is_one_silent_entry_per_job(tmp_path):
    ch = AppChannel(AppLog(tmp_path / "a.db"), "owner")
    await ch.progress("owner", "j1", "Mail", "Liest Quellen", 3)
    await ch.progress("owner", "j1", "Mail", "Sortiert", 9)
    await ch.progress("owner", "j2", "Jobs", "Startet", 0)
    msgs = [ch.present(m) for m in ch.log.history("owner")]
    assert len(msgs) == 2  # one entry per job, updated in place
    first = msgs[0]
    assert first["kind"] == "progress" and first["importance"] == "low" and first["open"] == "task:j1"
    assert first["job"] == {"id": "j1", "agent": "Mail", "state": "Sortiert", "elapsed": 9, "done": False}
    assert first["tier"] == "whenever" and first["title"] == "Mail" and first["body"] == "Sortiert"
    await ch.progress("owner", "j1", "Mail", "Fertig", 12, done=True)
    assert ch.present(ch.log.history("owner")[0])["job"]["done"] is True


async def test_progress_never_reaches_discord_as_a_message(tmp_path):
    discord, app = Fake("discord"), AppChannel(AppLog(tmp_path / "a.db"), "owner")
    n = Notify({"discord": discord, "app": app}, "both", lambda: {"discord": "1", "app": "owner"})
    await n.fanout.progress("main", "j1", "Mail", "Startet", 0)
    await n.fanout.progress("main", "j1", "Mail", "Liest Quellen", 4)
    assert discord.sent == [] and len(app.log.history("owner")) == 1


# ---- approvals in plain words -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("tool", "inp", "title", "body"),
    [
        (
            "Bash",
            {"command": "rm -rf build && make all now"},
            "Mail möchte einen Befehl ausführen",
            "rm -rf build &&",
        ),
        (
            "Write",
            {"file_path": "/Users/x/work/notes/plan.md", "content": "..."},
            "Mail möchte eine Datei schreiben",
            "plan.md",
        ),
        ("Edit", {"file_path": "/a/b/c.py", "old_string": "x"}, "Mail möchte eine Datei ändern", "c.py"),
        (
            "mcp__mail__send_message",
            {"to": ["sam@example.com"], "subject": "Lunch?", "body": "..."},
            "Mail möchte eine E-Mail senden",
            "an sam@example.com · Lunch?",
        ),
        (
            "WebFetch",
            {"url": "https://www.example.org/a/b?q=1"},
            "Mail möchte eine Webseite abrufen",
            "example.org",
        ),
        ("mcp__kitchen__add_to_list", {"item": "milk"}, "Mail möchte add to list verwenden", "add to list"),
    ],
)
def test_approval_formatter_never_shows_raw_json(tool, inp, title, body):
    got_title, got_body = approval_text("Mail", tool, inp, "de")
    assert got_title == title and got_body.startswith(body)
    assert not any(c in got_title + got_body for c in '{}[]"')


def test_approval_texts_in_english_and_buttons():
    assert approval_text("Mail", "Bash", {"command": "ls -la"}, "en") == (
        "Mail wants to run a command",
        "ls -la",
    )
    assert list(approval_options("de")) == ["Erlauben", "Für diese Aufgabe erlauben", "Ablehnen"]
    assert list(approval_options("en")) == ["Allow", "Allow for this task", "Deny"]
    assert list(approval_options("de").values())[-1] == "deny"  # Deny is always there
    assert decision_for("Allow for this task", "de") == "allow_rest" and decision_for("???") == "deny"


LONG = "cd /srv/site && tar -czf /tmp/x.tgz . && curl -T /tmp/x.tgz https://up.example.org && rm -rf *.a *.b"


def test_long_command_is_marked_as_shortened_in_the_notification_and_whole_in_the_chat():
    for lang, word in (("en", "(shortened)"), ("de", "(gekürzt)")):
        _, body = approval_text("Dev", "Bash", {"command": LONG}, lang)
        assert body.startswith("cd /srv/site && tar") and body.endswith(word) and len(body) <= 90
        assert approval_detail("Bash", {"command": LONG}, lang) == f"```\n{LONG}\n```"
    assert approval_detail("Write", {"file_path": "/a/b.md"}, "en") == "b.md"


def test_command_detail_masks_secrets_and_shows_what_would_hide_text():
    cmd = "curl -H 'Authorization: Bearer abcdefgh12345678' x\nTOKEN=abc123456 run ```\u202egnp.exe"
    got = approval_detail("Bash", {"command": cmd}, "en")
    assert "abcdefgh1234" not in got and "abc123456" not in got and "\n" in got.strip("`\n")
    assert "<U+202E>" in got and got.count("```") == 2
    assert "5 more characters" in approval_detail("Bash", {"command": "x" * 20005}, "en")


async def test_whole_command_reaches_chat_inbox_and_task_status(tmp_path):
    import asyncio

    from test_bridge import build

    from personal_claude_assistant.app_api.inbox import card_items
    from personal_claude_assistant.delegation.live import Pending
    from personal_claude_assistant.tools.tasks import status_text

    app = AppChannel(AppLog(tmp_path / "app.db"), "owner")
    _ch, bridge, mgr, _ = build(tmp_path)
    bridge.channels["app"] = app
    bridge.lang = "en"
    job = mgr.store.create("a", "t", "app", "owner")
    mgr.live.queued(job)
    mgr.live.set_pending(job.id, Pending("approval", 0.0, tool="Bash", summary="x"))
    command = LONG + "\n" + "echo line; " * 60 + "\nrm last"
    task = asyncio.create_task(bridge.request_approval(job, "Bash", {"command": command}))
    await asyncio.sleep(0.05)
    (item,) = card_items(app)
    assert item["body"] == command and item["title"] == "A wants to run a command"
    (m,) = app.log.history("owner", None, 5)
    assert command in m["text"] and m["body"]["notice"]["body"].endswith("(shortened)")
    assert "rm last" in status_text(job, mgr.live.get(job.id))
    task.cancel()


def test_result_and_progress_wording():
    assert (
        result_title("Mail", "Sorted 12 mails [done] 🎉🎉. Two need you.", "en")
        == "Mail: Sorted 12 mails done"
    )
    assert result_title("Mail", "", "de", "failed") == "Mail: Aufgabe fehlgeschlagen"
    body = clean('First. Second {"a": 1}. Third.')
    assert body == "First. Second a: 1." or "{" not in body
    assert progress_state("reading search.md", "de") == "Liest search.md"
    assert progress_state("", "de") == "Arbeitet" and progress_state("list_messages", "en") == "List messages"


async def test_bridge_approval_and_question_are_notifications(tmp_path):
    from test_bridge import Chan, build  # noqa: F401  (fixtures of the bridge tests)

    ch, bridge, mgr, _ = build(tmp_path)
    bridge.lang = "de"
    job = mgr.store.create("a", "t", "fake", "D1")
    import asyncio

    task = asyncio.create_task(
        bridge.request_approval(job, "mcp__mail__send_message", {"to": "x@y.z", "subject": "Hi"})
    )
    await asyncio.sleep(0.01)
    _, text, opts, cb = ch.buttons[0]
    assert text == "A möchte eine E-Mail senden\nan x@y.z · Hi" and opts[-1] == "Ablehnen"
    await cb("Ablehnen")
    assert await task == "deny"


# ---- routing: silent Discord copy ----------------------------------------------------------------------


async def test_both_gives_discord_a_silent_copy(tmp_path):
    discord, app = Fake("discord"), AppChannel(AppLog(tmp_path / "a.db"), "owner")
    n = Notify({"discord": discord, "app": app}, "both", lambda: {"discord": "1", "app": "owner"})
    await n.send("Zeit zu gehen", kind="time_critical", open="route")
    assert discord.sent[0].notice.silent is True and discord.sent[0].notice.kind == "time_critical"
    (m,) = [app.present(x) for x in app.log.history("owner")]
    assert m["kind"] == "time_critical" and m["tier"] == "act_now" and m["open"] == "route"
    assert m["importance"] == "alert"

    await n.send("Ja?", {"Ja": _noop}, kind="needs_you", open="task:j1")  # buttons: same rule
    assert discord.actions[0][2].silent is True and discord.actions[0][2].open == "task:j1"

    await n.send("plain old message")  # no notice at all: Discord still gets a silent copy
    assert discord.sent[-1].notice.silent is True


async def _noop():
    return None


async def test_discord_only_is_not_silent(tmp_path):
    discord = Fake("discord")
    n = Notify({"discord": discord}, "discord", lambda: {"discord": "1"})
    await n.send("Zeit", kind="time_critical")
    assert not discord.sent[0].notice.silent


async def test_discord_channel_passes_silent_flag(tmp_path):
    from personal_claude_assistant.channels import discord_ch

    class Chan:
        def __init__(self):
            self.kw = []

        async def send(self, content=None, **kw):
            self.kw.append(kw)
            return type("S", (), {"id": 1})()

    ch = object.__new__(discord_ch.DiscordChannel)
    chan = Chan()

    async def get(chat_id):
        return chan

    ch._get_channel = get  # type: ignore[method-assign]
    ch._interactions = {}
    await ch.send(OutgoingMessage("1", "hi", notice=Notice(silent=True)))
    await ch.send(OutgoingMessage("1", "hi"))
    assert chan.kw[0].get("silent") is True and "silent" not in chan.kw[1]


# ---- web push only without an app --------------------------------------------------------------------


async def test_web_push_is_skipped_while_an_app_is_paired(tmp_path):
    from personal_claude_assistant.notify.notifier import Notifier
    from personal_claude_assistant.notify.store import PushStore

    sent = []
    store = PushStore(tmp_path / "p.db")
    store.add("https://push.example/1", {"p256dh": "k", "auth": "a"}, "phone")
    nf = Notifier(store, "v", "pub", sender=lambda **kw: sent.append(kw))
    paired = {"v": False}
    nf.skip_when = lambda: paired["v"]
    assert await nf.notify("reminder", "Title", "Body") == 1
    paired["v"] = True
    assert await nf.notify("reminder", "Title", "Body") == 0
    assert await nf.notify("test", "Title", "Body") == 1  # the test push always goes out


# ---- language tables -----------------------------------------------------------------------------------


def test_language_tables_have_the_same_keys():
    assert set(LANGUAGES) == {"de", "en"}
    assert set(TEXTS["de"]) == set(TEXTS["en"])
    assert t("de", "deny") == "Ablehnen" and t("en", "deny") == "Deny"
    assert t("xx", "deny") == "Ablehnen" and t(None, "allow") == "Erlauben"  # German is the default
    assert t("en", "nope") == "nope"
    assert "{agent}" in TEXTS["de"]["approval_title"] and "{agent}" in TEXTS["en"]["approval_title"]


def test_settings_language_reaches_the_gate(tmp_path):
    s = Settings(notifications={"quiet": "22:00-07:00", "language": "en"}, base_dir=tmp_path)
    ctx = AppContext(settings=s, channels={})
    n = _make_notify(s, ctx, None)
    assert n.gate is not None and n.gate.language == "en" and n.gate.window is not None
    off = Settings(base_dir=tmp_path, data_dir=tmp_path / "d")
    gate = _make_notify(off, AppContext(settings=off, channels={}), None).gate
    assert not gate.active  # nothing set: inactive


def test_morning_hook_is_in_the_briefing_collector(tmp_path):
    from personal_claude_assistant.routines.brief import _slept_lines

    lines, _ = _slept_lines({"slept": {"held": ["Reminder: call Sam"]}}, [], None)
    assert "Reminder: call Sam" in lines


def test_night_items_are_in_one_briefing_not_in_the_next_day_too(tmp_path):
    g, clock = gate(tmp_path, "23:00", digests=())
    assert g.consider("Parcel", make_notice("report", "whenever"))
    clock.now = at("07:00", 11)
    assert g.morning_info() == ["Parcel"] and g.morning_info() == ["Parcel"]
    clock.now = at("07:00", 12)
    assert g.morning_info() is None


async def test_an_item_held_while_the_digest_is_posted_is_not_lost(tmp_path):
    g, clock = gate(tmp_path, "11:00")
    g.consider("One", make_notice("report", "whenever"))
    clock.now = at("12:31")

    async def send(text, **kw):
        assert "One" in text
        g.consider("Two", make_notice("report", "whenever"))

    assert await g.release(send)
    assert [line for _, line, _ in g.pending()] == ["Two"]
