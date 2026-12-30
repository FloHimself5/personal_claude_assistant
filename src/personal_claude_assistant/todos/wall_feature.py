"""The to-dos on the household's display (`wall.py`): a person's instance publishes its own selection and has
the switch for it (``GET/PUT /household/wall``, ``/wall on|off``); the household's instance shows and says
everybody's."""

import asyncio
import json
import logging
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request

from ..core.feature import ApiDeps, BackgroundTask, ChatRef, Feature, FeatureContext, McpServer
from ..core.interfaces import CommandHandler, IncomingMessage
from ..core.kiosk import is_kiosk_session
from ..core.notice import stored_language
from .wall import PREFS, Publisher, WallReader

log = logging.getLogger("assistant")

EVENT = "todos.changed"
PUBLISH_S = 3.0
WATCH_S = 2.0

TEXTS = {
    "none": (
        "There is no shared display here that shows your to-dos.",
        "Hier gibt es kein gemeinsames Display, das deine Aufgaben zeigt.",
    ),
    "on": (
        "The display at home shows your to-dos that are due, with your initial, to anybody in the room. Not "
        'the project "private", bills or what came from mails. Switch it off: /wall off',
        "Das Display zu Hause zeigt deine fälligen Aufgaben mit deinem Buchstaben, für jeden im Raum. Nicht "
        'das Projekt "privat", keine Rechnungen und nichts aus Mails. Ausschalten: /wall off',
    ),
    "off": (
        "The display at home does not show your to-dos. Switch it on: /wall on",
        "Das Display zu Hause zeigt deine Aufgaben nicht. Einschalten: /wall on",
    ),
}
ON, OFF = ("on", "an", "ein"), ("off", "aus")


class WallTodosFeature(Feature):
    name = "wall_todos"
    after = ("todos",)
    share_point = "wall"

    def __init__(self) -> None:
        self.publisher: Publisher | None = None
        self.reader: WallReader | None = None
        self.channels: dict[str, Any] = {}
        self.language = "en"

    def enabled(self, cfg: Any) -> bool:
        return True

    def build(self, ctx: FeatureContext, cfg: Any) -> Any | None:
        settings = ctx.settings
        if not settings.instance.managed:
            return None  # one Jarvis on its own: its kiosk shows its to-dos directly
        from ..instances.home import jarvis_root

        me, root = settings.base_dir.name, jarvis_root()
        self.channels, self.language = ctx.channels, settings.notifications.language
        if settings.instance.household:
            self.reader = WallReader(me, root)
            return self.reader
        if (store := ctx.get("todos")) is None:
            return None
        self.publisher = Publisher(me, root, lambda: store.list("open"), ctx.data_dir / PREFS)
        return self.publisher

    # ---- background --------------------------------------------------------------------------------
    def background(self) -> list[BackgroundTask]:
        return [self._watch] if self.reader else [self._publish] if self.publisher else []

    async def _publish(self, stop: asyncio.Event) -> None:
        assert self.publisher is not None
        failing = False
        while not stop.is_set():
            try:
                self.publisher.tick()
                failing = False
            except Exception:
                if not failing:  # once, not every few seconds; the display marks the lines as old meanwhile
                    log.exception("wall: could not publish the to-dos")
                failing = True
            await _pause(stop, PUBLISH_S)

    async def _watch(self, stop: asyncio.Event) -> None:
        """Tell the open pages when somebody's lines changed."""
        assert self.reader is not None
        seen: dict[str, Any] | None = None
        while not stop.is_set():
            try:
                view = self.reader.view()
                app = self.channels.get("app")
                if seen is not None and view != seen and app is not None:
                    app.broadcast_kiosk(EVENT, {})
                seen = view
            except Exception:
                log.exception("wall: could not read the to-dos")
            await _pause(stop, WATCH_S)

    # ---- the household's side ----------------------------------------------------------------------
    def turn_servers(self, chat: ChatRef) -> dict[str, McpServer]:
        if self.reader is None or not is_kiosk_session(chat.key):
            return {}
        from .kiosk_tool import create_wall_todo_server

        return {"kiosk_todos": create_wall_todo_server(self.reader.text)}

    # ---- the person's side -------------------------------------------------------------------------
    def commands(self) -> dict[str, CommandHandler]:
        pub = self.publisher
        if pub is None:
            return {}

        async def wall(msg: IncomingMessage, arg: str) -> str:
            de = (stored_language() or self.language) == "de"
            word = arg.strip().lower()
            if not pub.available:
                if word in OFF:  # said before it exists: it stays off when it comes
                    pub.set_show(False)
                return TEXTS["none"][de]
            if word in (*ON, *OFF):
                pub.set_show(word in ON)
            return TEXTS["on" if pub.show else "off"][de]

        return {"wall": wall}

    def api_routes(self, router: APIRouter, deps: ApiDeps) -> None:
        pub = self.publisher
        if pub is None:
            return
        Authed = Annotated[Any, Depends(deps.auth)]

        def state() -> dict[str, Any]:
            return {"available": pub.available, "show": pub.show}

        @router.get("/household/wall")
        async def get_wall(device: Authed) -> dict[str, Any]:
            """`{available, show}`: whether a display at home could show my to-dos, and whether it may."""
            return state()

        @router.put("/household/wall")
        async def put_wall(request: Request, device: Authed) -> dict[str, Any]:
            """`{"show": bool}`; false deletes the published lines before the answer is sent."""
            body = await request.body()
            try:
                show = json.loads(body[:1000]).get("show")
            except (ValueError, AttributeError):
                show = None
            if not isinstance(show, bool):
                raise HTTPException(400, "show must be true or false")
            pub.set_show(show)
            return state()


async def _pause(stop: asyncio.Event, seconds: float) -> None:
    try:
        await asyncio.wait_for(stop.wait(), seconds)
    except TimeoutError:
        pass
