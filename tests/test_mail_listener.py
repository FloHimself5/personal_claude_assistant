"""IMAP IDLE mail listener: rules parsing, IDLE loop, batching, direct moves, delegation (all fakes)."""

from __future__ import annotations

import asyncio
import logging
import subprocess
import threading
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from personal_claude_assistant.config import KeychainItem, MailListenerConfig
from personal_claude_assistant.mail_listener import imap as imap_mod
from personal_claude_assistant.mail_listener.imap import PasswordError, resolve_password
from personal_claude_assistant.mail_listener.rules import match, parse_rules
from personal_claude_assistant.mail_listener.service import (
    MailListener,
    UidState,
    Watcher,
    append_log,
    make_connect,
)

RULES = """# Sorting rules

| Sender rule | Folder | Exceptions (stay in INBOX) |
|---|---|---|
| `shop.example` (shop.example, shop.example.com) | Shopping | security alerts stay |
| `promo@shop.example`, `news@shop.example` | Trash | – |
| `parcel.example`, `courier.example` | Shopping | – |
| `codes@parcel.example` (login codes), confirmation mails | Accounts | – |
| `invoice+statements@mail.vendor.example` | Finanzen | - |
| Vendor `alerts-noreply`, `jobs-noreply` | JobAlert | – |
| `inmail@net.example` | stay in INBOX | – |
| `mailings@*.provider.example`, Apple newsletters | Trash | – |
| bank.example, bankmail.example | Finanzen | |
| uni.example, labs | Uni | – |
| `work.example` | Work | – |
"""


class FakeKv:
    def __init__(self) -> None:
        self.data: dict[str, str] = {}

    def get(self, key: str) -> str | None:
        return self.data.get(key)

    def set(self, key: str, value: str) -> None:
        self.data[key] = value


class FakeSession:
    """Scripted MailSession: ``mailbox`` = {uid: (from, subject)}; ``idle`` = responses per check."""

    def __init__(self, mailbox: dict[int, tuple[str, str]] | None = None, validity: int = 7) -> None:
        self.mailbox = dict(mailbox or {})
        self.validity = validity
        self.idle_responses: list[list[Any]] = []
        self.on_idle_check: Any = None
        self.calls: list[tuple] = []
        self.folder_names = {"INBOX", "Trash", "Shopping", "Finanzen", "Work"}

    def select(self, folder: str, readonly: bool = False) -> int:
        self.calls.append(("select", folder, readonly))
        return self.validity

    def uids_above(self, uid: int) -> list[int]:
        found = [u for u in self.mailbox if u > uid]
        return found or ([max(self.mailbox)] if self.mailbox else [])  # IMAP "n:*" quirk

    def max_uid(self) -> int:
        return max(self.mailbox, default=0)

    def idle_start(self) -> None:
        self.calls.append(("idle",))

    def idle_check(self, timeout: float) -> list[Any]:
        if self.on_idle_check:
            self.on_idle_check()
        return self.idle_responses.pop(0) if self.idle_responses else []

    def idle_done(self) -> None:
        self.calls.append(("idle_done",))

    def envelopes(self, uids: list[int]) -> dict[int, tuple[str, str]]:
        return {u: self.mailbox[u] for u in uids if u in self.mailbox}

    def folders(self) -> set[str]:
        return set(self.folder_names)

    def move(self, uids: list[int], folder: str) -> None:
        self.calls.append(("move", tuple(uids), folder))
        for u in uids:
            self.mailbox.pop(u, None)

    def logout(self) -> None:
        self.calls.append(("logout",))


class FakeStop:
    """threading.Event stand-in that records backoff waits and stops after ``limit`` checks."""

    def __init__(self, limit: int = 10_000) -> None:
        self.waits: list[float] = []
        self._set = False
        self.limit = limit
        self.checks = 0

    def is_set(self) -> bool:
        self.checks += 1
        if self.checks > self.limit:
            self._set = True
        return self._set

    def set(self) -> None:
        self._set = True

    def wait(self, t: float) -> bool:
        self.waits.append(t)
        return self._set


def _cfg(tmp_path: Path, **kw: Any) -> MailListenerConfig:
    rules = tmp_path / "rules.md"
    rules.write_text(RULES, encoding="utf-8")
    (tmp_path / "log.md").write_text(
        "# Move log\n\n| Date | Rule | From → To | Count | Notes |\n|---|---|---|---|---|\n"
        "| 2026-01-01 | `old.example` | INBOX → Trash | 3 | |\n",
        encoding="utf-8",
    )
    base = {"enabled": True, "host": "imap.example", "rules_file": rules, "batch_minutes": 0.0005}
    return MailListenerConfig(**{**base, **kw})


# --- rules ---------------------------------------------------------------------------------------


def test_parse_rules_keeps_only_plain_rows_without_exceptions() -> None:
    rules = {r.patterns: r.folder for r in parse_rules(RULES)}
    assert rules == {
        ("promo@shop.example", "news@shop.example"): "Trash",
        ("parcel.example", "courier.example"): "Shopping",
        ("invoice+statements@mail.vendor.example",): "Finanzen",
        ("bank.example", "bankmail.example"): "Finanzen",
        ("work.example",): "Work",
    }  # exceptions, prose, wildcards, "stay in INBOX" and non-domains ("labs") are all excluded


def test_match_prefers_address_and_matches_subdomains() -> None:
    rules = parse_rules(RULES + "| `shop.example` | Shopping | – |\n")
    rule, pattern = match(rules, "Promo@Shop.Example")  # type: ignore[misc]
    assert (rule.folder, pattern) == ("Trash", "promo@shop.example")
    rule, pattern = match(rules, "track@mail.parcel.example")  # type: ignore[misc]
    assert (rule.folder, pattern) == ("Shopping", "parcel.example")
    assert match(rules, "someone@notparcel.example") is None
    assert match(rules, "no-address") is None


# --- watcher -------------------------------------------------------------------------------------


def _watcher(session: FakeSession, kv: FakeKv, stop: Any, **kw: Any) -> tuple[Watcher, list[list[int]]]:
    got: list[list[int]] = []
    w = Watcher(lambda: session, "INBOX", UidState(kv, "INBOX"), got.append, stop, **kw)
    return w, got


def test_first_run_starts_from_now_and_persists() -> None:
    s = FakeSession({1: ("a@x.example", "s"), 5: ("b@x.example", "t")})
    kv = FakeKv()
    stop = FakeStop()
    s.on_idle_check = stop.set
    w, got = _watcher(s, kv, stop)
    w.run()
    assert got == []  # existing mail is left for the nightly sort
    assert UidState(kv, "INBOX").get() == (7, 5)
    assert ("select", "INBOX", True) in s.calls and ("logout",) in s.calls


def test_new_uids_after_idle_are_reported_once() -> None:
    s = FakeSession({5: ("a@x.example", "s")})
    kv = FakeKv()
    UidState(kv, "INBOX").set(7, 5)
    stop = FakeStop()
    s.idle_responses = [[(6, b"EXISTS")]]
    n = 0

    def arrive() -> None:
        nonlocal n
        n += 1
        if n == 1:
            s.mailbox[6] = ("new@x.example", "hi")
            s.mailbox[7] = ("new2@x.example", "hi")
        elif n > 3:
            stop.set()

    s.on_idle_check = arrive
    w, got = _watcher(s, kv, stop)
    w.run()
    assert got == [[6, 7]]  # the "n:*" quirk (returns uid 7 again) does not re-report
    assert w.last_idle_ok is not None


def test_backlog_on_restart_is_capped_and_uidvalidity_change_resets() -> None:
    s = FakeSession({u: ("a@x.example", "s") for u in range(1, 21)})
    kv = FakeKv()
    UidState(kv, "INBOX").set(7, 2)
    stop = FakeStop()
    s.on_idle_check = stop.set
    w, got = _watcher(s, kv, stop, max_backlog=5)
    w.run()
    assert got == [[16, 17, 18, 19, 20]]

    kv2 = FakeKv()
    UidState(kv2, "INBOX").set(99, 2)  # folder rebuilt: other UIDVALIDITY
    stop2 = FakeStop()
    s.on_idle_check = stop2.set
    w2, got2 = _watcher(s, kv2, stop2)
    w2.run()
    assert got2 == [] and UidState(kv2, "INBOX").get() == (7, 20)


def test_idle_is_renewed() -> None:
    s = FakeSession({1: ("a@x.example", "s")})
    stop = FakeStop()
    t = [0.0]

    def tick() -> None:
        t[0] += 10
        if t[0] > 65:
            stop.set()

    s.on_idle_check = tick
    w, _ = _watcher(s, FakeKv(), stop, renew=30, clock=lambda: t[0], wall=lambda: t[0])
    w.run()
    assert s.calls.count(("idle",)) >= 2 and s.calls.count(("idle_done",)) >= 2


def test_reconnect_with_backoff_then_recovers() -> None:
    s = FakeSession({1: ("a@x.example", "s")})
    stop = FakeStop()
    attempts = [0]

    def connect() -> FakeSession:
        attempts[0] += 1
        if attempts[0] <= 3:
            raise OSError("network down")
        return s

    s.on_idle_check = stop.set
    w = Watcher(connect, "INBOX", UidState(FakeKv(), "INBOX"), lambda u: None, stop, backoff=(5, 12))
    w.run()
    assert w.reconnects == 3
    assert stop.waits == [5, 10, 12]  # doubling, capped
    assert "network down" in w.last_error and w._delay == 5  # reset after a good connect


def test_sleep_is_detected_and_reconnects() -> None:
    s = FakeSession({1: ("a@x.example", "s")})
    stop = FakeStop()
    wall = [0.0]
    checks = [0]

    def jump() -> None:
        checks[0] += 1
        if checks[0] == 1:
            wall[0] += 3600  # wall clock jumps, monotonic does not: the Mac slept
        else:
            stop.set()

    s.on_idle_check = jump
    w, _ = _watcher(s, FakeKv(), stop, clock=lambda: 0.0, wall=lambda: wall[0])
    w.run()
    assert w.reconnects == 1 and "slept" in w.last_error


# --- listener: batching, direct moves, delegation -----------------------------------------------


class FakeEvents:
    def __init__(self) -> None:
        self.started: list[Any] = []

    async def on_started(self, job: Any) -> None:
        self.started.append(job)


class FakeManager:
    def __init__(self) -> None:
        self.registry = {"email": SimpleNamespace(card=None)}
        self.events = FakeEvents()
        self.calls: list[tuple] = []

    async def start(self, agent: str, task: str, channel: str, chat: str, **kw: Any) -> Any:
        self.calls.append((agent, task, channel, chat, kw))
        return SimpleNamespace(id="j1")


def _listener(tmp_path: Path, session: FakeSession, manager: Any = None, **kw: Any) -> MailListener:
    kv = FakeKv()
    UidState(kv, "INBOX").set(7, 0)
    return MailListener(
        _cfg(tmp_path, **kw),
        lambda: session,
        kv,
        manager,
        "discord",
        "42",
        now=lambda: datetime(2026, 2, 3, 9, 0),
    )


async def test_batching_collects_uids_into_one_run(tmp_path: Path) -> None:
    lst = _listener(tmp_path, FakeSession())
    batches: list[list[int]] = []

    async def fake_process(uids: list[int]) -> None:
        batches.append(uids)

    lst.process = fake_process  # type: ignore[method-assign]
    lst.add([3])
    lst.add([1, 2])
    timer = lst.timer
    assert timer is not None
    await timer
    lst.add([4])
    await lst.timer  # type: ignore[misc]
    assert batches == [[1, 2, 3], [4]]


async def test_process_moves_plain_rule_mail_and_delegates_rest(tmp_path: Path) -> None:
    s = FakeSession(
        {
            10: ("promo@shop.example", "Big | sale\nnow"),
            11: ("track@parcel.example", "Your parcel"),
            12: ("friend@mail.example", "Dinner?"),
            13: ("boss@work.example", "Hi"),
            14: ("x@bank.example", "Statement"),
        }
    )
    s.folder_names.discard("Finanzen")  # folder missing on the server -> not moved, agent decides
    m = FakeManager()
    lst = _listener(tmp_path, s, m, context_exports=[])
    await lst.process([10, 11, 12, 13, 14, 15])  # 15 already gone
    moves = [c for c in s.calls if c[0] == "move"]
    assert sorted(moves) == [("move", (10,), "Trash"), ("move", (11,), "Shopping"), ("move", (13,), "Work")]
    log_text = (tmp_path / "log.md").read_text(encoding="utf-8")
    assert (
        "| 2026-02-03 | `promo@shop.example` | INBOX → Trash | 1 | "
        "auto (mail listener): promo@shop.example — Big / sale now |"
    ) in log_text
    assert "| 2026-02-03 | `parcel.example` | INBOX → Shopping | 1 |" in log_text
    assert log_text.count("\n| 2026-02-03") == 3
    [(agent, task, channel, chat, kw)] = m.calls
    assert (agent, channel, chat) == ("email", "discord", "42")
    assert "uids: 12, 14" in task and "Do not process other mail" in task
    assert "needs_reply" in task and "junk_count" in task and "type=job_mail" in task
    assert kw == {}  # not quiet: the bridge relays the result
    assert m.events.started and lst.state.get() == (7, 15)


async def test_nothing_left_means_no_delegation(tmp_path: Path) -> None:
    s = FakeSession({10: ("news@shop.example", "Deals")})
    m = FakeManager()
    lst = _listener(tmp_path, s, m)
    await lst.process([10])
    assert m.calls == [] and lst.state.get() == (7, 10)


async def test_failed_batch_is_retried_and_state_not_advanced(tmp_path: Path) -> None:
    def broken() -> FakeSession:
        raise OSError("down")

    lst = _listener(tmp_path, FakeSession())
    lst.connect = broken
    await lst.process([5])
    assert lst.pending == {5} and lst.state.get() == (7, 0)
    assert lst.timer is not None
    lst.timer.cancel()


def test_append_log_adds_missing_newline(tmp_path: Path) -> None:
    p = tmp_path / "log.md"
    p.write_text("| a |", encoding="utf-8")
    append_log(p, ["| b |"])
    assert p.read_text(encoding="utf-8") == "| a |\n| b |\n"


async def test_run_stops_watcher_thread(tmp_path: Path) -> None:
    s = FakeSession({1: ("a@x.example", "s")})
    lst = _listener(tmp_path, s)
    lst.watcher.poll = 0.01
    stop = asyncio.Event()
    task = asyncio.create_task(lst.run(stop))
    await asyncio.sleep(0.05)
    assert lst.watcher.connected
    stop.set()
    await asyncio.wait_for(task, 2)
    assert not lst.watcher.connected
    check = await lst.doctor_check()
    assert check.name == "Mail listener" and "reconnect" in check.detail


# --- password handling ---------------------------------------------------------------------------

SECRET = "s3cr3t-pw"


def test_keychain_lookup_uses_security_cli() -> None:
    seen: list[list[str]] = []

    def run(cmd: list[str], **kw: Any) -> Any:
        seen.append(cmd)
        return SimpleNamespace(returncode=0, stdout=SECRET + "\n")

    cfg = MailListenerConfig(password_keychain=KeychainItem(service="svc", account="acc"))
    assert resolve_password(cfg, run) == SECRET
    assert seen == [["security", "find-generic-password", "-s", "svc", "-a", "acc", "-w"]]

    def missing(cmd: list[str], **kw: Any) -> Any:
        return SimpleNamespace(returncode=44, stdout="")

    with pytest.raises(PasswordError):
        resolve_password(cfg, missing)

    def boom(cmd: list[str], **kw: Any) -> Any:
        raise subprocess.TimeoutExpired(cmd, 30, output=SECRET)

    with pytest.raises(PasswordError) as e:
        resolve_password(cfg, boom)
    assert SECRET not in str(e.value) and e.value.__cause__ is None


def test_password_env_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEST_MAIL_PW", SECRET)
    assert resolve_password(MailListenerConfig(password_env="TEST_MAIL_PW")) == SECRET
    with pytest.raises(PasswordError):
        resolve_password(MailListenerConfig())


class FakeIMAPClient:
    caps = {"MOVE"}
    instances: list[FakeIMAPClient] = []

    def __init__(self, host: str, port: int, ssl: bool, timeout: float) -> None:
        self.calls: list[tuple] = []
        FakeIMAPClient.instances.append(self)

    def login(self, user: str, password: str) -> None:
        if password != SECRET:
            raise RuntimeError(f"LOGIN {user} {password} rejected")

    def has_capability(self, c: str) -> bool:
        return c in self.caps

    def move(self, uids: list[int], folder: str) -> None:
        self.calls.append(("move", uids, folder))

    def copy(self, uids: list[int], folder: str) -> None:
        self.calls.append(("copy", uids, folder))

    def add_flags(self, uids: list[int], flags: list[Any]) -> None:
        self.calls.append(("flags", uids))

    def uid_expunge(self, uids: list[int]) -> None:
        self.calls.append(("uid_expunge", uids))

    def expunge(self, messages: Any = None) -> None:
        self.calls.append(("expunge", messages))

    def logout(self) -> None:
        pass


def test_password_never_logged(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    import imapclient

    monkeypatch.setattr(imapclient, "IMAPClient", FakeIMAPClient)
    caplog.set_level(logging.DEBUG)
    cfg = MailListenerConfig(host="imap.example")
    wrong = "wrong-" + SECRET
    connect = make_connect(cfg, "user@example", lambda: wrong)
    stop = FakeStop()
    w = Watcher(connect, "INBOX", UidState(FakeKv(), "INBOX"), lambda u: None, stop, backoff=(1, 1))
    stop.limit = 4
    w.run()
    assert w.reconnects >= 1 and "login failed" in w.last_error
    assert stop.waits[0] == 1800  # rejected credentials: long backoff, no lockout
    assert wrong not in caplog.text and SECRET not in caplog.text and wrong not in w.last_error


def test_move_falls_back_to_copy_and_flag_without_expunging_others(monkeypatch: pytest.MonkeyPatch) -> None:
    import imapclient

    monkeypatch.setattr(imapclient, "IMAPClient", FakeIMAPClient)
    sess = imap_mod.ImapSession("h", 993, "u", SECRET)
    sess.move([3], "Trash")
    assert sess.client.calls == [("move", [3], "Trash")]

    monkeypatch.setattr(FakeIMAPClient, "caps", set())
    sess = imap_mod.ImapSession("h", 993, "u", SECRET)
    sess.move([3], "Trash")
    assert sess.client.calls == [("copy", [3], "Trash"), ("flags", [3])]  # no expunge at all

    monkeypatch.setattr(FakeIMAPClient, "caps", {"UIDPLUS"})
    sess = imap_mod.ImapSession("h", 993, "u", SECRET)
    sess.move([3], "Trash")
    assert sess.client.calls[-1] == ("uid_expunge", [3])
    assert not any(c[0] == "expunge" for c in sess.client.calls)


def test_threading_event_is_accepted() -> None:
    s = FakeSession({1: ("a@x.example", "s")})
    stop = threading.Event()
    s.on_idle_check = stop.set
    w, _ = _watcher(s, FakeKv(), stop)
    w.run()
    assert w.high == 1
