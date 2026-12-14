"""Admin console "Find my phone": calls the findphone service in-process and shows the real result."""

from fastapi.testclient import TestClient
from test_admin_console import LOCAL, _app, _pair

from personal_claude_assistant.findphone.service import NOT_REACHABLE, RingResult


class FakeFind:
    def __init__(self):
        self.calls: list[tuple[str, str]] = []
        self.result = RingResult(True, "Your phone is ringing.")

    async def ring(self, device="", requester="", owner=""):
        assert not requester and not owner  # own instance only: no cross-user parameters
        self.calls.append(("ring", device))
        return self.result

    async def stop(self, device=""):
        self.calls.append(("stop", device))
        return RingResult(True, "Stopped ringing.")


FORM = {"back": "/admin/system/devices", "device": "Pixel", "action": "ring"}


def test_ring_and_stop_show_real_result(tmp_path):
    app, svc = _app(tmp_path)
    fake = svc.findphone = FakeFind()
    with TestClient(app, client=LOCAL) as c:
        c.post("/admin/findphone", data=FORM, follow_redirects=False)
        assert not fake.calls  # signed out: nothing rang
        c.cookies.set("jarvis_admin", _pair(c, svc))
        r = c.post("/admin/findphone", data=FORM, follow_redirects=False)
        loc = r.headers["location"]
        assert r.status_code == 303 and "Your+phone+is+ringing" in loc and "ok=1" in loc
        r = c.post("/admin/findphone", data={**FORM, "action": "stop"}, follow_redirects=False)
        assert "Stopped+ringing" in r.headers["location"]
        fake.result = RingResult(False, NOT_REACHABLE, 502)
        loc = c.post("/admin/findphone", data=FORM, follow_redirects=False).headers["location"]
        assert "ok=0" in loc and "nothing+is+ringing" in loc
        fake.result = RingResult(False, "Already rang a moment ago; wait 5 s.", 429)
        loc = c.post("/admin/findphone", data=FORM, follow_redirects=False).headers["location"]
        assert "ok=0" in loc and "wait+5+s" in loc
        assert "Find my phone" in c.get("/admin/system/devices").text
    assert [x[0] for x in fake.calls] == ["ring", "stop", "ring", "ring"]
    assert any(e.action == "console.ring" for e in svc.audit.recent())


def test_unavailable_without_findphone(tmp_path):
    app, svc = _app(tmp_path)
    with TestClient(app, client=LOCAL) as c:
        c.cookies.set("jarvis_admin", _pair(c, svc))
        assert "Find my phone" not in c.get("/admin/system/devices").text
        loc = c.post("/admin/findphone", data=FORM, follow_redirects=False).headers["location"]
        assert "ok=0" in loc and "not+available" in loc
