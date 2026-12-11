# ruff: noqa: E501
"""The spotify feature: music tools, /music, /api/v1/music/*, OAuth callback, briefing autoplay, doctor check."""

import asyncio
import html
import logging
from datetime import date
from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse

from ..config import SpotifyConfig
from ..core.feature import ApiDeps, Collector, DoctorCheck, Feature, FeatureContext, McpServer
from ..core.interfaces import CommandHandler
from ..core.notice import tagged
from .auth import AuthError, SpotifyAuth
from .client import SpotifyClient, SpotifyError
from .service import SpotifyService

log = logging.getLogger("assistant")

CALLBACK_PATH = "/spotify/callback"
USAGE = "/music [status] · play <query> · pause · next · devices · speaker [name] · login · logout"


class SpotifyFeature(Feature):
    name = "spotify"
    config_model = SpotifyConfig
    config_section = "spotify"
    app_capability = "spotify"
    after = ("learning",)

    transport: httpx.AsyncBaseTransport | None = None  # tests
    autoplay_delay: float = 20.0

    def __init__(self) -> None:
        self.svc: SpotifyService | None = None
        self.cfg: SpotifyConfig | None = None
        self.learning: Any = None
        self._autoplay_day: date | None = None
        self._tasks: set[asyncio.Task] = set()
        self.channels: dict[str, Any] = {}
        self.alert: Any = None

    def build(self, ctx: FeatureContext, cfg: SpotifyConfig) -> SpotifyService:
        auth = SpotifyAuth(
            cfg.client_id, cfg.redirect_uri, ctx.data_dir / "spotify_token.json", self.transport
        )
        self.svc = SpotifyService(
            cfg, auth, SpotifyClient(auth, self.transport), store=ctx.data_dir / "spotify_devices.json"
        )
        if cfg.speakers and cfg.mac_player:
            from .speakers import Speakers

            self.svc.speakers = Speakers(cfg)
        self.channels = ctx.channels
        self.alert = tagged(ctx.alert, "nudge", open="chat")
        self.cfg = cfg
        self.learning = ctx.get("learning")
        if not cfg.client_id:
            log.warning("spotify enabled but spotify.client_id is not set (docs/spotify.md)")
        elif not auth.logged_in:
            log.info("spotify: not logged in yet (/music login)")
        return self.svc

    def prompt(self) -> str:
        from .tools import MUSIC_PROMPT

        return MUSIC_PROMPT

    def mcp_servers(self) -> dict[str, McpServer]:
        from .tools import create_music_server

        return {"music": create_music_server(self.svc)} if self.svc else {}

    # -- /music ------------------------------------------------------------------------------
    def turn_servers(self, chat: Any) -> dict[str, McpServer]:
        """App chats get a music server whose phone actions (open Spotify) go to that chat."""
        channel = self.channels.get(chat.channel)
        if self.svc is None or chat.channel != "app" or channel is None:
            return {}
        from ..core.interfaces import OutgoingMessage
        from .tools import create_music_server

        async def post(text: str, card: Any) -> bool:
            try:
                await channel.send(OutgoingMessage(chat.chat_id, text, card=card))
            except Exception:
                log.exception("could not post the open_app action")
                return False
            return True

        return {"music": create_music_server(self.svc.with_poster(post))}

    def commands(self) -> dict[str, CommandHandler]:
        async def music(msg: Any, arg: str) -> str:
            svc = self.svc
            if svc is None:
                return "Spotify is off."
            sub, _, rest = arg.strip().partition(" ")
            sub = sub.lower()
            try:
                if sub == "login":
                    return (
                        "Open this link in a browser on this computer and approve:\n" + svc.auth.login_url()
                    )
                if sub == "logout":
                    svc.auth.logout()
                    return "Logged out of Spotify."
                if not svc.logged_in:
                    return "Spotify: not logged in. Run /music login (setup: docs/spotify.md)."
                if sub in ("", "status", "now"):
                    return await svc.now_text()
                if sub == "play":
                    return await svc.play(rest.strip() or None)
                if sub in ("pause", "next", "previous"):
                    return await svc.control(sub)
                if sub == "devices":
                    return await svc.devices()
                if sub == "speaker":
                    return await svc.play_on_speaker(rest.strip() or None)
            except SpotifyError as e:
                return e.friendly()
            except (AuthError, ValueError) as e:
                return str(e)
            except httpx.HTTPError:
                return "Could not reach Spotify."
            return USAGE

        return {"music": music}

    # -- OAuth callback on the dashboard server --------------------------------------------------
    def dashboard_routes(self, app: Any) -> None:
        svc = self.svc

        def page(text: str, status: int = 200) -> HTMLResponse:
            body = f"<!doctype html><meta charset=utf-8><title>Spotify</title><p style='font-family:system-ui'>{html.escape(text)}</p>"
            return HTMLResponse(body, status_code=status)

        @app.get(CALLBACK_PATH)
        async def spotify_callback(code: str = "", state: str = "", error: str = "") -> HTMLResponse:
            if svc is None:
                return page("Spotify is off.", 404)
            if error or not code:
                return page(f"Spotify login was not completed ({error or 'no code'}).", 400)
            try:
                await svc.auth.complete(code, state)
            except AuthError as e:
                return page(str(e), 400)
            except httpx.HTTPError:
                return page("Could not reach Spotify.", 502)
            return page("Spotify is connected. You can close this tab.")

    # -- phone API -----------------------------------------------------------------------------
    def api_routes(self, router: APIRouter, deps: ApiDeps) -> None:
        from ..app_api.api import SMALL_BODY, read_json

        Authed = Annotated[Any, Depends(deps.auth)]
        svc = self.svc

        async def call(fn):
            try:
                return await fn()
            except SpotifyError as e:
                raise HTTPException(502 if e.status >= 500 else 400, e.friendly()) from None
            except (AuthError, ValueError) as e:
                raise HTTPException(400, str(e)) from None
            except httpx.HTTPError:
                raise HTTPException(502, "Could not reach Spotify.") from None

        @router.get("/music/now")
        async def music_now(device: Authed) -> dict[str, Any]:
            """{logged_in, playing, title, artist, album, image, device, volume, ...}; only logged_in=false when not connected."""
            if not svc.logged_in:
                return {"logged_in": False, "playing": False}
            return {"logged_in": True, **await call(svc.now)}

        @router.post("/music/control")
        async def music_control(request: Request, device: Authed) -> dict[str, Any]:
            """Body {action, value?}; actions as the music_control tool. Returns {ok, message}."""
            data = await read_json(request, SMALL_BODY)
            action = data.get("action")
            if not isinstance(action, str) or not action:
                raise HTTPException(400, "action required")
            if not svc.logged_in:
                raise HTTPException(409, "Spotify is not logged in")
            value = data.get("value")
            msg = await call(lambda: svc.control(action, None if value is None else str(value)))
            return {"ok": True, "message": msg}

    # -- doctor ------------------------------------------------------------------------------
    def doctor_checks(self) -> dict[str, DoctorCheck]:
        async def check() -> Any:
            from ..doctor.checks import Check

            svc = self.svc
            if svc is None or not svc.cfg.client_id:
                return Check("Spotify", False, "client_id not set", "Set spotify.client_id (docs/spotify.md)")
            if not svc.logged_in:
                return Check("Spotify", False, "not logged in", "Run /music login")
            try:
                me = await svc.client.request("GET", "/me")
            except AuthError as e:
                return Check("Spotify", False, str(e), "Run /music login")
            except SpotifyError as e:
                return Check("Spotify", False, e.friendly())
            except httpx.HTTPError:
                return Check("Spotify", False, "unreachable")
            if (me or {}).get("product") != "premium":
                return Check(
                    "Spotify",
                    False,
                    "logged in, but not Premium (playback control returns 403)",
                    "Needs Spotify Premium",
                )
            return Check("Spotify", True, "logged in, Premium")

        return {"Spotify": check}

    # -- briefing autoplay ---------------------------------------------------------------------
    def collectors(self) -> dict[str, Collector]:
        from ..routines.collectors import KINDS

        if "spotify_autoplay" not in KINDS["briefing"]:
            KINDS["briefing"].append("spotify_autoplay")

        async def spotify_autoplay(ctx: Any, kind: str) -> Any:
            """Side effect only (returns None): shortly after the briefing is posted, start the playlist quietly."""
            svc, cfg = self.svc, self.cfg
            if kind != "briefing" or svc is None or cfg is None or cfg.after_briefing is None:
                return None
            if not svc.logged_in or self._autoplay_day == ctx.now.date():
                return None
            self._autoplay_day = ctx.now.date()
            playlist = cfg.after_briefing.playlist
            try:
                if cfg.french_days_playlist and self.learning is not None and self.learning.french_day():
                    playlist = cfg.french_days_playlist
            except Exception:  # a hook must never break the briefing
                log.exception("spotify: french-day check failed")
            task = asyncio.create_task(self._autoplay(playlist), name="spotify-autoplay")
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
            return None

        return {"spotify_autoplay": spotify_autoplay}

    async def _autoplay(self, playlist: str) -> None:
        svc, ab = self.svc, self.cfg.after_briefing  # type: ignore[union-attr]
        try:
            await asyncio.sleep(self.autoplay_delay)  # the briefing is posted by now
            if svc.speakers is not None and self.cfg.speakers:  # type: ignore[union-attr]
                text = await svc.speakers.play_morning(svc, playlist, ab.volume, None, ab.device)  # type: ignore[union-attr]
                log.info("spotify: %s", text)
                await self._notify_quiet(text)
                return
            dev = await svc.pick_device(ab.device)  # type: ignore[union-attr]
            if dev is not None:
                try:
                    await svc.client.volume(ab.volume, dev["id"])  # type: ignore[union-attr]
                except SpotifyError:
                    pass  # some devices have fixed volume
            await svc.play(playlist, "playlist", ab.device)  # type: ignore[union-attr]
        except Exception:
            log.warning("spotify: briefing autoplay failed", exc_info=True)

    async def _notify_quiet(self, text: str) -> None:
        """The one quiet line after the morning playlist (best effort)."""
        if self.alert is None:
            return
        try:
            await self.alert(text)
        except Exception:
            log.info("spotify: could not post the speaker line", exc_info=True)

    async def close(self) -> None:
        for t in list(self._tasks):
            t.cancel()
