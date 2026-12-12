"""The interests feature (C1/C2/C4/C5): `interests.db` per instance, source plugins polled in the background,
a local score, the brief's "For you" block (max 3), a My day item, chat capture with one confirm card,
`/interests`, the `interests` tools and `/api/v1/interests*`. Football is the first source: the configured
clubs are seeded once as team interests and their brief lines move into "For you". No push notifications."""

import logging
from datetime import date, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request

from ..config import InterestsConfig
from ..core.feature import (
    ApiDeps,
    BackgroundTask,
    ChatRef,
    Collector,
    Feature,
    FeatureContext,
    Intercept,
    McpServer,
)
from ..core.interfaces import CommandHandler, IncomingMessage
from .model import KINDS, SCOPES

log = logging.getLogger("assistant")


DISMISSED = "dismissed"  # `shown` day marker for a For you line the user dismissed


class InterestsFeature(Feature):
    name = "interests"
    config_model = InterestsConfig
    config_section = "interests"
    app_capability = "interests"

    def __init__(self) -> None:
        self.svc: Any = None
        self.cfg = InterestsConfig()
        self.alias_football = False
        self.base_dir: Any = None
        self.ctx: Any = None
        self._said: dict[str, str] = {}  # chat key -> the last user message (for the small-talk line)

    def build(self, ctx: FeatureContext, cfg: InterestsConfig) -> Any:
        from .service import InterestsService
        from .sources.football import FootballSource
        from .sources.tvmaze import TvmazeSource
        from .store import InterestsStore

        self.cfg, self.ctx = cfg, ctx
        self.base_dir = getattr(ctx.settings, "base_dir", None)
        store = InterestsStore(ctx.data_dir / "interests.db")
        teams = list(getattr(getattr(ctx.settings, "routines", None), "football", None) or [])
        football = FootballSource(store, tz=ctx.tz)
        sources: list[Any] = [football, TvmazeSource(store, tz=ctx.tz, country=cfg.tv_country.upper())]
        tvmaze = TvmazeSource(store, tz=ctx.tz)
        sources: list[Any] = [football, tvmaze]
        if cfg.markets_enabled:
            from .sources.markets import MarketSource

            sources.append(MarketSource(store, None, cfg.move_pct_stock, cfg.move_pct_crypto, cfg.market_52w))
        self.svc = InterestsService(
            store,
            cfg,
            sources=sources,
            channels=ctx.channels,
            tz=ctx.tz,
            known_teams=[t.team for t in teams],
        )
        if cfg.live_enabled:
            from .live import LiveTracker

            svc = self.svc
            self.svc.live = LiveTracker(
                football.client, store.events, svc.football_teams, cfg, ctx.tz,
                on_finish=lambda: svc.poll(force=True),
            )  # fmt: skip
        self._wire_learning(ctx, cfg, store)
        if self.svc.learner is not None:
            self.svc.catalog = self._catalog(football, tvmaze)
        try:
            if seeded := self.svc.seed_football(teams):
                log.info("interests: seeded %d club(s) from the football config", len(seeded))
        except Exception:
            log.exception("interests: football seed failed")
        self.alias_football = not teams  # with a football config the router's /football stays as it is
        return self.svc

    def _wire_learning(self, ctx: FeatureContext, cfg: InterestsConfig, store: Any) -> None:
        """C7: providers for the signals that exist on this instance (a missing one is skipped)."""
        from ..usersettings.feature import reply_language
        from .learn import Learner

        self.svc.notify = ctx.notify
        self.svc.lang = lambda: reply_language(ctx.settings)
        if not cfg.learn_enabled:
            return
        providers = []
        if (sp := ctx.get("spotify")) is not None and getattr(sp, "client", None) is not None:
            providers.append(lambda: _spotify_signals(sp))
        providers.append(lambda: _memory_signals(ctx.settings))
        if (mt := ctx.get("mail_triage")) is not None:
            providers.append(lambda: _mail_signals(mt))
        if (cal := ctx.get("calendar")) is not None:
            providers.append(lambda: _calendar_signals(cal))
        self.svc.learner = Learner(store, providers, cfg.learn_max_per_week)

    def _catalog(self, football: Any, tvmaze: Any) -> Any:
        """Look-ups for the learned suggestions: the sources' cached search (team, show) and a local stock
        check; each gives the kind plus the source id so the added interest needs no later resolve."""
        from ..football.client import season_of
        from .learn import Catalog, CatalogMatch
        from .model import norm
        from .sources import markets
        from .sources import tvmaze as tv
        from .sources.football import NAME as FB

        async def team(name: str) -> CatalogMatch | None:
            for league in ("bl1", "bl2"):
                if hit := await football.client.team(league, season_of(date.today()), name):
                    ids = {"team_id": hit[0], "team": hit[1], "leagues": [league, "dfb"]}
                    return CatalogMatch("team", {FB: ids})
            return None

        async def show(name: str) -> CatalogMatch | None:
            found = tv.best_match(name, await tvmaze._get("/search/shows", q=name) or [])
            if found is None or found[1]:
                return None  # no hit, or not a clear one: keep the local guess
            s = found[0]
            return CatalogMatch(
                "show", {tv.NAME: {"id": s["id"], "name": s.get("name", ""), "ambiguous": False}}
            )

        async def stock(name: str) -> CatalogMatch | None:
            sym = markets.CRYPTO.get(norm(name)) or (
                name.strip().lstrip("$") if name.strip().isupper() else None
            )
            return CatalogMatch("stock", {markets.NAME: {"symbol": sym}}) if sym else None

        return Catalog(team=team, show=show, stock=stock)

    def small_talk_on(self) -> bool:
        """The user's own setting (overlay, live) first, then the config."""
        if self.base_dir is not None:
            try:
                from ..instances import overrides

                v = overrides.load(self.base_dir).get("interests.small_talk")
                if isinstance(v, bool):
                    return v
            except Exception:  # noqa: BLE001 - a broken overlay falls back to the config
                pass
        return bool(self.cfg.small_talk)

    def incoming_hooks(self) -> list[Any]:
        if not self.svc:
            return []

        async def remember(msg: IncomingMessage) -> None:
            if not self.small_talk_on():
                return
            self._said[f"{msg.channel}:{msg.chat_id}"] = msg.text or ""
            if len(self._said) > 50:
                self._said.pop(next(iter(self._said)))

        return [remember]

    async def turn_context(self, chat_key: str, now: datetime) -> str | None:
        """I18: up to 3 followed names that fit the message, as one short line (local match, no model)."""
        text = self._said.pop(chat_key, "")
        if not self.svc or not self.small_talk_on() or not text:
            return None
        from ..core.autonomy_service import autonomy
        from .learn import context_line, relevant

        auto = autonomy()
        if auto is not None and auto.policy.model_blocked():
            return None  # budget nearly used: keep the turn lean
        return context_line(relevant(self.svc.store.all(), text, self.svc.today()))

    def prompt(self) -> str:
        from .tools import PROMPT

        return PROMPT

    def turn_servers(self, chat: ChatRef) -> dict[str, McpServer]:
        from .tools import create_interests_server

        return {"interests": create_interests_server(self.svc, chat)} if self.svc else {}

    def commands(self) -> dict[str, CommandHandler]:
        from .commands import football_command, interests_command

        if not self.svc:
            return {}
        out = {"interests": interests_command(self.svc)}
        if self.alias_football:
            out["football"] = football_command(self.svc, self.svc.store)
        return out

    def intercepts(self) -> list[Intercept]:
        if not self.svc or not self.cfg.capture_phrases:
            return []
        from .capture import parse
        from .commands import capture_reply

        svc = self.svc

        async def capture(msg: IncomingMessage) -> str | None:
            cap = parse(msg.text)
            if cap is None:
                return None
            if cap.action == "add" and svc.store.find(cap.name) is not None and cap.kind is None:
                return None  # already followed: let the agent answer normally
            if cap.action == "forget" and svc.resolve(cap.name) is None:
                return None
            return await capture_reply(svc, msg, cap)

        return [capture]

    def background(self) -> list[BackgroundTask]:
        if not self.svc:
            return []
        tasks = [self.svc.run]
        if self.svc.live is not None:
            tasks.append(self.svc.run_live)
        if self.svc.learner is not None:
            tasks.append(self.svc.run_learn)
        return tasks

    def collectors(self) -> dict[str, Collector]:
        from ..routines.collectors import KINDS as ROUTINE_KINDS

        if "for_you" not in ROUTINE_KINDS["briefing"]:
            ROUTINE_KINDS["briefing"].append("for_you")
        svc = self.svc

        async def for_you(ctx: Any, kind: str) -> Any:
            """At most `max_for_you` plain lines, best first (the compose step may phrase them)."""
            if svc is None or kind != "briefing":
                return None
            try:
                await svc.poll()
            except Exception:
                log.exception("interests: poll before the brief failed")
            return [p.line() for p in svc.for_you()] or None

        return {"for_you": for_you}

    def today_items(self, now: datetime) -> list[dict[str, Any]]:
        return self.svc.today_items(now) if self.svc else []

    def api_routes(self, router: APIRouter, deps: ApiDeps) -> None:
        from ..app_api.api import SMALL_BODY, read_json

        Authed = Annotated[Any, Depends(deps.auth)]
        svc = self.svc

        def fields(data: dict[str, Any]) -> dict[str, Any]:
            out: dict[str, Any] = {}
            if "name" in data:
                if not isinstance(data["name"], str) or not data["name"].strip():
                    raise HTTPException(400, "name required")
                out["name"] = data["name"]
            if "kind" in data:
                if data["kind"] not in KINDS:
                    raise HTTPException(400, f"kind must be one of {', '.join(KINDS)}")
                out["kind"] = data["kind"]
            if "strength" in data:
                if not isinstance(data["strength"], int) or not 1 <= data["strength"] <= 3:
                    raise HTTPException(400, "strength must be 1, 2 or 3")
                out["strength"] = data["strength"]
            if "watch_for" in data:
                w = data["watch_for"]
                if not isinstance(w, list) or not all(isinstance(x, str) for x in w):
                    raise HTTPException(400, "watch_for must be a list of strings")
                out["watch_for"] = [x.strip()[:40] for x in w if x.strip()][:12]
            if "spoiler" in data:
                out["spoiler"] = bool(data["spoiler"])
            if "scope" in data:
                if data["scope"] not in SCOPES:
                    raise HTTPException(400, "scope must be me or us")
                out["scope"] = data["scope"]
            return out

        def replay(data: dict[str, Any]) -> bool:
            """True when this `client_id` (a queued offline write) was applied before; else remember it.
            Writes are last-write-wins by arrival, so a replay must not undo a newer edit."""
            cid = data.get("client_id")
            if not isinstance(cid, str) or not cid.strip():
                return False
            key = "cid:" + cid[:80]
            if svc.store.get(key):
                return True
            svc.store.set(key, "1")
            return False

        def one(iid: int) -> Any:
            it = svc.store.get_interest(iid)
            if it is None:
                raise HTTPException(404, "no such interest")
            return it

        @router.get("/interests")
        async def interests_list(device: Authed) -> dict[str, Any]:
            today = svc.today()
            return {
                "interests": [i.as_dict(today) for i in svc.store.all()],
                "kinds": [{"key": k, "label": v} for k, v in KINDS.items()],
            }

        @router.get("/interests/live")
        async def interests_live(device: Authed) -> dict[str, Any]:
            """Matches live now; a spoiler interest only reports that one is on (no score)."""
            out = []
            for m in svc.live.matches.values() if svc.live else []:
                it = svc.store.get_interest(m.interest_id)
                if it is None:
                    continue
                d = m.as_dict(svc.tz)
                if it.spoiler:
                    d = {k: d[k] for k in ("interest_id", "interest", "opponent", "kickoff", "started")}
                    d["spoiler"] = True
                out.append(d)
            return {"matches": out}

        def us_svc() -> Any:
            us = self.ctx.get("us") if self.ctx is not None else None
            if us is None:
                raise HTTPException(409, "shared interests need the us feature")
            return us

        @router.get("/interests/shared")
        async def interests_shared(device: Authed) -> dict[str, Any]:
            """Shared / waiting / declined (name, kind, status only; nothing else crosses)."""
            us = self.ctx.get("us") if self.ctx is not None else None
            if us is None or us.partner is None:
                return {"enabled": False, "partner": "", "shared": [], "waiting": [], "declined": []}
            return {"enabled": True, "partner": us.person_of(us.partner), **us.shared_overview()}

        @router.post("/interests/{iid}/share")
        async def interests_share(iid: int, device: Authed) -> dict[str, Any]:
            """Offer one of my interests as shared; it is shared once the partner says yes too."""
            it = one(iid)
            us = us_svc()
            msg = us.propose_interest(it.name, it.kind)
            return {"ok": True, "message": msg, **us.shared_overview()}

        @router.post("/interests/shared/unshare")
        async def interests_unshare(request: Request, device: Authed) -> dict[str, Any]:
            data = await read_json(request, SMALL_BODY)
            key = data.get("key")
            if not isinstance(key, str) or not key.strip():
                raise HTTPException(400, "key required")
            us = us_svc()
            if us.sint.unshare(key) is None:
                raise HTTPException(404, "no such shared interest")
            return {"ok": True, **us.shared_overview()}

        @router.post("/interests/shared/dismiss")
        async def interests_shared_dismiss(request: Request, device: Authed) -> dict[str, Any]:
            """Clean up a declined (or waiting) proposal of mine."""
            data = await read_json(request, SMALL_BODY)
            key = data.get("key")
            if not isinstance(key, str) or not key.strip():
                raise HTTPException(400, "key required")
            us = us_svc()
            if not us.sint.dismiss(key):
                raise HTTPException(404, "no such proposal")
            return {"ok": True, **us.shared_overview()}

        @router.get("/interests/{iid}/live")
        async def interests_live_one(iid: int, device: Authed) -> dict[str, Any]:
            """The full live card (score, minute, last goal): what "tap to reveal" fetches."""
            one(iid)
            m = svc.live.matches.get(iid) if svc.live else None
            if m is None:
                raise HTTPException(404, "no live match")
            return m.as_dict(svc.tz)

        @router.get("/interests/for-you")
        async def interests_for_you(device: Authed) -> dict[str, Any]:
            """Every current candidate, best first (the brief shows the top few)."""
            return {
                "items": [
                    p.as_dict()
                    for p in svc.ranked(include_shown=True)
                    if svc.store.shown_day(p.event.key) != DISMISSED
                ]
            }

        @router.post("/interests/for-you/dismiss")
        async def interests_for_you_dismiss(request: Request, device: Authed) -> dict[str, Any]:
            """ "Not interested" on one For you line: it stays out of For you and the brief. Idempotent."""
            data = await read_json(request, SMALL_BODY)
            iid, title = data.get("interest_id"), data.get("title")
            if not isinstance(iid, int) or not isinstance(title, str) or not title:
                raise HTTPException(400, "interest_id and title required")
            if replay(data):
                return {"ok": True, "dismissed": 0}
            keys = [e.key for e in svc.store.events(iid) if e.title == title]
            svc.store.mark_shown(keys, DISMISSED)
            return {"ok": True, "dismissed": len(keys)}

        @router.post("/interests")
        async def interests_add(request: Request, device: Authed) -> dict[str, Any]:
            data = await read_json(request, SMALL_BODY)
            if replay(data):  # a queued offline add that already arrived: do not add it twice
                return {"ok": True, "duplicate": True}
            f = fields({"name": data.get("name"), **{k: v for k, v in data.items() if k != "name"}})
            it = svc.add(f.pop("name"), f.pop("kind", None), f.pop("strength", 2), origin="app", **f)
            return {"ok": True, "interest": it.as_dict(svc.today())}

        @router.patch("/interests/{iid}")
        async def interests_edit(iid: int, request: Request, device: Authed) -> dict[str, Any]:
            one(iid)
            data = await read_json(request, SMALL_BODY)
            if replay(data):
                return {"ok": True, "interest": one(iid).as_dict(svc.today())}
            f = fields(data)
            if data.get("status") == "active":
                svc.unmute(iid)
            it = svc.store.update(iid, **f)
            return {"ok": True, "interest": it.as_dict(svc.today())}

        @router.post("/interests/{iid}/mute")
        async def interests_mute(iid: int, request: Request, device: Authed) -> dict[str, Any]:
            one(iid)
            data = await read_json(request, SMALL_BODY)
            if replay(data):
                return {"ok": True, "interest": one(iid).as_dict(svc.today())}
            days = data.get("days", 7)
            if not isinstance(days, int) or not 1 <= days <= 365:
                raise HTTPException(400, "days must be 1..365")
            return {"ok": True, "interest": svc.mute(iid, days).as_dict(svc.today())}

        @router.delete("/interests/{iid}")
        async def interests_forget(iid: int, device: Authed, client_id: str | None = None) -> dict[str, Any]:
            if replay({"client_id": client_id}):
                return {"ok": True}
            one(iid)
            svc.forget(iid)
            return {"ok": True}

        @router.get("/interests/{iid}/why")
        async def interests_why(iid: int, device: Authed) -> dict[str, Any]:
            one(iid)
            return svc.why(iid)

    async def close(self) -> None:
        if self.svc is not None:
            self.svc.store.close()


async def _spotify_signals(sp: Any) -> list[Any]:
    from .learn import from_artists

    if not sp.logged_in():
        return []
    artists = await sp.client.top("artists", "medium_term", 10)
    return from_artists([a.get("name", "") for a in artists])


async def _memory_signals(settings: Any) -> list[Any]:
    from ..memory.store import FactStore, default_db
    from .learn import from_facts

    ws = settings.agent.workspace
    if not default_db(ws).exists():
        return []
    store = FactStore(default_db(ws))
    try:
        return from_facts([f.text for f in store.long_term()])
    finally:
        store.close()


async def _mail_signals(mt: Any) -> list[Any]:
    from .learn import from_senders

    rows = mt.store.by_category("bulk", 500)
    return from_senders([str(r.get("name") or "") for r in rows])


async def _calendar_signals(cal: Any) -> list[Any]:
    from datetime import timedelta

    from .learn import from_titles

    end = datetime.now().astimezone()
    events = await cal.events(end - timedelta(days=60), end)
    return from_titles([e.title for e in events])
