import json
import stat
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from test_board import NOW, view
from test_bridge import build
from test_dashboard import TOKEN, ctx  # noqa: F401  (fixture)
from test_reminders import CFG, dt

import personal_claude_assistant.board.service as board_service
from personal_claude_assistant.config import DiscordBoardConfig
from personal_claude_assistant.dashboard.app import create_app
from personal_claude_assistant.icon import draw_icon
from personal_claude_assistant.notify import Notifier, PushStore
from personal_claude_assistant.notify.vapid import load_or_create
from personal_claude_assistant.reminders.service import ReminderService, ReminderStore
from personal_claude_assistant.todos.store import TodoStore

SUB = {"endpoint": "https://push.example/abc", "keys": {"p256dh": "P", "auth": "A"}}


class FakePushError(Exception):
    def __init__(self, status):
        self.response = type("R", (), {"status_code": status})()


class Sender:
    def __init__(self, fail=None):
        self.calls: list[dict] = []
        self.fail = fail

    def __call__(self, **kw):
        self.calls.append(kw)
        if self.fail is not None:
            raise self.fail


@pytest.fixture
def store(tmp_path):
    return PushStore(tmp_path / "state.db")


def make_notifier(store, sender=None, kinds=("reminder", "approval")):
    return Notifier(store, object(), "PUBKEY", "mailto:admin@localhost", kinds, sender or Sender())


# ---- PWA shell --------------------------------------------------------------------------------


@pytest.fixture
def anon(ctx):  # noqa: F811
    with TestClient(create_app(ctx)) as c:
        yield c


def test_manifest_public(anon):
    r = anon.get("/manifest.webmanifest")
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/manifest+json")
    m = r.json()
    assert m["name"] == "Jarvis" and m["display"] == "standalone" and m["start_url"] == "/"
    assert {(i["sizes"], i["purpose"]) for i in m["icons"]} >= {("192x192", "any"), ("512x512", "maskable")}
    for icon in m["icons"]:
        assert anon.get(icon["src"]).status_code == 200


def test_icons_public(anon):
    for name in ("icon-192", "icon-512", "icon-512-maskable", "apple-touch-icon"):
        r = anon.get(f"/static/icons/{name}.png")
        assert r.status_code == 200 and r.headers["content-type"] == "image/png"


def test_service_worker(anon):
    r = anon.get("/sw.js")
    assert r.status_code == 200 and "javascript" in r.headers["content-type"]
    assert r.headers["service-worker-allowed"] == "/"
    assert "no-cache" in r.headers["cache-control"]
    assert "__VERSION__" not in r.text and "__SHELL__" not in r.text
    assert r.text.count('"/events"') == 1 and 'const NEVER = ["/events", "/api/"' in r.text  # never cached
    assert "/events" not in r.text.split("const SHELL")[1].split("\n")[0]  # not precached either
    assert "addAll(SHELL)" in r.text and '"/offline"' in r.text
    assert "notificationclick" in r.text and '"push"' in r.text
    assert 'networkFirst(req, CACHE, "/", url.pathname === "/")' in r.text  # only the start page is kept


SW_HARNESS = r"""
const src = require("fs").readFileSync(0, "utf8");
const store = {}, listeners = {};
const key = (k) => (typeof k === "string" ? k : new URL(k.url).pathname);
const hit = (n, k) => (store[n] && key(k) in store[n] ? { body: store[n][key(k)] } : undefined);
const caches = {
  open: async (n) => ({
    put: async (k, v) => { (store[n] = store[n] || {})[key(k)] = v.body; },
    match: async (k) => hit(n, k),
    addAll: async () => {},
  }),
  match: async (k) => Object.keys(store).map((n) => hit(n, k)).find(Boolean),
  keys: async () => Object.keys(store),
  delete: async () => true,
};
let online = true;
const fetch = async (req) => {
  if (!online) throw new Error("offline");
  return { ok: true, body: "page " + new URL(req.url).pathname, clone() { return this; } };
};
const self = { location: { origin: "http://dash" }, addEventListener: (n, f) => { listeners[n] = f; } };
const Response = { error: () => ({ body: "error" }) };
new Function("self", "caches", "fetch", "Response", src)(self, caches, fetch, Response);
async function go(path, mode) {
  let out;
  const request = { method: "GET", url: "http://dash" + path, mode };
  listeners.fetch({ request, respondWith: (p) => { out = p; } });
  return out === undefined ? "not handled" : (await out).body;
}
(async () => {
  const seen = [];
  for (const p of ["/", "/health-data", "/admin/users", "/vault"]) seen.push(await go(p, "navigate"));
  seen.push(await go("/panel/todos", "cors"), await go("/files/3/view", "navigate"));
  online = false;
  const offline = [await go("/", "navigate"), await go("/health-data", "navigate")];
  offline.push(await go("/panel/todos", "cors"));
  console.log(JSON.stringify({ seen, offline, kept: Object.values(store).flatMap(Object.keys).sort() }));
})();
"""


def test_service_worker_keeps_only_the_start_page_and_panels(anon):
    """Runs the real worker in node against a fake Cache API: a visit to the health page or the admin
    console must not become the offline copy of the start page."""
    import shutil
    import subprocess

    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    run = subprocess.run(
        [node, "-e", SW_HARNESS],
        input=anon.get("/sw.js").text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    assert run.returncode == 0, run.stderr
    got = json.loads(run.stdout)
    assert got["seen"] == [
        "page /",
        "page /health-data",
        "page /admin/users",
        "page /vault",
        "page /panel/todos",
        "not handled",  # /files: the worker stays out of it
    ]
    assert got["kept"] == ["/", "/panel/todos"]
    assert got["offline"] == [
        "page /",
        "page /",
        "page /panel/todos",
    ]  # the start page, not the last one seen


def test_offline_page_public(anon):
    assert anon.get("/offline").status_code == 200


def test_index_links_manifest(anon):
    anon.get("/login", params={"token": TOKEN})
    html = anon.get("/").text
    assert 'rel="manifest"' in html and "theme-color" in html and "apple-touch-icon" in html


def test_maskable_icon_has_no_transparent_corners():
    img = draw_icon(128, maskable=True)
    assert img.getpixel((0, 0))[3] == 255
    assert draw_icon(128).getpixel((0, 0))[3] == 0


# ---- routes -----------------------------------------------------------------------------------


def test_push_routes_require_auth(ctx, store):  # noqa: F811
    ctx.notifier = make_notifier(store)
    with TestClient(create_app(ctx)) as c:
        assert c.get("/api/push/key").status_code == 401
        for path in ("subscribe", "unsubscribe", "test"):
            assert c.post(f"/api/push/{path}", json={}).status_code == 401
        c.get("/login", params={"token": TOKEN})
        assert c.get("/api/push/key").json() == {"key": "PUBKEY"}
        assert c.post("/api/push/subscribe", json={"subscription": SUB}).json() == {"ok": True}
        assert [s["endpoint"] for s in store.list()] == [SUB["endpoint"]]
        assert c.post("/api/push/test").json() == {"sent": 1}
        assert c.post("/api/push/unsubscribe", json={"endpoint": SUB["endpoint"]}).json() == {"ok": True}
        assert store.list() == []


def test_subscribe_validation(ctx, store):  # noqa: F811
    ctx.notifier = make_notifier(store)
    with TestClient(create_app(ctx)) as c:
        c.get("/login", params={"token": TOKEN})
        assert c.post("/api/push/subscribe", json={"nope": 1}).status_code == 422
        bad = {"endpoint": "http://x", "keys": SUB["keys"]}
        assert c.post("/api/push/subscribe", json={"subscription": bad}).status_code == 422


def test_push_disabled_without_notifier(ctx):  # noqa: F811
    with TestClient(create_app(ctx)) as c:
        c.get("/login", params={"token": TOKEN})
        assert c.get("/api/push/key").status_code == 503


# ---- store / notifier -------------------------------------------------------------------------


def test_store_crud(store):
    store.add(SUB["endpoint"], SUB["keys"], "phone")
    store.add(SUB["endpoint"], {"p256dh": "P2", "auth": "A2"}, "phone")  # upsert
    [s] = store.list()
    assert s["keys"]["p256dh"] == "P2" and s["label"] == "phone" and s["failures"] == 0
    store.mark_failed(SUB["endpoint"])
    assert store.list()[0]["failures"] == 1
    store.mark_ok(SUB["endpoint"])
    assert store.list()[0]["failures"] == 0 and store.list()[0]["last_ok"]
    assert store.remove(SUB["endpoint"]) and not store.remove(SUB["endpoint"])


async def test_notify_sends_payload(store):
    store.add(SUB["endpoint"], SUB["keys"])
    sender = Sender()
    n = make_notifier(store, sender)
    assert await n.notify("reminder", "T", "B", "/#tasks") == 1
    call = sender.calls[0]
    assert json.loads(call["data"])["url"] == "/#tasks" and json.loads(call["data"])["tag"].startswith(
        "reminder-"
    )
    assert call["subscription_info"]["endpoint"] == SUB["endpoint"]
    assert call["vapid_claims"] == {"sub": "mailto:admin@localhost"}


async def test_notify_respects_kinds(store):
    store.add(SUB["endpoint"], SUB["keys"])
    sender = Sender()
    n = make_notifier(store, sender)
    assert await n.notify("task_finished", "T", "B") == 0
    assert sender.calls == []
    assert await n.notify("test", "T", "B") == 1


@pytest.mark.parametrize("status", [404, 410])
async def test_gone_subscription_removed(store, status):
    store.add(SUB["endpoint"], SUB["keys"])
    n = make_notifier(store, Sender(FakePushError(status)))
    assert await n.notify("reminder", "T", "B") == 0
    assert store.list() == []


async def test_other_failure_counts_and_never_raises(store):
    store.add(SUB["endpoint"], SUB["keys"])
    n = make_notifier(store, Sender(FakePushError(500)))
    assert await n.notify("reminder", "T", "B") == 0
    assert store.list()[0]["failures"] == 1

    store.list = lambda: (_ for _ in ()).throw(RuntimeError("db gone"))  # type: ignore[method-assign]
    assert await n.notify("reminder", "T", "B") == 0


def test_vapid_generated_once_and_private(tmp_path):
    p = tmp_path / "vapid.json"
    _, pub = load_or_create(p)
    assert stat.S_IMODE(p.stat().st_mode) == 0o600
    _, pub2 = load_or_create(p)
    assert pub == pub2 and len(pub) > 80


def test_vapid_file_is_created_private(tmp_path, monkeypatch):
    """Owner-only from the first moment: the mode must not depend on the later chmod."""
    from pathlib import Path

    monkeypatch.setattr(Path, "chmod", lambda self, mode: None)
    p = tmp_path / "vapid.json"
    load_or_create(p)
    assert stat.S_IMODE(p.stat().st_mode) & 0o077 == 0


# ---- hooks ------------------------------------------------------------------------------------


class FakeNotifier:
    def __init__(self):
        self.calls: list[tuple] = []

    async def notify(self, kind, title, body, url="/"):
        self.calls.append((kind, title, body, url))
        return 1


async def test_reminder_hook(tmp_path):
    db = tmp_path / "state.db"
    todos = TodoStore(db)
    sent = []

    async def sink(t):
        sent.append(t)

    fake = FakeNotifier()
    svc = ReminderService(todos, ReminderStore(db), sink, CFG, fake)
    todos.add("call", due="2026-03-10 15:00")
    await svc.tick(dt("2026-03-10 14:30"))
    assert sent and fake.calls[0][0] == "reminder" and "call" in fake.calls[0][2]


async def test_bridge_hooks(tmp_path):
    ch, bridge, mgr, reg = build(tmp_path, ask_timeout=0.05, approval_timeout=0.05)
    bridge.notifier = fake = FakeNotifier()
    job = mgr.store.create("a", "t", "fake", "D1")
    await bridge.ask_user(job, "which one?")
    assert fake.calls[0] == ("task_question", "A asks", "which one?", "/#tasks")
    await bridge.request_approval(job, "Bash", {"command": "ls"})
    assert fake.calls[1][0] == "approval" and fake.calls[1][3] == "/#tasks"
    await bridge.on_finished(mgr.store.update(job.id, status="done", summary="ok"))
    assert fake.calls[2][0] == "task_finished" and fake.calls[2][2] == "ok"
    assert len(ch.sent) >= 2  # Discord messages unchanged


async def test_board_alert_hook(tmp_path, monkeypatch):
    from test_board import BoardChannel as FakeChannel

    from personal_claude_assistant.board.store import KvStore
    from personal_claude_assistant.delegation.store import JobStore
    from personal_claude_assistant.usage.events import UsageStore
    from personal_claude_assistant.usage.plan import RateLimitStore

    db = tmp_path / "state.db"
    ch, fake = FakeChannel(), FakeNotifier()
    svc = board_service.BoardService(
        ch, "1", DiscordBoardConfig(), KvStore(db), UsageStore(db), RateLimitStore(db),
        JobStore(db), TodoStore(db), tmp_path / "missing.json", 5.0, NOW, lambda: NOW, notifier=fake,
    )  # fmt: skip
    monkeypatch.setattr(board_service, "plan_alerts", lambda *a: [("k1", "80% used")])
    await svc._alerts(view(84, 50), NOW)
    await svc._alerts(view(84, 50), NOW + timedelta(minutes=1))  # deduped
    assert fake.calls == [("plan_alert", "Plan usage", "80% used", "/")]
