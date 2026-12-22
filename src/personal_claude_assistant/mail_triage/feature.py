# ruff: noqa: E501
"""The mail triage feature (R36): the app's Post tab.

New mail of every folder is sorted locally from its headers into needs reply / info / bulk (no model). The
phone gets headers and, on open, the text fetched from the mail server; Jarvis stores no bodies. A summary
or reply draft is one Claude call with only that mail, personal data replaced by placeholders that are filled
back in locally. Nothing is ever sent automatically: a draft leaves only after "I checked the draft", through
the phone's mail app (mailto:). Needs-reply mail also shows in the action inbox."""

import logging
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request

from ..config import MailTriageConfig
from ..core.feature import ApiDeps, BackgroundTask, DoctorCheck, Feature, FeatureContext

log = logging.getLogger(__name__)


def contact_emails(connections: Any) -> Any:
    """() -> addresses of the phone's contacts (`contacts.emails`), None while the phone is unreachable."""
    if connections is None:
        return None

    async def fetch() -> list[str] | None:
        if not connections.enabled("contacts"):
            return None
        timeout = connections.settings.connections.media_timeout_seconds
        out = await connections.commands.send("contacts.emails", {}, timeout=timeout)
        if out.state != "done":
            return None
        return [str(e) for e in (out.result or {}).get("emails") or [] if isinstance(e, str)]

    return fetch


class MailTriageFeature(Feature):
    name = "mail_triage"
    config_model = MailTriageConfig
    config_section = "mail_triage"
    app_capability = "mail"
    after = ("connections",)

    def __init__(self) -> None:
        self.svc: Any = None

    def build(self, ctx: FeatureContext, cfg: MailTriageConfig) -> Any:
        from ..mail_listener import account
        from ..mail_listener.service import make_connect
        from .service import MailTriage
        from .store import TriageStore

        acc = account(ctx.settings)
        if acc is None:
            return None
        ml_cfg, user, password = acc
        me = {user, *cfg.addresses}
        self.svc = MailTriage(
            TriageStore(ctx.data_dir / "mail_triage.db"),
            make_connect(ml_cfg, user, password),
            cfg,
            me,
            contacts=contact_emails(ctx.get("connections")),
        )
        return self.svc

    def started(self, ctx: FeatureContext) -> None:
        agent = ctx.agent
        if self.svc is None or agent is None or not hasattr(agent, "oneshot"):
            return

        async def oneshot(prompt: str, ref: str) -> str:
            return await agent.oneshot(prompt, source="mail", ref=ref, minimal=True) or ""

        self.svc.oneshot = oneshot

    def background(self) -> list[BackgroundTask]:
        return [self.svc.run] if self.svc else []

    def inbox_items(self) -> list[dict[str, Any]]:
        return self.svc.inbox_items() if self.svc else []

    def doctor_checks(self) -> dict[str, DoctorCheck]:
        if self.svc is None:
            return {}
        svc = self.svc

        async def check() -> Any:
            from ..doctor.checks import Check

            ok, detail = svc.doctor_detail()
            return Check("Mail triage", ok, detail, "" if ok else "check the mail account and network")

        return {"Mail triage": check}

    def api_routes(self, router: APIRouter, deps: ApiDeps) -> None:
        from ..app_api.api import SMALL_BODY, read_json
        from .service import TriageError

        Authed = Annotated[Any, Depends(deps.auth)]
        svc = self.svc

        async def guard(coro_or_fn: Any, *a: Any, **kw: Any) -> Any:
            try:
                out = coro_or_fn(*a, **kw)
                return await out if hasattr(out, "__await__") else out
            except TriageError as e:
                raise HTTPException(404 if "Unknown mail" in str(e) else 400, str(e)) from e

        def mail_id(raw: str) -> int:
            try:
                return int(raw)
            except ValueError:
                raise HTTPException(404, "Unknown mail") from None

        @router.get("/mail")
        async def mail_list(device: Authed, category: str | None = None) -> dict[str, Any]:
            """`{counts: {reply, info, bulk}, mails: [...], settings: {summaries, unsubscribe,
            mark_read_on_archive, send_mode}}`; `category` = reply | info | bulk filters the list."""
            return await guard(svc.overview, category)

        @router.post("/mail/sync")
        async def mail_sync(device: Authed) -> dict[str, Any]:
            import asyncio

            try:
                added = await asyncio.to_thread(svc.sync)
            except Exception as e:  # noqa: BLE001 - mail server down: tell the app, keep the list
                raise HTTPException(502, f"Mail server not reachable ({type(e).__name__})") from None
            return {"ok": True, "added": added}

        @router.post("/mail/archive")
        async def mail_archive(request: Request, device: Authed) -> dict[str, Any]:
            """`{ids: [..]}` or `{category: "bulk", keep: [..]}`; optional `mark_read` (default from config)."""
            data = await read_json(request, SMALL_BODY * 16)
            if data.get("category") == "bulk":
                keep = [i for i in data.get("keep") or [] if isinstance(i, int)]
                ids = svc.bulk_ids(keep)
            else:
                ids = [i for i in data.get("ids") or [] if isinstance(i, int)]
            mr = data.get("mark_read")
            n = await guard(svc.archive, ids, mr if isinstance(mr, bool) else None)
            return {"ok": True, "archived": n}

        @router.post("/mail/known")
        async def mail_known(request: Request, device: Authed) -> dict[str, Any]:
            """`{emails: [..]}` from the phone's contacts; stored only as hashes (known senders)."""
            data = await read_json(request, SMALL_BODY * 64)
            emails = [str(e) for e in data.get("emails") or [] if isinstance(e, str)]
            return {"ok": True, "added": svc.add_contacts(emails)}

        @router.get("/mail/{ref}")
        async def mail_get(ref: str, device: Authed) -> dict[str, Any]:
            """`{mail, body}`: the text is fetched from the mail server now and not stored."""
            return await guard(svc.detail, mail_id(ref))

        @router.patch("/mail/{ref}")
        async def mail_patch(ref: str, request: Request, device: Authed) -> dict[str, Any]:
            """`{category}` re-sorts (reply also remembers the sender), `{done: bool}` hides / restores,
            `{replied: bool}`: the answer was sent from the mail app (or was not after all)."""
            data = await read_json(request, SMALL_BODY)
            i = mail_id(ref)
            out = None
            if "category" in data:
                out = await guard(svc.set_category, i, str(data["category"]))
            if "done" in data:
                out = await guard(svc.set_done, i, bool(data["done"]))
            if "replied" in data:
                out = await guard(svc.set_replied, i, bool(data["replied"]))
            if out is None:
                raise HTTPException(400, "category, done or replied required")
            return {"ok": True, "mail": out}

        @router.post("/mail/{ref}/summary")
        async def mail_summary(ref: str, device: Authed) -> dict[str, Any]:
            """One redacted Claude call for this mail only: `{summary, redacted: {NAME: 2, ...}}`."""
            return await guard(svc.summarize, mail_id(ref))

        @router.post("/mail/{ref}/draft")
        async def mail_draft(ref: str, request: Request, device: Authed) -> dict[str, Any]:
            """`{hint?: shorter|formal|rewrite|<text>, current?: <draft>}` -> `{draft: {to, subject, body},
            redacted, sent: false}`. Never sends."""
            data = await read_json(request, SMALL_BODY * 4)
            return await guard(
                svc.draft, mail_id(ref), str(data.get("hint") or ""), str(data.get("current") or "")
            )

        @router.delete("/mail/{ref}/draft")
        async def mail_draft_discard(ref: str, device: Authed) -> dict[str, Any]:
            """Discards the reply draft Jarvis prepared ahead -> `{ok: true}`."""
            return await guard(svc.discard_draft, mail_id(ref))

        @router.post("/mail/{ref}/send")
        async def mail_send(ref: str, request: Request, device: Authed) -> dict[str, Any]:
            """`{to, subject, body, reviewed: true}` -> `{mode: "mail_app", mailto}`: the phone opens its mail
            app with the draft. Without `reviewed: true` -> 400."""
            data = await read_json(request, SMALL_BODY * 8)
            return await guard(
                svc.send,
                mail_id(ref),
                str(data.get("to") or ""),
                str(data.get("subject") or ""),
                str(data.get("body") or ""),
                data.get("reviewed"),
            )

        @router.post("/mail/{ref}/unsubscribe")
        async def mail_unsubscribe(ref: str, request: Request, device: Authed) -> dict[str, Any]:
            """`{confirm: bool}`. one_click: POSTs (RFC 8058) only with `confirm: true`; mailto / link: returns
            `open` (the URL for the phone to open)."""
            data = await read_json(request, SMALL_BODY)
            return await guard(svc.unsubscribe, mail_id(ref), data.get("confirm") is True)

    async def close(self) -> None:
        if self.svc is not None:
            self.svc.store.close()
