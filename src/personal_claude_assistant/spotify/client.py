"""Thin Spotify Web API client (httpx, timeouts, 429 Retry-After). Only endpoints still open to new apps."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx

from .auth import SpotifyAuth

log = logging.getLogger(__name__)

API = "https://api.spotify.com/v1"
MAX_RETRY_WAIT = 10.0
RETRIES = 2


class SpotifyError(Exception):
    def __init__(self, status: int, reason: str = "", message: str = "") -> None:
        self.status, self.reason, self.message = status, reason, message
        super().__init__(f"Spotify {status} {reason}: {message}".strip())

    def friendly(self) -> str:
        if self.reason == "PREMIUM_REQUIRED":
            return "Spotify Premium is required to control playback."
        if self.reason == "NO_ACTIVE_DEVICE" or self.status == 404 and "device" in self.message.lower():
            return "No active Spotify device: open Spotify on a device (see music_devices) and try again."
        if self.status == 429:
            return "Spotify is rate limiting requests: try again in a moment."
        return f"Spotify error {self.status}: {self.message or self.reason or 'request failed'}"


def uri_id(uri: str) -> str:
    return uri.rsplit(":", 1)[-1]


class SpotifyClient:
    def __init__(
        self,
        auth: SpotifyAuth,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep=asyncio.sleep,
    ) -> None:
        self.auth = auth
        self.transport = transport
        self.sleep = sleep

    async def request(self, method: str, path: str, *, params=None, json=None, ok404: bool = False) -> Any:
        for attempt in range(RETRIES + 1):
            token = await self.auth.access_token()
            async with httpx.AsyncClient(timeout=15, transport=self.transport) as c:
                r = await c.request(
                    method, API + path, params=params, json=json, headers={"Authorization": f"Bearer {token}"}
                )
            if r.status_code == 429 and attempt < RETRIES:
                wait = min(float(r.headers.get("Retry-After", "1") or 1), MAX_RETRY_WAIT)
                await self.sleep(wait)
                continue
            if r.status_code == 204 or (r.status_code == 200 and not r.content):
                return None
            if r.status_code < 300:
                try:
                    return r.json()
                except ValueError:
                    return None
            if ok404 and r.status_code == 404:
                return None
            try:
                err = r.json().get("error", {})
            except ValueError:
                err = {}
            if not isinstance(err, dict):
                err = {"message": str(err)}
            raise SpotifyError(r.status_code, str(err.get("reason", "")), str(err.get("message", "")))
        raise SpotifyError(429, "", "rate limited")  # pragma: no cover

    # -- player ----------------------------------------------------------------------------
    async def devices(self) -> list[dict]:
        return (await self.request("GET", "/me/player/devices") or {}).get("devices", [])

    async def player(self) -> dict | None:
        """Playback state (device, is_playing, shuffle/repeat, item) or None when nothing is active."""
        return await self.request("GET", "/me/player")

    async def currently_playing(self) -> dict | None:
        return await self.request("GET", "/me/player/currently-playing")

    def _dev(self, device_id: str | None) -> dict | None:
        return {"device_id": device_id} if device_id else None

    async def play(
        self,
        device_id: str | None = None,
        context_uri: str | None = None,
        uris: list[str] | None = None,
    ) -> None:
        body: dict[str, Any] = {}
        if context_uri:
            body["context_uri"] = context_uri
        elif uris:
            body["uris"] = uris
        await self.request("PUT", "/me/player/play", params=self._dev(device_id), json=body or None)

    async def pause(self, device_id: str | None = None) -> None:
        await self.request("PUT", "/me/player/pause", params=self._dev(device_id))

    async def next(self, device_id: str | None = None) -> None:
        await self.request("POST", "/me/player/next", params=self._dev(device_id))

    async def previous(self, device_id: str | None = None) -> None:
        await self.request("POST", "/me/player/previous", params=self._dev(device_id))

    async def volume(self, percent: int, device_id: str | None = None) -> None:
        p = {"volume_percent": max(0, min(100, int(percent))), **(self._dev(device_id) or {})}
        await self.request("PUT", "/me/player/volume", params=p)

    async def shuffle(self, on: bool, device_id: str | None = None) -> None:
        p = {"state": "true" if on else "false", **(self._dev(device_id) or {})}
        await self.request("PUT", "/me/player/shuffle", params=p)

    async def repeat(self, mode: str, device_id: str | None = None) -> None:
        p = {"state": mode, **(self._dev(device_id) or {})}  # off | context | track
        await self.request("PUT", "/me/player/repeat", params=p)

    async def transfer(self, device_id: str, play: bool = True) -> None:
        await self.request("PUT", "/me/player", json={"device_ids": [device_id], "play": play})

    async def queue_add(self, uri: str, device_id: str | None = None) -> None:
        await self.request("POST", "/me/player/queue", params={"uri": uri, **(self._dev(device_id) or {})})

    # -- catalogue / library -----------------------------------------------------------------
    async def search(self, q: str, types: str = "track", limit: int = 5) -> dict:
        return await self.request("GET", "/search", params={"q": q, "type": types, "limit": limit}) or {}

    async def my_playlists(self, limit: int = 50) -> list[dict]:
        out: list[dict] = []
        path, params = "/me/playlists", {"limit": min(limit, 50)}
        while path and len(out) < limit:
            data = await self.request("GET", path, params=params) or {}
            out += [p for p in data.get("items", []) if p]
            nxt = data.get("next")
            path, params = (nxt.removeprefix(API) if nxt else None), None
        return out[:limit]

    async def saved_tracks(self, limit: int = 50) -> list[dict]:
        data = await self.request("GET", "/me/tracks", params={"limit": min(limit, 50)}) or {}
        return [i["track"] for i in data.get("items", []) if i.get("track")]

    async def save(self, track_uri: str, on: bool = True) -> None:
        method = "PUT" if on else "DELETE"
        try:
            await self.request(method, "/me/library", params={"uris": track_uri})
        except SpotifyError as e:
            if e.status != 404:
                raise
            await self.request(method, "/me/tracks", params={"ids": uri_id(track_uri)})

    async def add_to_playlist(self, playlist_id: str, uris: list[str]) -> None:
        for i in range(0, len(uris), 100):
            chunk = {"uris": uris[i : i + 100]}
            try:
                await self.request("POST", f"/playlists/{playlist_id}/items", json=chunk)
            except SpotifyError as e:
                if e.status != 404:
                    raise
                await self.request("POST", f"/playlists/{playlist_id}/tracks", json=chunk)

    async def create_playlist(self, name: str, description: str = "", public: bool = False) -> dict:
        return await self.request(
            "POST", "/me/playlists", json={"name": name, "description": description, "public": public}
        )

    async def top(self, kind: str, time_range: str = "medium_term", limit: int = 10) -> list[dict]:
        data = await self.request("GET", f"/me/top/{kind}", params={"time_range": time_range, "limit": limit})
        return (data or {}).get("items", [])

    async def recently_played(self, limit: int = 20) -> list[dict]:
        data = await self.request("GET", "/me/player/recently-played", params={"limit": limit})
        return [i["track"] for i in (data or {}).get("items", []) if i.get("track")]
