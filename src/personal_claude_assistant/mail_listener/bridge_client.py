"""MailSession running IMAP in ``imap_bridge.py`` on another Python (``imap_via: system_python``).

Some servers reject the login from the venv's OpenSSL build but accept it from macOS' system Python
(LibreSSL). The listener calls sessions synchronously from worker threads, so this client talks to the
bridge over a plain subprocess pipe. One bridge process per session; if it dies, the call raises
``ConnectionError`` and the Watcher reconnects (spawning a fresh bridge) with its usual backoff.
"""

from __future__ import annotations

import base64
import json
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

from .imap import AuthError, Envelope

BRIDGE = Path(__file__).with_name("imap_bridge.py")


class BridgeProcess(Protocol):
    stdin: Any
    stdout: Any

    def poll(self) -> int | None: ...
    def kill(self) -> None: ...
    def wait(self, timeout: float | None = None) -> int: ...


def spawn_bridge(python: str) -> BridgeProcess:
    # -I: isolated mode (no user site-packages / cwd on sys.path); stderr dropped (never echo traffic)
    return subprocess.Popen(
        [python, "-I", str(BRIDGE)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
        bufsize=1,
    )


class BridgeError(ConnectionError):
    pass


class BridgeSession:
    """MailSession over a bridge subprocess (same interface as ``ImapSession``)."""

    def __init__(
        self,
        host: str,
        port: int,
        user: str,
        password: str,
        python: str = "/usr/bin/python3",
        timeout: float = 60,
        spawn: Callable[[str], BridgeProcess] = spawn_bridge,
    ) -> None:
        try:
            self.proc = spawn(python)
        except OSError as e:
            raise BridgeError(f"cannot start IMAP bridge with {python} ({type(e).__name__})") from None
        try:
            self._call("login", host=host, port=port, user=user, password=password, timeout=timeout)
        except Exception:
            self._kill()
            raise

    def _call(self, op: str, **args: Any) -> Any:
        if self.proc.poll() is not None:
            raise BridgeError("IMAP bridge is not running")
        try:
            self.proc.stdin.write(json.dumps({"op": op, **args}) + "\n")
            self.proc.stdin.flush()
            line = self.proc.stdout.readline()
        except (OSError, ValueError) as e:
            raise BridgeError(f"IMAP bridge pipe failed during {op} ({type(e).__name__})") from None
        if not line:
            raise BridgeError(f"IMAP bridge exited during {op}")
        try:
            reply = json.loads(line)
        except ValueError:
            raise BridgeError(f"IMAP bridge sent garbage during {op}") from None
        if reply.get("ok"):
            return reply.get("result")
        err = str(reply.get("error", "unknown error"))[:200]
        if reply.get("auth"):
            raise AuthError(f"IMAP login failed ({err})")
        raise BridgeError(f"IMAP {op} failed: {err}")

    def select(self, folder: str, readonly: bool = False) -> int:
        return int(self._call("select", folder=folder, readonly=readonly))

    def uids_above(self, uid: int) -> list[int]:
        return [int(u) for u in self._call("uids_above", uid=uid)]

    def max_uid(self) -> int:
        return int(self._call("max_uid"))

    def idle_start(self) -> None:
        self._call("idle_start")

    def idle_check(self, timeout: float) -> list[Any]:
        return list(self._call("idle_check", timeout=timeout))

    def idle_done(self) -> None:
        self._call("idle_done")

    def envelopes(self, uids: list[int]) -> dict[int, Envelope]:
        raw = self._call("envelopes", uids=list(uids)) or {}
        return {int(k): (str(v[0]), str(v[1])) for k, v in raw.items()}

    def fetch_raw(self, uid: int) -> bytes:
        return base64.b64decode(self._call("raw", uid=uid) or "")

    def headers(self, uids: list[int]) -> dict[int, tuple[bytes, bool]]:
        raw = self._call("headers", uids=list(uids)) or {}
        return {int(k): (base64.b64decode(v[0] or ""), bool(v[1])) for k, v in raw.items()}

    def mark_seen(self, uids: list[int]) -> None:
        self._call("mark_seen", uids=list(uids))

    def folders(self) -> set[str]:
        return set(self._call("folders"))

    def move(self, uids: list[int], folder: str) -> None:
        self._call("move", uids=list(uids), folder=folder)

    def logout(self) -> None:
        try:
            if self.proc.poll() is None:
                self._call("logout")
        except Exception:
            pass
        finally:
            self._kill()

    def _kill(self) -> None:
        try:
            if self.proc.stdin:
                self.proc.stdin.close()
        except Exception:
            pass
        try:
            self.proc.wait(timeout=5)
        except Exception:
            self.proc.kill()
