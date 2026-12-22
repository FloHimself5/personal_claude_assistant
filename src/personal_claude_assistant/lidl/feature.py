"""The lidl feature: nightly Lidl Plus receipt sync, `/lidl`, the in-app login (`/api/v1/connections/lidl/*`)
and a `lidl` entry in GET /connections. Off by default; see docs/lidl.md for the risks."""

import asyncio
import logging
import time
from collections.abc import Callable
from datetime import datetime
from typing import TYPE_CHECKING, Annotated, Any

from ..config import LidlConfig
from ..core.feature import ApiDeps, BackgroundTask, DoctorCheck, Feature, FeatureContext
from ..core.interfaces import CommandHandler
from ..util.clock import seconds_until, stopped_within

if TYPE_CHECKING:
    from fastapi import APIRouter

log = logging.getLogger("assistant")

PROPOSE_EVERY_SECONDS = 600
SYNC_COOLDOWN_SECONDS = 60


class LidlConnection:
    """The `lidl` entry of the connections feature (status + disconnect-deletes)."""

    def __init__(self, feature: "LidlFeature") -> None:
        self.f = feature

    def status(self) -> tuple[str, str | None, dict[str, Any]]:
        from .token import load_token

        f = self.f
        assert f.sync is not None
        err = f.sync.store.meta("last_error")
        if load_token(f.data_dir) is None:
            state = "off"
        else:
            state = "error" if err else "on"
        extra = {"account": f.sync.store.meta("account"), "receipts": f.sync.store.count(), "last_error": err}
        extra["review"] = len(f.sync.store.review_groups())
        extra["last_ok"] = f.sync.store.meta("last_ok")
        extra["syncing"] = f.sync_lock.locked()
        if state != "off" and (others := f.accounts.others()):
            from .accounts import WARNING

            extra["warning"] = WARNING
            extra["duplicate"] = {"instances": len(others), "skipped": f.accounts.is_later()}
        return state, "lidlplus", extra

    async def disconnect(self) -> list[str]:
        from .token import delete_token

        f = self.f
        assert f.sync is not None
        delete_token(f.data_dir)
        f.accounts.release()
        await asyncio.to_thread(f.sync.wipe)
        log.info("lidl: disconnected, token and receipts deleted")
        return ["Lidl login", "Lidl receipts"]


class LidlFeature(Feature):
    name = "lidl"
    config_model = LidlConfig
    config_section = "lidl"
    after = ("expenses", "connections")

    def __init__(self) -> None:
        self.cfg: LidlConfig | None = None
        self.ctx: FeatureContext | None = None
        self.sync: Any = None
        self.sync_lock = asyncio.Lock()
        self.synced_at: float | None = None
        self.clock: Callable[[], float] = time.monotonic  # tests: a fake clock
        self.logins: Any = None
        self.data_dir: Any = None
        self.transport: Any = None  # tests: an httpx.MockTransport
        self.accounts: Any = None
        """lidl/accounts.AccountRegistry: the same Lidl account on two instances (tests: a tmp file)."""

    def build(self, ctx: FeatureContext, cfg: LidlConfig) -> Any:
        from .auth import PendingLogins
        from .store import LidlStore
        from .sync import LidlSync

        self.cfg, self.ctx, self.data_dir = cfg, ctx, ctx.data_dir
        self.logins = PendingLogins()
        conn = ctx.get("connections")
        notify = ctx.notify

        def quiet() -> bool:
            gate = getattr(notify, "gate", None)
            return bool(gate is not None and gate.quiet_now())

        self.sync = LidlSync(
            cfg,
            LidlStore(ctx.data_dir / "lidl.db"),
            self.make_client,
            kitchen=ctx.get("kitchen"),
            expenses=ctx.get("expenses"),
            say_admin=self._say_admin,
            post_card=self._post_card,
            quiet=quiet,
            oneshot=self._oneshot,
            on_ok=(lambda s: conn.touch("lidl", s)) if conn is not None and hasattr(conn, "touch") else None,
            blocked=self.blocked,
            say_note=self._say_note,
        )
        kitchen = ctx.get("kitchen")
        if kitchen is not None:
            kitchen.prices = self.sync.prices  # chat tool + app sparkline read it
            try:
                self.sync.prices.backfill(self.sync.price_name)
            except Exception:
                log.exception("lidl: price backfill failed")
        self.accounts = _account_registry(ctx.settings)
        self._claim()
        if conn is not None and hasattr(conn, "register"):
            conn.register("lidl", LidlConnection(self))
        log.info("lidl sync on (%s, nightly %s)", cfg.country, cfg.time)
        return self.sync

    def _claim(self) -> None:
        """Note this instance's account in the shared list (a login made with `lidl-login` included)."""
        from .token import load_token

        store = self.sync.store
        fp = store.meta("account_fp")
        if not fp or load_token(self.data_dir) is None:
            return
        try:
            since = float(store.meta("connected_at") or 0) or None
        except ValueError:
            since = None
        self.accounts.claim(fp, since)

    def blocked(self) -> str | None:
        """The skip reason when another Jarvis connected the same Lidl account first."""
        from .accounts import SKIPPED

        if self.accounts is None or not self.accounts.others() or not self.accounts.is_later():
            return None
        return SKIPPED

    async def _oneshot(self, prompt: str) -> str | None:
        agent = self.ctx.agent if self.ctx else None
        if agent is None or not hasattr(agent, "oneshot"):
            return None
        return await agent.oneshot(prompt, source="lidl", ref="normalize", minimal=True)

    def cooldown_left(self) -> float:
        if self.synced_at is None:
            return 0.0
        return max(0.0, SYNC_COOLDOWN_SECONDS - (self.clock() - self.synced_at))

    # -- plumbing ----------------------------------------------------------------------------------
    def _client(self, refresh: str | None) -> Any:
        from .client import LidlClient
        from .token import save_token

        assert self.cfg is not None
        data_dir = self.data_dir
        return LidlClient(
            self.cfg.country,
            self.cfg.language,
            self.cfg.app_version,
            refresh,
            lambda t: save_token(data_dir, t),
            transport=self.transport,
        )

    def make_client(self) -> Any:
        from .parse import LidlAuthError
        from .token import load_token

        token = load_token(self.data_dir)
        if not token:
            raise LidlAuthError("not logged in (connect Lidl in the app or run lidl-login)")
        return self._client(token)

    async def _say_admin(self, text: str, card: Any) -> None:
        notify = self.ctx.notify if self.ctx else None
        if notify is None:
            log.warning("%s", text)
            return
        await notify.send(text, None, card=card, kind="report", open="chat", audience="system")

    async def _say_note(self, text: str) -> None:
        """A price jump: quiet (nudge, whenever tier), to the user, nothing leaves the instance."""
        notify = self.ctx.notify if self.ctx else None
        if notify is not None:
            await notify.send(text, None, kind="nudge", open="chat")

    async def _post_card(self, text: str, actions: Any, card: Any, notice: Any) -> None:
        from ..core.interfaces import send_with_actions
        from ..core.notify import MAIN

        notify = self.ctx.notify if self.ctx else None
        if notify is None or not notify.targets():
            raise RuntimeError("no chat to post the Lidl card to")
        await notify.fanout.wait_ready()
        await send_with_actions(
            notify.fanout, MAIN, text, actions, card=card, once=bool(actions), notice=notice
        )

    def seconds_until(self, now: datetime) -> float:
        assert self.cfg is not None
        return seconds_until(self.cfg.time, now)

    async def _wait(self, stop: asyncio.Event, seconds: float) -> bool:
        try:
            await asyncio.wait_for(stop.wait(), seconds)
            return True
        except TimeoutError:
            return False

    async def _nightly(self, stop: asyncio.Event) -> None:
        tz = self.ctx.tz if self.ctx else None
        while not stop.is_set():
            if await stopped_within(stop, self.seconds_until(datetime.now(tz))):
                return
            try:
                async with self.sync_lock:
                    await self.sync.run_once()
            except Exception:
                log.exception("lidl: nightly sync failed")

    async def _proposer(self, stop: asyncio.Event) -> None:
        """Pending expense cards go out once quiet hours are over."""
        while not stop.is_set():
            try:
                await self.sync.propose_pending()
            except Exception:
                log.exception("lidl: could not post the expense cards")
            if await self._wait(stop, PROPOSE_EVERY_SECONDS):
                return

    # -- contributions -----------------------------------------------------------------------------
    def background(self) -> list[BackgroundTask]:
        return [self._nightly, self._proposer] if self.sync else []

    def prompt(self) -> str | None:
        from .tools import PROMPT

        return PROMPT if self.sync else None

    def mcp_servers(self) -> dict[str, Any]:
        """The chat tool; it answers "not connected" itself until a Lidl account is linked."""
        from .tools import create_lidl_server

        return {"lidl": create_lidl_server(self)} if self.sync else {}

    def commands(self) -> dict[str, CommandHandler]:
        from .commands import lidl_command

        return {"lidl": lidl_command(self)} if self.sync else {}

    def doctor_checks(self) -> dict[str, DoctorCheck]:
        from ..doctor.checks import Check
        from .token import load_token

        async def last_ok() -> Check:
            ok, detail = self.sync.health(load_token(self.data_dir) is not None)
            hint = "" if ok else "connect Lidl in the app (or lidl-login); bump lidl.app_version if rejected"
            return Check("Lidl sync: last ok", ok, detail, hint)

        return {"Lidl sync: last ok": last_ok} if self.sync else {}

    def api_routes(self, router: "APIRouter", deps: ApiDeps) -> None:
        from fastapi import Depends, HTTPException, Request

        from ..app_api.api import SMALL_BODY, read_json
        from .auth import LoginError
        from .parse import LidlAuthError, LidlError

        Authed = Annotated[Any, Depends(deps.auth)]
        feature = self

        @router.get("/connections/lidl/auth")
        async def lidl_auth(device: Authed) -> dict[str, Any]:
            assert feature.cfg is not None
            return feature.logins.start(feature.cfg.country, feature.cfg.language)

        @router.post("/connections/lidl/sync")
        async def lidl_sync(device: Authed) -> dict[str, Any]:
            """Sync now (the instance's own connection; any paired device). 60 s cooldown."""
            wait = feature.cooldown_left()
            if wait > 0:
                raise HTTPException(
                    429, f"Try again in {int(wait) + 1} s", headers={"Retry-After": str(int(wait) + 1)}
                )
            if feature.sync_lock.locked():
                raise HTTPException(409, "A Lidl sync is already running")
            feature.synced_at = feature.clock()
            async with feature.sync_lock:
                await feature.sync.run_once()
            err = feature.sync.store.meta("last_error")
            if err:
                raise HTTPException(502, err)
            res = dict(feature.sync.last)
            return {"ok": True, "needs_review": res.get("to_review", 0), **res}

        @router.get("/lidl/review")
        async def lidl_review(device: Authed) -> dict[str, Any]:
            """Unmatched receipt names: `{items: [{name, clean, count, qty, unit, suggestions}]}`."""
            return {"items": feature.sync.review_items()}

        @router.post("/lidl/review")
        async def lidl_review_resolve(request: Request, device: Authed) -> dict[str, Any]:
            """`{name, action: "map"|"new"|"ignore", product?}`: remembers the name for next time and puts the
            open lines into stock (map = existing product, new = create it). -> `{resolved, remaining}`."""
            data = await read_json(request, SMALL_BODY)
            name = str(data.get("name") or "").strip()
            action, product = data.get("action"), str(data.get("product") or "").strip()[:80]
            if not name or action not in ("map", "new", "ignore"):
                raise HTTPException(400, "name and action (map|new|ignore) are required")
            if action != "ignore" and not product:
                raise HTTPException(400, "product is required")
            async with feature.sync_lock:
                n = await feature.sync.map_item(
                    name, "" if action == "ignore" else product, new=action == "new"
                )
            return {"resolved": n, "remaining": len(feature.sync.store.review_groups())}

        @router.post("/lidl/review/map-all")
        async def lidl_review_map_all(request: Request, device: Authed) -> dict[str, Any]:
            """Names with exactly one strong suggestion. `{confirm: false}` (default) only lists them:
            `{pairs: [{name, product}]}`; `{confirm: true}` maps them -> `{mapped, pairs, remaining}`."""
            data = await read_json(request, SMALL_BODY)
            if data.get("confirm") is not True:
                return {"pairs": feature.sync.bulk_candidates()}
            async with feature.sync_lock:
                pairs = await feature.sync.map_all_suggested()
            return {
                "mapped": len(pairs),
                "pairs": pairs,
                "remaining": len(feature.sync.store.review_groups()),
            }

        @router.post("/connections/lidl/callback")
        async def lidl_callback(request: Request, device: Authed) -> dict[str, Any]:
            data = await read_json(request, SMALL_BODY)
            try:
                code, verifier = feature.logins.take(data.get("state"), data.get("url"))
            except LoginError as e:
                raise HTTPException(400, str(e)) from None
            try:
                return await feature.finish_login(code, verifier)
            except LidlAuthError as e:
                raise HTTPException(400, str(e)) from None
            except LidlError as e:
                raise HTTPException(502, str(e)) from None

    async def finish_login(self, code: str, verifier: str) -> dict[str, Any]:
        """Code + PKCE verifier -> refresh token in the keyring. Raises LidlError; never returns tokens."""
        client = self._client(None)
        try:
            await client.exchange_code(code, verifier)
        finally:
            await client.aclose()
        store = self.sync.store
        store.set_meta("account", client.account)
        store.set_meta("account_fp", client.fingerprint)
        store.set_meta("connected_at", str(time.time()))
        store.set_meta("last_error", None)
        store.set_meta("failure_posted", None)
        self.accounts.release()
        self._claim()
        if self.accounts.others():
            log.warning("lidl: this Lidl account is also connected on another instance")
        log.info("lidl: connected from the app")  # never the token or the account
        return {"connected": True, "account": client.account}

    async def close(self) -> None:
        if self.sync is not None:
            self.sync.store.close()


def _account_registry(settings: Any) -> Any:
    """The shared account list of managed instances (``<root>/shared/lidl/``); a no-op list otherwise."""
    from .accounts import FILE, AccountRegistry

    if not getattr(getattr(settings, "instance", None), "managed", False):
        return AccountRegistry(None, "")
    from ..instances.shared import feature_dir

    try:
        return AccountRegistry(feature_dir("lidl") / FILE, settings.base_dir.name)
    except Exception:  # noqa: BLE001 - no Jarvis root: nothing to compare with
        return AccountRegistry(None, "")
