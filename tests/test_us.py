# ruff: noqa: E501
"""The `us` feature: the hard wall, surprises, question reveal, dates, appreciation notes, pause."""

import re
import sqlite3
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from fakes import DtClock as Clock

from personal_claude_assistant.config import UsConfig
from personal_claude_assistant.core.quiet import QuietHours
from personal_claude_assistant.us import pool
from personal_claude_assistant.us.service import UsService, next_occurrence, parse_date
from personal_claude_assistant.us.store import PrivateStore, UsStore
from personal_claude_assistant.us.tools import US_PROMPT, create_us_server

MON = datetime(2026, 12, 7, 20, 0, tzinfo=UTC)  # Monday
MARKER = "PARTNER-MEMORY-SECRET-7f3a"


class FakeCal:
    def __init__(self) -> None:
        self.created: list[dict] = []
        self.updated: list[tuple] = []
        self.busy: list = []

    async def resolve(self, _name):
        return SimpleNamespace(id="primary")

    async def create(self, cal_id, body):
        self.created.append(body)
        return SimpleNamespace(id=f"ev{len(self.created)}")

    async def update(self, cal_id, event_id, patch):
        self.updated.append((cal_id, event_id, patch))

    async def events(self, start, end):
        return self.busy


class Pair:
    """Alice and Bob on one shared db, each with a private db and a recording `post`."""

    def __init__(self, tmp_path: Path, now: datetime = MON, **cfg) -> None:
        self.clock = Clock(now)
        self.cal = {"alice": FakeCal(), "bob": FakeCal()}
        self.posts: dict[str, list] = {"alice": [], "bob": []}
        self.svc: dict[str, UsService] = {}
        people = {"alice": "Alice", "bob": "Robert"}
        for me in people:

            async def post(text, actions=None, *, card=None, importance=None, once=False, me=me):
                self.posts[me].append((text, actions, card))

            self.svc[me] = UsService(
                UsStore(tmp_path / "shared" / "us.db", me),
                PrivateStore(tmp_path / me / "us_private.db"),
                me, people, post, UsConfig(**cfg), None, self.cal[me], None, self.clock,
            )  # fmt: skip

    @property
    def a(self) -> UsService:
        return self.svc["alice"]

    @property
    def b(self) -> UsService:
        return self.svc["bob"]

    def texts(self, who: str) -> list[str]:
        return [t for t, _a, _c in self.posts[who]]


@pytest.fixture
def pair(tmp_path):
    return Pair(tmp_path)


# ---- C60 wall ------------------------------------------------------------------------------------


def test_wall_filters_rows_by_instance(pair):
    mine = pair.a.add_date("Secret trip", "2027-03-01", "trip")
    shared = pair.a.add_date("Anniversary", "05-20", "anniversary", shared=True)
    assert [d["id"] for d in pair.a.store.dates()] == [mine, shared]
    assert [d["id"] for d in pair.b.store.dates()] == [shared]
    assert pair.b.store.remove_date(shared) is False  # not the owner
    assert pair.b.store.remove_date(mine) is False
    pair.a.store.put_answer("2026-12-07", "q001", "private words", MON)
    assert pair.b.store._select("answers") == []
    pair.a.store.set_setting("q_time", "21:00")  # own setting, not shared
    assert pair.b.store.setting("alice", "q_time") == ""


def test_wall_matches_instance_names_exactly(tmp_path):
    """An underscore in a name is no wildcard: `a_b` must not read what is addressed to `a-b` or `axb`."""
    db = tmp_path / "us.db"
    sender, dash, under, upper = (UsStore(db, n) for n in ("sam", "a-b", "a_b", "A-B"))
    sender.add_note("a-b", "for the dash only", MON)
    assert [n["text"] for n in dash._select("notes")] == ["for the dash only"]
    assert under._select("notes") == [] and upper._select("notes") == []
    sender.add_note("a_b", "for the underscore", MON)
    assert [n["text"] for n in under.inbox()] == ["for the underscore"]
    assert [n["text"] for n in dash._select("notes")] == ["for the dash only"]


def test_no_partner_memory_leaks_anywhere(pair, tmp_path):
    ws = tmp_path / "bob" / "workspace"
    ws.mkdir(parents=True)
    (ws / "MEMORY.md").write_text(MARKER)
    (tmp_path / "bob" / "us_notes.txt").write_text(MARKER)
    # exercise everything from alice's side
    pair.a.add_date("Trip", "2027-01-01", "trip", shared=True)
    pair.a.set_frequency("daily")
    pair.b.set_frequency("daily")
    pair.a.send_note("thanks for dinner")
    outputs = [pair.a.status(), pair.a.log_text(), pair.a.dates_text(), US_PROMPT, str(pair.a.countdowns())]
    server, names = create_us_server(pair.a)
    outputs += [str(server), *names]
    assert all(MARKER not in o for o in outputs)
    import asyncio

    asyncio.run(pair.a.tick())
    assert all(MARKER not in t for t in pair.texts("alice") + pair.texts("bob"))


def test_feature_code_never_reads_other_folders():
    src = Path(__file__).parents[1] / "src" / "personal_claude_assistant" / "us"
    for f in src.glob("*.py"):
        if f.name == "pool.py":
            continue  # reads its own packaged data file only
        text = f.read_text()
        assert not re.search(
            r"instance_dir|jarvis_root|read_text|read_bytes|iterdir|glob\(|\.workspace", text
        ), f.name


async def test_crossing_log_lists_what_reached_the_partner(pair):
    pair.a.send_note("thanks for the soup")
    pair.a.add_date("Joint trip", "2027-05-01", "trip", shared=True)
    log_b = pair.b.log_text()
    assert "thanks for the soup" in log_b and "Joint trip" in log_b
    pair.a.add_date("Private idea", "2027-06-01", "trip")
    assert "Private idea" not in pair.b.log_text()
    assert "Alice -> Robert" in pair.a.log_text()


# ---- C61 surprise ----------------------------------------------------------------------------------


async def test_surprise_is_never_in_the_share_point_until_reveal(pair, tmp_path):
    reveal = MON + timedelta(days=3)
    sid = await pair.a.create_surprise(
        "Weekend in the mountains", reveal.isoformat(), "hotel booked",
        (MON + timedelta(days=10)).isoformat(), (MON + timedelta(days=11)).isoformat(),
    )  # fmt: skip
    body = pair.cal["alice"].created[0]
    assert body["visibility"] == "private" and body["transparency"] == "opaque"
    dump = "\n".join(sqlite3.connect(tmp_path / "shared" / "us.db").iterdump())
    assert "mountains" not in dump and "hotel" not in dump
    assert pair.b.private.open() == [] and len(pair.a.busy_slots()) == 1
    # before the reveal time nothing is asked
    await pair.a.tick()
    assert not any("Reveal" in t for t in pair.texts("alice"))
    pair.clock.now = reveal + timedelta(hours=1)
    await pair.a.tick()
    text, actions, card = pair.posts["alice"][-1]
    assert text.startswith("🎁 Reveal now?") and [b.label for b in card.buttons] == ["Reveal now", "Later"]
    await pair.a.tick()  # snoozed: not asked again at once
    assert sum("Reveal now?" in t for t in pair.texts("alice")) == 1
    assert "mountains" not in "\n".join(sqlite3.connect(tmp_path / "shared" / "us.db").iterdump())
    await actions["Reveal now"]()
    assert pair.cal["alice"].updated[0][2] == {"visibility": "default"}
    assert pair.a.private.get(sid)["revealed_at"]
    pair.clock.now += timedelta(minutes=1)
    await pair.b.tick()
    assert any("Surprise: Weekend in the mountains" in t for t in pair.texts("bob"))


async def test_surprise_later_snoozes(pair):
    await pair.a.create_surprise("Gift", (MON - timedelta(hours=1)).isoformat())
    await pair.a.tick()
    _t, actions, _c = pair.posts["alice"][-1]
    await actions["Later"]()
    pair.clock.now += timedelta(hours=5)
    await pair.a.tick()
    assert sum("Reveal now?" in t for t in pair.texts("alice")) == 1


# ---- C01 questions ---------------------------------------------------------------------------------


def test_pool_is_big_bilingual_and_tagged():
    qs = pool.load()
    assert len(qs) >= 150 and {q.tag for q in qs} == set(pool.TAGS)
    assert all(q.en and q.de and q.en != q.de for q in qs)
    assert len({q.id for q in qs}) == len(qs)


def test_no_repeat_within_a_year():
    asked: set[str] = set()
    for i in range(150):
        q = pool.pick(date(2026, 1, 1) + timedelta(days=i), asked)
        assert q is not None and q.id not in asked
        asked.add(q.id)
    assert pool.pick(date(2027, 1, 1), {q.id for q in pool.load()}) is None


async def _both_daily(pair):
    pair.a.set_frequency("daily")
    pair.b.set_frequency("daily", "21:00")


async def test_answers_revealed_only_after_both_answered(pair):
    await _both_daily(pair)
    await pair.a.tick()
    await pair.b.tick()  # bob prefers 21:00: not yet
    assert len(pair.posts["alice"]) == 1 and pair.posts["bob"] == []
    _t, actions, card = pair.posts["alice"][0]
    assert [b.label for b in card.buttons] == ["Answer", "Skip"]
    await actions["Answer"]()
    assert "[us:" in (await pair.a.turn_context() or "")
    msg = await pair.a.answer("Long walks")
    assert "only once" in msg
    assert pair.b.store._select("answers") == []  # wall: invisible to bob
    await pair.b.tick()
    pair.clock.now = MON.replace(hour=21, minute=5)
    await pair.b.tick()
    await pair.b.answer("Cooking together")
    await pair.a.tick()
    await pair.b.tick()
    for who in ("alice", "bob"):
        reveal = [t for t in pair.texts(who) if t.startswith("💛 You both answered")]
        assert len(reveal) == 1 and "Long walks" in reveal[0] and "Cooking together" in reveal[0]
    await pair.a.tick()  # not announced twice
    assert sum(t.startswith("💛 You both") for t in pair.texts("alice")) == 1


async def test_skip_is_silent_and_reask_is_single(pair):
    await _both_daily(pair)
    await pair.a.tick()
    pair.a.skip()
    assert pair.b.store._select("qstate") == []
    assert pair.a.store.qstate("2026-12-07")["state"] == "skipped"
    pair.clock.now = MON + timedelta(hours=5)
    await pair.a.tick()
    assert len(pair.posts["alice"]) == 1  # skipped: no re-ask
    # bob never answers: exactly one re-ask
    pair.b.set_frequency("daily", "10:00")
    base = MON.replace(hour=10, minute=1)
    pair.clock.now = base
    await pair.b.tick()
    for h in (1, 4, 6, 9):
        pair.clock.now = base + timedelta(hours=h)
        await pair.b.tick()
    assert len(pair.posts["bob"]) == 2 and "Still thinking" in pair.posts["bob"][1][0]
    with pytest.raises(LookupError):
        await pair.a.answer("late")


async def test_frequency_decides_the_days(tmp_path):
    p = Pair(tmp_path, now=MON)  # Monday
    p.a.set_frequency("weekly")
    p.b.set_frequency("daily")
    await p.a.tick()
    await p.b.tick()
    assert p.posts["alice"] == [] and p.posts["bob"] == []  # weekly = Sundays only
    p.clock.now = datetime(2026, 12, 13, 20, 0, tzinfo=UTC)  # Sunday
    await p.a.tick()
    await p.b.tick()
    assert len(p.posts["alice"]) == 1 and len(p.posts["bob"]) == 1
    p.a.set_frequency("off")
    p.clock.now += timedelta(days=7)
    await p.a.tick()
    assert len(p.posts["alice"]) == 1  # off: nothing more
    p.a.set_frequency("3x")
    p.b.set_frequency("3x")
    p.clock.now = MON + timedelta(days=9)  # Wed 16th
    assert p.a.question_due(p.clock.now.date())
    assert not p.a.question_due(p.clock.now.date() + timedelta(days=1))


# ---- C20 dates ---------------------------------------------------------------------------------------


def test_date_parsing_and_occurrence():
    assert parse_date("2027-03-01", MON.date()) == (2027, 3, 1)
    assert parse_date("14.02.", MON.date()) == (None, 2, 14)
    with pytest.raises(ValueError):
        parse_date("2027-13-40", MON.date())
    leap = {"yearly": True, "month": 2, "day": 29, "year": None}
    assert next_occurrence(leap, date(2027, 1, 1)) == date(2027, 2, 28)
    assert next_occurrence({"yearly": False, "month": 1, "day": 1, "year": 2020}, date(2026, 1, 1)) is None


async def test_reminders_at_21_7_and_day_once(tmp_path):
    p = Pair(tmp_path, now=datetime(2026, 12, 4, 9, 0, tzinfo=UTC))
    p.a.add_date("Birthday of Mum", "12-25", "birthday")  # 21 days away
    await p.a.remind_dates(p.clock.now)
    assert (
        len(p.posts["alice"]) == 1 and "in 21 days" in p.texts("alice")[0] and "gift" in p.texts("alice")[0]
    )
    await p.a.remind_dates(p.clock.now)
    assert len(p.posts["alice"]) == 1  # once
    p.clock.now = datetime(2026, 12, 18, 9, 0, tzinfo=UTC)
    await p.a.remind_dates(p.clock.now)
    assert "in 7 days" in p.texts("alice")[-1]
    p.clock.now = datetime(2026, 12, 25, 9, 0, tzinfo=UTC)
    await p.a.remind_dates(p.clock.now)
    assert p.texts("alice")[-1].startswith("🎉 Today")
    assert p.posts["bob"] == []  # personal: only the owner
    assert await p.a.remind_dates(datetime(2026, 12, 25, 6, 0, tzinfo=UTC)) == 0  # before remind_hour


async def test_shared_date_reminds_both_and_feeds(tmp_path):
    p = Pair(tmp_path, now=datetime(2026, 12, 4, 9, 0, tzinfo=UTC), lead_days=[10])
    p.a.add_date("Anniversary", "2020-12-14", "anniversary", shared=True)
    await p.a.remind_dates(p.clock.now)
    await p.b.remind_dates(p.clock.now)
    assert len(p.posts["alice"]) == 1 and len(p.posts["bob"]) == 1
    c = p.b.countdowns()[0]
    assert c["days"] == 10 and c["years"] == 6 and c["shared"] and not c["mine"]
    items = p.b.today_items(p.clock.now)
    assert p.b.week_items(date(2026, 12, 5), 7) == []  # the 14th is beyond the week
    (w,) = p.b.week_items(date(2026, 12, 10), 7)
    assert w["date"] == "2026-12-14" and w["kind"] == "us" and w["title"] == "💛 Anniversary (6.)"
    assert items[0]["title"].startswith("💛 Anniversary") and items[0]["kind"] == "us"
    p.b.set_paused(True)
    assert p.b.today_items(p.clock.now) == []


# ---- C31 appreciation ---------------------------------------------------------------------------------


async def test_note_waits_for_a_calm_moment(tmp_path):
    p = Pair(tmp_path, now=datetime(2026, 12, 7, 23, 0, tzinfo=UTC))
    p.a.send_note("thanks for cooking")
    await p.b.tick()
    assert p.posts["bob"] == []  # night
    p.b.quiet = QuietHours("12:00", "14:00")
    p.clock.now = datetime(2026, 12, 8, 12, 30, tzinfo=UTC)
    await p.b.deliver_notes(p.clock.now)
    assert p.posts["bob"] == []  # quiet hours
    p.clock.now = datetime(2026, 12, 8, 15, 0, tzinfo=UTC)
    p.cal["bob"].busy = [SimpleNamespace(start=p.clock.now, end=p.clock.now + timedelta(hours=1))]
    await p.b.deliver_notes(p.clock.now)
    assert p.posts["bob"] == []  # in a meeting
    p.cal["bob"].busy = []
    await p.b.deliver_notes(p.clock.now)
    assert p.texts("bob") == ["💛 from Alice: thanks for cooking"]
    await p.b.deliver_notes(p.clock.now)
    assert len(p.posts["bob"]) == 1  # delivered once
    assert p.posts["alice"] == []  # the sender gets no receipt


async def test_weekly_prompt_is_off_by_default_and_once(tmp_path):
    p = Pair(tmp_path, now=datetime(2026, 12, 13, 20, 0, tzinfo=UTC))
    assert not await p.a.weekly_prompt(p.clock.now)
    q = Pair(tmp_path / "q", now=datetime(2026, 12, 13, 20, 0, tzinfo=UTC), appreciation_prompt=True)
    assert await q.a.weekly_prompt(q.clock.now) and not await q.a.weekly_prompt(q.clock.now)
    assert "Robert" in q.texts("alice")[0]


# ---- pause, commands, wiring ---------------------------------------------------------------------------


async def test_pause_stops_everything(pair):
    await _both_daily(pair)
    pair.a.add_date("Today thing", "12-07", "other", yearly=True)
    pair.b.send_note("hello")
    assert "paused" in (await pair.a.command(None, "pause")).lower()
    await pair.a.tick()
    assert pair.posts["alice"] == []
    await pair.a.command(None, "pause off")
    await pair.a.tick()
    assert pair.posts["alice"]


async def test_commands(pair):
    assert "Error" in await pair.a.command(None, "questions fortnightly")
    assert await pair.a.command(None, "questions weekly 20:30") == "Questions: weekly."
    assert pair.a.question_time().hour == 20
    out = await pair.a.command(None, "date 2027-03-01 Concert in the park concert")
    assert out == "Saved date #1."
    assert "Concert in the park" in await pair.a.command(None, "dates")
    assert "mine" not in pair.a.status() and "weekly" in pair.a.status()
    assert "I will pass it on" in await pair.a.command(None, "thanks you are great")
    assert (await pair.a.command(None, "remove 1")) == "Removed."


def test_feature_off_for_non_members(tmp_path):
    from personal_claude_assistant.us.feature import UsFeature

    ctx = SimpleNamespace(settings=SimpleNamespace(instance=SimpleNamespace(managed=False)))
    assert UsFeature().build(ctx, UsConfig()) is None  # type: ignore[arg-type]
