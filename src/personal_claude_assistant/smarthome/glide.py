"""The light mode "Colour glide": lamps move softly from colour to colour until somebody ends it.

One loop per bridge drives all lamps, one request at a time (`GAP`). It never works from a list of commands:
each time it asks which lamp is due for which colour *now*, so a slow bridge means fewer steps, never a queue.
Before a command it looks at the lamps; one that is off or shows a colour the loop did not send was changed by
somebody (Hue app, switch, scene) and leaves the mode as it is."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, tzinfo
from pathlib import Path
from typing import Any

from ..config import GlideConfig
from ..core.quiet import QuietHours
from .glide_state import GlideState
from .hue import HueError
from .look import active_scenes, look, no_effect, put_lamp_back
from .model import Home
from .palettes import DEFAULT_PALETTE, DEFAULT_SPEED, GAMUT_C, PALETTES, SPEEDS, XY, Gamut, along, clamp

log = logging.getLogger(__name__)

GAP = 0.25
"""Seconds from one request to the next: at most 4 a second, all lamps and looks counted."""
MOVES = 3.0
"""Glides a second at most (the rest is for looking); with more lamps than that every glide takes longer."""
PHASE = 0.33
"""Neighbours start their glides so many seconds after each other."""
LOOK_FRESH, LOOK_EVERY, LINKS_EVERY = 1.0, 5.0, 30.0
SETTLE = 1.0
"""The bridge reports a command a moment late: no conclusions about a lamp so soon after one."""
TIMEOUT = 4.0
RETRY, RETRY_MAX = 5.0, 60.0
GONE_AFTER = 300.0
"""A lamp without power (wall switch) for so long is off: it does not glide again by itself."""
NEAR = 0.02
FIRST_MS, AGAIN_MS = 2000, 8000
UNTOUCHED = 3600.0
"""In the night window the mode ends when nobody has used it for so long."""
GIVE_UP = 3600.0
MAX_PAUSE = 120.0


@dataclass
class _Track:
    """What the loop last sent to a lamp."""

    rev: int
    k: int
    frm: XY | None
    to: XY | None
    """None: not sure what the lamp shows (a command failed)."""
    at: float
    seconds: float


def _xy(v: Any) -> XY | None:
    return (float(v[0]), float(v[1])) if v else None


class ColourGlide:
    def __init__(
        self,
        home: Any,
        cfg: GlideConfig,
        folder: Path,
        tz: tzinfo | None = None,
        *,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.home, self.client, self.cfg, self.tz = home, home.client, cfg, tz
        self.state = GlideState(folder)
        self.clock, self._sleep = clock, sleep
        start, _, end = cfg.night.partition("-")
        self.night = QuietHours(start, end) if end else None
        self._wake = asyncio.Event()
        self._sending = asyncio.Lock()
        self._driving = False
        self._forget()

    def _forget(self) -> None:
        """What only the loop knows; empty when it takes over."""
        self.tracks: dict[str, _Track] = {}
        self.lamps: dict[str, dict[str, Any]] = {}  # light id -> how it looked at the last look
        self.gamuts: dict[str, Gamut] = {}
        self.unplugged: dict[str, float] = {}  # light id -> since when it has no connection
        self.owners_down: set[str] = set()
        self.retry: dict[str, float] = {}
        self.fails: dict[str, int] = {}
        self.looked_at = self.links_at = self.bridge_retry = 0.0
        self.bridge_fails = 0

    # -- what everybody may ask for ----------------------------------------------------------------
    async def start(
        self, home: Home, ids: Iterable[str], palette: str | None, speed: str | None
    ) -> list[str]:
        """Let these lamps glide, or change how they do; None keeps what is, else the default. Of several
        lamps those that are on take part, or all when none is. Returns the lamps ([] = none has colours).
        Raises ValueError, HueError."""
        if palette is not None and palette not in PALETTES:
            raise ValueError(f"palette must be one of {', '.join(PALETTES)}")
        if speed is not None and speed not in SPEEDS:
            raise ValueError(f"speed must be one of {', '.join(SPEEDS)}")
        able = [i for i in dict.fromkeys(ids) if i in home.lights and home.lights[i].color]
        ids = [i for i in able if home.lights[i].on] or able
        if not ids:
            return []
        now = self.clock()
        scenes = active_scenes(await self.client.resources(), set(ids))

        def begin(s: dict[str, Any]) -> None:
            old = {i: e for i in ids if (e := s["lamps"].get(i))}
            is_now = next((e for e in old.values() if not e["ending"]), {})
            for n, i in enumerate(ids):
                e = old.get(i)
                if e and e["begun"] and not home.lights[i].on:
                    e = None  # switched off meanwhile: this is a new start
                s["lamps"][i] = {
                    "n": n,
                    "palette": palette or is_now.get("palette") or DEFAULT_PALETTE,
                    "speed": speed or is_now.get("speed") or DEFAULT_SPEED,
                    "rev": time.time_ns(),
                    "started": now,
                    "until": now + self.cfg.hours * 3600,
                    "touched": now,
                    "before": e["before"] if e else None,
                    "scenes": e["scenes"] if e else [x for x in scenes if i in x["lights"]],
                    "begun": bool(e and e["begun"]),
                    "ending": 0.0,
                }

        try:
            await self._change(begin)
        except OSError:  # not on disk = no glide: it could not be ended properly
            raise HueError("The colour glide could not be saved") from None
        return ids

    async def finish(self, ids: Iterable[str] | None = None, *, on: bool = False) -> list[str]:
        """End the mode and put the lamps back to how they were (None: all of them). on: but switched on,
        because an automation wants them on. Returns the lamps that were gliding."""
        found: list[str] = []

        def end(s: dict[str, Any]) -> None:
            for i in list(s["lamps"]) if ids is None else ids:
                e = s["lamps"].get(i)
                if e is None or e["ending"]:
                    continue
                found.append(i)
                if e["before"] is None:
                    del s["lamps"][i]
                    continue
                e["ending"] = self.clock()
                if on and not e["before"]["on"]:
                    e["before"]["on"] = True

        if self.state.read()["lamps"]:
            await self._change(end)
        return found

    async def release(self, ids: Iterable[str]) -> None:
        """Somebody chose something else for these lamps and sends it right after this: the loop is done with
        them and does not touch them any more."""
        mine = set(ids) & set(self.state.read()["lamps"])
        if not mine:
            return
        with contextlib.suppress(OSError):
            await self._change(lambda s: [s["lamps"].pop(i, None) for i in mine])
        if self._driving:
            async with self._sending:  # a command on its way arrives first
                pass
        else:
            await self._sleep(0.3)  # the same, for the loop of the other instance

    async def touch(self, ids: Iterable[str]) -> None:
        """Somebody uses the lamps (brightness): the night does not end the mode."""
        mine = set(ids) & set(self.state.read()["lamps"])
        if mine:
            with contextlib.suppress(OSError):
                await self._change(lambda s: self._touch(s, mine))

    async def pause(self, ids: Iterable[str], seconds: float) -> None:
        until = self.clock() + min(seconds, MAX_PAUSE)
        await self._change(lambda s: s["paused"].update({i: until for i in ids}))

    async def unpause(self, ids: Iterable[str]) -> None:
        await self._change(lambda s: [s["paused"].pop(i, None) for i in ids])

    def view(self) -> dict[str, dict[str, str]]:
        """{light id: {palette, speed}} of the lamps in the mode."""
        lamps = self.state.read()["lamps"].items()
        return {i: {"palette": e["palette"], "speed": e["speed"]} for i, e in lamps if not e["ending"]}

    def _touch(self, s: dict[str, Any], ids: Iterable[str]) -> None:
        for i in ids:
            if i in s["lamps"]:
                s["lamps"][i]["touched"] = self.clock()

    async def _change(self, fn: Callable[[dict[str, Any]], Any]) -> None:
        await self.state.change(fn)
        self._wake.set()

    # -- the loop ----------------------------------------------------------------------------------
    async def background(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            lock = self.state.loop_lock() if self.state.read()["lamps"] else None
            if lock is None:
                await self._wait(2.0)
                continue
            self._forget()
            self._driving = True
            try:
                while not stop.is_set() and (pause := await self.step()) is not None:
                    await self._wait(min(pause, 1.0))
            except Exception:
                log.exception("colour glide: the loop failed, trying again soon")
                await self._wait(RETRY)
            finally:
                self._driving = False
                lock.release()

    async def _wait(self, seconds: float) -> None:
        if seconds > 0:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), seconds)
        self._wake.clear()

    async def step(self) -> float | None:
        """The one thing that is to be done now; how long nothing is after it, None = no lamp glides."""
        now, s = self.clock(), self.state.read()
        entries = s["lamps"]
        if not entries:
            return None
        waits = {i for i, until in s["paused"].items() if 0 < until - now <= MAX_PAUSE}
        for i in [i for i in self.tracks if i not in entries or i in waits]:
            del self.tracks[i]  # after a pause it is not known what the lamp shows
        free = {i: e for i, e in entries.items() if i not in waits}
        if not free:
            return 0.5
        if now < self.bridge_retry <= now + RETRY_MAX:
            return self.bridge_retry - now
        if over := [i for i, e in free.items() if not e["ending"] and self._over(e, now)]:
            log.info("colour glide: ends by itself")
            await self.finish(over)
            return 0.0
        awake = {i: e for i, e in free.items() if not now < self.retry.get(i, 0.0) <= now + RETRY_MAX}
        ending = [i for i, e in awake.items() if e["ending"]]
        due = self._due(awake, now)
        age = now - self.looked_at
        unknown = due is not None and (due not in self.lamps or awake[due]["before"] is None)
        if not 0 <= age <= LOOK_EVERY or ((ending or due) and age > LOOK_FRESH) or unknown:
            await self._look(free)
        elif ending:
            await self._put_back(ending, entries)
        elif due is not None:
            await self._glide(due, awake[due], self._stretch(free), now)
        else:
            return LOOK_EVERY - age
        return 0.0

    def _over(self, e: dict[str, Any], now: float) -> bool:
        if now >= e["until"]:
            return True
        local = datetime.fromtimestamp(now, self.tz)
        return self.night is not None and self.night.active(local) and now - e["touched"] >= UNTOUCHED

    async def _ask(self, method: str, path: str, body: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        """One request, and at least GAP until the next. Past the client's cache on purpose: colours are not
        in it, and a command every second would make everybody else read the whole bridge again."""
        began = self.clock()
        try:
            return await asyncio.wait_for(self.client.request(method, path, body), TIMEOUT)
        except TimeoutError:
            raise HueError("Hue bridge does not answer") from None
        finally:
            await self._sleep(max(0.0, began + GAP - self.clock()))

    # -- colours -----------------------------------------------------------------------------------
    @staticmethod
    def _stretch(entries: dict[str, dict[str, Any]]) -> float:
        return max(1.0, sum(1 / SPEEDS[e["speed"]].seconds for e in entries.values()) / MOVES)

    @staticmethod
    def _slot(e: dict[str, Any], stretch: float, now: float) -> tuple[int, float]:
        """(number of the glide the lamp should be in, when that began)."""
        length = SPEEDS[e["speed"]].seconds * stretch
        zero = e["started"] + e["n"] * PHASE
        k = int((now - zero) // length)
        return k, zero + k * length

    def _due(self, entries: dict[str, dict[str, Any]], now: float) -> str | None:
        stretch, best = self._stretch(entries), None
        for i, e in entries.items():
            if e["ending"]:
                continue
            k, began = self._slot(e, stretch, now)
            t = self.tracks.get(i)
            if (t is None or t.rev != e["rev"] or t.k != k) and (best is None or began < best[0]):
                best = (began, i)
        return best[1] if best else None

    def _colours(self, i: str, e: dict[str, Any]) -> list[XY]:
        return [clamp(c, self.gamuts.get(i, GAMUT_C)) for c in PALETTES[e["palette"]].xy]

    async def _glide(self, i: str, e: dict[str, Any], stretch: float, now: float) -> None:
        k, _ = self._slot(e, stretch, now)
        colours, t = self._colours(i, e), self.tracks.get(i)
        to = colours[(k + e["n"]) % len(colours)]
        length = int(SPEEDS[e["speed"]].seconds * stretch * 920)  # done a little before the next one
        if not e["begun"] or (t and t.rev != e["rev"]):
            length = min(length, FIRST_MS)  # the choice shows at once
        elif t is None:
            length = min(length, AGAIN_MS)
        body: dict[str, Any] = {"color": {"xy": {"x": to[0], "y": to[1]}}, "dynamics": {"duration": length}}
        if not e["begun"] and not e["before"]["on"]:
            body["on"] = {"on": True}
        async with self._sending:
            try:
                if not e["begun"] and e["before"]["effect"]:  # it would keep running over the colours
                    await self._ask("PUT", f"resource/light/{i}", no_effect(e["before"]["effect"]))
                if self.state.read()["lamps"].get(i) != e:
                    return  # somebody was faster
                await self._ask("PUT", f"resource/light/{i}", body)
            except HueError:
                self._failed(i)
                self.tracks[i] = _Track(e["rev"], k - 1, None, None, now, length / 1000)
                return
        self._worked(i)
        frm = t.to if t and t.to else _xy(self.lamps[i]["xy"])
        self.tracks[i] = _Track(e["rev"], k, frm, to, now, length / 1000)
        if not e["begun"]:
            await self._edit({i: e}, lambda x: x.update(begun=True))

    def _failed(self, i: str) -> None:
        n = self.fails[i] = self.fails.get(i, 0) + 1
        self.retry[i] = self.clock() + min(RETRY_MAX, RETRY * 2 ** min(n - 1, 8))

    def _worked(self, i: str) -> None:
        self.fails.pop(i, None)
        self.retry.pop(i, None)

    async def _edit(self, entries: dict[str, dict[str, Any]], fn: Callable[[dict[str, Any]], Any]) -> None:
        """Change these entries, except those that were started again or taken away meanwhile."""

        def edit(s: dict[str, Any]) -> None:
            for i, e in entries.items():
                if (x := s["lamps"].get(i)) and x["rev"] == e["rev"]:
                    fn(x)

        await self.state.change(edit)

    # -- looking at the lamps ----------------------------------------------------------------------
    async def _look(self, entries: dict[str, dict[str, Any]]) -> None:
        try:
            raw = {d["id"]: d for d in await self._ask("GET", "resource/light") if d.get("id")}
            if not 0 <= self.clock() - self.links_at < LINKS_EVERY:
                links = await self._ask("GET", "resource/zigbee_connectivity")
                self.links_at = self.clock()
                self.owners_down = {
                    (x.get("owner") or {}).get("rid", "")
                    for x in links
                    if x.get("status") not in (None, "connected")
                }
        except HueError:
            self.bridge_fails += 1
            self.bridge_retry = self.clock() + min(RETRY_MAX, RETRY * 2 ** min(self.bridge_fails - 1, 8))
            return
        self.bridge_fails = 0
        now = self.looked_at = self.clock()
        gone, used, first = {}, {}, {}
        for i, e in entries.items():
            d = raw.get(i)
            if d is None:
                gone[i] = e
                continue
            if (d.get("owner") or {}).get("rid") in self.owners_down:
                since = self.unplugged.setdefault(i, now)
                self.retry[i] = now + RETRY
                if now - since > GONE_AFTER:
                    gone[i] = e
                continue
            self.unplugged.pop(i, None)
            before, cur = self.lamps.get(i), look(d)
            g = (d.get("color") or {}).get("gamut") or {}
            if all(c in g for c in ("red", "green", "blue")):
                self.gamuts[i] = tuple((g[c]["x"], g[c]["y"]) for c in ("red", "green", "blue"))  # type: ignore
            self.lamps[i] = cur
            if e["before"] is None:
                first[i] = e
                continue
            t = self.tracks.get(i)
            if not e["begun"] or (t and now - t.at < SETTLE) or (e["ending"] and self.fails.get(i)):
                continue
            moving = (d.get("dynamics") or {}).get("status") == "dynamic_palette"
            if not cur["on"] or cur["effect"] or moving or not self._ours(i, e, _xy(cur["xy"]), now):
                gone[i] = e
            elif before and abs((cur["brightness"] or 0) - (before["brightness"] or 0)) > 1:
                used[i] = e
        if gone:
            log.info("colour glide: %d lamp(s) changed elsewhere, left alone", len(gone))
            await self.state.change(
                lambda s: [
                    s["lamps"].pop(i) for i, e in gone.items() if s["lamps"].get(i, {}).get("rev") == e["rev"]
                ]
            )
        if used:
            await self._edit(used, lambda x: x.update(touched=now))
        for i, e in first.items():
            await self._edit({i: e}, lambda x, i=i: x.update(before=self.lamps[i]))

    def _ours(self, i: str, e: dict[str, Any], xy: XY | None, now: float) -> bool:
        """The lamp shows what the loop sent: the goal of its glide, or where it should be on the way."""
        if xy is None:
            return True
        t = self.tracks.get(i)
        if t is None or t.to is None:  # taken over from another run: any place between two colours
            c = self._colours(i, e)
            return any(along(xy, c[n - 1], c[n])[1] <= NEAR for n in range(len(c)))
        if along(xy, t.to, t.to)[1] <= NEAR:
            return True
        if t.frm is None:
            return False
        part, off = along(xy, t.frm, t.to)
        late = 0.15 + 2 / t.seconds
        return off <= NEAR and abs(part - min(1.0, (now - t.at) / t.seconds)) <= late

    # -- the end -----------------------------------------------------------------------------------
    async def _put_back(self, ending: list[str], entries: dict[str, dict[str, Any]]) -> None:
        """One scene or one lamp per call."""
        for s in (s for i in ending for s in entries[i]["scenes"]):
            mine = [i for i in ending if s in entries[i]["scenes"]]
            if set(s["lights"]) <= set(mine):  # the whole scene glided, so it can come back as a scene
                done = True
                try:
                    await self._ask("PUT", f"resource/scene/{s['id']}", {"recall": {"action": s["action"]}})
                except HueError:  # deleted meanwhile
                    done = False
                await self.state.change(
                    lambda x, s=s, done=done, mine=mine: self._scene_back(x, s, mine, done)
                )
                self.client.invalidate()
                return
        i = ending[0]
        e = entries[i]
        async with self._sending:
            if self.state.read()["lamps"].get(i) != e:
                return
            try:
                await put_lamp_back(self.client, i, e["before"], self.lamps[i], GAP)
                self._worked(i)
            except HueError:
                self._failed(i)
                if self.clock() - e["ending"] < GIVE_UP:
                    return
            await self.state.change(lambda s: s["lamps"].pop(i, None))

    @staticmethod
    def _scene_back(x: dict[str, Any], s: dict[str, Any], mine: list[str], done: bool) -> None:
        for i in mine:
            if e := x["lamps"].get(i):
                if done and e["ending"]:
                    del x["lamps"][i]
                else:
                    e["scenes"] = [y for y in e["scenes"] if y["id"] != s["id"]]


def in_words(view: dict[str, dict[str, str]], home: Home) -> str:
    """For the model's `home_status`."""
    parts = [
        f"{home.lights[i].name} ({v['palette']}, {v['speed']})" for i, v in view.items() if i in home.lights
    ]
    return "Colour glide runs on: " + ", ".join(parts) if parts else ""
