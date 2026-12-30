"""Admin console: automation management (levels per person, kill switch, compare matrix, "Jarvis did" feed,
needs-attention lines). Fakes only; the other instance's done log is a temp sqlite file."""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient
from test_admin_control import LOCAL, Rig, _app, _rows, _signed_in

from personal_claude_assistant.admin_console import automations
from personal_claude_assistant.core.autonomy import ActionKind, register_kind, unregister_kind
from personal_claude_assistant.core.donelog import DoneLog
from personal_claude_assistant.instances.home import instance_dir
from personal_claude_assistant.smarthome.automations import OFF_KIND, ON_KIND

SHOP = "kitchen.shopping_add"
PAY = "expenses.pay_bill"
SECRET = "SECRET-payload-text"


@pytest.fixture(autouse=True)
def kinds_registered():
    register_kind(ActionKind(SHOP, reversible=True, max_level="silent", default_level="ask",
                             title="Add to the shopping list"), undo=lambda p: None)  # fmt: skip
    register_kind(ActionKind(PAY, reversible=True, max_level="silent", default_level="ask", risks=("pay",)),
                  undo=lambda p: None)  # fmt: skip
    yield
    unregister_kind(SHOP)
    unregister_kind(PAY)


def _seed(rig: Rig, name: str, now: float):
    base = instance_dir(name, rig.root)
    (base / "data").mkdir(parents=True, exist_ok=True)
    dl = DoneLog(base / "data" / "autonomy.db", clock=lambda: now)
    return base, dl


def _fill(rig: Rig):
    now = time.time()
    _, dl = _seed(rig, "sam", now - 3 * 86400)
    dl.record(SHOP, "ask", "Milk is out", state="pending", payload={"x": SECRET})
    for _ in range(3):
        rid = dl.record(SHOP, "tell", "Eggs", undo={"x": SECRET})
        dl.set_state(rid, "undone")
    dl.close()
    _, dl = _seed(rig, "alex", now)
    dl.record(SHOP, "tell", "Bread", undo={"x": 1})
    dl.close()


async def test_autolevel_writes_overlay_audits_and_respects_cap(tmp_path):
    rig = Rig(tmp_path)
    out = await rig.ctl.run("console:Mac", "autolevel", "sam", {"kind": SHOP, "level": "tell"})
    assert out.ok and rig.sent[-1] == ("sam", "overrides", {"set": {"autonomy.levels": {SHOP: "tell"}}})
    assert rig.told[-1][0] == "sam" and "from the next restart" in rig.told[-1][1]
    assert ("console.autolevel", "sam") in [(a[1], a[2]) for a in rig.actions()]
    # above the cap / hard-never / unknown kinds / bad levels are refused and nothing is sent
    sent = len(rig.sent)
    assert not (await rig.ctl.run("console:Mac", "autolevel", "sam", {"kind": SHOP, "level": "loud"})).ok
    assert not (await rig.ctl.run("console:Mac", "autolevel", "sam", {"kind": PAY, "level": "ask"})).ok
    assert not (
        await rig.ctl.run("console:Mac", "autolevel", "sam", {"kind": "nope.x", "level": "silent"})
    ).ok
    assert not (await rig.ctl.run("console:Mac", "autolevel", "sam", {"kind": SHOP, "level": ""})).ok
    assert len(rig.sent) == sent
    assert [a for a in rig.actions() if a[1] == "console.autolevel"][-1][3].startswith("failed")


async def test_autolevel_keeps_config_levels_and_undo(tmp_path):
    rig = Rig(tmp_path)
    base = instance_dir("sam", rig.root)
    base.mkdir(parents=True)
    (base / "config.yaml").write_text("autonomy:\n  levels:\n    kitchen.other: 'off'\n")
    out = await rig.ctl.run("console:Mac", "autolevel", "sam", {"kind": SHOP, "level": "silent"})
    assert out.ok
    assert rig.sent[-1][2] == {"set": {"autonomy.levels": {"kitchen.other": "off", SHOP: "silent"}}}


async def test_kill_switch_needs_typed_confirmation(tmp_path):
    rig = Rig(tmp_path)
    first = await rig.ctl.run("console:Mac", "autokill", "sam", {"on": "true"})
    assert not first.ok and first.confirm and rig.sent == []
    bad = await rig.ctl.run("console:Mac", "autokill", "sam", {"on": "true"}, first.confirm["nonce"], "x")
    assert not bad.ok and rig.sent == []
    c = (await rig.ctl.run("console:Mac", "autokill", "sam", {"on": "true"})).confirm
    out = await rig.ctl.run("console:Mac", "autokill", "sam", {"on": "true"}, c["nonce"], "sam")
    assert out.ok and rig.sent[-1][2] == {"set": {"autonomy.kill_switch": True}}
    assert "kill switch" in rig.told[-1][1]


def test_person_kinds_levels_hints_and_pending(tmp_path):
    rig = Rig(tmp_path)
    _fill(rig)
    row = _rows()[1]
    row["summary"]["control"]["overrides"] = {"autonomy.levels": {SHOP: "tell"}}
    p = automations.person_kinds("sam", row, rig.root)
    k = next(x for x in p["kinds"] if x["name"] == SHOP)
    assert k["level"] == "ask" and k["lowered"] and k["cap"] == "silent" and k["overridden"]
    assert k["label"] == "Kitchen and shopping: Add to the shopping list" and k["last"]["state"] in (
        "undone",
        "pending",
    )
    pay = next(x for x in p["kinds"] if x["name"] == PAY)
    assert pay["locked"] and pay["choices"] == [] and pay["cap"] == "off"
    items = automations.pending_items(row)
    assert items[0]["akind"] == SHOP and items[0]["to"] == "Do it and tell"
    assert automations.pending_items(_rows()[0]) == []


def test_feed_and_attention_are_content_free(tmp_path):
    rig = Rig(tmp_path)
    _fill(rig)
    rows = _rows()
    fd = automations.feed(rows, rig.root)
    assert {i["person"] for i in fd["items"]} == {"alex", "sam"} and fd["items"][0]["title"] == "Bread"
    assert SECRET not in repr(fd)
    assert {i["person"] for i in automations.feed(rows, rig.root, person="sam")["items"]} == {"sam"}
    assert all(i["state"] == "undone" for i in automations.feed(rows, rig.root, state="undone")["items"])
    assert automations.feed(rows, rig.root, kind="other.x")["items"] == []
    lines = [(n["name"], n["line"]) for n in automations.attention(rows, rig.root)]
    assert ("sam", "1 automation ask waiting for more than a day") in lines
    assert any(n == "sam" and "lowered itself" in line for n, line in lines)
    assert not [x for x in lines if x[0] == "alex"]


def test_screens_and_form_flow(tmp_path):
    app, rig = _app(tmp_path)
    _fill(rig)
    with TestClient(app, client=LOCAL) as c:
        for p in ("/admin/people/sam/automations", "/admin/compare/automations", "/admin/activity/did"):
            assert c.get(p, follow_redirects=False).status_code == 303
        _signed_in(c, rig.svc)
        sam = c.get("/admin/people/sam/automations").text
        assert (
            "Add to the shopping list" in sam and "Lowered itself" in sam and "Pause all automations" in sam
        )
        assert "locked" in sam and 'name="level"' in sam and SECRET not in sam
        assert "Automation “Kitchen and shopping: Add to the shopping list”" not in sam  # no pending overlay
        cx = c.get("/admin/compare/automations").text
        assert "Add to the shopping list" in cx and "/admin/people/alex/automations" in cx
        did = c.get("/admin/activity/did?person=sam&state=undone").text
        assert "Eggs" in did and "Bread" not in did and SECRET not in did
        ov = c.get("/admin").text
        assert "waiting for more than a day" in ov and "/admin/people/sam/automations" in ov
        r = c.post(
            "/admin/do",
            data={
                "action": "autolevel",
                "target": "sam",
                "kind": SHOP,
                "level": "tell",
                "back": "/admin/people/sam/automations",
            },
            follow_redirects=False,
        )
        assert r.status_code == 303 and "ok=1" in r.headers["location"]
        assert rig.sent[-1][2] == {"set": {"autonomy.levels": {SHOP: "tell"}}}
        page = c.post(
            "/admin/do",
            data={
                "action": "autokill",
                "target": "sam",
                "on": "true",
                "back": "/admin/people/sam/automations",
            },
        ).text
        assert "Pause" in page and "Type" in page and 'name="on" value="true"' in page
        assert not any(s[2] == {"set": {"autonomy.kill_switch": True}} for s in rig.sent)


def test_when_a_person_came_home_or_left_is_not_shown(tmp_path):
    app, rig = _app(tmp_path)
    _, dl = _seed(rig, "sam", time.time())
    dl.record(ON_KIND, "tell", "ARRIVED-TITLE", undo={"x": 1})
    dl.record(OFF_KIND, "tell", "LEFT-TITLE", undo={"x": 1})
    dl.close()
    rows = _rows()
    fd = automations.feed(rows, rig.root)
    assert fd["items"] == [] and fd["kinds"] == []
    kinds = automations.person_kinds("sam", rows[1], rig.root)["kinds"]
    mine = [k for k in kinds if k["name"] in (ON_KIND, OFF_KIND)]
    assert len(mine) == 2 and all(k["hidden"] and k["last"] is None for k in mine)
    with TestClient(app, client=LOCAL) as c:
        _signed_in(c, rig.svc)
        page = c.get("/admin/people/sam/automations").text
        assert "not shown (it would tell" in page
        for text in (page, c.get("/admin/activity/did").text, c.get("/admin/compare/automations").text):
            assert "ARRIVED-TITLE" not in text and "LEFT-TITLE" not in text
