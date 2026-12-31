"""Service builders + their MCP servers: portfolio/health/football tools, warnings/transit, driving,
smarthome, kitchen, football, calendar, routines."""

from __future__ import annotations

import logging
import os
from datetime import datetime

from ..core.notice import tagged

log = logging.getLogger("assistant")


def _extra_servers(portfolio, health=None, football=None) -> dict:
    from ..tools.portfolio import create_portfolio_server

    servers = {"portfolio": create_portfolio_server(portfolio)}
    if health is not None:
        from ..tools.health import create_health_server

        servers["health"] = create_health_server(health)
    if football is not None:
        from ..tools.football import create_football_server

        servers["football"] = create_football_server(football)
    return servers


def _make_warnings_transit(settings, alert, calendar, todo_store, location=None):
    """(WarningsService | None, TransitService | None); notes are alerts (`alert`)."""
    wc, tc = settings.warnings, settings.transit
    if not wc.enabled and not tc.enabled:
        return None, None
    from zoneinfo import ZoneInfo

    from ..board.store import KvStore

    rt = settings.routines
    tz = ZoneInfo(rt.timezone) if rt.timezone else None
    kv = KvStore(settings.data_dir / "state.db")

    safe = tagged(alert, "safety", open="today")  # severe DWD warnings
    minor = tagged(alert, "report", open="today")  # minor ones wait for a digest
    leave = tagged(alert, "time_critical", open="route")  # leave-by and connections
    sender = leave
    wx = tr = None
    if wc.enabled:
        from ..routines.collectors import CollectCtx, _locate
        from ..warnings.service import WarningsService

        async def locate():
            c = CollectCtx(datetime.now(), todo_store, None, None, None, None, settings.agent.web, rt, kv)
            loc = await _locate(c)
            return (loc[0], loc[1]) if loc else None

        async def send_text(text: str) -> None:
            await safe(text)

        async def send_minor(text: str) -> None:
            await minor(text)

        here = location.warn_position if location is not None else None
        wx = WarningsService(wc, kv, locate, send_text if sender else None, tz, here=here)
        wx.send_minor = send_minor if sender else None
        log.info("weather warnings on (min %s, notify %s)", wc.min_severity, wc.notify_severity)
    if tc.enabled:
        from ..transit.client import RateLimiter, TransitClient
        from ..transit.efa import EfaClient
        from ..transit.service import TransitService

        limiter = RateLimiter(tc.rate_per_minute)
        if tc.provider == "hafas":
            client = TransitClient(tc.api_url, tc.products, limiter)
        else:
            client = EfaClient(tc.efa_url, tc.products, limiter)
        away = location.away_position if location is not None else None
        home_pos = location.home_position if location is not None else None
        if settings.instance.household and not (tc.home or tc.home_stop_id):
            w = rt.weather  # no stop named: the one nearest to the home's place

            def home_pos():
                return (w.lat, w.lon) if w.lat is not None and w.lon is not None else None

        tr = TransitService(
            tc,
            client,
            kv,
            calendar,
            sender,
            tz,
            here=away,
            home_pos=home_pos,
            place_for=location.place_for if location is not None else None,
        )
        if alert is not None:
            from ..core.notice import live_notice

            async def live_send(text: str, live: dict) -> None:
                await alert(text, None, notice=live_notice(live, text))

            tr.live_send = live_send
        if not tc.home and not tc.home_stop_id and location is None:
            log.warning("transit enabled but transit.home is empty: no leave-by reminders")
        log.info(
            "transit on (%s, buffer %s min, lead %s min)", tc.provider, tc.buffer_minutes, tc.lead_minutes
        )
    return wx, tr


def _warnings_transit_servers(wx, transit) -> dict:
    servers: dict = {}
    if wx is not None:
        from ..warnings.tools import create_warnings_server

        servers["warnings"] = create_warnings_server(wx)
    if transit is not None:
        from ..transit.tools import create_transit_server

        servers["transit"] = create_transit_server(transit)
    return servers


def _commute_servers(commute) -> dict:
    if commute is None:
        return {}
    from ..commute.tools import create_commute_server

    return {"commute": create_commute_server(commute)}


def _make_driving(settings, location=None):
    """DrivingService (TomTom, key TOMTOM_API_KEY) when driving.enabled, else None."""
    cfg = settings.driving
    if not cfg.enabled:
        return None
    key = os.environ.get("TOMTOM_API_KEY", "").strip()
    cc = settings.connections
    if not key and not cc.enabled:
        log.warning("driving enabled but TOMTOM_API_KEY is not set: car routing off")
        return None
    from zoneinfo import ZoneInfo

    from ..driving.client import DrivingClient
    from ..driving.service import DrivingService

    ttl = cfg.cache_minutes * 60
    if key:
        client = DrivingClient(
            key, api_url=cfg.api_url, country=cfg.country, daily_cap=cfg.daily_cap, route_ttl=ttl
        )
    else:  # D01: keyless estimate, no live traffic
        from ..driving.keyless import KeylessDrivingClient

        client = KeylessDrivingClient(
            cc.osrm_url,
            cc.geocode_url,
            country=cfg.country,
            rush_margin_percent=cc.rush_margin_percent,
            ttl=ttl,
        )
        log.info("driving: no TOMTOM_API_KEY, keyless estimate (OSRM, no live traffic)")
    tz = ZoneInfo(settings.routines.timezone) if settings.routines.timezone else None
    svc = DrivingService(
        cfg,
        client,
        here=location.away_position if location is not None else None,
        home_pos=location.home_position if location is not None else None,
        place_for=location.place_for if location is not None else None,
        home_text=settings.transit.home,
        buffer_minutes=settings.transit.buffer_minutes,
        tz=tz,
    )
    if key:
        log.info("driving on (TomTom, cap %s/day)", cfg.daily_cap)
    return svc


def _make_driving_live(settings, driving, transit, calendar, alert):
    """DrivingLive (phone-app live car leave-by) or None. Events transit already tracks are left to it."""
    if driving is None or calendar is None or alert is None or not settings.driving.live_leave_by:
        return None
    from ..core.notice import live_notice
    from ..driving.live import DrivingLive

    async def live_send(text: str, live: dict) -> None:
        await alert(text, None, notice=live_notice(live, text))

    has_trip = None
    if transit is not None:

        def has_trip(e) -> bool:
            return transit.key(e) in transit._trips()

    return DrivingLive(
        driving,
        calendar,
        live_send,
        interval_seconds=settings.driving.live_check_seconds,
        handled_elsewhere=has_trip,
    )


def _driving_turn_servers(driving, inner, channels, own_key):
    """Chain the per-turn "driving" server (route cards go to the turn's chat) onto `inner`."""
    if driving is None:
        return inner
    from ..driving.tools import create_driving_server

    def driving_turn_servers(key: str):
        servers, names = inner(key) if inner else ({}, [])
        channel, chat_id = own_key(key) if own_key else key.partition(":")[::2]
        server, d_names = create_driving_server(driving, channels.get(channel), chat_id)
        return {**servers, "driving": server}, names + d_names

    return driving_turn_servers


def _make_smarthome(settings):
    """HomeService over the Hue bridge (smarthome.enabled + paired credentials), else None."""
    sc = settings.smarthome
    if not sc.enabled:
        return None
    from ..smarthome.hue import HueClient, load_credentials
    from ..smarthome.service import HomeService

    path = sc.hue.credentials  # load_settings: absolute (data_dir or the shared home folder)
    path = path if path.is_absolute() else settings.data_dir / path
    creds = load_credentials(path)
    if creds is None:
        log.warning("smarthome: no Hue credentials at %s; lights disabled", path.name)
        return None
    log.info("smarthome on (Hue%s)", "" if sc.hue.host else ", bridge discovery")
    return HomeService(HueClient(creds, sc.hue.host, ttl=sc.hue.cache_seconds), sc.aliases)


def _make_kitchen(settings):
    """KitchenService over kitchen.db (data/ or the shared kitchen folder; kitchen.enabled), else None."""
    kc = settings.kitchen
    if not kc.enabled:
        return None
    from ..kitchen.off import OpenFoodFacts
    from ..kitchen.service import KitchenService
    from ..kitchen.store import KitchenStore

    log.info("kitchen on (shopping, stock, recipes)")
    off = OpenFoodFacts() if kc.open_food_facts else None
    by = settings.instance.name if settings.instance.managed else None
    db = kc.db if kc.db.is_absolute() else settings.data_dir / kc.db  # load_settings makes it absolute
    from ..kitchen.automations import register as register_automations

    store = KitchenStore(db, instance=by)
    store.nonfood_keywords = list(kc.nonfood_keywords)
    store.storage_only = kc.storage_only
    svc = KitchenService(store, off, kc.expiring_days, kc.staples)
    register_automations(svc)
    return svc


def _briefing_servers(settings, routine_store) -> dict:
    """Chat tool `briefing_sections` (on/off per brief section); only with routines on."""
    if routine_store is None:
        return {}
    from ..board.store import KvStore
    from ..routines.brief_prefs import BriefPrefs
    from ..routines.brief_tools import create_briefing_server

    prefs = BriefPrefs(KvStore(settings.data_dir / "state.db"))
    return {"briefing": create_briefing_server(prefs, settings.routines.briefing.sections)}


def _kitchen_servers(kitchen) -> dict:
    if kitchen is None:
        return {}
    from ..kitchen.tools import create_kitchen_server

    return {"kitchen": create_kitchen_server(kitchen)}


def _make_messages(settings, notify, root=None, todos=None):
    """MessageService over the shared messages.db when this instance is a member of the ``messages``
    share point (``settings.messages.db`` set at load time) and it is enabled, else None."""
    mc = settings.messages
    if mc.db is None or not mc.enabled:
        return None
    from zoneinfo import ZoneInfo

    from ..instances.registry import load
    from ..instances.shared import members
    from ..messages.service import MessageService
    from ..messages.store import MessageStore

    me = settings.base_dir.name
    try:
        people = {i.name: i.display_name for i in load(root)}
    except Exception:  # noqa: BLE001 - a broken registry must not stop the instance
        people = {}
    names = members("messages", root) or [me]
    post = None
    if notify is not None:

        async def post(text, actions=None, **kw):
            if not notify.targets():
                return []  # no channel now: the poller retries
            return await notify.send(text, actions, **kw)

    tz = ZoneInfo(settings.routines.timezone) if settings.routines.timezone else None
    svc = MessageService(
        MessageStore(mc.db),
        me,
        {n: people.get(n) or n.capitalize() for n in names},
        post,
        mc.poll_seconds,
        tz,
        todos,
        admin=settings.instance.admin_instance,
    )
    if (gate := getattr(notify, "gate", None)) is not None:
        from ..core.notice import make_notice

        svc.held = lambda kind, tier: bool(gate.holds(make_notice(kind, tier), True))
    log.info("messages on (%s)", svc.others_text())
    return svc


def _messages_servers(messages) -> dict:
    if messages is None:
        return {}
    from ..messages.tools import create_messages_server

    return {"messages": create_messages_server(messages)}


def _home_servers(home) -> dict:
    if home is None:
        return {}
    from ..smarthome.tools import create_home_server

    return {"home": create_home_server(home)}


def _make_football(settings):
    """FootballService over routines.football (OpenLigaDB), else None."""
    rt = settings.routines
    if not rt.football:
        return None
    from zoneinfo import ZoneInfo

    from ..board.store import KvStore
    from ..football.service import FootballService

    tz = ZoneInfo(rt.timezone) if rt.timezone else None
    return FootballService(rt.football, KvStore(settings.data_dir / "state.db"), tz=tz)


def _make_calendar(settings):
    """CalendarSource (phone/Google by calendar.provider); the bare Google client when connections are off."""
    cc = settings.calendar
    from zoneinfo import ZoneInfo

    tz = ZoneInfo(settings.routines.timezone) if settings.routines.timezone else None
    google = None
    if cc.enabled:
        from ..calendar_g.auth import TokenProvider
        from ..calendar_g.client import GoogleCalendarClient

        tokens = TokenProvider(cc.credentials_dir)
        if not tokens.available():
            log.warning("calendar enabled but not authorized yet: run `uv run calendar-auth`")
        log.info("calendar on (%s)", ", ".join(cc.calendars) or "all selected calendars")
        google = GoogleCalendarClient(tokens, cc.calendars, tz)
    if not settings.connections.enabled:
        return google
    from ..connections.phone_calendar import PhoneCalendarStore
    from ..connections.source import CalendarSource

    zone = tz or datetime.now().astimezone().tzinfo
    k = settings.connections
    phone = PhoneCalendarStore(
        settings.data_dir / "calendar_phone.db",
        zone,
        past_days=k.window_past_days,
        future_days=k.window_future_days,
    )
    return CalendarSource(phone, google, zone, cc.provider, cc.phone_fresh_hours)


def _make_routines(
    settings,
    ctx,
    routine_store,
    agent,
    manager,
    todo_store,
    usage_store,
    rate_limits,
    proactive,
    portfolio=None,
    calendar=None,
    health=None,
    context=None,
):
    from ..board.store import KvStore
    from ..delegation.store import JobStore
    from ..routines.collectors import CollectCtx
    from ..routines.service import RoutineService

    rt = settings.routines
    db = settings.data_dir / "state.db"
    base = CollectCtx(
        now=datetime.now(),
        todos=todo_store,
        jobs=manager.store if manager is not None else JobStore(db),
        usage=usage_store,
        rate_limits=rate_limits,
        plan_file=settings.dashboard.plan_usage_file,
        web=settings.agent.web,
        cfg=rt,
        kv=KvStore(db),
        workspace=settings.agent.workspace,
        portfolio=portfolio,
        calendar=calendar,
        health=health,
        context=context,
        registry=manager.registry if manager is not None else None,
    )
    models = settings.agent.models
    return RoutineService(
        rt,
        routine_store,
        ctx.channels[proactive[0]],  # Discord / fan-out: #routines via find_text_channel
        proactive[1],
        base,
        agent,
        manager,
        rt.compose_model or models.get("haiku") or settings.agent.model,
    )
