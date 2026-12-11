"""R04: the console's Secrets screen (names / set / last changed, never values) and "Scan now" / "Backup now"
through /ops/control, admin only and audited. Fakes only."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from test_admin_control import LOCAL, Rig, _app, _signed_in

from personal_claude_assistant.admin_console import views
from personal_claude_assistant.config import Settings
from personal_claude_assistant.instances import control, secrets_state

VALUE = "SUPER-SECRET-VALUE-12345"


def _settings(tmp_path, **sections) -> Settings:
    s = Settings(**sections)
    s.base_dir = tmp_path
    s.data_dir = tmp_path / "data"
    s.data_dir.mkdir(exist_ok=True)
    return s


def test_collect_reports_existence_and_mtime_never_values(tmp_path):
    s = _settings(tmp_path)
    (tmp_path / ".env").write_text(f"BRAVE_API_KEY={VALUE}\n")
    (s.data_dir / "dashboard_token").write_text(VALUE)
    (s.data_dir / "spotify_token.json").write_text(json.dumps({"refresh_token": VALUE}))
    (s.data_dir / "hue").mkdir()
    (s.data_dir / "hue" / "credentials.json").write_text("")  # empty: not set
    env = {"BRAVE_API_KEY": VALUE, "ZEPP_EMAIL": "  ", "TOMTOM_API_KEY": VALUE}
    out = secrets_state.collect(s, environ=env)
    blob = json.dumps(out)
    assert VALUE not in blob
    by = {i["name"]: i for i in out["items"]}
    assert by["BRAVE_API_KEY"]["set"] and by["BRAVE_API_KEY"]["changed"]
    assert not by["ZEPP_EMAIL"]["set"] and by["ZEPP_EMAIL"]["changed"] is None
    assert by["dashboard_token"]["set"] and by["spotify_token.json"]["set"]
    assert not by["hue credentials"]["set"] and not by["google/token.json"]["set"]
    assert set(by["BRAVE_API_KEY"]) == {"name", "group", "kind", "set", "changed"}


def test_missing_for_enabled_features(tmp_path):
    s = _settings(tmp_path)
    s.location.enabled = True
    s.spotify.enabled = True
    out = secrets_state.collect(s, environ={"OWNTRACKS_USER": "x"})
    assert "location: OWNTRACKS_PASSWORD missing" in out["missing"]
    assert "spotify: spotify_token.json missing" in out["missing"]
    assert not any(m.startswith("smarthome") for m in out["missing"])  # feature off: no warning
    out = secrets_state.collect(s, environ={"OWNTRACKS_USER": "x", "OWNTRACKS_PASSWORD": VALUE})
    assert not any(m.startswith("location") for m in out["missing"])


def test_mail_env_names_come_from_config_but_must_look_like_names(tmp_path):
    s = _settings(tmp_path)
    s.mail_listener.enabled = True
    s.mail_listener.password_env = "my secret; rm -rf /"  # not an env name: ignored, never echoed
    out = secrets_state.collect(s, environ={})
    assert "mail_listener: MAIL_USER missing" in out["missing"]
    assert "rm -rf" not in json.dumps(out)


class FakeSecurity:
    def __init__(self):
        self.last: dict = {}
        self.runs = 0

    def check(self):
        self.runs += 1
        self.last = {"files": 12, "new": 2, "findings": 3}


class FakeBackup:
    def __init__(self, healthy=True):
        self.healthy_, self.runs = healthy, 0

    def run_sync(self):
        self.runs += 1
        return f"backup ok: /Users/someone/{VALUE}"

    def healthy(self):
        return self.healthy_, f"/Users/someone/{VALUE}"


async def test_instance_handler_scan_backup_secrets(tmp_path, monkeypatch):
    s = _settings(tmp_path)
    monkeypatch.setenv("BRAVE_API_KEY", VALUE)
    sec, bak = FakeSecurity(), FakeBackup()
    handle = control.make_handler(s, None, sec, bak)
    assert await handle("scan", {}) == {"ok": True, "files": 12, "new": 2, "findings": 3}
    assert await handle("backup", {}) == {"ok": True, "healthy": True}
    assert sec.runs == 1 and bak.runs == 1
    assert VALUE not in json.dumps(await handle("backup", {}))  # the paths in its detail stay home
    sec_out = await handle("secrets", {})
    assert VALUE not in json.dumps(sec_out) and any(
        i["name"] == "BRAVE_API_KEY" and i["set"] for i in sec_out["items"]
    )
    off = control.make_handler(s)
    for action in ("scan", "backup"):
        with pytest.raises(control.ControlError):
            await off(action, {})


def test_view_drops_unknown_fields_and_values():
    entries = [{
        "name": "sam", "role": "user", "error": "",
        "reply": {"items": [{"name": "X", "group": "g", "kind": "env", "set": "yes", "changed": None, "value": VALUE},  # noqa: E501
                            "junk"], "missing": ["a: B missing"], "value": VALUE},
    }]  # fmt: skip
    out = views.secrets(entries)
    assert VALUE not in json.dumps(out)
    assert out[0]["entries"] == [{"name": "X", "group": "g", "kind": "env", "set": True, "changed": None}]
    assert views.secrets([{"name": "alex", "reply": None, "error": "not responding"}])[0]["known"] is False


def _wire(rig, replies=None, fail=None):
    sent = []

    def send(inst, action, body, root=None, timeout=10):
        sent.append((inst.name, action, body, timeout))
        if fail:
            raise control.ControlError(fail)
        return (replies or {}).get(action, {"ok": True})

    rig.ctl.send = send
    return sent


async def test_controller_scan_and_backup_audited(tmp_path):
    rig = Rig(tmp_path)
    sent = _wire(
        rig,
        {"scan": {"ok": True, "files": 9, "new": 1, "findings": 4}, "backup": {"ok": True, "healthy": False}},
    )
    out = await rig.ctl.run("console:Mac", "scan", "sam")
    assert out.ok and "1 new finding(s) in 9 files" in out.line and sent[0][:3] == ("sam", "scan", {})
    assert sent[0][3] >= 60  # long timeout for slow operations
    out = await rig.ctl.run("console:Mac", "backup", "sam")
    assert out.ok and "FAILED" in out.line
    acts = [(a, t) for _actor, a, t, _res in rig.actions()]
    assert ("console.scan", "sam") in acts and ("console.backup", "sam") in acts
    assert not (await rig.ctl.run("console:Mac", "scan", "nobody")).ok
    _wire(rig, fail="security scan is off on this instance")
    out = await rig.ctl.run("console:Mac", "scan", "sam")
    assert not out.ok and "off on this instance" in out.line
    assert any("failed" in r for *_x, r in rig.actions())  # failures are audited too


async def test_controller_secrets_per_instance(tmp_path):
    rig = Rig(tmp_path)
    reply = {"items": [{"name": "TOMTOM_API_KEY", "group": "Driving", "kind": "env", "set": False, "changed": None}],  # noqa: E501
             "missing": ["driving: TOMTOM_API_KEY missing"]}  # fmt: skip
    _wire(rig, {"secrets": reply})
    out = await rig.ctl.secrets()
    assert [o["name"] for o in out] == ["alex", "sam"] and out[0]["missing"] == reply["missing"]
    _wire(rig, fail="sam refused: 401")
    assert (await rig.ctl.secrets())[0]["known"] is False


def test_secrets_screen_and_security_buttons(tmp_path):
    app, rig = _app(tmp_path)
    reply = {"items": [{"name": "OWNTRACKS_PASSWORD", "group": "Location (OwnTracks)", "kind": "env", "set": False,  # noqa: E501
                        "changed": None, "value": VALUE},
                       {"name": "dashboard_token", "group": "Dashboard", "kind": "file", "set": True,
                        "changed": "2026-12-01T10:00:00+01:00"}],
             "missing": ["location: OWNTRACKS_PASSWORD missing"], "token": VALUE}  # fmt: skip
    sent = _wire(rig, {"secrets": reply, "scan": {"ok": True, "files": 3, "new": 0, "findings": 0}})
    with TestClient(app, client=LOCAL) as c:
        assert c.get("/admin/secrets", follow_redirects=False).status_code == 303  # signed out
        assert c.get("/admin/api/v1/secrets").status_code == 401
        token = _signed_in(c, rig.svc)
        page = c.get("/admin/secrets").text
        assert "Missing for an enabled feature: location: OWNTRACKS_PASSWORD missing" in page
        assert (
            "dashboard_token" in page and 'datetime="2026-12-01T10:00:00+01:00"' in page and "missing" in page
        )
        assert c.get("/admin/people/sam/secrets").text.count("dashboard_token") == 1  # one person per page
        api = c.get("/admin/api/v1/secrets", headers={"Authorization": f"Bearer {token}"})
        assert api.status_code == 200 and VALUE not in api.text and VALUE not in page
        sec = c.get("/admin/security").text
        assert "Scan now" in sec and "Back up now" in sec
        r = c.post("/admin/do", data={"action": "scan", "target": "sam", "back": "/admin/security"},
                   follow_redirects=False)  # fmt: skip
        assert r.status_code == 303 and r.headers["location"].startswith("/admin/system/health?msg=")
        assert "scan" in [a for _n, a, *_ in sent]
        assert "console.scan" in [a for _x, a, _t, _r in rig.actions()]
        j = c.post("/admin/api/v1/control", headers={"Authorization": f"Bearer {token}"},
                   json={"action": "backup", "target": "sam"})  # fmt: skip
        assert j.status_code == 200 and j.json()["ok"] is True


def test_security_live_mark_changes_after_a_scan():
    from personal_claude_assistant.admin_console.web import live_marks

    rows = [{"name": "sam", "enabled": True, "up": True, "role": "user",
             "summary": {"security": {"at": "2026-12-11T01:00:00", "files": 1, "new": 0, "findings": 0}}}]  # fmt: skip  # noqa: E501
    before = live_marks(rows)
    rows[0]["summary"]["security"]["at"] = "2026-12-11T09:00:00"
    assert live_marks(rows) != before
