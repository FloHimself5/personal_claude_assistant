"""The URL + code login, driven from the phone: ``claude auth login --claudeai`` in a subprocess.

The CLI prints a sign-in URL and waits for the code the browser shows after sign-in ("Paste code here").
We read the URL from its output, the app opens it, the user pastes the code back, we type it into the
CLI and wait for it to finish. On POSIX the CLI runs on a pseudo terminal (it is an interactive prompt; a
very wide window keeps the URL on one line); elsewhere on plain pipes. The CLI's output and the code are
never logged or returned (the terminal echoes the code back); only the URL is passed on."""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import sys
import time
from collections.abc import Awaitable, Callable, Mapping
from typing import Any, Protocol

from .status import cli_env

ANSI = re.compile(r"\x1b\][^\x07\x1b]*(\x07|\x1b\\)|\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b[@-Z\\-_]")
URL = re.compile(r"https://[^\s\"'<>\x07\x1b]+")
CODE = re.compile(r"^[A-Za-z0-9._~#=+/-]{6,1024}$")
MAX_OUTPUT = 64 * 1024


class Session(Protocol):
    async def read(self, timeout: float) -> str | None:
        """Next output chunk; "" at end of output; None on timeout."""

    async def write(self, text: str) -> None: ...

    async def wait(self, timeout: float) -> int: ...

    def kill(self) -> None: ...


Spawner = Callable[[list[str], Mapping[str, str]], Awaitable[Session]]


def strip_ansi(text: str) -> str:
    return ANSI.sub("", text).replace("\r", "")


def find_url(output: str) -> str | None:
    """The sign-in URL in the CLI's output (an https URL about oauth / authorize)."""
    for m in URL.finditer(strip_ansi(output)):
        url = m.group(0).rstrip(".,;)]")
        if "oauth" in url.lower() or "authorize" in url.lower():
            return url
    return None


def check_code(code: str) -> str:
    c = (code or "").strip()
    if not CODE.fullmatch(c):
        raise ValueError("that does not look like the code from the sign-in page")
    return c


# ---- real sessions ------------------------------------------------------------------------------------


class _PtySession:
    def __init__(self, proc: Any, master: int) -> None:
        self.proc, self.master = proc, master
        self._reading = self._closing = False

    def _close(self) -> None:
        if self.master >= 0:
            with contextlib.suppress(OSError):
                os.close(self.master)
            self.master = -1

    def _read(self, timeout: float) -> str | None:
        import select

        self._reading = True
        try:
            if self.master < 0 or self._closing:
                return ""
            ready, _, _ = select.select([self.master], [], [], timeout)
            if not ready:
                return None
            data = os.read(self.master, 4096)
            return data.decode(errors="replace") if data else ""
        except (OSError, ValueError):  # EIO: the child closed the terminal
            return ""
        finally:
            self._reading = False
            if self._closing:
                self._close()

    async def read(self, timeout: float) -> str | None:
        return await asyncio.to_thread(self._read, timeout)

    async def write(self, text: str) -> None:
        os.write(self.master, text.encode())

    async def wait(self, timeout: float) -> int:
        return await asyncio.wait_for(self.proc.wait(), timeout)

    def kill(self) -> None:
        if self.proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                self.proc.kill()
        self._closing = True
        if not self._reading:  # else the reader closes it when its select returns (no fd reuse race)
            self._close()


class _PipeSession:
    def __init__(self, proc: Any) -> None:
        self.proc = proc

    async def read(self, timeout: float) -> str | None:
        try:
            data = await asyncio.wait_for(self.proc.stdout.read(4096), timeout)
        except TimeoutError:
            return None
        return data.decode(errors="replace")

    async def write(self, text: str) -> None:
        self.proc.stdin.write(text.encode())
        await self.proc.stdin.drain()

    async def wait(self, timeout: float) -> int:
        return await asyncio.wait_for(self.proc.wait(), timeout)

    def kill(self) -> None:
        if self.proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                self.proc.kill()


async def spawn(argv: list[str], env: Mapping[str, str]) -> Session:
    if sys.platform != "win32":
        import fcntl
        import pty
        import struct
        import termios

        master, slave = pty.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 40, 2000, 0, 0))
        try:
            proc = await asyncio.create_subprocess_exec(
                *argv, stdin=slave, stdout=slave, stderr=slave, env=dict(env), start_new_session=True
            )
        except BaseException:
            os.close(master)
            raise
        finally:
            os.close(slave)
        return _PtySession(proc, master)
    proc = await asyncio.create_subprocess_exec(
        *argv,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        env=dict(env),
    )
    return _PipeSession(proc)


# ---- the flow -------------------------------------------------------------------------------------------

IDLE, WAITING, VERIFYING, DONE, FAILED = "idle", "waiting_code", "verifying", "done", "failed"


class LoginFlow:
    """One login at a time: ``start()`` -> URL, ``submit(code)`` -> exit code of the CLI. The verification
    (status check, test call) is the service's job."""

    def __init__(
        self,
        cli: Callable[[], str | None],
        spawner: Spawner = spawn,
        timeout_s: float = 600,
        url_wait_s: float = 45,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.cli, self.spawner = cli, spawner
        self.timeout_s, self.url_wait_s, self.clock = timeout_s, url_wait_s, clock
        self.session: Session | None = None
        self.state, self.url, self.error = IDLE, "", ""
        self.started = 0.0
        self._out = ""
        self._reader: asyncio.Task[None] | None = None
        self._chunk = asyncio.Event()
        self._lock = asyncio.Lock()

    def view(self) -> dict[str, Any]:
        self._expire()
        out: dict[str, Any] = {"state": self.state}
        if self.state == WAITING:
            out["url"] = self.url
            out["expires_in"] = max(0, int(self.timeout_s - (self.clock() - self.started)))
        if self.error:
            out["error"] = self.error
        return out

    def _expire(self) -> None:
        if self.state == WAITING and self.clock() - self.started > self.timeout_s:
            self._stop()
            self.state, self.error = FAILED, "the login timed out; start it again"

    async def _pump(self, session: Session) -> None:
        while True:
            chunk = await session.read(1.0)
            if chunk is None:
                continue
            if chunk == "":
                self._chunk.set()
                return
            self._out = (self._out + chunk)[-MAX_OUTPUT:]
            self._chunk.set()

    def _stop(self) -> None:
        if self._reader is not None:
            self._reader.cancel()
            self._reader = None
        if self.session is not None:
            self.session.kill()
            self.session = None
        self._out = ""

    async def start(self) -> dict[str, Any]:
        async with self._lock:
            self._expire()
            if self.state == WAITING:
                return self.view()
            cli = self.cli()
            if cli is None:
                self.state, self.error = FAILED, "Claude CLI not found"
                return self.view()
            self._stop()
            self.state, self.url, self.error, self._out = IDLE, "", "", ""
            # --claudeai: the subscription login, never the Console (API billing)
            argv = [cli, "auth", "login", "--claudeai"]
            try:
                self.session = await self.spawner(argv, cli_env(keep_token=False))
            except OSError as e:
                self.state, self.error = FAILED, f"could not start the CLI ({type(e).__name__})"
                return self.view()
            self._reader = asyncio.create_task(self._pump(self.session))
            deadline = self.clock() + self.url_wait_s
            url = None
            while url is None and self.clock() < deadline:
                self._chunk.clear()
                url = find_url(self._out)
                if url or (self._reader.done()):
                    break
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._chunk.wait(), max(0.05, deadline - self.clock()))
            url = url or find_url(self._out)
            if url is None:
                self._stop()
                self.state, self.error = FAILED, "the CLI did not show a sign-in link"
                return self.view()
            self.state, self.url, self.started = WAITING, url, self.clock()
            return self.view()

    async def submit(self, code: str, wait_s: float = 90) -> bool:
        """Type the code into the CLI and wait for it to finish; True when it exited 0."""
        c = check_code(code)
        async with self._lock:
            self._expire()
            if self.state != WAITING or self.session is None:
                raise RuntimeError("no login is waiting for a code; start it again")
            self.state = VERIFYING
            session = self.session
            try:
                await session.write(c + "\r")
                rc = await session.wait(wait_s)
            except (TimeoutError, OSError):
                rc = -1
            self._stop()
            if rc != 0:
                self.state, self.error = FAILED, "the CLI did not accept the code; start again"
                return False
            return True

    def finish(self, ok: bool, error: str = "") -> None:
        self.state, self.error, self.url = (DONE, "", "") if ok else (FAILED, error, "")

    def cancel(self) -> None:
        self._stop()
        self.state, self.url, self.error = IDLE, "", ""
