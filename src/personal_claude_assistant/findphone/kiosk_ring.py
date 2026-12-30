"""The household's display makes somebody's phone ring, through the share point ``ring``.

The household's instance never talks to a phone or to another instance: `Desk` writes a request,
``<root>/shared/ring/cache/ask-<household>-<person>.json`` ``{id, at, op}``. The person's own Jarvis
(`Answerer`) decides, rings its phone with `FindPhoneService` and writes ``answer-<person>.json``
``{id, state, at, ...}`` with nothing but the state, until when it rings or how long to wait, and, when the
phone was not reachable, when it was last heard of (to the minute). No device name, place or battery level.

Who may ask and who can be asked is decided by ``instances.yaml`` alone, on both sides. A request counts for
`GOOD_S` seconds, so nothing rings later because of an old one. The files lie in a folder called ``cache``
(backups skip those) and are deleted after minutes."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..todos.wall import Members, badges
from ..util import atomic
from .service import FindPhoneService, RingResult

log = logging.getLogger("assistant")

POINT = "ring"
FOLDER = "cache"
PREFS = "kiosk_ring.json"
GOOD_S = 20.0
"""A request is good for this long, then nobody rings because of it."""
SKEW_S = 2.0
NO_ANSWER_S = 10.0
"""The person's Jarvis has not even taken the request: it is down."""
PAUSE_S = 30.0
"""Rest between two rings of a phone."""
MAX_PER_HOUR = 6
SHOW_S = 60.0
"""How long the display shows how a call ended."""
KEEP_S = 120.0
"""An answer older than this is deleted (longer than a request is good, so none is answered twice)."""
MAX_FILE = 2_000

ASKED, RINGING, STOPPED, UNREACHABLE = "asked", "ringing", "stopped", "unreachable"
OFF, PAUSE, LIMIT = "off", "pause", "limit"
"""off: this person does not want it; pause / limit: rang a moment ago / too often in the last hour."""
STATES = (ASKED, RINGING, STOPPED, UNREACHABLE, OFF, PAUSE, LIMIT)
ACTIVE = (ASKED, RINGING)


def _folder(root: Path) -> Path:
    return root / "shared" / POINT / FOLDER


def ask_file(household: str, person: str, root: Path) -> Path:
    return _folder(root) / f"ask-{household}-{person}.json"


def answer_file(person: str, root: Path) -> Path:
    return _folder(root) / f"answer-{person}.json"


def _read(path: Path) -> dict[str, Any]:
    try:
        if path.stat().st_size > MAX_FILE:
            return {}
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _write(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    for folder in (path.parent, path.parent.parent):
        folder.chmod(0o700)
    atomic.write_text(path, json.dumps(data))


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        return None
    return float(value)


# ---- the person's side ---------------------------------------------------------------------------------


class Answerer:
    """A person's Jarvis: takes requests of the household's display for this person's own phone."""

    def __init__(
        self,
        me: str,
        root: Path,
        svc: FindPhoneService | None,
        prefs: Path,
        *,
        seen: Callable[[], float | None] = lambda: None,
        tell: Callable[[], Awaitable[None]] | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.me, self.root, self.svc, self.prefs = me, root, svc, prefs
        self.seen, self.tell, self.clock = seen, tell, clock
        self.members = Members(root, POINT)
        self.answer = _read(answer_file(me, root))  # after a restart the same request is not taken again
        self._own = False
        """The ring was started by this process, so the service knows when it is over."""
        self._stops: tuple[str, float] | None = None
        self._ended = -math.inf
        self._task: asyncio.Task[None] | None = None

    # -- the switch --
    @property
    def available(self) -> bool:
        """This person is a member and there is a household instance that could ask."""
        return bool(self.members.households()) and self.me in {i.name for i in self.members.people()}

    def _load(self) -> dict[str, Any]:
        """A damaged file counts as switched off."""
        try:
            raw = json.loads(self.prefs.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {"allow": True}
        except (OSError, ValueError):
            return {}
        return raw if isinstance(raw, dict) else {}

    def _save(self, **change: Any) -> None:
        atomic.write_text(self.prefs, json.dumps({**self._load(), **change}))

    @property
    def allow(self) -> bool:
        return self._load().get("allow") is True

    async def set_allow(self, on: bool) -> None:
        """Off also ends a ring the display asked for."""
        self._save(allow=bool(on))
        if not on:
            await self._stop()

    def _starts(self) -> list[float]:
        now, raw = self.clock(), self._load().get("starts")
        return [t for t in (raw if isinstance(raw, list) else []) if _num(t) and 0 <= now - t < 3600]

    # -- requests --
    async def tick(self) -> None:
        """Looks once. Ringing itself runs beside it, so that a "stop" is taken meanwhile."""
        if not self.available:
            await self._stop()
            if self.answer:
                self._forget()
            return
        for household in sorted(self.members.households()):
            ask = _read(ask_file(household, self.me, self.root))
            call, at = ask.get("id"), _num(ask.get("at"))
            if not isinstance(call, str) or not call or at is None:
                continue
            if not -SKEW_S <= self.clock() - at <= GOOD_S:
                continue
            if ask.get("op") == "stop":
                if call == self.answer.get("id") and (call, at) != self._stops:
                    self._stops = (call, at)
                    await self._stop()
            elif ask.get("op") == "ring" and call != self.answer.get("id"):
                self._take(call, at)
        now, state = self.clock(), self.answer.get("state")
        if state == RINGING:
            silent = self._own and (self.svc is None or not self.svc.ringing_for)
            if silent or now >= (_num(self.answer.get("until")) or 0):
                self._over()  # its time is up, or its owner stopped it
        elif state == ASKED and self._task is None:  # this Jarvis was restarted in the middle of it
            self._say(str(self.answer.get("id")), UNREACHABLE)
        elif state and state != ASKED and now - (_num(self.answer.get("at")) or 0) > KEEP_S:
            self._forget()

    def _take(self, call: str, at: float) -> None:
        state = self.answer.get("state")
        if not self.allow or self.svc is None:
            if state not in ACTIVE:  # else it is just being stopped
                self._say(call, OFF)
        elif state == ASKED:  # asked twice (the display was restarted): the same ring answers both
            self._say(call, ASKED)
        elif left := self.svc.ringing_for:
            self._say(call, RINGING, left=left)
        elif (rest := PAUSE_S - (self.clock() - self._ended)) > 0:
            self._say(call, PAUSE, wait=min(rest, PAUSE_S))
        elif len(starts := self._starts()) >= MAX_PER_HOUR:
            self._say(call, LIMIT, wait=3600 - (self.clock() - min(starts)))
        else:
            self._say(call, ASKED)
            self._task = asyncio.create_task(self._ring(at + GOOD_S - self.clock()))

    async def _ring(self, left: float) -> None:
        assert self.svc is not None
        try:
            res = await self.svc.ring(by="kiosk", timeout=max(0.5, left))
        except Exception:
            log.exception("kiosk ring: could not ask the phone")
            res = RingResult(False, "", 500, "failed")
        self._task = None
        if res.ok:
            self._save(starts=[*self._starts(), self.clock()])
        if self.answer.get("state") != ASKED:  # stopped or switched off before the phone answered
            if res.ok:
                await self.svc.stop()
            return
        call = str(self.answer.get("id") or "")
        log.info("kiosk ring: %s", "ringing" if res.ok else res.reason)
        if res.ok:
            self._say(call, RINGING, left=self.svc.ringing_for)
            if self.tell is not None:
                try:
                    await self.tell()
                except Exception:
                    log.exception("kiosk ring: could not say who asked")
        elif res.reason == "refused":
            self._say(call, OFF)
        elif res.reason == "pause":
            self._say(call, PAUSE, wait=res.wait)
        else:
            seen = self.seen() if res.reason == "unreachable" else None
            self._say(call, UNREACHABLE, **({"seen": int(seen // 60 * 60)} if seen else {}))

    async def _stop(self) -> None:
        state = self.answer.get("state")
        if state not in ACTIVE or self.svc is None:
            return
        if state == ASKED:
            self._over()  # said at once; `_ring` silences the phone if it still starts
            await self.svc.stop()
        elif (await self.svc.stop()).ok:
            self._over()
        # not reached: it rings on until its time is up, and the answer keeps saying so

    # -- answers --
    def _over(self) -> None:
        self._ended = self.clock()
        self._say(str(self.answer.get("id") or ""), STOPPED)

    def _say(self, call: str, state: str, *, left: float = 0, wait: float = 0, **more: Any) -> None:
        now = self.clock()
        self.answer = {"id": call, "state": state, "at": now, **more}
        self._own = state == RINGING
        if left:
            self.answer["until"] = now + left
        if wait:
            self.answer["wait"] = now + wait
        _write(answer_file(self.me, self.root), self.answer)

    def _forget(self) -> None:
        self.answer = {}
        answer_file(self.me, self.root).unlink(missing_ok=True)

    async def close(self) -> None:
        if self._task is not None:
            self._task.cancel()


# ---- the household's side ------------------------------------------------------------------------------


@dataclass
class _Call:
    id: str
    at: float
    stopping: bool = False


class Desk:
    """The display's side: whose phone can be asked for, the requests, and how they stand."""

    def __init__(self, me: str, root: Path, clock: Callable[[], float] = time.time) -> None:
        self.me, self.root, self.clock = me, root, clock
        self.members = Members(root, POINT)
        self.calls: dict[str, _Call] = {}

    def people(self) -> list[tuple[str, str]]:
        """(instance, name) of everybody whose Jarvis can be asked."""
        if self.me not in self.members.households():
            return []
        return [(i.name, i.display_name) for i in self.members.people()]

    def ring(self, who: str) -> None:
        """KeyError: not somebody who can be asked. A call that runs already goes on."""
        if who not in dict(self.people()):
            raise KeyError(who)
        if self.state(who)["state"] in ACTIVE:
            return
        call = self.calls[who] = _Call(secrets.token_hex(8), self.clock())
        self._ask(who, call.id, "ring")

    def stop(self, who: str) -> None:
        if who not in dict(self.people()):
            raise KeyError(who)
        if (call := self.calls.get(who)) and self.state(who)["state"] in ACTIVE:
            call.stopping = True
            self._ask(who, call.id, "stop")

    def _ask(self, who: str, call: str, op: str) -> None:
        _write(ask_file(self.me, who, self.root), {"id": call, "at": self.clock(), "op": op})

    def state(self, who: str) -> dict[str, Any]:
        """``{state: "" | one of STATES, left, wait: seconds, seen: epoch seconds | None}``"""
        nothing: dict[str, Any] = {"state": "", "left": 0, "wait": 0, "seen": None}
        if (call := self.calls.get(who)) is None:
            return nothing
        now, out = self.clock(), dict(nothing)
        raw = _read(answer_file(who, self.root))
        state, at = raw.get("state"), _num(raw.get("at"))
        if raw.get("id") != call.id or state not in STATES or at is None:  # nobody has taken it (yet)
            state = STOPPED if call.stopping else ASKED if now - call.at <= NO_ANSWER_S else UNREACHABLE
            at = call.at
        elif state == ASKED and now - call.at > GOOD_S + SKEW_S:
            state = UNREACHABLE
        elif state == RINGING:
            until = _num(raw.get("until")) or at
            out["left"] = max(0, min(300, round(until - now)))
            if not out["left"]:
                state, at = STOPPED, max(at, min(until, now))
        elif state in (PAUSE, LIMIT):
            out["wait"] = max(1, min(3600, round((_num(raw.get("wait")) or 0) - now)))
        elif state == UNREACHABLE and (seen := _num(raw.get("seen"))) and 0 < seen <= now:
            out["seen"] = int(seen)
        if state not in ACTIVE and now - max(at, call.at) > SHOW_S:
            return nothing
        return {**out, "state": state}

    def view(self) -> list[dict[str, Any]]:
        """For the page: everybody with badge and state."""
        people = self.members.people() if self.people() else []
        marks = badges([(i.display_name, i.color) for i in people])
        return [
            {"id": i.name, "name": m.name, "badge": m.letters, "color": m.color, "ink": m.ink}
            | self.state(i.name)
            for i, m in zip(people, marks, strict=True)
        ]

    def active(self) -> list[str]:
        return [who for who, _ in self.people() if self.state(who)["state"] in ACTIVE]

    async def settled(self, who: str, poll: float = 0.15) -> dict[str, Any]:
        """The state once it is no longer "asked"; that takes `GOOD_S` and a little at most."""
        while (now := self.state(who))["state"] == ASKED:
            await asyncio.sleep(poll)
        return now

    def tidy(self) -> None:
        """Requests that count no more are deleted, also those from before a restart."""
        for path in _folder(self.root).glob(f"ask-{self.me}-*.json"):
            at = _num(_read(path).get("at"))
            if at is None or not -SKEW_S <= self.clock() - at <= GOOD_S:
                path.unlink(missing_ok=True)
