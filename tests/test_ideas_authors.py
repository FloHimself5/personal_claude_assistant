"""Ideas inbox: authors (`by`), annoyance prefixes, weekly digest for the admin."""

from datetime import datetime
from types import SimpleNamespace

from personal_claude_assistant.core.interfaces import IncomingMessage
from personal_claude_assistant.fastpath.service import FastPath
from personal_claude_assistant.ideas.commands import ideas_command
from personal_claude_assistant.ideas.digest import weekly_digest
from personal_claude_assistant.ideas.feature import IdeasFeature
from personal_claude_assistant.ideas.service import IdeasService
from personal_claude_assistant.ideas.store import Idea, IdeasStore, parse_line, show_line


def clock():
    return datetime(2026, 12, 11, 14, 3)


def msg(text, channel="discord"):
    return IncomingMessage(channel=channel, chat_id="c", user_id="u", text=text)


def test_by_round_trip_and_legacy(tmp_path):
    ws = tmp_path / "workspace"
    store = IdeasStore(ws, clock=clock, by="Alex")
    store.add("dark mode", "App")
    store.add("kettle", "annoyance", "voice", by="Sam")
    lines = (ws / "ideas.md").read_text().splitlines()
    assert lines[-2] == "- 2026-12-11 14:03 — dark mode (tags: app; from: chat; by: Alex)"
    i = parse_line(lines[-1])
    assert (i.by, i.source, i.tags) == ("Sam", "voice", ["annoyance"]) and i.line() == lines[-1]
    assert show_line(i).startswith("- 2026-12-11 14:03 [Sam] — kettle")
    legacy = parse_line("- 2026-12-11 14:03 — old (tags: app; from: chat)")
    assert legacy.by == "" and legacy.source == "chat" and "[" not in show_line(legacy)
    assert legacy.id == parse_line("- 2026-12-11 14:03 — old (tags: x; from: app; by: Z)").id
    assert legacy.as_dict()["by"] == "" and i.as_dict()["by"] == "Sam"
    assert [x.by for x in store.search("sam")] == ["Sam"]


def test_shared_file_two_authors(tmp_path):
    ws = tmp_path / "shared"
    a = IdeasService(IdeasStore(ws, clock=clock, by="Alex"))
    b = IdeasService(IdeasStore(ws, clock=clock, by="Sam"))
    a.add("one")
    b.add("two")
    assert [i.by for i in a.store.all()] == ["Alex", "Sam"]
    assert "[Sam]" in a.list_text() and "[Alex]" in a.list_text()


async def test_annoyance_prefixes(tmp_path):
    svc = IdeasService(IdeasStore(tmp_path / "ws", clock=clock, by="Alex"))
    fp = FastPath({"ideas"}, ideas=svc)
    for t in (
        "annoying: the lamp switch",
        "Annoys me: slow replies",
        "nervt: der Timer",
        "Ärgert mich: x",
        "stört mich: y",
    ):
        assert await fp.handle(msg(t)) is not None
    assert svc.store.count() == 5
    assert all(i.tags == ["annoyance"] and i.by == "Alex" for i in svc.store.all())
    assert "Ideenliste" in str(await fp.handle(msg("nervt: noch was")))
    assert "Saved to your ideas list." in str(await fp.handle(msg("annoying: more")))
    n = svc.store.count()
    for t in ("the annoying thing about this plan is fine", "that is annoying: really", "annoying", "nervt:"):
        assert await fp.handle(msg(t)) is None
    assert svc.store.count() == n
    await fp.handle(msg("idea: plain"))
    assert svc.store.all()[-1].tags == ["general"]
    out = await ideas_command(svc)(msg(""), "annoyance")
    assert "plain" not in out and "[Alex]" in out


def test_weekly_digest():
    now = datetime(2026, 12, 14, 12, 0)
    ideas = [
        Idea("2026-12-12 10:00", "a", ["annoyance"], "chat", "Sam"),
        Idea("2026-12-13 10:00", "b", [], "chat", "Sam"),
        Idea("2026-12-13 11:00", "c", [], "chat", "Sam"),
        Idea("2026-12-13 12:00", "d", [], "chat", "Alex"),
        Idea("2026-12-10 12:00", "e", [], "chat", "alex"),
        Idea("2026-11-01 12:00", "old", [], "chat", "Sam"),
        Idea("2026-12-13 12:00", "legacy", [], "chat", ""),
    ]
    assert weekly_digest(ideas, "Alex", now) == "New notes this week: Sam 3 (1 annoyance), you 2"
    assert weekly_digest([i for i in ideas if i.by != "Sam"], "Alex", now) == ""
    assert weekly_digest([], "Alex", now) == ""


def _ctx(ws, person, role):
    inst = SimpleNamespace(person=person, name=person.lower(), role=role)
    return SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(workspace=ws), instance=inst))


async def test_feature_stamps_and_collector(tmp_path):
    from personal_claude_assistant.routines.collectors import KINDS

    ws = tmp_path / "workspace"
    feat = IdeasFeature()
    feat.build(_ctx(ws, "Alex", "admin"), SimpleNamespace(weekly_line=True))
    feat.svc.add("mine")
    IdeasStore(ws, by="Sam").add("hers", "annoyance")
    assert [i.by for i in feat.svc.store.all()] == ["Alex", "Sam"]
    col = feat.collectors()["ideas"]
    assert "ideas" in KINDS["weekly"]
    out = await col(SimpleNamespace(now=datetime.now()), "weekly")
    assert out == ["New notes this week: Sam 1 (1 annoyance), you 1"]
    assert await col(SimpleNamespace(now=datetime.now()), "morning") is None
    off = IdeasFeature()
    off.build(_ctx(ws, "Alex", "admin"), SimpleNamespace(weekly_line=False))
    assert off.collectors() == {}
    user = IdeasFeature()
    user.build(_ctx(ws, "Sam", "user"), SimpleNamespace(weekly_line=True))
    assert user.collectors() == {}
