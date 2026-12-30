"""Runs the party: one loop on the whole machine, a gentle beat for the relays, and everything back as it was.

The states from before go into the journal on disk before anything is switched. They leave it only when they
are restored, so an error, a slow plug or a restart in the middle is made good by `recover`."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from pathlib import Path
from typing import Any

from ..config import PartyConfig
from ..core import kiosk
from ..core.interfaces import IncomingMessage
from ..core.limits import Slot
from ..plugs.quiet import QuietPlugs
from ..plugs.service import PlugService
from ..plugs.shelly import PlugError
from ..smarthome.hue import HueError
from .journal import Journal
from .lamps import Lamps
from .phrases import Phrases
from .texts import line

log = logging.getLogger(__name__)

# Limits for the relays, on purpose not in the config: a plug's relay is mechanical and wears out.
BEAT = 1.0
"""Seconds from one switch command to the next."""
MIN_GAP = 0.8
"""Seconds of rest after the plug answered, however late that was."""
MAX_SECONDS = 60.0
"""Longest party, extensions included."""
MAX_PER_HOUR = 6

PULSE_TIMEOUT = 2.0
READ_TIMEOUT = 5.0
QUIET_AFTER = 5.0
"""The readings settle before rules, alerts and the history look at the plugs again."""
SAVED_FOR = 6 * 3600.0
"""An older state is not restored any more: somebody has long decided otherwise."""
SCENES_FOR = 300.0
RECOVER_EVERY, RECOVER_MAX = 5.0, 60.0


class PartyService:
    def __init__(
        self, cfg: PartyConfig, folder: Path, lang: Any = lambda: "en", *, speed: float = 1.0
    ) -> None:
        """speed: tests only, divides the beat and the pauses."""
        self.cfg = cfg
        self.lang = lang
        self.phrases = Phrases(cfg.phrases)
        self.journal = Journal(folder)
        self.quiet = QuietPlugs(folder)
        self.beat, self.gap, self.poll = BEAT / speed, MIN_GAP / speed, 0.1 / speed
        self.svc: PlugService | None = None
        self.lamps: Lamps | None = None
        self.names: list[str] = []
        self._sent: dict[str, float] = {}  # plug -> when its last switch command left or was answered
        self._task: asyncio.Task[None] | None = None

    def bind(self, svc: PlugService | None, home: Any = None) -> None:
        """The other features exist now. Without a usable plug the phrase goes to Jarvis like any other."""
        if svc is None:
            log.warning("party: the plugs feature is off")
            return
        self.svc = svc
        svc.before_set = self.let_go
        for wanted in self.cfg.plugs:
            key = wanted.strip().casefold()
            d = next(
                (d for d in svc.devices.values() if key in (x.casefold() for x in (d.name, *d.aliases))), None
            )
            if d is None or d.critical or d.provider != "shelly":
                log.warning("party: a plug in party.plugs is unknown, critical or not a Shelly: left out")
            elif d.name not in self.names:
                self.names.append(d.name)
        if self.cfg.hue.lights and home is not None:
            self.lamps = Lamps(home, self.cfg.hue)

    # -- the chat ----------------------------------------------------------------------------------
    async def handle(self, msg: IncomingMessage) -> str | None:
        """Intercept (Feature.intercepts); None = not about a party."""
        wish = self.phrases.wish(msg.text)
        if wish is None or not self.names or msg.written is not None:  # written: sent hours ago, too late
            return None
        what, spoken = wish
        return await self.act(what, spoken or kiosk._langs.get(msg.session_key) or self.lang())

    # anybody in the room may say it: it only blinks what the owner named, for seconds, a few times an hour
    handle.kiosk_safe = True  # type: ignore[attr-defined]

    async def act(self, what: str, lang: str) -> str:
        """Start or stop; the sentence to say."""
        try:
            key = await self.start() if what == "start" else self.stop()
        except Exception:
            log.exception("party: %s failed", what)
            key = "failed"
        log.info("party: %s -> %s", what, key)
        return line(key, lang)

    # -- start and stop ----------------------------------------------------------------------------
    async def start(self) -> str:
        """Key of the answer (texts.py). A party that runs already, in any instance, only gets longer."""
        assert self.svc is not None
        seen = self.journal.last_wish()[0]
        give_up = time.monotonic() + 3
        while (lock := self.journal.lock()) is None:
            if self.journal.read()["phase"] == "on":
                self.journal.wish("more")
                return "more"
            if time.monotonic() > give_up:
                return "busy"
            await asyncio.sleep(self.poll)
        started = False
        try:
            j = self._load()
            now = self.journal.clock()
            j["starts"] = [t for t in j["starts"] if 0 <= now - t < 3600]
            if len(j["starts"]) >= MAX_PER_HOUR:
                return "limit"
            states = await asyncio.gather(*(self._read(n) for n in self.names))
            there = {n: on for n, on in zip(self.names, states, strict=True) if on is not None}
            if not there:
                return "silent"
            for n, on in there.items():  # a state still waiting to be restored is the real one
                j["before"].setdefault(self._host(n), on)
            j.update(phase="on", saved=now, starts=[*j["starts"], now])
            self.quiet.mute([self._host(n) for n in there], MAX_SECONDS + 20)
            self.journal.write(j)  # not on disk = no party: it could not be put back after a crash
            self._task = asyncio.create_task(self._run(there, j, lock, seen))
            started = True
            return "start"
        finally:
            if not started:
                lock.release()

    def stop(self) -> str:
        """The running party, in any instance, ends within a tenth of a second."""
        lock = self.journal.lock()
        if lock is not None:
            lock.release()
            return "idle"
        self.journal.wish("stop")
        return "stop"

    async def let_go(self, name: str) -> None:
        """Somebody switches a plug by hand: the party ends first and does not touch it afterwards."""
        assert self.svc is not None
        host = self._host(name)
        if host not in self.journal.read()["before"]:
            return
        self.stop()
        give_up = time.monotonic() + 5
        while host in self.journal.read()["before"] and time.monotonic() < give_up:
            lock = self.journal.lock()
            if lock is None:
                await asyncio.sleep(self.poll)
                continue
            try:  # nobody works on it (left over from a crash or an unreachable plug): forget it
                j = self.journal.read()
                j["before"].pop(host, None)
                self.journal.write(j)
            finally:
                lock.release()

    async def close(self) -> None:
        """Shutdown: end the own party and wait until everything is back."""
        if self._task is not None and not self._task.done():
            self.journal.wish("stop")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(asyncio.shield(self._task), 8)

    # -- the loop ----------------------------------------------------------------------------------
    async def _run(self, plugs: dict[str, bool], j: dict[str, Any], lock: Slot, seen: Any) -> None:
        jobs = [asyncio.create_task(self._blink(n, on)) for n, on in plugs.items()]
        if self.lamps is not None:
            jobs.append(asyncio.create_task(self._glide(self.lamps, j)))
        try:
            await self._until_over(seen)
        finally:
            try:
                j["phase"] = "ending"
                self._write(j)
                for t in jobs:
                    t.cancel()
                await asyncio.gather(*jobs, return_exceptions=True)
                await self._put_back(j)
                if j["before"] or j["hue"]:
                    log.warning("party: not everything is back yet, trying again soon")
            finally:
                lock.release()

    async def _until_over(self, seen: Any) -> None:
        latest = time.monotonic() + MAX_SECONDS
        end = min(time.monotonic() + self.cfg.seconds, latest)
        while (left := end - time.monotonic()) > 0:
            wid, what = self.journal.last_wish()
            if wid != seen:
                seen = wid
                if what == "stop":
                    return
                end = min(time.monotonic() + self.cfg.seconds, latest)
            await asyncio.sleep(min(self.poll, left))

    async def _blink(self, name: str, on: bool) -> None:
        """One request at a time; a slow plug simply blinks more slowly, no beat is made up for."""
        assert self.svc is not None
        while True:
            on = not on
            began = self._sent[name] = time.monotonic()
            try:
                await asyncio.wait_for(self.svc.pulse(name, on), PULSE_TIMEOUT)
            except (PlugError, TimeoutError):
                log.debug("party: a plug missed a beat")
            finally:
                self._sent[name] = time.monotonic()
            await asyncio.sleep(max(began + self.beat, self._sent[name] + self.gap) - time.monotonic())

    async def _glide(self, lamps: Lamps, j: dict[str, Any]) -> None:
        """Any trouble here leaves the plugs alone at the party."""
        try:
            saved = await lamps.capture()
            if old := j["hue"]:  # still waiting to be restored: that is how those lamps really were
                saved["lights"] |= old["lights"]
                saved["scenes"] = old["scenes"]
            j["hue"] = saved
            self.journal.write(j)
            await lamps.dance(saved)
        except HueError as e:
            log.warning("party: without the Hue lamps (%s)", e)
        except Exception:
            log.exception("party: the Hue lamps gave up")

    # -- putting everything back -------------------------------------------------------------------
    async def _put_back(self, j: dict[str, Any]) -> None:
        """What is restored leaves the journal, the rest stays for `recover`."""
        assert self.svc is not None
        names = {d.host: d.name for d in self.svc.devices.values()}

        async def plug(host: str) -> None:
            if await self._restore_plug(names[host], j["before"][host]):
                del j["before"][host]
                self._write(j)

        async def hue() -> None:
            if await self._restore_lamps(j):
                j["hue"] = None
                self._write(j)

        hosts = [h for h in j["before"] if h in names]
        results = await asyncio.gather(*(plug(h) for h in hosts), hue(), return_exceptions=True)
        for r in results:
            if isinstance(r, Exception):
                log.error("party: putting things back failed", exc_info=r)
        self._mute(hosts, QUIET_AFTER)

    async def _restore_plug(self, name: str, want: bool) -> bool:
        assert self.svc is not None
        for _ in range(4):
            await asyncio.sleep(max(0.0, self._sent.get(name, 0.0) + self.gap - time.monotonic()))
            now = await self._read(name)  # also tells the rest of Jarvis the real state again
            if now == want:
                return True
            if now is None:
                continue
            self._sent[name] = time.monotonic()
            with contextlib.suppress(PlugError, TimeoutError):
                await asyncio.wait_for(self.svc.pulse(name, want), PULSE_TIMEOUT)
            self._sent[name] = time.monotonic()
        return False

    async def _restore_lamps(self, j: dict[str, Any]) -> bool:
        if not j["hue"]:
            return True
        if self.lamps is None:
            return False  # another instance has the lamps
        fresh = self.journal.clock() - j["saved"] < SCENES_FOR
        for attempt in range(2):
            try:  # the second time without the scene: it may be gone
                await self.lamps.put_back(j["hue"], scenes=fresh and attempt == 0)
                return True
            except HueError:
                continue
        return False

    async def recover(self) -> bool:
        """Put back what a party left behind (crash, restart, plug or bridge out of reach). True = something
        is still left and the next try may come later."""
        j = self.journal.read()
        if self.svc is None or not (j["before"] or j["hue"]) or (lock := self.journal.lock()) is None:
            return False
        try:
            j = self._load()
            hosts = {d.host for d in self.svc.devices.values()} & set(j["before"])
            if hosts or (j["hue"] and self.lamps):
                self._mute(hosts, 20)
                await self._put_back(j)
            elif not (j["before"] or j["hue"]):
                self._write(j)  # too old: forgotten
            return bool(j["before"] or j["hue"])
        finally:
            lock.release()

    async def background(self, stop: asyncio.Event) -> None:
        pause = RECOVER_EVERY
        while not stop.is_set():
            left = True
            try:
                left = await self.recover()
            except Exception:
                log.exception("party: recovery failed")
            pause = min(pause * 2, RECOVER_MAX) if left else RECOVER_EVERY
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), pause)

    # -- helpers -----------------------------------------------------------------------------------
    def _host(self, name: str) -> str:
        assert self.svc is not None
        return self.svc.devices[name].host

    async def _read(self, name: str) -> bool | None:
        assert self.svc is not None
        try:
            st = await asyncio.wait_for(self.svc.status(name), READ_TIMEOUT)
        except TimeoutError:
            return None
        return bool(st["on"]) if st["reachable"] else None

    def _load(self) -> dict[str, Any]:
        """The journal without states that are too old to be restored."""
        j = self.journal.read()
        if self.journal.clock() - j["saved"] > SAVED_FOR:
            j.update(before={}, hue=None)
        return j

    def _write(self, j: dict[str, Any]) -> None:
        try:
            self.journal.write(j)
        except OSError:
            log.exception("party: the journal could not be written")

    def _mute(self, hosts: Any, seconds: float) -> None:
        with contextlib.suppress(OSError):
            self.quiet.mute(hosts, seconds)
