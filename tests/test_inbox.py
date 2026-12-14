"""Action inbox: open chat cards with their own buttons, digests (marked read), feature items."""

import pytest
from test_app_api import USER, Clock, make_client, pair, running  # noqa: F401

from personal_claude_assistant.app_api.devices import DeviceStore
from personal_claude_assistant.channels.app_ch import AppChannel
from personal_claude_assistant.channels.app_log import AppLog
from personal_claude_assistant.core.interfaces import OutgoingMessage
from personal_claude_assistant.core.notice import make_notice


@pytest.fixture
def parts(tmp_path):
    clock = Clock()
    log = AppLog(tmp_path / "app.db", clock=clock)
    ch = AppChannel(log, USER, clock=clock)
    devices = DeviceStore(tmp_path / "app.db", clock=clock)
    yield ch, devices, clock
    log.close()
    devices.close()


async def test_inbox_lists_cards_digests_and_sources(parts, tmp_path):
    ch, devices, clock = parts
    got: list[str] = []

    async def on(a: str) -> None:
        got.append(a)

    await ch.send_actions(
        USER, "Run X wants to send mail", ["Allow", "Deny"], on, once=True,
        notice=make_notice("needs_you", open="task:1", inbox="approval"),
    )  # fmt: skip
    await ch.send_actions(USER, "Calendar: add lunch?", ["Yes", "No"], on, once=True)
    await ch.send(
        OutgoingMessage(
            USER, "Digest\n• one", notice=make_notice("report", "for_you", "chat", inbox="digest")
        )
    )
    await ch.send(OutgoingMessage(USER, "plain reply"))
    h = pair(devices)
    src = lambda: [{"id": "money:uncategorized", "kind": "money", "title": "2 expenses", "open": "money"}]  # noqa: E731
    async with (
        make_client(ch, devices, clock, tmp_path, inbox_sources=[src]) as c,
        running(ch, lambda m: None),
    ):
        r = (await c.get("/api/v1/inbox", headers=h)).json()
        kinds = {i["kind"] for i in r["items"]}
        assert kinds == {"approval", "calendar", "digest", "money"} and r["count"] == 4
        appr = next(i for i in r["items"] if i["kind"] == "approval")
        assert [a["label"] for a in appr["actions"]] == ["Allow", "Deny"] and appr["open"] == "task:1"
        act = appr["actions"][0]
        # acting from the inbox is the same call as the card button
        assert (await c.post("/api/v1/actions", headers=h, json=act)).status_code == 200
        await ch.drain()
        assert got == ["Allow"]
        digest = next(i for i in r["items"] if i["kind"] == "digest")
        assert (await c.post("/api/v1/inbox/read", headers=h, json={"id": digest["id"]})).status_code == 200
        assert (await c.post("/api/v1/inbox/read", headers=h, json={"id": appr["id"]})).status_code == 404
        r = (await c.get("/api/v1/inbox", headers=h)).json()
        assert {i["kind"] for i in r["items"]} == {"calendar", "money"}  # answered + read ones are gone


async def test_inbox_empty_and_expired(parts, tmp_path):
    ch, devices, clock = parts

    async def on(a: str) -> None: ...

    await ch.send_actions(USER, "Q?", ["A"], on, timeout=10)
    h = pair(devices)
    async with make_client(ch, devices, clock, tmp_path) as c:
        assert (await c.get("/api/v1/inbox", headers=h)).json()["count"] == 1
        clock.t += 20
        assert (await c.get("/api/v1/inbox", headers=h)).json()["count"] == 0
        assert (await c.get("/api/v1/inbox")).status_code == 401


# --- thumbs + weekly feedback review (M05) ---------------------------------------------------------

import json  # noqa: E402
from datetime import UTC, datetime, timedelta  # noqa: E402

from personal_claude_assistant.config import FeedbackConfig  # noqa: E402
from personal_claude_assistant.feedback.feature import WeeklyReview, build_prompt, parse_fixes  # noqa: E402


async def test_feedback_endpoint_stores_and_validates(parts, tmp_path):
    ch, devices, clock = parts
    uid = ch.log.add_message(USER, "user", "turn the lamp on", {})
    rid = ch.log.add_message(USER, "assistant", "I cannot do that", {})
    h = pair(devices)
    async with make_client(ch, devices, clock, tmp_path) as c:
        post = lambda **b: c.post("/api/v1/chat/feedback", headers=h, json=b)  # noqa: E731
        assert (await post(message_id=str(rid), rating=-1, note="wrong tool")).status_code == 200
        assert ch.log.rating(rid) == -1
        assert (await post(message_id=str(uid), rating=1)).status_code == 404  # only replies
        assert (await post(message_id="9999", rating=1)).status_code == 404
        assert (await post(message_id=str(rid), rating=5)).status_code == 400
        assert (await post(message_id=str(rid), rating=0)).status_code == 200 and ch.log.rating(rid) == 0
        await post(message_id=str(rid), rating=-1)
        msgs = (await c.get("/api/v1/messages", headers=h)).json()["messages"]
        assert [m["rating"] for m in msgs] == [0, -1]


async def test_delete_message_endpoint_is_idempotent(parts, tmp_path):
    ch, devices, clock = parts
    mid = ch.log.add_message(USER, "user", "oops", {})
    keep = ch.log.add_message(USER, "assistant", "fine", {})
    h = pair(devices)
    async with make_client(ch, devices, clock, tmp_path) as c:
        r = await c.delete(f"/api/v1/messages/{mid}", headers=h)
        assert r.json() == {"ok": True, "deleted": True}
        assert (await c.delete(f"/api/v1/messages/{mid}", headers=h)).json()["deleted"] is False
        msgs = (await c.get("/api/v1/messages", headers=h)).json()["messages"]
        assert [m["id"] for m in msgs] == [str(keep)]
        assert (await c.delete(f"/api/v1/messages/{mid}")).status_code == 401


class FakeLlm:
    def __init__(self, answer: str) -> None:
        self.answer, self.prompts = answer, []

    async def oneshot(self, prompt, **kw):
        self.prompts.append(prompt)
        return self.answer


async def test_weekly_review_redacts_caps_and_posts_once(parts, tmp_path):
    ch, _, clock = parts
    ch.log.add_message(USER, "user", "mail me at jane.doe@example.org from /Users/someone/x", {})
    rid = ch.log.add_message(USER, "assistant", "sorry, no", {})
    ch.log.set_feedback(USER, rid, -1)
    up = ch.log.add_message(USER, "assistant", "good reply", {})
    ch.log.set_feedback(USER, up, 1)
    llm, posted = FakeLlm("- add a mail tool (turn 1)\n" + "\n".join(f"- fix {i}" for i in range(9))), []

    async def post(text, card):
        posted.append((text, card))

    sunday = datetime.fromtimestamp(clock.t, UTC).replace(hour=20)
    sunday += timedelta(days=6 - sunday.weekday())
    rev = WeeklyReview(
        FeedbackConfig(), lambda: ch.log, lambda: llm, post, tmp_path / "s.json", lambda: sunday
    )
    clock.t = sunday.timestamp()
    assert rev.due(sunday)
    assert await rev.review(sunday) is True
    assert not rev.due(sunday)  # once per day
    assert len(llm.prompts) == 1 and "jane.doe@example.org" not in llm.prompts[0]
    assert "good reply" not in llm.prompts[0] and "/Users/someone" not in llm.prompts[0]
    assert len(posted[0][1].sections[0].lines) == 5
    assert json.loads((tmp_path / "s.json").read_text())["last"] == sunday.date().isoformat()


async def test_weekly_review_skips_without_feedback(parts, tmp_path):
    ch, _, clock = parts
    llm = FakeLlm("- x")
    rev = WeeklyReview(FeedbackConfig(), lambda: ch.log, lambda: llm, None, tmp_path / "s.json")  # type: ignore[arg-type]
    assert await rev.review() is False and llm.prompts == []


def test_prompt_and_parse():
    assert parse_fixes("- a\n\n* b\n1") == ["a", "b", "1"]
    p = build_prompt([{"request": "r", "reply": "x" * 2000, "note": "n"}])
    assert "Turn 1" in p and len(p) < 1500
