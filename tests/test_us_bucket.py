"""Us bucket list (private swipes) and the date-night planner."""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from test_us import MON, Pair

from personal_claude_assistant.us.bucket import is_match
from personal_claude_assistant.us.dateplan import hand_off_link


@pytest.fixture
def pair(tmp_path):
    return Pair(tmp_path)


class FakeMessages:
    """Records asks/sends; replies come from `answers`."""

    def __init__(self) -> None:
        self.me = "alice"
        self.sent: list[tuple[str, str, str]] = []
        self.answers: dict[int, str] = {}
        self.store = SimpleNamespace(replies=self._replies)

    def ask_date(self, to, text):
        self.sent.append(("date", to, text))
        return SimpleNamespace(id=len(self.sent))

    def send(self, to, text, **_kw):
        self.sent.append(("text", to, text))
        return SimpleNamespace(id=len(self.sent)), "ok"

    def _replies(self, mid):
        if mid in self.answers:
            return [SimpleNamespace(from_instance="bob", text=self.answers[mid])]
        return []


def test_is_match_modes():
    assert is_match(["yes", "yes"], "yes", 2)
    assert not is_match(["yes", "maybe"], "yes", 2)
    assert is_match(["yes", "maybe"], "yes_maybe", 2)
    assert not is_match(["maybe", "maybe"], "yes_maybe", 2)
    assert not is_match(["yes", "no"], "yes_maybe", 2)
    assert not is_match(["yes"], "yes", 2)


def test_swipes_are_private_and_match_only_on_mutual_yes(pair: Pair):
    a, b = pair.a.bucket, pair.b.bucket
    i = a.add("Hot air balloon", "activity", MON)
    assert [r["title"] for r in b.deck()] == ["Hot air balloon"]
    assert b.swipe(i, "maybe", MON) is False
    # the partner's store never returns the other's vote rows
    assert pair.b.store._select("swipes") and all(r["owner"] == "bob" for r in pair.b.store._select("swipes"))
    assert all(r["owner"] == "alice" for r in pair.a.store._select("swipes"))
    assert a.matches() == [] and b.matches() == []
    assert not any("maybe" in c["summary"] for c in pair.a.store.crossings())
    b.swipe(i, "yes", MON)
    assert [r["title"] for r in a.matches()] == ["Hot air balloon"]
    assert [r["title"] for r in b.matches()] == ["Hot air balloon"]


def test_no_is_never_visible_and_changing_vote_removes_match(pair: Pair):
    a, b = pair.a.bucket, pair.b.bucket
    i = a.add("Skydiving", "activity", MON)
    b.swipe(i, "no", MON)
    assert a.matches() == []
    assert not any("Skydiving" in c["summary"] for c in pair.a.store.crossings())
    b.swipe(i, "yes", MON)
    assert a.matches()
    b.swipe(i, "no", MON)
    assert a.matches() == []


def test_yes_maybe_mode(tmp_path):
    p = Pair(tmp_path, bucket_match="yes_maybe")
    i = p.a.bucket.add("Picnic", "try", MON)
    p.b.bucket.swipe(i, "maybe", MON)
    assert p.a.bucket.matches()


def test_done_needs_match_and_keeps_date_and_note(pair: Pair):
    a, b = pair.a.bucket, pair.b.bucket
    i = a.add("Rome", "trip", MON)
    with pytest.raises(LookupError):
        a.done(i, MON)
    b.swipe(i, "yes", MON)
    done = b.done(i, MON, "Lovely", "https://photos.example/rome")
    assert done["done_at"] == "2026-12-07" and done["done_note"] == "Lovely"
    assert a.matches() == [] and a.done_text().startswith("2026-12-07 Rome")
    with pytest.raises(ValueError):
        a.add("x", "try", MON, "javascript:alert(1)")


def test_only_adder_removes(pair: Pair):
    i = pair.a.bucket.add("Sailing", "activity", MON)
    assert not pair.b.bucket.remove(i)
    assert pair.a.bucket.remove(i)


class Ev:
    def __init__(self, start, end):
        self.start, self.end = start, end


def _plan(pair: Pair, cal_events=None, **kw):
    pair.a.messages = FakeMessages()
    pair.a.calendar.busy = cal_events or []
    return pair.a.planner


async def test_proposal_fits_own_calendar(pair: Pair):
    # Monday 2026-12-07 20:00 UTC: Tue 8th evening is blocked, Wed 9th is free
    blocked = Ev(datetime(2026, 12, 8, 19, tzinfo=UTC), datetime(2026, 12, 8, 21, tzinfo=UTC))
    allday = Ev(datetime(2026, 12, 9).date(), datetime(2026, 12, 10).date())
    planner = _plan(pair, [blocked, allday])
    days = {p["start"][:10] for p in await planner.propose(limit=20)}
    assert "2026-12-08" not in days and "2026-12-09" not in days
    assert "2026-12-10" in days
    first = (await planner.propose())[0]
    assert first["weekday"] in (4, 5)  # Friday/Saturday first


async def test_proposal_uses_matches_budget_and_handoff_link(tmp_path):
    p = Pair(tmp_path, date_budget="about 60 EUR")
    i = p.a.bucket.add("Trattoria Roma", "restaurant", MON)
    p.b.bucket.swipe(i, "yes", MON)
    planner = _plan(p)
    prop = (await planner.propose())[0]
    assert "Trattoria Roma" in prop["title"] and "about 60 EUR" in prop["hints"]
    assert prop["link"].startswith("https://www.google.com/maps/search/")
    assert hand_off_link({"title": "x", "link": "https://x.example"}) == "https://x.example"


async def test_surprise_hides_slot_from_planner(pair: Pair):
    planner = _plan(pair)
    prop = (await planner.propose())[0]
    await pair.a.create_surprise("Gift", "2026-12-30", "", prop["start"], prop["end"])
    again = {p["start"] for p in await planner.propose(limit=20)}
    assert prop["start"] not in again


async def test_ask_answer_flow_yes_adds_to_calendar(pair: Pair):
    planner = _plan(pair)
    prop = (await planner.propose())[0]
    await planner.ask(prop)
    kind, to, text = pair.a.messages.sent[0]
    assert kind == "date" and to == "bob" and text.startswith("Date ")
    assert await planner.poll() == 0  # no answer yet
    pair.a.messages.answers[1] = "Yes"
    assert await planner.poll() == 1
    sent, actions, _card = pair.posts["alice"][-1]
    assert "said yes" in sent and "Add to calendar" in actions
    assert pair.cal["alice"].created == []  # nothing before the confirm tap
    await actions["Add to calendar"]()
    assert pair.cal["alice"].created[0]["summary"].startswith("Date night")
    assert pair.cal["bob"].created == []


@pytest.mark.parametrize("answer", ["No", "Other day"])
async def test_ask_answer_flow_no_and_other_day(pair: Pair, answer):
    planner = _plan(pair)
    await planner.ask((await planner.propose())[0])
    pair.a.messages.answers[1] = answer
    await planner.poll()
    assert pair.cal["alice"].created == []
    assert pair.posts["alice"]


async def test_surprise_mode_partner_gets_only_keep_free(pair: Pair):
    planner = _plan(pair)
    prop = (await planner.propose())[0]
    await planner.ask({**prop, "title": "Secret dinner at Luigi's"}, surprise=True)
    kind, to, text = pair.a.messages.sent[0]
    assert (kind, to) == ("text", "bob")
    assert text.endswith("evening free 😊") and "Luigi" not in text
    assert pair.cal["alice"].created[0]["visibility"] == "private"
    assert pair.b.store.crossings() is not None
