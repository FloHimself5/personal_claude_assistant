"""Live leave-by (one notification updated in place) and files that open on the phone."""

from datetime import timedelta

from test_open_on_mac import Chan
from test_transit import BERLIN, at, make

from personal_claude_assistant.channels.app_ch import AppChannel
from personal_claude_assistant.channels.app_log import AppLog
from personal_claude_assistant.config import FilesConfig
from personal_claude_assistant.core.interfaces import Notice, OutgoingMessage
from personal_claude_assistant.core.notice import live_notice
from personal_claude_assistant.core.notify import Notify
from personal_claude_assistant.delegation.store import JobStore
from personal_claude_assistant.library.store import LibraryStore
from personal_claude_assistant.tools.files import SendRoots
from personal_claude_assistant.transit import plan


def attach_live(svc):
    got: list[tuple[str, dict]] = []

    async def live_send(text, live):
        got.append((text, live))

    svc.live_send = live_send
    return got


async def test_live_starts_30_min_before_updates_on_change_and_ends_at_departure(tmp_path):
    svc, api, clock = make(tmp_path, sent=[])
    got = attach_live(svc)
    await svc.tick()  # planned: leave-by 08:40
    assert got == []
    clock.t = at(8, 5)  # not yet in the 30-min window
    await svc.tick()
    assert got == []
    clock.t = at(8, 11)
    await svc.tick()
    assert len(got) == 1
    text, live = got[0]
    assert text.startswith("Leave 8:40") and "S1" in text
    assert live["id"] and live["state"] == "active" and live["depart_at"] == at(8, 40).isoformat()
    assert live["starts_at"] == at(8, 10).isoformat() and live["line"] == "S1" and live["from"] == "Home Stop"
    await svc.tick()  # nothing changed: no new update
    assert len(got) == 1
    clock.t = at(8, 41)
    await svc.tick()
    assert got[-1][1]["state"] == "done" and got[-1][1]["id"] == live["id"]
    n = len(got)
    await svc.tick()
    assert len(got) == n  # done once


async def test_no_live_when_the_bot_was_down_past_departure(tmp_path):
    svc, api, clock = make(tmp_path, sent=[])
    got = attach_live(svc)
    await svc.tick()
    clock.t = at(8, 50)
    await svc.tick()
    assert got == []


def test_live_payload_and_signature():
    t = plan.Trip(
        "e1", "Dentist", at(9, 0).isoformat(), at(8, 55).isoformat(), {"name": "X"}, at(8, 12).isoformat()
    )
    t.line, t.ride_departure, t.delay_min = "S6", at(8, 21).isoformat(), 0
    d = plan.live_data(t, BERLIN)
    assert d["id"] == "leave:e1" and d["dest"]["name"] == "X"
    a = plan.live_signature(d)
    t.delay_min = 4
    assert plan.live_signature(plan.live_data(t, BERLIN)) != a
    assert plan.live_text(t, BERLIN).startswith("Leave 8:12 · S6 08:21")
    assert d["starts_at"] == (at(8, 12) - timedelta(minutes=30)).isoformat()


async def test_app_updates_one_message_per_live_id_and_discord_gets_none(tmp_path):
    app = AppChannel(AppLog(tmp_path / "a.db"), "owner")
    discord = Chan()
    discord.name = "discord"
    n = Notify({"discord": discord, "app": app}, "both", lambda: {"discord": "1", "app": "owner"})
    live = {"id": "leave:e1", "state": "active", "depart_at": "x"}
    await n.fanout.send(OutgoingMessage("main", "Leave 8:12", notice=live_notice(live, "Leave 8:12")))
    await n.fanout.send(
        OutgoingMessage("main", "Leave 8:15", notice=live_notice({**live, "depart_at": "y"}, "Leave 8:15"))
    )
    await n.fanout.send(
        OutgoingMessage("main", "x", notice=live_notice({"id": "leave:e2", "state": "active"}, "x"))
    )
    msgs = [app.present(m) for m in app.log.history("owner")]
    assert len(msgs) == 2 and msgs[0]["text"] == "Leave 8:15"
    assert msgs[0]["live"]["depart_at"] == "y" and msgs[0]["kind"] == "time_critical"
    assert discord.sent == []


# ---- files that open on the phone -----------------------------------------------------------------


def _roots(tmp_path, **kw):
    data = tmp_path / "data"
    lib = LibraryStore(data / "state.db", data / "library")
    (data / "reports").mkdir(parents=True)
    (data / "reports" / "a.pdf").write_bytes(b"%PDF")
    return SendRoots(data, lib, JobStore(data / "state.db"), {}, **kw)


async def test_send_file_from_the_app_is_marked_auto_open(tmp_path):
    app = AppChannel(AppLog(tmp_path / "a.db"), "owner")
    roots = _roots(tmp_path, auto_open_max_mb=12)
    from personal_claude_assistant.tools.files import file_tools

    tools = {t.name: t.handler for t in file_tools(roots, app, "owner", None, "", True)}
    res = await tools["send_file"]({"ref": "a.pdf"})
    assert "Sent" in res["content"][0]["text"]
    f = app.present(app.log.history("owner")[0])["files"][0]
    assert f["name"] == "a.pdf" and f["auto_open"] is True and f["auto_open_max_mb"] == 12


async def test_send_file_from_discord_keeps_the_mac_buttons_and_no_auto_open(tmp_path):
    roots = _roots(tmp_path)
    ch = Chan()
    ch.name = "discord"
    from personal_claude_assistant.tools.files import file_tools

    tools = {t.name: t.handler for t in file_tools(roots, ch, "C", None, "", True)}
    await tools["send_file"]({"ref": "a.pdf"})
    assert ch.sent[0][1]  # buttons


def test_auto_open_default_is_20_mb():
    assert FilesConfig().auto_open_max_mb == 20
    assert Notice(auto_open=20).auto_open == 20
