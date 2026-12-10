"""IMAP bridge (system-Python helper) and its venv-side client — fakes only, no network."""

from __future__ import annotations

import io
import json
import os
import socket
import subprocess
import sys
from typing import Any

import pytest

from personal_claude_assistant.config import MailListenerConfig
from personal_claude_assistant.mail_listener import bridge_client
from personal_claude_assistant.mail_listener import imap_bridge as b
from personal_claude_assistant.mail_listener.bridge_client import BRIDGE, BridgeError, BridgeSession
from personal_claude_assistant.mail_listener.imap import AuthError
from personal_claude_assistant.mail_listener.service import make_connect

SECRET = "s3cret-pw"


class FakeIMAP:
    """imaplib-like connection."""

    caps = b"IMAP4rev1 MOVE UIDPLUS"

    def __init__(self, fail_login: bool = False) -> None:
        self.fail_login = fail_login
        self.calls: list[tuple[Any, ...]] = []
        self.untagged_responses: dict[str, list[bytes]] = {}
        self.idle: list[list[str]] = [[], ["* 5 EXISTS"]]

    def login(self, user: str, password: str) -> None:
        if self.fail_login:
            raise b.imaplib.IMAP4.error(f"[AUTHENTICATIONFAILED] authentication failed for {user} {password}")

    def select(self, mailbox: str, readonly: bool = False) -> tuple[str, list[bytes]]:
        self.calls.append(("select", mailbox, readonly))
        self.untagged_responses["UIDVALIDITY"] = [b"77"]
        return "OK", [b"3"]

    def uid(self, cmd: str, *args: str) -> tuple[str, list[Any]]:
        self.calls.append((cmd, *args))
        if cmd == "SEARCH":
            return "OK", [b"3 4 9" if args[0] == "ALL" else b"9"]
        if cmd == "FETCH":
            return "OK", [
                (
                    b"1 (UID 4 BODY[HEADER.FIELDS (FROM SUBJECT)] {60}",
                    b"From: Shop <News@Shop.example>\r\nSubject: =?utf-8?q?Gr=C3=BC=C3=9Fe?=\r\n\r\n",
                ),
                b")",
            ]
        return "OK", [None]

    def capability(self) -> tuple[str, list[bytes]]:
        return "OK", [self.caps]

    def list(self) -> tuple[str, list[Any]]:
        return "OK", [
            b'(\\HasNoChildren) "/" "INBOX"',
            b'(\\HasNoChildren) "/" "Gel&APY-scht"',
            b'(\\HasNoChildren) "/" Trash',
            (b'(\\HasNoChildren) "/" {4}', b"Spam"),
        ]

    def idle_start(self) -> None:
        self.calls.append(("idle_start",))

    def idle_check(self, timeout: float) -> list[str]:
        return self.idle.pop(0) if self.idle else []

    def idle_done(self) -> None:
        self.calls.append(("idle_done",))

    def logout(self) -> None:
        self.calls.append(("logout",))


def make_bridge(**kw: Any) -> tuple[b.Bridge, list[FakeIMAP]]:
    made: list[FakeIMAP] = []

    def factory(host: str, port: int, timeout: float) -> FakeIMAP:
        made.append(FakeIMAP(**kw))
        return made[-1]

    return b.Bridge(factory), made


LOGIN = {"op": "login", "host": "h", "port": 993, "user": "me@example", "password": SECRET}


def test_utf7_mailbox_names() -> None:
    assert b.utf7_encode("Gelöscht") == "Gel&APY-scht"
    assert b.utf7_encode("A&B") == "A&-B"
    for name in ("Gelöscht", "A&B", "Ärger & Öl", "INBOX", "日本"):
        assert b.utf7_decode(b.utf7_encode(name)) == name


def test_parsers() -> None:
    _, data = FakeIMAP().list()
    assert b.parse_list(data) == ["INBOX", "Gelöscht", "Trash", "Spam"]
    _, data = FakeIMAP().uid("FETCH")
    assert b.parse_headers(data) == {4: ["news@shop.example", "Grüße"]}


def test_bridge_ops() -> None:
    br, made = make_bridge()
    assert br.handle({"op": "select", "folder": "INBOX"})["error"] == "not logged in"
    assert br.handle(dict(LOGIN)) == {"ok": True, "result": True}
    assert br.handle({"op": "select", "folder": "Gelöscht", "readonly": True})["result"] == 77
    assert made[0].calls[0] == ("select", '"Gel&APY-scht"', True)
    assert br.handle({"op": "max_uid"})["result"] == 9
    assert br.handle({"op": "uids_above", "uid": 4})["result"] == [9]
    assert br.handle({"op": "envelopes", "uids": [4]})["result"] == {"4": ["news@shop.example", "Grüße"]}
    assert br.handle({"op": "folders"})["result"][1] == "Gelöscht"
    br.handle({"op": "idle_start"})
    assert br.handle({"op": "idle_check", "timeout": 1})["result"] == []
    assert br.handle({"op": "idle_check", "timeout": 1})["result"] == ["* 5 EXISTS"]
    br.handle({"op": "move", "uids": [4, 9], "folder": "Gelöscht"})
    assert made[0].calls[-1] == ("MOVE", "4,9", '"Gel&APY-scht"')
    assert br.handle({"op": "nope"})["ok"] is False


def test_bridge_move_fallback_expunges_only_given_uids() -> None:
    br, made = make_bridge()
    br.handle(dict(LOGIN))
    made[0].caps = b"IMAP4rev1"
    br.handle({"op": "move", "uids": [4], "folder": "Trash"})
    assert [c[0] for c in made[0].calls] == ["COPY", "STORE"]
    made[0].caps = b"IMAP4rev1 UIDPLUS"
    br.handle({"op": "move", "uids": [4], "folder": "Trash"})
    assert made[0].calls[-1] == ("EXPUNGE", "4")


def test_bridge_auth_failure_is_redacted() -> None:
    br, _ = make_bridge(fail_login=True)
    reply = br.handle(dict(LOGIN))
    assert reply["ok"] is False and reply["auth"] is True
    assert SECRET not in reply["error"] and "me@example" not in reply["error"]
    assert "authentication failed" in reply["error"]


def test_serve_json_lines() -> None:
    br, made = make_bridge()
    inp = io.StringIO(
        "\n".join(json.dumps(c) for c in (LOGIN, {"op": "max_uid"}, {"op": "logout"}, {"op": "max_uid"}))
        + "\n"
    )
    out = io.StringIO()
    b.serve(br, inp, out)
    replies = [json.loads(x) for x in out.getvalue().splitlines()]
    assert [r["ok"] for r in replies] == [True, True, True]  # stops after logout
    assert made[0].calls[-1] == ("logout",)
    assert SECRET not in out.getvalue()


class _Sock:
    def __init__(self, s: socket.socket) -> None:
        self.s = s

    def recv(self, n: int) -> bytes:
        return self.s.recv(n)

    def sendall(self, data: bytes) -> None:
        self.s.sendall(data)

    def fileno(self) -> int:
        return self.s.fileno()

    def pending(self) -> int:
        return 0


def test_bridge_imap_idle_over_socket() -> None:
    ours, server = socket.socketpair()
    conn = object.__new__(b.BridgeIMAP)
    conn.sock = _Sock(ours)
    conn.tagpre, conn.tagnum, conn.tagged_commands, conn.debug, conn._encoding = b"T", 0, {}, 0, "ascii"
    server.sendall(b"+ idling\r\n")
    conn.idle_start()
    tag = conn._idle_tag
    assert server.recv(100) == tag + b" IDLE\r\n"
    assert conn.idle_check(0.05) == []
    server.sendall(b"* 5 EXISTS\r\n* 1 RECENT\r\n")
    assert conn.idle_check(1) == ["* 5 EXISTS", "* 1 RECENT"]
    server.sendall(tag + b" OK IDLE terminated\r\n")
    conn.idle_done()
    assert server.recv(100) == b"DONE\r\n"
    ours.close()
    server.close()


class InProcBridge:
    """BridgeProcess fake: runs ``Bridge.handle`` in-process over real JSON lines."""

    def __init__(self, bridge: b.Bridge) -> None:
        self.bridge = bridge
        self.sent: list[str] = []
        self.alive = True
        self.stdin = self
        self.stdout = self
        self.die_on: str | None = None

    def write(self, s: str) -> None:
        self.sent.append(s)

    def flush(self) -> None:
        pass

    def close(self) -> None:
        self.alive = False

    def readline(self) -> str:
        cmd = json.loads(self.sent[-1])
        if cmd["op"] == self.die_on:
            self.alive = False
            return ""
        return json.dumps(self.bridge.handle(cmd)) + "\n"

    def poll(self) -> int | None:
        return None if self.alive else 1

    def kill(self) -> None:
        self.alive = False

    def wait(self, timeout: float | None = None) -> int:
        return 0


def test_client_session_over_fake_process() -> None:
    br, made = make_bridge()
    proc = InProcBridge(br)
    s = BridgeSession("h", 993, "me@example", SECRET, spawn=lambda py: proc)
    assert s.select("INBOX", readonly=True) == 77
    assert s.max_uid() == 9 and s.uids_above(4) == [9]
    assert s.envelopes([4]) == {4: ("news@shop.example", "Grüße")}
    assert "Gelöscht" in s.folders()
    s.idle_start()
    assert s.idle_check(1) == [] and s.idle_check(1) == ["* 5 EXISTS"]
    s.idle_done()
    s.move([4], "Trash")
    s.logout()
    assert not proc.alive and made[0].calls[-1] == ("logout",)


def test_client_auth_error_and_crash() -> None:
    br, _ = make_bridge(fail_login=True)
    proc = InProcBridge(br)
    with pytest.raises(AuthError) as ei:
        BridgeSession("h", 993, "me@example", SECRET, spawn=lambda py: proc)
    assert SECRET not in str(ei.value) and not proc.alive

    br, _ = make_bridge()
    proc = InProcBridge(br)
    s = BridgeSession("h", 993, "me@example", SECRET, spawn=lambda py: proc)
    proc.die_on = "max_uid"
    with pytest.raises(BridgeError, match="exited"):
        s.max_uid()
    with pytest.raises(ConnectionError):  # Watcher treats it as a reconnect (normal backoff)
        s.select("INBOX")
    s.logout()

    def missing(py: str) -> Any:
        raise FileNotFoundError(py)

    with pytest.raises(BridgeError, match="cannot start"):
        BridgeSession("h", 993, "u", SECRET, spawn=missing)


def test_make_connect_uses_bridge_when_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[Any] = []

    class Dummy:
        def __init__(self, *a: Any, **kw: Any) -> None:
            seen.append((a, kw))

    monkeypatch.setattr(bridge_client, "BridgeSession", Dummy)
    cfg = MailListenerConfig(host="imap.example", imap_via="system_python", system_python="/opt/py")
    assert isinstance(make_connect(cfg, "u", lambda: SECRET)(), Dummy)
    assert seen[0][1] == {"python": "/opt/py"}
    assert MailListenerConfig().imap_via == "native"


@pytest.mark.parametrize("python", [sys.executable, "/usr/bin/python3"])
def test_real_bridge_script_starts(python: str) -> None:
    """The script runs standalone (incl. the macOS system Python 3.9) and speaks JSON lines."""
    if not os.path.exists(python):
        pytest.skip(f"{python} not available")
    cmds = [{"op": "max_uid"}, {"op": "bogus"}]
    out = subprocess.run(
        [python, "-I", str(BRIDGE)],
        input="\n".join(json.dumps(c) for c in cmds) + "\nnot json\n",
        capture_output=True,
        text=True,
        timeout=30,
    )
    replies = [json.loads(x) for x in out.stdout.splitlines()]
    assert [r["ok"] for r in replies] == [False, False, False]
    assert replies[0]["error"] == "not logged in"
