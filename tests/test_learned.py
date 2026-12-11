"""What Jarvis learned: the weekly diff, the Keep / Edit / Forget buttons (durable), /learned, quiet hours.
Fakes only: a tmp workspace and fact store, no network."""

from datetime import datetime, timedelta

import pytest

from personal_claude_assistant.config import LearnedConfig
from personal_claude_assistant.core import actions as A
from personal_claude_assistant.core.feature import FeatureContext
from personal_claude_assistant.learned.feature import LearnedFeature, run_command
from personal_claude_assistant.learned.service import Learned, fact_id
from personal_claude_assistant.memory import topics
from personal_claude_assistant.memory.store import FactStore, default_db

SUNDAY_18 = datetime(2026, 12, 13, 18, 5).astimezone()  # a Sunday


@pytest.fixture(autouse=True)
def _registry(tmp_path):
    old = A._registry
    A.set_registry(A.ActionRegistry(tmp_path / "actions.db"))
    yield
    A.set_registry(old)


def write(ws, name, *bullets):
    p = topics.path(ws, name)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(f"# {name}\n\n" + "\n".join(f"- {b}" for b in bullets) + "\n", encoding="utf-8")


class Rig:
    def __init__(self, tmp_path, quiet=False):
        self.ws = tmp_path / "ws"
        self.ws.mkdir(parents=True)
        self.posts: list = []
        self.said: list[str] = []
        self.quiet = quiet

        async def post(text, card, actions):
            self.posts.append((text, card, actions))

        async def say(text):
            self.said.append(text)

        self.svc = Learned(
            LearnedConfig(),
            self.ws,
            tmp_path / "learned.json",
            post,
            say,
            lambda: self.quiet,
            clock=lambda: SUNDAY_18,
        )

    def texts(self):
        return [i.text for i in self.svc.pending()]


def test_first_pass_shows_recent_facts_then_only_the_diff(tmp_path):
    r = Rig(tmp_path)
    write(r.ws, "people", "Anna is the sister")
    write(r.ws, "preferences", "Likes oat milk")
    assert sorted(r.texts()) == ["Anna is the sister", "Likes oat milk"]


async def test_weekly_review_posts_only_what_is_new_since_the_last_one(tmp_path):
    r = Rig(tmp_path)
    write(r.ws, "preferences", "Likes oat milk")
    assert await r.svc.review() is True
    assert len(r.posts) == 1 and "oat milk" in r.posts[0][0]
    # answered: nothing is open any more
    key = topics.norm("Likes oat milk")
    r.svc.keep(key)
    assert r.texts() == []
    write(r.ws, "preferences", "Likes oat milk", "Prefers tea after 5pm")
    assert r.texts() == ["Prefers tea after 5pm"]  # diff vs the snapshot
    assert await r.svc.review() is True
    assert "tea" in r.posts[1][0] and "oat milk" not in r.posts[1][0]


async def test_nothing_new_means_no_card(tmp_path):
    r = Rig(tmp_path)
    write(r.ws, "preferences", "Likes oat milk")
    await r.svc.review()
    r.svc.keep(topics.norm("Likes oat milk"))
    assert await r.svc.review() is False
    assert len(r.posts) == 1


async def test_changed_fact_counts_as_new_and_unanswered_ones_come_back(tmp_path):
    r = Rig(tmp_path)
    write(r.ws, "places", "Lives in Berlin")
    await r.svc.review()  # shown, not answered
    write(r.ws, "places", "Lives in Hamburg")
    assert sorted(r.texts()) == ["Lives in Hamburg"]  # the old text is gone from the store
    write(r.ws, "places", "Lives in Hamburg", "Works near the station")
    r.svc.keep(topics.norm("Lives in Hamburg"))
    assert r.texts() == ["Works near the station"]


async def test_quiet_hours_hold_the_review_and_it_retries(tmp_path):
    r = Rig(tmp_path, quiet=True)
    write(r.ws, "preferences", "Likes oat milk")
    assert r.svc.due(SUNDAY_18)
    assert await r.svc.review() is False and not r.posts
    assert r.svc.due(SUNDAY_18)  # still due: not marked as done
    r.quiet = False
    assert await r.svc.review() is True and len(r.posts) == 1
    assert not r.svc.due(SUNDAY_18)  # once per day
    assert not r.svc.due(SUNDAY_18 - timedelta(days=1))  # a Saturday


async def test_not_due_on_other_days_or_before_the_time(tmp_path):
    r = Rig(tmp_path)
    assert not r.svc.due(SUNDAY_18.replace(hour=17, minute=59))
    assert r.svc.due(SUNDAY_18.replace(hour=18, minute=0))


async def test_card_has_keep_edit_forget_durable_buttons(tmp_path):
    r = Rig(tmp_path)
    write(r.ws, "preferences", "Likes oat milk")
    await r.svc.review()
    _, card, actions = r.posts[0]
    fid = fact_id(topics.norm("Likes oat milk"))
    assert [b.label for b in card.rows[0].buttons] == ["Keep", "Edit", "Forget"]
    assert set(actions) == {f"keep:{fid}", f"edit:{fid}", f"forget:{fid}"}
    assert all(b.key in actions for b in card.rows[0].buttons)
    assert set(A.durable_ids(actions)) == set(actions)


async def test_forget_removes_from_files_and_fact_store_after_a_restart(tmp_path):
    r = Rig(tmp_path)
    write(r.ws, "preferences", "Likes oat milk", "Hates mondays")
    write(r.ws, "profile", "Likes oat milk")
    await r.svc.review()
    actions = r.posts[0][2]
    ids = A.durable_ids(actions)
    fid = fact_id(topics.norm("Likes oat milk"))
    A.set_registry(A.ActionRegistry(tmp_path / "actions.db"))  # restart: only the stored action is left
    assert await A.registry().run(ids[f"forget:{fid}"]) == "ok"
    assert "oat milk" not in topics.read(topics.path(r.ws, "preferences"))
    assert "oat milk" not in topics.read(topics.path(r.ws, "profile"))
    assert "Hates mondays" in topics.read(topics.path(r.ws, "preferences"))
    store = FactStore(default_db(r.ws))
    try:
        assert store.search("oat milk") == []
        assert [f.text for f in store.search("mondays")] == ["Hates mondays"]
    finally:
        store.close()
    assert A.registry().state(ids[f"keep:{fid}"]) == "used"  # Keep / Forget are one choice
    assert r.said == ["Forgotten."]


async def test_forget_also_drops_a_remembered_fact_without_a_file(tmp_path):
    r = Rig(tmp_path)
    store = FactStore(default_db(r.ws))
    from personal_claude_assistant.memory.store import Fact

    store.add(Fact("Allergic to nuts", "remember", SUNDAY_18.date().isoformat(), "profile", 1.0))
    store.close()
    assert r.texts() == ["Allergic to nuts"]
    assert r.svc.forget(topics.norm("Allergic to nuts")) is True
    assert r.texts() == []


async def test_keep_confirms_and_is_not_asked_again(tmp_path):
    r = Rig(tmp_path)
    write(r.ws, "preferences", "Likes oat milk")
    await r.svc.review()
    ids = A.durable_ids(r.posts[0][2])
    fid = fact_id(topics.norm("Likes oat milk"))
    assert await A.registry().run(ids[f"keep:{fid}"]) == "ok"
    assert r.texts() == []
    assert "Likes oat milk" in topics.read(topics.path(r.ws, "preferences"))  # still there
    assert await A.registry().run(ids[f"forget:{fid}"]) == "used"  # the group is closed


async def test_edit_button_asks_for_the_new_text_then_edit_rewrites_everywhere(tmp_path):
    r = Rig(tmp_path)
    write(r.ws, "places", "Lives in Berlin")
    write(r.ws, "profile", "Lives in Berlin")
    await r.svc.review()
    ids = A.durable_ids(r.posts[0][2])
    fid = fact_id(topics.norm("Lives in Berlin"))
    assert await A.registry().run(ids[f"edit:{fid}"]) == "ok"
    assert f"/learned edit #{fid}" in r.said[0] and "Lives in Berlin" in r.said[0]
    assert await A.registry().run(ids[f"edit:{fid}"]) == "ok"  # Edit stays open (not one-shot)
    assert r.svc.edit(topics.norm("Lives in Berlin"), "Lives in Hamburg") is True
    for name in ("places", "profile"):
        text = topics.read(topics.path(r.ws, name))
        assert "Lives in Hamburg" in text and "Berlin" not in text
    store = FactStore(default_db(r.ws))
    try:
        assert store.search("Berlin") == []
        assert [f.text for f in store.search("Hamburg")][:1] == ["Lives in Hamburg"]
    finally:
        store.close()
    assert r.texts() == []  # the corrected text counts as confirmed


async def test_slash_commands_by_id(tmp_path):
    r = Rig(tmp_path)
    write(r.ws, "places", "Lives in Berlin", "Has a dog")
    fid = fact_id(topics.norm("Lives in Berlin"))
    assert (await run_command(r.svc, "")) == ""
    assert "Usage" in await run_command(r.svc, "edit " + fid)
    assert "No such fact" in await run_command(r.svc, "forget zzzzzz")
    assert "Changed to" in await run_command(r.svc, f"edit #{fid} Lives in Bonn")
    assert "Lives in Bonn" in topics.read(topics.path(r.ws, "places"))
    bonn = fact_id(topics.norm("Lives in Bonn"))
    assert "Forgotten" in await run_command(r.svc, f"forget {bonn}")
    assert "Bonn" not in topics.read(topics.path(r.ws, "places"))
    dog = fact_id(topics.norm("Has a dog"))
    assert "Kept" in await run_command(r.svc, f"keep {dog}")


async def test_only_this_instances_workspace_is_read(tmp_path):
    mine, other = Rig(tmp_path / "a"), Rig(tmp_path / "b")
    write(other.ws, "people", "Sam likes jazz")
    write(mine.ws, "people", "Alex likes rock")
    assert mine.texts() == ["Alex likes rock"]
    assert mine.svc.find(fact_id(topics.norm("Sam likes jazz"))) is None


async def test_command_and_tool_post_the_card_into_the_chat(tmp_path):
    from fakes import CardChannel

    from personal_claude_assistant.core.interfaces import IncomingMessage

    ch = CardChannel()
    ws = tmp_path / "ws"
    ws.mkdir()
    write(ws, "preferences", "Likes oat milk")
    ctx = FeatureContext(
        settings=type("S", (), {"agent": type("A", (), {"workspace": ws})()})(),
        channels={"fake": ch},
        data_dir=tmp_path,
    )
    f = LearnedFeature()
    f.build(ctx, LearnedConfig())
    handler = f.commands()["learned"]
    assert await handler(IncomingMessage("fake", "c1", "u", "/learned"), "") == ""
    text, card, buttons, _ = ch.sent[0]
    assert "oat milk" in text and len(buttons) == 3 and card.rows
    out = await handler(IncomingMessage("none", "c1", "u", ""), "")  # no such channel: plain text
    assert "oat milk" in out


async def test_app_api_list_edit_forget(tmp_path):
    import httpx
    from fastapi import APIRouter, FastAPI

    from personal_claude_assistant.core.feature import ApiDeps

    ws = tmp_path / "ws"
    ws.mkdir()
    write(ws, "preferences", "Likes oat milk", "Prefers tea after 5pm")
    f = LearnedFeature()
    settings = type("S", (), {"agent": type("A", (), {"workspace": ws})()})()
    f.build(FeatureContext(settings=settings, channels={}, data_dir=tmp_path), LearnedConfig())

    async def auth() -> str:
        return "dev"

    router = APIRouter(prefix="/api/v1")
    f.api_routes(router, ApiDeps(auth=auth))
    app = FastAPI()
    app.include_router(router)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        resp = await c.get("/api/v1/learned")
        got = resp.json()
        assert got["count"] == 2, resp.text
        oat = next(i for i in got["items"] if "oat" in i["text"])
        r = await c.patch(f"/api/v1/learned/{oat['id']}", json={"text": "Likes almond milk"})
        assert r.status_code == 200 and r.json()["text"] == "Likes almond milk"
        assert (await c.patch(f"/api/v1/learned/{oat['id']}", json={"text": "x"})).status_code == 404
        assert (await c.patch(f"/api/v1/learned/{r.json()['id']}", json={"text": " "})).status_code == 400
        tea = next(i for i in (await c.get("/api/v1/learned")).json()["items"] if "tea" in i["text"])
        assert (await c.delete(f"/api/v1/learned/{tea['id']}")).status_code == 200
        assert (await c.delete(f"/api/v1/learned/{tea['id']}")).status_code == 404
