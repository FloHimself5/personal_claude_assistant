# ruff: noqa: E501
"""Spotify behaviour on top of the client: name resolution, device choice, short texts for tools/commands/API."""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from ..config import SpotifyConfig
from ..core.device_actions import action_card, open_app
from ..core.interfaces import Card
from .auth import AuthError, SpotifyAuth
from .client import SpotifyClient, SpotifyError

LINK = re.compile(
    r"(?:open\.spotify\.com/(?:intl-\w+/)?|spotify:)(track|album|artist|playlist)[/:]([A-Za-z0-9]+)"
)
PERIODS = {"week": "short_term", "4weeks": "short_term", "6months": "medium_term", "alltime": "long_term"}
PHONE_ALIASES = {
    "phone",
    "my phone",
    "handy",
    "mein handy",
    "mein telefon",
    "smartphone",
    "mobile",
    "cellphone",
}
PhonePoster = Callable[[str, Card], Awaitable[bool]]
"""(text, action card) -> sent to the phone app chat that asked."""
KIND_PLURAL = {"track": "tracks", "album": "albums", "artist": "artists", "playlist": "playlists"}


def norm(s: str) -> str:
    return re.sub(r"[^\w ]+", "", s.casefold()).strip()


def parse_link(text: str) -> tuple[str, str] | None:
    m = LINK.search(text)
    return (m.group(1), f"spotify:{m.group(1)}:{m.group(2)}") if m else None


def artists_of(item: dict) -> str:
    return ", ".join(a["name"] for a in item.get("artists", []) if a.get("name"))


def track_line(t: dict) -> str:
    return f"{t.get('name', '?')} - {artists_of(t)}".rstrip(" -")


class SpotifyService:
    def __init__(
        self,
        cfg: SpotifyConfig,
        auth: SpotifyAuth,
        client: SpotifyClient,
        store: Path | None = None,
        poster: PhonePoster | None = None,
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    ) -> None:
        self.cfg, self.auth, self.client = cfg, auth, client
        self.store = store  # <data_dir>/spotify_devices.json: devices seen once (the phone sleeps)
        self.poster = poster  # set for turns from the phone app
        self.sleep = sleep
        self.poll_seconds, self.poll_interval = 8.0, 1.0
        self.speakers: Any = None  # speakers.Speakers when spotify.speakers/mac_player are configured

    def with_poster(self, poster: PhonePoster | None) -> SpotifyService:
        """A view of this service whose phone actions go to one app chat."""
        other = SpotifyService(self.cfg, self.auth, self.client, self.store, poster, self.sleep)
        other.poll_seconds, other.poll_interval = self.poll_seconds, self.poll_interval
        other.speakers = self.speakers
        return other

    # -- remembered devices (the phone is only listed while Spotify is in the foreground) ----
    def remembered(self) -> list[dict]:
        if self.store is None:
            return []
        try:
            data = json.loads(self.store.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return [d for d in data if isinstance(d, dict) and d.get("name")] if isinstance(data, list) else []

    def remember(self, devices: list[dict]) -> None:
        if self.store is None:
            return
        seen = {d["name"]: d for d in self.remembered()}
        changed = False
        for d in devices:
            if str(d.get("type", "")).casefold() == "smartphone" and d.get("name"):
                seen[d["name"]] = {"name": d["name"], "type": "Smartphone", "last_seen": int(time.time())}
                changed = True
        if changed:
            try:
                self.store.write_text(json.dumps(list(seen.values())), encoding="utf-8")
            except OSError:
                pass

    def phone_name(self) -> str | None:
        phones = [d for d in self.remembered() if str(d.get("type", "")).casefold() == "smartphone"]
        return max(phones, key=lambda d: d.get("last_seen", 0))["name"] if phones else None

    def is_phone(self, wanted: str | None) -> bool:
        """Does `wanted` mean the user's phone (alias, its remembered name, or the configured phone name)?"""
        if not wanted:
            return False
        w = norm(wanted)
        names = [self.phone_name(), self.cfg.phone_name]
        return w in PHONE_ALIASES or any(n and norm(n) == w for n in names)

    @staticmethod
    def _find_phone(devices: list[dict], remembered: str | None) -> dict | None:
        return next((d for d in devices if remembered and norm(d["name"]) == norm(remembered)), None) or next(
            (d for d in devices if str(d.get("type", "")).casefold() == "smartphone"), None
        )

    async def _wake_phone(self, uri: str | None, label: str) -> dict | None:
        """Ask the phone app to open Spotify (on `uri`), then poll for the phone for a few seconds."""
        if self.poster is not None:
            text, card = action_card([open_app("spotify", uri, label)])
            await self.poster(text, card)
        elif not self.phone_name():
            return None
        waited = 0.0
        while waited < self.poll_seconds:
            await self.sleep(self.poll_interval)
            waited += self.poll_interval
            devices = await self.client.devices()
            self.remember(devices)
            if hit := self._find_phone(devices, self.phone_name()):
                return hit
        return None

    @property
    def logged_in(self) -> bool:
        return self.auth.logged_in

    # -- devices ---------------------------------------------------------------------------
    async def pick_device(self, name: str | None = None) -> dict | None:
        """Device by (partial) name, else the configured default, else the active one, else None."""
        devices = await self.client.devices()
        self.remember(devices)
        for wanted in (name, self.cfg.default_device):
            if wanted:
                w = norm(wanted)
                hit = next((d for d in devices if norm(d["name"]) == w), None) or next(
                    (d for d in devices if w in norm(d["name"])), None
                )
                if hit:
                    return hit
                if name:
                    raise ValueError(f"No Spotify device named '{name}'. " + self.devices_text(devices))
        return next((d for d in devices if d.get("is_active")), None)

    def devices_text(self, devices: list[dict]) -> str:
        online = {norm(d["name"]) for d in devices}
        asleep = [d for d in self.remembered() if norm(d["name"]) not in online]
        if not devices and not asleep:
            return "No Spotify devices online: open Spotify on a device."
        parts = [
            f"{d['name']} ({d.get('type', '?')}{', active' if d.get('is_active') else ''}"
            f"{', vol ' + str(d['volume_percent']) if d.get('volume_percent') is not None else ''})"
            for d in devices
        ] + [f"{d['name']} ({d.get('type', 'Smartphone')}, asleep — will be woken)" for d in asleep]
        return "Devices: " + "; ".join(parts)

    async def devices(self) -> str:
        devices = await self.client.devices()
        self.remember(devices)
        return self.devices_text(devices)

    # -- resolving what to play ------------------------------------------------------------
    async def find_playlist(self, query: str) -> dict | None:
        """The user's own playlist best matching `query` (config alias first), or None."""
        q = norm(query)
        alias = next((v for k, v in self.cfg.playlists.items() if norm(k) == q), None)
        if alias:
            link = parse_link(alias)
            if link and link[0] == "playlist":
                return {"name": query, "uri": link[1]}
            q = norm(alias)
        mine = await self.client.my_playlists(200)
        words = [w for w in q.split() if w not in ("my", "playlist", "mein", "meine", "the")] or q.split()
        key = " ".join(words)
        exact = next((p for p in mine if norm(p["name"]) == q or norm(p["name"]) == key), None)
        if exact:
            return exact
        sub = [p for p in mine if key and key in norm(p["name"])]
        if sub:
            return min(sub, key=lambda p: len(p["name"]))
        scored = [(sum(w in norm(p["name"]) for w in words), p) for p in mine]
        best = max(scored, key=lambda s: s[0], default=(0, None))
        return best[1] if best[0] and best[0] >= max(1, len(words) // 2 + len(words) % 2) else None

    async def resolve(self, query: str, kind: str = "auto") -> tuple[str, str, bool]:
        """(uri, label, is_track) for a name, link or alias."""
        link = parse_link(query)
        if link:
            return link[1], query, link[0] == "track"
        if kind in ("auto", "playlist"):
            pl = await self.find_playlist(query)
            if pl:
                return pl["uri"], f"playlist {pl['name']}", False
        types = kind if kind in KIND_PLURAL else "track,album,artist,playlist"
        res = await self.client.search(query, types, 3)
        q = norm(query)
        order = [k for k in ("artist", "album", "playlist", "track") if k in types]
        for k in order:  # exact name wins
            for it in (res.get(KIND_PLURAL[k]) or {}).get("items", []):
                if it and norm(it.get("name", "")) == q:
                    return it["uri"], self.label(k, it), k == "track"
        for k in ("track", "artist", "album", "playlist"):
            items = [i for i in (res.get(KIND_PLURAL[k]) or {}).get("items", []) if i]
            if items and k in types:
                return items[0]["uri"], self.label(k, items[0]), k == "track"
        raise ValueError(f"Nothing found on Spotify for '{query}'.")

    def label(self, kind: str, it: dict) -> str:
        by = artists_of(it)
        return f"{kind} {it.get('name', '?')}" + (f" by {by}" if by else "")

    # -- actions ---------------------------------------------------------------------------
    async def play(self, query: str | None = None, kind: str = "auto", device: str | None = None) -> str:
        if self.is_phone(device or self.cfg.default_device):
            devices = await self.client.devices()
            self.remember(devices)
            if not self._find_phone(devices, self.phone_name()):
                return await self._play_on_sleeping_phone(query, kind)
            device = (self._find_phone(devices, self.phone_name()) or {})["name"]
        dev = await self.pick_device(device)
        did = dev["id"] if dev else None
        if not query:
            await self.client.play(did)
            return "Resumed" + (f" on {dev['name']}." if dev else ".")
        uri, label, is_track = await self.resolve(query, kind)
        if is_track:
            await self.client.play(did, uris=[uri])
        else:
            await self.client.play(did, context_uri=uri)
        return f"Playing {label}" + (f" on {dev['name']}." if dev else ".")

    async def play_on_speaker(self, name: str | None = None, playlist: str | None = None) -> str:
        """Morning playlist on the configured Bluetooth speakers (all in order, or the one named), else the phone."""
        ab = self.cfg.after_briefing
        if self.speakers is None or not self.cfg.speakers:
            return "No speakers configured (spotify.speakers, docs/spotify.md)."
        if ab is None and not playlist:
            return "Set spotify.after_briefing or name a playlist."
        return await self.speakers.play_morning(
            self, playlist or ab.playlist, ab.volume if ab else 30, name, ab.device if ab else None
        )

    async def _play_on_sleeping_phone(self, query: str | None, kind: str) -> str:
        uri = label = None
        is_track = False
        if query:
            uri, label, is_track = await self.resolve(query, kind)
        if self.poster is None and not self.phone_name():
            return "Your phone is not showing up in Spotify: open Spotify on it once (see music_devices)."
        what = f" and playing {label}" if label else ""
        phone = await self._wake_phone(uri, (label or "").removeprefix("playlist "))
        if phone is None:
            if self.poster is None:
                return "Your phone is asleep: open Spotify on it, then ask again."
            return f"Opening Spotify on your phone{what} (Spotify itself starts it; the phone did not show up for remote control)."
        if uri:
            if is_track:
                await self.client.play(phone["id"], uris=[uri])
            else:
                await self.client.play(phone["id"], context_uri=uri)
        else:
            await self.client.play(phone["id"])
        return f"Opening Spotify on your phone{what}: it is up on {phone['name']}."

    async def control(self, action: str, value: str | None = None) -> str:
        a = action.casefold().strip()
        if a in ("play", "resume"):
            await self.client.play()
            return "Resumed."
        if a == "pause":
            await self.client.pause()
            return "Paused."
        if a in ("next", "skip"):
            await self.client.next()
            return "Skipped."
        if a in ("previous", "prev", "back"):
            await self.client.previous()
            return "Previous track."
        if a == "volume":
            v = (value or "").strip()
            if not re.fullmatch(r"[+-]?\d+", v):
                raise ValueError("volume needs a number 0-100 (or +10 / -10)")
            if v[0] in "+-":
                st = await self.client.player() or {}
                cur = (st.get("device") or {}).get("volume_percent", 50)
                n = cur + int(v)
            else:
                n = int(v)
            n = max(0, min(100, n))
            await self.client.volume(n)
            return f"Volume {n}%."
        if a == "shuffle":
            on = (value or "on").casefold() not in ("off", "false", "0", "no")
            await self.client.shuffle(on)
            return f"Shuffle {'on' if on else 'off'}."
        if a == "repeat":
            m = (value or "context").casefold()
            m = {"on": "context", "all": "context", "one": "track"}.get(m, m)
            if m not in ("off", "context", "track"):
                raise ValueError("repeat needs off, context or track")
            await self.client.repeat(m)
            return f"Repeat {m}."
        if a == "queue":
            if not value:
                raise ValueError("queue needs a song name")
            uri, label, is_track = await self.resolve(value, "track")
            await self.client.queue_add(uri)
            return f"Queued {label}."
        if a == "transfer" and self.is_phone(value):
            devices = await self.client.devices()
            self.remember(devices)
            phone = self._find_phone(devices, self.phone_name()) or await self._wake_phone(None, "")
            if phone is None:
                return "Opening Spotify on your phone; it did not show up for transfer yet, try again in a moment."
            await self.client.transfer(phone["id"])
            return f"Moved playback to {phone['name']}."
        if a == "transfer":
            dev = await self.pick_device(value)
            if dev is None:
                raise ValueError("transfer needs a device name")
            await self.client.transfer(dev["id"])
            return f"Moved playback to {dev['name']}."
        raise ValueError(
            "action must be play, pause, next, previous, volume, shuffle, repeat, queue or transfer"
        )

    async def now(self) -> dict[str, Any]:
        """Structured now-playing for the app: {playing: False} when nothing is active."""
        st = await self.client.player()
        item = (st or {}).get("item")
        if not st or not item:
            return {"playing": False}
        imgs = (item.get("album") or {}).get("images") or []
        dev = st.get("device") or {}
        return {
            "playing": bool(st.get("is_playing")),
            "title": item.get("name"),
            "artist": artists_of(item),
            "album": (item.get("album") or {}).get("name"),
            "uri": item.get("uri"),
            "image": imgs[-2]["url"] if len(imgs) > 1 else (imgs[0]["url"] if imgs else None),
            "progress_ms": st.get("progress_ms"),
            "duration_ms": item.get("duration_ms"),
            "device": dev.get("name"),
            "volume": dev.get("volume_percent"),
            "shuffle": st.get("shuffle_state"),
            "repeat": st.get("repeat_state"),
        }

    async def now_text(self) -> str:
        n = await self.now()
        if "title" not in n:
            return "Nothing is playing."
        extra = [f"on {n['device']}" if n["device"] else "", "shuffle" if n["shuffle"] else ""]
        return (
            ("Playing: " if n["playing"] else "Paused: ")
            + f"{n['title']} - {n['artist']}"
            + (f" ({n['album']})" if n["album"] else "")
            + "".join(f", {e}" for e in extra if e)
        )

    async def _current_track_uri(self) -> tuple[str, str]:
        cur = await self.client.currently_playing()
        item = (cur or {}).get("item")
        if not item or item.get("type") != "track":
            raise ValueError("Nothing is playing right now.")
        return item["uri"], track_line(item)

    async def save(self, target: str = "current", playlist: str | None = None) -> str:
        if not target or target.casefold() == "current":
            uri, label = await self._current_track_uri()
        else:
            uri, label, is_track = await self.resolve(target, "track")
            if not is_track:
                raise ValueError("music_save needs a song")
            label = label.removeprefix("track ")
        if playlist:
            pl = await self.find_playlist(playlist)
            if pl is None:
                raise ValueError(f"No playlist of yours matches '{playlist}'.")
            await self.client.add_to_playlist(pl["uri"].rsplit(":", 1)[-1], [uri])
            return f"Added {label} to {pl['name']}."
        await self.client.save(uri)
        return f"Saved {label} to your library."

    async def create_playlist(
        self, name: str, source: str | None = None, query: str | None = None, description: str = ""
    ) -> str:
        src = (source or "").casefold()
        if src in ("favourites", "favorites", "liked"):
            tracks = await self.client.saved_tracks(50)
        elif src == "top":
            tracks = await self.client.top("tracks", "medium_term", 30)
        elif src == "query":
            if not query:
                raise ValueError("from=query needs a query")
            tracks = ((await self.client.search(query, "track", 20)).get("tracks") or {}).get("items", [])
        elif not src:
            tracks = []
        else:
            raise ValueError("from must be favourites, top or query")
        pl = await self.client.create_playlist(name, description)
        uris = [t["uri"] for t in tracks if t]
        if uris:
            await self.client.add_to_playlist(pl["id"], uris)
        return f"Created private playlist '{name}' with {len(uris)} track(s)."

    async def stats(self, period: str = "6months") -> str:
        p = period.casefold().replace(" ", "")
        if p in ("recent", "recently"):
            tracks = await self.client.recently_played(10)
            return (
                "Recently played: " + "; ".join(track_line(t) for t in tracks)
                if tracks
                else "No recent plays."
            )
        rng = PERIODS.get(p)
        if rng is None:
            raise ValueError("period must be recent, 4weeks, 6months or alltime")
        artists = await self.client.top("artists", rng, 5)
        tracks = await self.client.top("tracks", rng, 5)
        return (
            f"Top artists ({p}): "
            + ", ".join(a["name"] for a in artists)
            + "\nTop tracks: "
            + "; ".join(track_line(t) for t in tracks)
        )

    async def status_text(self) -> str:
        if not self.logged_in:
            return "Spotify: not logged in. /music login"
        try:
            return await self.now_text()
        except (SpotifyError, AuthError) as e:
            return e.friendly() if isinstance(e, SpotifyError) else str(e)
