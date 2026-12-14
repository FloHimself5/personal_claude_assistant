"""AutonomyFeature: builds the autonomy service (policy + done-log), the usage gate (A32), the phone API
(``/autonomy/*``, docs/app-api.md), ``/auto`` and inbox items for asks whose card was held."""

import asyncio
import logging
import time
from typing import TYPE_CHECKING, Annotated, Any

from ..config import AutonomyConfig
from ..core.autonomy import ActionKind, Policy, kinds, register_kind
from ..core.autonomy_service import Autonomy, set_autonomy
from ..core.donelog import DoneLog
from ..core.feature import ApiDeps, Feature, FeatureContext
from ..core.interfaces import CommandHandler, IncomingMessage
from ..core.usage_gate import UsageGate, set_usage_gate, usage_gate
from . import levels as lv

if TYPE_CHECKING:
    from fastapi import APIRouter

log = logging.getLogger("assistant")

DEFER_KIND = "system.usage_defer"
register_kind(
    ActionKind(DEFER_KIND, reversible=False, harmless=True, max_level="silent", default_level="silent",
               title="Wait for the 5-hour window to reset")
)  # fmt: skip


def five_hour_reader(ctx: FeatureContext) -> Any:
    """() -> (5-hour window percent, reset epoch) from the status-line file + rate-limit events."""
    from ..usage.plan import combine, read_plan_file

    def read() -> tuple[float | None, float | None]:
        agent = ctx.agent
        store = getattr(agent, "rate_limit_store", None) if agent is not None else None
        view = combine(read_plan_file(ctx.settings.dashboard.plan_usage_file), store.all() if store else [],
                       time.time())  # fmt: skip
        w = next((w for w in view.windows if w.name == "five_hour"), None)
        return (w.percent, float(w.resets_at) if w.resets_at else None) if w else (None, None)

    return read


def _audit(settings: Any) -> Any:
    try:
        from ..admin_console.audit import AuditLog
        from ..admin_console.service import audit_path

        return AuditLog(audit_path(settings))
    except Exception:  # noqa: BLE001 - no audit db is no reason to lose the feed
        log.exception("autonomy: audit log unavailable")
        return None


def _with_answer(item: dict[str, Any]) -> dict[str, Any]:
    """Additive feed fields: `inbox_id` (the item while it was open) and `answered_by` for decided asks."""
    out = {**item, "inbox_id": f"autonomy:{item['id']}"}
    if item["state"] in ("approved", "denied"):
        out["answered_by"] = "you"
    return out


class AutonomyFeature(Feature):
    name = "autonomy"
    config_model = AutonomyConfig
    config_section = "autonomy"
    app_capability = "autonomy"

    def __init__(self) -> None:
        self.svc: Autonomy | None = None
        self.cfg: AutonomyConfig | None = None
        self.ctx: FeatureContext | None = None

    def build(self, ctx: FeatureContext, cfg: AutonomyConfig) -> Any | None:
        self.ctx, self.cfg = ctx, cfg
        done = DoneLog(ctx.data_dir / "autonomy.db", audit=_audit(ctx.settings))
        try:
            done.prune()
        except Exception:
            log.exception("autonomy: prune failed")
        policy = Policy(
            levels=dict(cfg.levels),
            enabled=cfg.enabled,
            kill_switch=cfg.kill_switch,
            gate=getattr(ctx.notify, "gate", None),
            budget=lambda: getattr(ctx.agent, "budget", None),
            usage=usage_gate,
        )
        self.svc = Autonomy(policy, done, ctx.notify)

        def on_defer(label: str, resets: float | None) -> None:
            done.record(
                DEFER_KIND, "silent", f"Deferred {label} until the 5-hour window resets", source=label
            )

        set_usage_gate(UsageGate(five_hour_reader(ctx), cfg.budget_pct, on_defer=on_defer))
        set_autonomy(self.svc)
        return self.svc

    async def close(self) -> None:
        set_autonomy(None)
        set_usage_gate(None)
        if self.svc is not None:
            self.svc.log.close()

    # ---- reading -----------------------------------------------------------------------------

    def meta(self) -> dict[str, Any]:
        svc = self.svc
        assert svc is not None
        pol = svc.policy
        return {
            "enabled": pol.enabled,
            "kill_switch": pol.kill_switch,
            "usage": usage_gate().state(),
            "suggestions": [k.name for k in kinds() if pol.suggest_raise(k.name)],
            "lowered": [k.name for k in kinds() if pol.describe(k.name)["lowered"]],
        }

    def inbox_items(self) -> list[dict[str, Any]]:
        if self.svc is None:
            return []
        return [
            {
                "id": f"autonomy:{r['id']}",
                "kind": "approval",
                "title": r["title"],
                "body": "Jarvis would like to do this on its own.",
                "actions": [],
                "open": "today",
                "open_action": "review",
                "created": r.get("created"),
                "answer": {"kind": "approve_deny", "approve_label": "", "deny_label": "", "options": []},
            }
            for r in self.svc.log.pending()
            if not r["card"]  # with a card the inbox lists the card and its buttons already
        ]

    # ---- /auto ---------------------------------------------------------------------------------

    def commands(self) -> dict[str, CommandHandler]:
        async def auto(msg: IncomingMessage, arg: str) -> str:
            svc, ctx = self.svc, self.ctx
            assert svc is not None and ctx is not None
            word = arg.strip().lower()
            if word in ("off", "pause", "on", "resume"):
                kill = word in ("off", "pause")
                await asyncio.to_thread(lv.apply, svc.policy, ctx.settings.base_dir, {"kill_switch": kill})
                return "Autonomy paused (asks still come)." if kill else "Autonomy on."
            m = self.meta()
            state = "paused" if m["kill_switch"] or not m["enabled"] else "on"
            usage = m["usage"]
            lines = [f"Autonomy {state}. /auto off pauses, /auto on resumes."]
            if usage["deferring"]:
                lines.append(f"5-hour window at {usage['percent']}%: background model work waits.")
            done = [i for i in svc.feed(10) if i["state"] in ("done", "approved")]
            lines += [f"- {i['title']}" for i in done[:5]]
            return "\n".join(lines)

        return {"auto": auto}

    # ---- phone API -----------------------------------------------------------------------------

    def api_routes(self, router: "APIRouter", deps: ApiDeps) -> None:
        from fastapi import Depends, HTTPException, Request

        from ..app_api.api import SMALL_BODY, read_json

        Authed = Annotated[Any, Depends(deps.auth)]
        svc, cfg, ctx = self.svc, self.cfg, self.ctx
        assert svc is not None and cfg is not None and ctx is not None
        settings = ctx.settings
        own = settings.instance.name or settings.base_dir.name

        @router.get("/autonomy/feed")
        async def feed(device: Authed, limit: int = 0) -> dict[str, Any]:
            """Recent autonomous actions (newest first) with undo / decide state; ``meta``: switch, usage."""
            n = limit or cfg.feed_limit
            items = [_with_answer(i) for i in svc.feed(n)]
            from ..core.inbox_answers import answers_for

            store = answers_for(getattr(ctx, "channels", {}).get("app"))
            if store is not None:  # what you answered in the inbox: "Jarvis did" shows it as answered by you
                items = sorted(items + store.feed(n), key=lambda i: i["created"], reverse=True)[:n]
            return {"items": items, "meta": self.meta()}

        async def answer(row_id: str, fn: Any, ok: str) -> dict[str, str]:
            state = await fn(row_id)
            if state == "unknown":
                raise HTTPException(404, "unknown action")
            if state in ("expired", "not_undoable"):
                raise HTTPException(409, state)
            if state == "failed":
                raise HTTPException(500, "failed")
            return {"state": state if state != "done" else ok}

        @router.post("/autonomy/undo/{row_id}")
        async def undo(row_id: str, device: Authed) -> dict[str, str]:
            return await answer(row_id, svc.undo, "undone")

        @router.post("/autonomy/approve/{row_id}")
        async def approve(row_id: str, device: Authed) -> dict[str, str]:
            return await answer(row_id, svc.approve, "done")

        @router.post("/autonomy/deny/{row_id}")
        async def deny(row_id: str, device: Authed) -> dict[str, str]:
            return await answer(row_id, svc.deny, "denied")

        def target(instance: str) -> str:
            if instance and instance != own and settings.instance.role != "admin":
                raise HTTPException(403, "admin only")
            return "" if instance in ("", own) else instance

        @router.get("/autonomy/levels")
        async def get_levels(device: Authed, instance: str = "") -> dict[str, Any]:
            other = target(instance)
            if not other:
                return lv.payload(svc.policy, own)
            try:
                return lv.payload(lv.other_policy(lv.other_dir(other)), other, live=False)
            except lv.LevelError as e:
                raise HTTPException(e.status, str(e)) from e

        @router.put("/autonomy/levels")
        async def put_levels(request: Request, device: Authed) -> dict[str, Any]:
            data = await read_json(request, SMALL_BODY)
            other = target(str(data.get("instance") or ""))
            audit = svc.log.audit
            if audit is not None:  # names and levels only
                detail = {"levels": data.get("levels") or {}, "kill_switch": data.get("kill_switch")}
                await asyncio.to_thread(audit.record, "app", "autonomy.levels", other or own, detail)
            try:
                if not other:
                    await asyncio.to_thread(lv.apply, svc.policy, settings.base_dir, data)
                    return lv.payload(svc.policy, own)
                pol = await asyncio.to_thread(lv.apply_other, lv.other_dir(other), data)
                return {**lv.payload(pol, other, live=False), "restart_needed": True}
            except lv.LevelError as e:
                raise HTTPException(e.status, str(e)) from e
