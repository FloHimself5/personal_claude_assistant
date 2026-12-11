"""Learned interest suggestions (C7) and interest-aware small talk (I18): local only, fakes only."""

from datetime import UTC, date, datetime

import pytest

from personal_claude_assistant.config import InterestsConfig
from personal_claude_assistant.core.actions import ActionRegistry, set_registry
from personal_claude_assistant.core.interfaces import IncomingMessage
from personal_claude_assistant.interests.feature import InterestsFeature
from personal_claude_assistant.interests.learn import (
    Learner,
    Signal,
    context_line,
    from_artists,
    from_facts,
    from_senders,
    from_titles,
    relevant,
)
from personal_claude_assistant.interests.service import InterestsService
from personal_claude_assistant.interests.store import InterestsStore

NOW = datetime(2026, 12, 10, 8, 0, tzinfo=UTC)
TODAY = date(2026, 12, 10)


@pytest.fixture(autouse=True)
def fresh_registry():
    set_registry(ActionRegistry())
    yield
    set_registry(None)


class FakeNotify:
    def __init__(self):
        self.sent = []

    async def send(self, text, actions=None, **kw):
        self.sent.append((text, actions, kw))
        return ["1"]


def make(signals, max_per_week=3):
    store = InterestsStore(":memory:")

    async def prov():
        return signals

    svc = InterestsService(store, clock=lambda: NOW)
    svc.learner = Learner(store, [prov], max_per_week)
    svc.notify = FakeNotify()
    return svc


def test_signal_extractors():
    assert [s.name for s in from_facts(["Sam likes Radiohead a lot", "nothing here"])] == ["Radiohead"]
    assert from_senders(["Acme Weekly"] * 3) and not from_senders(["Rare"])
    assert from_titles(["Choir"] * 4) and not from_titles(["Choir"] * 3)
    assert not from_titles(["Meeting"] * 9)  # generic words never count


async def test_suggests_three_max_and_skips_known():
    sig = from_artists(["Radiohead", "Bjork", "Portishead", "Massive Attack", "Tracked", "Forgotten", "Nope"])
    svc = make(sig)
    svc.add("Tracked", "artist")
    svc.forget(svc.add("Forgotten", "artist").id)
    svc.learner.reject("Nope")
    assert await svc.suggest(NOW.timestamp()) == 3
    names = " ".join(t for t, _, _ in svc.notify.sent)
    assert "Tracked" not in names and "Forgotten" not in names and "Nope" not in names
    assert await svc.suggest(NOW.timestamp() + 60) == 0  # weekly cap used
    assert await svc.suggest(NOW.timestamp() + 8 * 86400) == 1  # a week later: the fourth one


async def test_yes_no_never():
    svc = make(from_artists(["Radiohead", "Bjork", "Portishead"]))
    await svc.suggest(NOW.timestamp())
    assert len(svc.notify.sent) == 3
    await svc._learn_yes({"name": "Radiohead", "kind": "artist", "strength": 2})
    assert svc.store.find("Radiohead") is not None
    svc.learner.reject("Bjork", now=NOW.timestamp())
    await svc._learn_never({"name": "Portishead"})
    lr = svc.learner
    assert lr.rejected("Bjork", NOW.timestamp()) and lr.rejected("Portishead", NOW.timestamp())
    assert lr.rejected("Bjork", NOW.timestamp() + 91 * 86400) is False  # "No" expires
    assert lr.rejected("Portishead", NOW.timestamp() + 999 * 86400)  # "Never" does not


async def test_german_card_and_failing_provider():
    svc = make(from_artists(["Radiohead"]))
    svc.lang = lambda: "de"
    await svc.suggest(NOW.timestamp())
    text, actions, _ = svc.notify.sent[0]
    assert "mögen" in text and set(actions) == {"Ja", "Nein", "Nie"}

    async def boom():
        raise RuntimeError("feature off")

    assert await Learner(InterestsStore(":memory:"), [boom], 3).candidates() == []


async def test_weak_signal_alone_is_not_offered():
    svc = make(from_titles(["Choir"] * 5))
    assert await svc.suggest(NOW.timestamp()) == 0
    svc = make([*from_titles(["Choir"] * 5), Signal("Choir", "memory", 3.0)])
    assert await svc.suggest(NOW.timestamp()) == 1


def test_small_talk_relevance():
    store = InterestsStore(":memory:")
    svc = InterestsService(store, clock=lambda: NOW)
    svc.add("Radiohead", "artist", 3)
    svc.add("Fortuna", "team", 2)
    muted = svc.add("Quiet Band", "artist", 3)
    svc.mute(muted.id, 30)
    items = store.all()
    assert relevant(items, "heard the new Radiohead song", TODAY)[0] == "Radiohead"
    assert "Quiet Band" not in relevant(items, "any good music or quiet band news?", TODAY)
    assert relevant(items, "what is the weather", TODAY) == []
    for i in range(6):
        svc.add(f"Band{i}", "artist")
    assert len(relevant(store.all(), "good music today", TODAY)) <= 3
    assert context_line([]) is None and "Radiohead" in context_line(["Radiohead"])


async def test_turn_context_and_off_switch():
    f = InterestsFeature()
    f.cfg = InterestsConfig(small_talk=True)
    f.svc = InterestsService(InterestsStore(":memory:"), clock=lambda: NOW)
    f.svc.add("Radiohead", "artist")
    (hook,) = f.incoming_hooks()
    await hook(IncomingMessage("app", "c", "u", "play some Radiohead"))
    assert "Radiohead" in (await f.turn_context("app:c", NOW))
    assert await f.turn_context("app:c", NOW) is None  # consumed
    f.cfg = InterestsConfig(small_talk=False)
    await hook(IncomingMessage("app", "c", "u", "play some Radiohead"))
    assert await f.turn_context("app:c", NOW) is None
