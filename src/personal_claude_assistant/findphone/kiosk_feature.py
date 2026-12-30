"""Find a phone from the household's display (`kiosk_ring.py`).

The household's instance: phrases without a model call, the tool `ring_phone` for other wordings, and
``GET/POST /kiosk/phones`` for the page. A person's instance: answers requests for its own phone and has the
person's switch (``GET/PUT /household/ring``, ``/kioskring on|off``)."""

import asyncio
import json
import logging
import sqlite3
import time
from pathlib import Path
from typing import Annotated, Any

from claude_agent_sdk import create_sdk_mcp_server, tool
from fastapi import APIRouter, Depends, HTTPException, Request

from ..core import kiosk
from ..core.feature import ApiDeps, BackgroundTask, ChatRef, Feature, FeatureContext, Intercept, McpServer
from ..core.interfaces import CommandHandler, IncomingMessage, OutgoingMessage
from ..core.notice import make_notice, stored_language
from ..util.db import read_only_uri
from .kiosk_phrases import wish
from .kiosk_ring import PREFS, Answerer, Desk
from .kiosk_texts import line, text

log = logging.getLogger("assistant")

CHANGED, SHOW = "ring.changed", "ring.show"
"""Live events for the page: look again / open "find a phone" (data ``{who}``, or empty: choose)."""
POLL_S = 0.4
WATCH_S = 0.4
ANSWER_S = 60
"""So long a name alone answers "Whose phone?"."""
ON, OFF = ("on", "an", "ein"), ("off", "aus")


class KioskRingFeature(Feature):
    name = "kiosk_ring"
    after = ("findphone",)
    share_point = "ring"

    def __init__(self) -> None:
        self.desk: Desk | None = None
        self.answerer: Answerer | None = None
        self.channels: dict[str, Any] = {}
        self.language = "en"
        self.db = Path()
        self._asked: dict[str, float] = {}

    def enabled(self, cfg: Any) -> bool:
        return True

    def build(self, ctx: FeatureContext, cfg: Any) -> Any | None:
        settings = ctx.settings
        if not settings.instance.managed:
            return None
        from ..instances.home import jarvis_root

        me, root = settings.base_dir.name, jarvis_root()
        self.channels, self.language = ctx.channels, settings.notifications.language
        if settings.instance.household:
            self.desk = Desk(me, root)
            return self.desk
        self.db = ctx.data_dir / "app.db"
        self.answerer = Answerer(
            me, root, ctx.get("findphone"), ctx.data_dir / PREFS, seen=self._seen, tell=self._tell
        )
        return self.answerer

    async def close(self) -> None:
        if self.answerer is not None:
            await self.answerer.close()

    # ---- background --------------------------------------------------------------------------------
    def background(self) -> list[BackgroundTask]:
        return [self._watch] if self.desk else [self._answer] if self.answerer else []

    async def _answer(self, stop: asyncio.Event) -> None:
        assert self.answerer is not None
        failing = False
        while not stop.is_set():
            try:
                await self.answerer.tick()
                failing = False
            except Exception:
                if not failing:  # once, not several times a second
                    log.exception("kiosk ring: could not look for requests")
                failing = True
            await _pause(stop, POLL_S)

    async def _watch(self, stop: asyncio.Event) -> None:
        """Tell the open pages when a call goes on (they count the seconds themselves)."""
        assert self.desk is not None
        last: Any = None
        failing = False
        while not stop.is_set():
            try:
                self.desk.tidy()
                now = [(p["id"], p["name"], p["state"], p["seen"]) for p in self.desk.view()]
                app = self.channels.get("app")
                if last is not None and now != last and app is not None:
                    app.broadcast_kiosk(CHANGED, {})
                last, failing = now, False
            except Exception:
                if not failing:
                    log.exception("kiosk ring: could not read the answers")
                failing = True
            await _pause(stop, WATCH_S)

    # ---- the household's side ----------------------------------------------------------------------
    def intercepts(self) -> list[Intercept]:
        return [self.handle] if self.desk else []

    async def handle(self, msg: IncomingMessage) -> str | None:
        """ "Find Alex's phone" at the display; None = about something else."""
        desk = self.desk
        if desk is None or not kiosk.is_kiosk_session(msg.session_key) or msg.written is not None:
            return None  # written: sent hours ago, nobody stands there any more
        asked = time.monotonic() - self._asked.get(msg.chat_id, -ANSWER_S) < ANSWER_S
        got = wish(msg.text, desk.people(), active=bool(desk.active()), asked=asked)
        if got is None:
            return None
        self._asked.pop(msg.chat_id, None)
        lang = got.lang or self._lang(msg.session_key)
        try:
            if got.what == "stop":
                return await self._stop_all(lang)
            if got.what == "ring":
                return await self._ring(str(got.who), msg.chat_id, lang)
            return self._choose(msg.chat_id, lang)
        except Exception:
            log.exception("kiosk ring: %s failed", got.what)
            return text("failed", lang)

    # Anybody in the room may say it. It reaches only members of the share point, their own Jarvis decides,
    # and all that comes back is how the call stands.
    handle.kiosk_safe = True  # type: ignore[attr-defined]

    def _lang(self, session_key: str) -> str:
        return kiosk._langs.get(session_key) or stored_language() or self.language

    def _show(self, chat_id: str, who: str = "") -> None:
        if (app := self.channels.get("app")) is not None:
            app.send_kiosk(chat_id, SHOW, {"who": who} if who else {})

    def _choose(self, chat_id: str, lang: str) -> str:
        assert self.desk is not None
        names = [n for _, n in self.desk.people()]
        if not names:
            return text("nobody", lang)
        if len(self._asked) > 100:
            self._asked.clear()
        self._asked[chat_id] = time.monotonic()
        self._show(chat_id)
        said = text("or", lang).join(filter(None, [", ".join(names[:-1]), names[-1]]))
        return text("whose", lang, names=said)

    async def _ring(self, who: str, chat_id: str, lang: str) -> str:
        assert self.desk is not None
        self.desk.ring(who)
        self._show(chat_id, who)
        return self._line(who, await self.desk.settled(who), lang)

    async def _stop_all(self, lang: str) -> str:
        """One "stop" for whatever rings."""
        assert self.desk is not None
        active = self.desk.active()
        for who in active:
            self.desk.stop(who)
        for _ in range(60):  # the phone needs a moment to confirm
            if not set(active) & set(self.desk.active()):
                break
            await asyncio.sleep(0.1)
        return " ".join(self._line(w, self.desk.state(w), lang) for w in active) or text("none", lang)

    def _line(self, who: str, state: dict[str, Any], lang: str) -> str:
        assert self.desk is not None
        return line(state, dict(self.desk.people()).get(who, who), lang, time.time())

    def turn_servers(self, chat: ChatRef) -> dict[str, McpServer]:
        desk = self.desk
        if desk is None or not kiosk.is_kiosk_session(chat.key) or not desk.people():
            return {}
        names = {n: i for i, n in desk.people()}

        @tool(
            "ring_phone",
            "Make the phone of somebody in the household ring loudly so that it is found, or stop it "
            f'(stop=true). person: one of {", ".join(names)}. You do not know who is speaking: for "my '
            'phone" leave person out, the display then shows the names to choose from. Say what the tool '
            "answers and nothing more; you know nothing else about anybody's phone.",
            {
                "type": "object",
                "properties": {
                    "person": {"type": "string", "enum": list(names)},
                    "stop": {"type": "boolean"},
                },
            },
        )
        async def ring_phone(args: dict[str, Any]) -> dict[str, Any]:
            lang = self._lang(chat.key)
            if args.get("stop"):
                said = await self._stop_all(lang)
            elif who := names.get(str(args.get("person") or "")):
                said = await self._ring(who, chat.chat_id, lang)
            else:
                said = self._choose(chat.chat_id, lang)
            return {"content": [{"type": "text", "text": said}]}

        server = create_sdk_mcp_server(name="kiosk_ring", tools=[ring_phone])
        return {"kiosk_ring": (server, ["mcp__kiosk_ring__ring_phone"])}

    # ---- the person's side -------------------------------------------------------------------------
    def _seen(self) -> float | None:
        """When one of this person's phones last talked to this Jarvis."""
        try:
            con = sqlite3.connect(read_only_uri(self.db), uri=True, timeout=2)
            try:
                return con.execute(
                    "SELECT MAX(last_seen) FROM app_devices WHERE role != 'kiosk' AND revoked IS NULL"
                ).fetchone()[0]
            finally:
                con.close()
        except sqlite3.Error:
            return None

    async def _tell(self) -> None:
        """On the phone that rings: who asked. Straight to the app; quiet hours must not hold it."""
        if (app := self.channels.get("app")) is None:
            return
        lang = stored_language() or self.language
        title, body = text("tell_title", lang), text("tell", lang)
        notice = make_notice("time_critical", open="chat", title=title, body=body, rings=True)
        await app.send(OutgoingMessage(app.chat_id, body, importance="alert", notice=notice))

    def commands(self) -> dict[str, CommandHandler]:
        mine = self.answerer
        if mine is None:
            return {}

        async def kioskring(msg: IncomingMessage, arg: str) -> str:
            lang = stored_language() or self.language
            word = arg.strip().lower()
            if word in OFF or (word in ON and mine.available):  # "off" counts before a display exists, too
                await mine.set_allow(word in ON)
            if not mine.available:
                return text("no_display", lang)
            return text("on" if mine.allow else "off_mine", lang)

        return {"kioskring": kioskring}

    # ---- routes ------------------------------------------------------------------------------------
    def api_routes(self, router: APIRouter, deps: ApiDeps) -> None:
        Authed = Annotated[Any, Depends(deps.auth)]
        if self.desk is not None:
            self._kiosk_routes(router, self.desk, Authed)
        if (mine := self.answerer) is None:
            return

        def state() -> dict[str, Any]:
            return {"available": mine.available, "allow": mine.allow}

        @router.get("/household/ring")
        async def get_ring(device: Authed) -> dict[str, Any]:
            """`{available, allow}`: whether a display at home could ring my phone, and whether it may."""
            return state()

        @router.put("/household/ring")
        async def put_ring(request: Request, device: Authed) -> dict[str, Any]:
            """`{"allow": bool}`; false also ends a ring that the display asked for."""
            allow = (await _body(request)).get("allow")
            if not isinstance(allow, bool):
                raise HTTPException(400, "allow must be true or false")
            await mine.set_allow(allow)
            return state()

    def _kiosk_routes(self, router: APIRouter, desk: Desk, Authed: Any) -> None:
        def people() -> dict[str, Any]:
            return {"people": desk.view(), "now": int(time.time())}

        @router.get("/kiosk/phones")
        async def phones(device: Authed) -> dict[str, Any]:
            """`{people: [{id, name, badge, color, ink, state, left, wait, seen}], now}`."""
            return people()

        @router.post("/kiosk/phones")
        async def ring(request: Request, device: Authed) -> dict[str, Any]:
            """`{who, action: "ring"|"stop"}`; answers like GET, how it goes on comes as `ring.changed`."""
            if not device.is_kiosk:
                raise HTTPException(403, "only for the shared display")
            data = await _body(request)
            who, action = data.get("who"), data.get("action")
            if not isinstance(who, str) or action not in ("ring", "stop"):
                raise HTTPException(400, "who and action (ring or stop) are needed")
            try:
                (desk.ring if action == "ring" else desk.stop)(who)
            except KeyError:
                raise HTTPException(404, "nobody whose phone can be rung from here") from None
            return people()


async def _body(request: Request) -> dict[str, Any]:
    raw = await request.body()
    try:
        data = json.loads(raw[:1000])
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


async def _pause(stop: asyncio.Event, seconds: float) -> None:
    try:
        await asyncio.wait_for(stop.wait(), seconds)
    except TimeoutError:
        pass
