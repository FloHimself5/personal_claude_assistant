# ruff: noqa: E501
"""Shared "us" interests (C8), date ideas from them (I11) and gift ideas (I12). Fakes only."""

from datetime import datetime
from types import SimpleNamespace

import pytest
from test_us import Pair

from personal_claude_assistant.birthdays.service import BirthdayService
from personal_claude_assistant.birthdays.store import BirthdayStore
from personal_claude_assistant.interests import ideas
from personal_claude_assistant.us.tools import NAMES, create_us_server


@pytest.fixture
def pair(tmp_path):
    return Pair(tmp_path)


async def press(pair, who, label):
    _t, actions, _c = pair.posts[who][-1]
    await actions[label]()


async def share(pair, name="Example FC", kind="team"):
    pair.a.propose_interest(name, kind)
    await pair.b.ask_interest_proposals()
    await press(pair, "bob", "Yes")


async def test_shared_only_when_both_confirm(pair):
    pair.a.propose_interest("Example FC", "team")
    assert pair.a.sint.shared() == []
    assert pair.b.sint.shared() == []
    assert "waiting" in pair.a.sint.text()
    await pair.b.ask_interest_proposals()
    text, actions, card = pair.posts["bob"][-1]
    assert [b.label for b in card.buttons] == ["Yes", "No"]
    assert "Alice" in text
    await actions["Yes"]()
    assert [r["name"] for r in pair.a.sint.shared()] == ["Example FC"]
    assert [r["name"] for r in pair.b.sint.shared()] == ["Example FC"]
    assert await pair.b.ask_interest_proposals() == 0  # asked once only


async def test_decline_keeps_it_unshared_and_unasked(pair):
    pair.a.propose_interest("Example FC", "team")
    await pair.b.ask_interest_proposals()
    await press(pair, "bob", "No")
    assert pair.a.sint.shared() == [] and pair.b.sint.shared() == []
    assert pair.b.sint.pending() == []


async def test_either_can_unshare(pair):
    await share(pair)
    assert "no longer" in pair.b.unshare_interest("example")
    assert pair.a.sint.shared() == [] and pair.b.sint.shared() == []
    assert pair.b.sint.pending() == []  # not asked again
    assert "No shared interest" in pair.b.unshare_interest("nothing")


async def test_german_card(pair):
    pair.b.store.set_setting("lang", "de")
    pair.a.propose_interest("Example FC", "team")
    await pair.b.ask_interest_proposals()
    _t, _a, card = pair.posts["bob"][-1]
    assert [b.label for b in card.buttons] == ["Ja", "Nein"]
    assert "gemeinsames Interesse" in card.subtitle


async def test_private_interests_never_cross(pair):
    pair.a.propose_interest("Secret Hobby", "hobby")
    rows = pair.b.store._select("sinterests")
    assert [r["name"] for r in rows] == ["Secret Hobby"]  # only the proposal itself, nothing else of mine
    pair.b.sint.decline("secret hobby")
    pair.a.unshare_interest("secret hobby")
    assert pair.b.store._select("sinterests") == []


async def test_command_and_tool_names(pair):
    out = await pair.a.command(None, "interest Example FC")
    assert "ask" in out.lower()
    assert "Example FC" in await pair.a.command(None, "interests")
    assert "no longer" in await pair.a.command(None, "unshare Example")
    assert "mcp__us__us_interest_share" in NAMES
    create_us_server(pair.a)


async def test_date_ideas_from_shared_interests(pair):
    await share(pair)
    props = await pair.a.planner.propose(limit=3)
    assert any("Watch a Example FC match together" in p["title"] for p in props)
    pair.a.store.set_setting("lang", "de")
    props = await pair.a.planner.propose(limit=3)
    assert any("Zusammen ein Spiel von Example FC schauen" in p["title"] for p in props)


async def test_no_shared_interest_keeps_old_titles(pair):
    props = await pair.a.planner.propose(limit=3)
    assert props and all("together" not in p["title"] for p in props)


class FakePolicy:
    def __init__(self, blocked: str) -> None:
        self.blocked = blocked

    def model_blocked(self) -> str:
        return self.blocked


async def test_model_wording_gated(pair, monkeypatch):
    await share(pair)
    calls = []

    async def oneshot(prompt, ref):
        calls.append(ref)
        return "Movie-night style: cheer for Example FC"

    pair.a.oneshot = oneshot
    monkeypatch.setattr(ideas, "autonomy", lambda: SimpleNamespace(policy=FakePolicy("daily budget reached")))
    props = await pair.a.planner.propose(limit=3)
    assert calls == [] and any("Watch a Example FC match" in p["title"] for p in props)
    monkeypatch.setattr(ideas, "autonomy", lambda: SimpleNamespace(policy=FakePolicy("")))
    props = await pair.a.planner.propose(limit=3)
    assert calls and any("cheer for Example FC" in p["title"] for p in props)

    async def boom(prompt, ref):
        raise RuntimeError("down")

    pair.a.oneshot = boom
    props = await pair.a.planner.propose(limit=3)
    assert any("Watch a Example FC match" in p["title"] for p in props)


# ---- I12 gifts ------------------------------------------------------------------------------------


async def test_gift_ideas_only_for_partner_and_shared(pair):
    assert await pair.a.gift_ideas_for("Robert") == []  # nothing shared yet
    await share(pair)
    pair.a.propose_interest("Private Thing", "hobby")  # only proposed, not shared
    got = await pair.a.gift_ideas_for("Robert")
    assert got == ["Something from Example FC (shirt, scarf, match tickets)"]
    assert await pair.a.gift_ideas_for("Someone Else") == []


async def test_birthday_reminder_includes_interest_gifts(pair, tmp_path):
    await share(pair)
    posts = []

    async def post(text, kind, title):
        posts.append(text)

    now = datetime(2026, 12, 11, 10, 0).astimezone()
    svc = BirthdayService(BirthdayStore(tmp_path / "b.db"), None, post, clock=lambda: now)
    svc.store.replace_people([("Robert", 12, 11, 1990)])
    svc.interest_ideas = pair.a.gift_ideas_for
    text = svc.reminder_text(
        {"name": "Robert", "month": 12, "day": 11, "year": 1990},
        now.date(),
        0,
        await svc.interest_gifts("Robert"),
    )
    assert "From shared interests: Something from Example FC" in text
    full = await svc.ideas_text_full("Robert")
    assert "From shared interests:" in full
    svc.interest_ideas = None
    assert await svc.interest_gifts("Robert") == []
    assert "From shared interests" not in await svc.ideas_text_full("Robert")
