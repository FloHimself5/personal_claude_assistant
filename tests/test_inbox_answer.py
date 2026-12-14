"""Uniform inbox items and `POST /inbox/<id>/answer`: approve/deny, options, text, idempotency, errors."""

import sqlite3
from types import SimpleNamespace

import pytest
from test_app_api import USER, Clock, make_client, pair, running  # noqa: F401

from personal_claude_assistant.app_api.devices import DeviceStore
from personal_claude_assistant.app_api.inbox_answer import job_items
from personal_claude_assistant.autonomy.feature import _with_answer
from personal_claude_assistant.channels.app_ch import AppChannel
from personal_claude_assistant.channels.app_log import AppLog
from personal_claude_assistant.core import autonomy_service
from personal_claude_assistant.core.inbox_answers import InboxAnswers, answers_for
from personal_claude_assistant.core.notice import make_notice

BASE = "/api/v1/inbox"


@pytest.fixture
def parts(tmp_path):
    clock = Clock()
    log = AppLog(tmp_path / "app.db", clock=clock)
    ch = AppChannel(log, USER, clock=clock)
    devices = DeviceStore(tmp_path / "app.db", clock=clock)
    yield ch, devices, clock
    log.close()
    devices.close()


class FakeLive:
    def __init__(self) -> None:
        self.got: list[str] = []
        self.p = SimpleNamespace(answered=False, resolve=self.resolve)

    async def resolve(self, text: str) -> None:
        self.got.append(text)
        self.p.answered = True

    def snapshot(self, active_only: bool = False):
        if self.p.answered:
            return []
        return [
            {
                "id": "j1",
                "agent": "research",
                "title": "Research",
                "needs_you": True,
                "started_at": 100.0,
                "elapsed": 50,
                "pending": {"kind": "question", "options": [], "summary": "Which year?", "waiting_s": 20},
            }
        ]

    def pending(self, job_id: str):
        return self.p


class FakeAutonomy:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    async def approve(self, rid: str) -> str:
        self.calls.append(("approve", rid))
        return "done"

    async def deny(self, rid: str) -> str:
        self.calls.append(("deny", rid))
        return "denied"


async def _noop(a: str) -> None: ...


async def test_uniform_items_order_count_and_answer_kinds(parts, tmp_path):
    ch, devices, clock = parts
    await ch.send_actions(
        USER,
        "Calendar: add lunch?",
        ["Yes", "No"],
        _noop,
        once=True,
        notice=make_notice("needs_you", inbox="calendar"),
    )
    await ch.send_actions(
        USER,
        "Run X wants to send mail",
        ["Allow", "Allow for this task", "Deny"],
        _noop,
        once=True,
        notice=make_notice("needs_you", open="task:1", inbox="question", inbox_id="job:1"),
    )

    def src():
        return [
            {"id": "money:a", "kind": "money", "title": "old", "created": 1.0},
            {"id": "money:b", "kind": "money", "title": "low", "urgency": "low", "created": 0.5},
        ]

    live = FakeLive()
    h = pair(devices)
    async with (
        make_client(ch, devices, clock, tmp_path, inbox_sources=[src], jobs=SimpleNamespace(live=live)) as c,
        running(ch, lambda m: None),
    ):
        r = (await c.get(BASE, headers=h)).json()
        ids = [i["id"] for i in r["items"]]
        assert r["count"] == 5 and set(ids[:2]) == {"job:1", "job:j1"}  # high urgency first
        assert ids[-1] == "money:b"  # low last
        by = {i["id"]: i for i in r["items"]}
        assert ids.index("money:a") < ids.index("money:b")
        assert by["job:1"]["source"] == "jobs" and by["job:1"]["urgency"] == "high"
        a = by["job:1"]["answer"]
        assert a["kind"] == "approve_deny" and [o["label"] for o in a["options"]] == ["Allow for this task"]
        assert by["job:j1"]["answer"] == {"kind": "text"}
        cal = next(i for i in r["items"] if i["kind"] == "calendar")
        assert cal["answer"]["kind"] == "options" and cal["source"] == "chat"
        assert by["money:a"]["answer"] == {"kind": "open"}


async def test_answer_card_text_idempotent_and_errors(parts, tmp_path):
    ch, devices, clock = parts
    got: list[str] = []

    async def on(a: str) -> None:
        got.append(a)

    await ch.send_actions(
        USER,
        "Run X wants to send mail",
        ["Allow", "Deny"],
        on,
        once=True,
        notice=make_notice("needs_you", open="task:1", inbox="question", inbox_id="job:1"),
    )
    await ch.send_actions(USER, "Calendar: add lunch?", ["Yes", "No"], on, once=True)
    live = FakeLive()
    h = pair(devices)
    async with (
        make_client(ch, devices, clock, tmp_path, jobs=SimpleNamespace(live=live)) as c,
        running(ch, lambda m: None),
    ):
        r = (await c.get(BASE, headers=h)).json()
        cal = next(i for i in r["items"] if i["kind"] == "calendar")
        post = c.post
        assert (
            await post(f"{BASE}/job:1/answer", headers=h, json={"kind": "text", "text": "x"})
        ).status_code == 400
        assert (await post(f"{BASE}/job:1/answer", headers=h, json={"kind": "bogus"})).status_code == 400
        ok = await post(f"{BASE}/job:1/answer", headers=h, json={"kind": "approve", "client_id": "c1"})
        assert ok.status_code == 200 and ok.json()["answer"] == "Allow" and not ok.json()["duplicate"]
        await ch.drain()
        assert got == ["Allow"]
        again = await post(f"{BASE}/job:1/answer", headers=h, json={"kind": "approve", "client_id": "c1"})
        assert again.json()["duplicate"] is True and got == ["Allow"]
        other = await post(f"{BASE}/job:1/answer", headers=h, json={"kind": "deny", "client_id": "c2"})
        assert other.status_code == 409
        assert (await post(f"{BASE}/nope/answer", headers=h, json={"kind": "approve"})).status_code == 404
        bad = await post(f"{BASE}/{cal['id']}/answer", headers=h, json={"kind": "option", "option_id": "zzz"})
        assert bad.status_code == 400
        opt = cal["answer"]["options"][1]
        r2 = await post(
            f"{BASE}/{cal['id']}/answer", headers=h, json={"kind": "option", "option_id": opt["id"]}
        )
        assert r2.json()["answer"] == "No"
        # free text goes to the waiting job, which then leaves the inbox
        t = await post(f"{BASE}/job:j1/answer", headers=h, json={"kind": "text", "text": " 2024 "})
        assert t.status_code == 200 and live.got == ["2024"]
        assert (await c.get(BASE, headers=h)).json()["count"] == 0
        late = await post(f"{BASE}/job:j1/answer", headers=h, json={"kind": "text", "text": "z"})
        assert late.status_code == 409
    feed = answers_for(ch).feed()
    assert {e["inbox_id"] for e in feed} == {"job:1", cal["id"], "job:j1"}
    assert all(e["answered_by"] == "you" and e["state"] == "answered" for e in feed)


async def test_answer_autonomy_and_feature_handler(parts, tmp_path, monkeypatch):
    ch, devices, clock = parts
    fake = FakeAutonomy()
    monkeypatch.setattr(autonomy_service, "autonomy", lambda: fake)

    def src():
        return [
            {"id": "autonomy:r1", "kind": "approval", "title": "Do it?"},
            {
                "id": "tip:1",
                "kind": "other",
                "title": "Pick",
                "answer": {"kind": "options", "options": [{"id": "a", "label": "A"}]},
            },
        ]

    seen: list[str] = []

    async def handler(item_id, answer):
        if not item_id.startswith("tip:"):
            return None
        if answer["option_id"] != "a":
            raise ValueError("unknown option")
        seen.append(item_id)
        return "A"

    h = pair(devices)
    async with (
        make_client(ch, devices, clock, tmp_path, inbox_sources=[src], inbox_answerers=[handler]) as c,
        running(ch, lambda m: None),
    ):
        items = (await c.get(BASE, headers=h)).json()["items"]
        assert next(i for i in items if i["id"] == "autonomy:r1")["answer"]["kind"] == "approve_deny"
        r = await c.post(f"{BASE}/autonomy:r1/answer", headers=h, json={"kind": "deny"})
        assert r.json()["answer"] == "denied" and fake.calls == [("deny", "r1")]
        bad = await c.post(f"{BASE}/tip:1/answer", headers=h, json={"kind": "option", "option_id": "q"})
        assert bad.status_code == 400
        ok = await c.post(f"{BASE}/tip:1/answer", headers=h, json={"kind": "option", "option_id": "a"})
        assert ok.json()["answer"] == "A" and seen == ["tip:1"]
    # autonomy answers are not duplicated into the store: the autonomy feed row shows them
    assert [e["inbox_id"] for e in answers_for(ch).feed()] == ["tip:1"]


def test_feed_fields_are_additive_and_job_items_shape():
    row = {"id": "r1", "state": "approved", "created": 5.0}
    out = _with_answer(row)
    assert out["answered_by"] == "you" and out["inbox_id"] == "autonomy:r1" and out["state"] == "approved"
    assert "answered_by" not in _with_answer({**row, "state": "done"})
    assert job_items(FakeLive())[0]["id"] == "job:j1"


def test_store_retention_and_by_client(tmp_path):
    now = [1000.0]
    s = InboxAnswers(sqlite3.connect(tmp_path / "x.db"), lambda: now[0])
    s.record("a", client_id="c", source="s", title="t", kind="text", answer="x")
    assert s.by_client("c")["item_id"] == "a" and s.by_client("") is None
    now[0] += 40 * 86400
    s.record("b", client_id="", source="s", title="t", kind="text", answer="y")
    assert s.get("a") is None and s.get("b")
