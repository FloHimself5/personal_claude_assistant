"""The paperwork feature: scan a letter (app scanner, share sheet or a chat attachment), confirm the extracted
fields, file it into the library and get reminded of its deadlines (a week ahead and the day before).

No `from __future__ import annotations`: FastAPI reads the (runtime) ``Authed`` annotation."""

import logging
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request

from ..config import PaperworkConfig
from ..core.autonomy_service import autonomy
from ..core.feature import ApiDeps, BackgroundTask, ChatRef, Feature, FeatureContext, McpServer
from .automations import KIND, propose_file

log = logging.getLogger("assistant")

SAVE, DISCARD = "paperwork.save", "paperwork.discard"
MAX_UPLOAD = 25 * 1024 * 1024
MAX_FILES = 12
NAMES = [
    f"mcp__paperwork__{n}"
    for n in ("paperwork_deadlines", "paperwork_find", "paperwork_done", "paperwork_notice_deadline")
]
PROMPT = (
    "Paperwork: scanned letters are filed in the library (paperwork/<type>/<year>/) with their deadlines. "
    'paperwork_deadlines(month|days) answers "which letters have deadlines this month"; paperwork_find('
    'query, type, month, year) finds a filed letter ("the insurance letter from March" -> type=insurance, '
    "month=3); paperwork_done(letter_id) marks a reply/payment as handled; paperwork_notice_deadline("
    "term_end, notice) computes a contract's last day to give notice. When the user sends a photo or PDF "
    "of a letter and wants it filed, call paperwork_scan(file) with the inbox file name: it posts a "
    "confirm card (nothing is filed before Save)."
)


def _text(s: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": s}]}


def draft_card(d: Any) -> tuple[str, Any]:
    """(fallback text, card) of one letter draft."""
    from ..core.interfaces import Card, CardSection

    f = d.fields
    lines = [
        f"Sender: {f.sender or '?'}",
        f"Type: {f.type}",
        f"Date: {f.date or '?'}",
        *([f"Amount: {f.amount:.2f} {f.currency}"] if f.amount is not None else []),
        *([f"Refs: {', '.join(f.references)}"] if f.references else []),
        *([f"Needs: {f.action}"] if f.action else []),
    ]
    dls = [f"{x.date}: {x.what}" for x in f.deadlines] or ["none found"]
    footer = "File this letter? (Edit the fields in the app's Paperwork view.)"
    card = Card(
        title=f"Letter: {f.sender or 'Unknown'}",
        subtitle=f.summary,
        accent="attention",
        sections=[CardSection("Fields", lines), CardSection("Deadlines", dls)],
        footer=footer,
    )
    text = f"Letter draft: {f.sender or 'Unknown'} ({f.type})\n" + "\n".join(f"• {x}" for x in lines + dls)
    return f"{text}\n{footer}", card


def run_choice(svc: Any, kind: str, p: dict[str, Any]) -> str:
    did = str(p.get("draft_id") or "")
    try:
        if kind == DISCARD:
            svc.discard(did)
            return "Letter draft discarded."
        letter = svc.commit(did)
    except LookupError:
        return "That letter draft is gone (saved or discarded already)."
    except ValueError as e:
        return f"Could not file the letter: {e}"
    n = len(letter.fields.deadlines)
    return f"Filed letter #{letter.id} as {letter.path}" + (f" with {n} deadline reminder(s)." if n else ".")


def create_paperwork_server(svc: Any) -> McpServer:
    from claude_agent_sdk import create_sdk_mcp_server, tool

    from .schema import contract_notice

    S, I = {"type": "string"}, {"type": "integer"}  # noqa: E741

    @tool(
        "paperwork_deadlines",
        "Open deadlines of filed letters: a calendar `month` (YYYY-MM, default this month) or the next "
        "`days`.",
        {"type": "object", "properties": {"month": S, "days": I}},
    )
    async def deadlines(a: dict[str, Any]) -> dict[str, Any]:
        try:
            return _text(svc.deadlines_text(a.get("month") or None, int(a.get("days") or 0) or None))
        except ValueError:
            return _text("Error: month must be YYYY-MM.")

    @tool(
        "paperwork_find",
        "Find filed letters: words (sender, topic, reference), `type` (invoice, contract, tax, insurance, "
        "official, other), `month` (1-12) and `year`.",
        {"type": "object", "properties": {"query": S, "type": S, "month": I, "year": I}},
    )
    async def find(a: dict[str, Any]) -> dict[str, Any]:
        return _text(
            svc.find_text(
                str(a.get("query") or ""),
                a.get("type") or None,
                a.get("month") or None,
                a.get("year") or None,
            )
        )

    @tool(
        "paperwork_done",
        "Mark a filed letter's reply/payment as handled (leaves the action inbox, no more reminders).",
        {"type": "object", "properties": {"letter_id": I}, "required": ["letter_id"]},
    )
    async def done(a: dict[str, Any]) -> dict[str, Any]:
        ok = svc.mark_done(int(a.get("letter_id") or 0))
        return _text("Marked as handled." if ok else "No such letter.")

    @tool(
        "paperwork_notice_deadline",
        "Last day to give notice on a contract: `term_end` (YYYY-MM-DD), `notice` ('3 months', '6 Wochen'), "
        "`end_of_month` when notice must arrive by a month's end. Returns the deadline and reminder days.",
        {
            "type": "object",
            "properties": {"term_end": S, "notice": S, "end_of_month": {"type": "boolean"}},
            "required": ["term_end", "notice"],
        },
    )
    async def notice(a: dict[str, Any]) -> dict[str, Any]:
        try:
            end = date.fromisoformat(str(a.get("term_end") or "")[:10])
            out = contract_notice(
                end, str(a.get("notice") or ""), svc.today(), end_of_month=bool(a.get("end_of_month"))
            )
        except ValueError as e:
            return _text(f"Error: {e}")
        return _text(
            f"Notice deadline {out['deadline']} ({out['days_left']} days left); reminders on "
            f"{', '.join(out['reminders']) or 'none (too late)'}."
        )

    server = create_sdk_mcp_server(name="paperwork", tools=[deadlines, find, done, notice])
    return server, list(NAMES)


class PaperworkFeature(Feature):
    name = "paperwork"
    config_model = PaperworkConfig
    config_section = "paperwork"
    app_capability = "paperwork"

    def __init__(self) -> None:
        self.svc: Any = None
        self.channels: dict[str, Any] = {}
        self.inbox_dir: Path | None = None

    def build(self, ctx: FeatureContext, cfg: PaperworkConfig) -> Any:
        from ..core.actions import register_action
        from .service import PaperworkService
        from .store import PaperworkStore

        library = ctx.get("library")
        if library is None:
            return None
        notify = ctx.notify

        async def post(text: str, lead: int, title: str) -> None:
            if notify is None:
                return
            # a week ahead: a nudge for you; the day before: time critical. Quiet hours apply in the gate.
            kind, tier = ("time_critical", None) if lead <= 1 else ("nudge", "for_you")
            await notify.send(
                text, None, kind=kind, tier=tier, open="paperwork", title=title, must_deliver=True
            )

        self.channels = ctx.channels
        self.inbox_dir = ctx.data_dir / "inbox"
        self.svc = PaperworkService(
            PaperworkStore(ctx.data_dir / "paperwork.db"),
            ctx.data_dir / "paperwork" / "pending",
            library,
            post=post,
            hour=cfg.hour,
            leads=tuple(cfg.lead_days),
        )
        for kind in (SAVE, DISCARD):
            register_action(kind, self._handler(kind))
        from .automations import register as register_automations

        register_automations(self.svc, cfg.auto_file_confidence)
        return self.svc

    def started(self, ctx: FeatureContext) -> None:
        agent = ctx.agent
        if agent is None or self.svc is None:
            return

        async def extract(prompt: str, images: list) -> str:
            out = await agent.oneshot(
                prompt, source="paperwork", ref="letter", images=images or None, minimal=True
            )
            return out or ""

        self.svc.extract = extract

    def prompt(self) -> str:
        return PROMPT

    def mcp_servers(self) -> dict[str, McpServer]:
        return {"paperwork": create_paperwork_server(self.svc)} if self.svc else {}

    def background(self) -> list[BackgroundTask]:
        return [self.svc.run] if self.svc else []

    def inbox_items(self) -> list[dict[str, Any]]:
        return self.svc.inbox_items() if self.svc else []

    def today_items(self, now: datetime) -> list[dict[str, Any]]:
        if self.svc is None:
            return []
        return [
            {"time": "", "kind": "paperwork", "title": f"Letter deadline: {it['what']}",
             "detail": it["letter"]["fields"]["sender"], "done": False}
            for it in self.svc.deadlines(now.date(), now.date())
        ]  # fmt: skip

    def week_items(self, start: date, days: int) -> list[dict[str, Any]]:
        if self.svc is None or days <= 0:
            return []
        return [
            {"date": it["date"], "time": None, "kind": "paperwork", "title": f"Letter deadline: {it['what']}",
             "detail": it["letter"]["fields"]["sender"]}
            for it in self.svc.deadlines(start, start + timedelta(days - 1))
        ]  # fmt: skip

    # -- chat card ------------------------------------------------------------------------------
    def _handler(self, kind: str) -> Any:
        async def run(p: dict[str, Any]) -> None:
            text = run_choice(self.svc, kind, p)
            ch = self.channels.get(str(p.get("channel") or ""))
            if ch is not None and p.get("chat_id"):
                from ..core.interfaces import OutgoingMessage

                await ch.send(OutgoingMessage(str(p["chat_id"]), text))

        return run

    def inbox_file(self, name: str) -> Path:
        """A file in data/inbox by (file) name; nothing outside it."""
        if self.inbox_dir is None:
            raise ValueError("no inbox")
        base = Path(str(name or "").strip()).name
        if not base:
            raise ValueError("give the inbox file name")
        p = (self.inbox_dir / base).resolve()
        if not p.is_file() or not p.is_relative_to(self.inbox_dir.resolve()):
            raise ValueError(f"{base}: not in the inbox")
        return p

    async def show(self, chat: ChatRef, did: str) -> str:
        from ..core.actions import durable_choices
        from ..core.interfaces import send_with_actions
        from ..core.notice import make_notice

        text, card = draft_card(self.svc.draft(did))
        channel = self.channels.get(chat.channel)
        if channel is None or not chat.chat_id:
            return text
        where = {"channel": chat.channel, "chat_id": chat.chat_id, "draft_id": did}
        actions = durable_choices({"Save": (SAVE, where), "Discard": (DISCARD, where)})
        await send_with_actions(
            channel, chat.chat_id, text, actions, card=card, once=True,
            notice=make_notice("needs_you", open="paperwork"),
        )  # fmt: skip
        return "A confirm card is shown; the letter is filed only when the user taps Save."

    def turn_servers(self, chat: ChatRef) -> dict[str, McpServer]:
        if self.svc is None:
            return {}
        from claude_agent_sdk import create_sdk_mcp_server, tool

        async def scan(args: dict[str, Any]) -> dict[str, Any]:
            try:
                names = args.get("files") or [args.get("file") or ""]
                paths = [self.inbox_file(str(n)) for n in names][:MAX_FILES]
                d = await self.svc.scan_paths(paths, "chat")
                state = await propose_file(self.svc, d)
                if state:
                    return _text(
                        "Filed automatically (undo in the Jarvis did feed)."
                        if state == "done"
                        else "A card asks whether to file it."
                    )
                return _text(await self.show(chat, d.id))
            except (LookupError, ValueError) as e:
                return _text(f"Error: {e}")

        t = tool(
            "paperwork_scan",
            "Read a letter the user sent (photo pages or a PDF in data/inbox; `file` or `files` = inbox file "
            "names) and post a confirm card (sender, type, date, deadlines, amount) with Save / Discard.",
            {
                "type": "object",
                "properties": {
                    "file": {"type": "string"},
                    "files": {"type": "array", "items": {"type": "string"}},
                },
            },
        )(scan)
        return {
            "paperwork_chat": (
                create_sdk_mcp_server(name="paperwork_chat", tools=[t]),
                ["mcp__paperwork_chat__paperwork_scan"],
            )
        }

    # -- phone API ------------------------------------------------------------------------------
    def api_routes(self, router: APIRouter, deps: ApiDeps) -> None:
        from ..app_api.api import read_json

        Authed = Annotated[Any, Depends(deps.auth)]
        svc = self.svc

        def errors(fn: Any) -> Any:
            try:
                return fn()
            except LookupError as e:
                raise HTTPException(404, str(e)) from None
            except ValueError as e:
                raise HTTPException(400, str(e)) from None

        scan_ids: dict[str, tuple[float, str]] = {}  # client_id -> (time, draft id)

        def seen_scan(cid: str) -> tuple[float, str] | None:
            now = time.time()
            for k in [k for k, (t, _) in scan_ids.items() if now - t > 24 * 3600]:
                del scan_ids[k]
            return scan_ids.get(cid)

        @router.post("/paperwork/scan")
        async def post_scan(request: Request, device: Authed) -> dict[str, Any]:
            """Multipart: `file` parts (a PDF or up to 12 images), optional `client_id` -> {"draft"}.

            A repeated `client_id` (24 h) is not read again: `{"duplicate": true, "draft"?}`."""
            declared = request.headers.get("content-length")
            if declared is None or not declared.isdigit():
                raise HTTPException(411, "Content-Length required")
            if int(declared) > MAX_UPLOAD + 64 * 1024:
                raise HTTPException(413, "scan too large")
            form = await request.form(max_files=MAX_FILES, max_fields=2)
            cid = str(form.get("client_id") or "").strip()[:100]
            try:
                files = [
                    (str(f.filename or "page.jpg"), await f.read(MAX_UPLOAD + 1))
                    for f in form.getlist("file")
                    if not isinstance(f, str)
                ]
            finally:
                await form.close()
            if sum(len(b) for _, b in files) > MAX_UPLOAD:
                raise HTTPException(413, "scan too large")
            if cid and (prev := seen_scan(cid)) is not None:
                old = svc.store.draft(prev[1])
                return {"duplicate": True, "auto": "duplicate", **({"draft": old.json()} if old else {})}
            try:
                d = await svc.scan_bytes(files, "app")
            except (ValueError, LookupError) as e:
                raise HTTPException(400, str(e)) from None
            except Exception as e:  # model failure: report, don't crash
                log.warning("paperwork scan failed: %s", type(e).__name__)
                raise HTTPException(502, "could not read the letter, try again") from None
            if cid:
                scan_ids[cid] = (time.time(), d.id)
            state = await propose_file(svc, d)
            out: dict[str, Any] = {"draft": d.json(), "auto": state}  # "done": filed already (draft is gone)
            if state == "done" and (lid := svc.last_filed.pop(d.id, None)) is not None:
                if (letter := svc.store.letter(lid)) is not None:
                    out["letter"] = letter.json()
            return out

        @router.get("/paperwork/drafts")
        async def get_drafts(device: Authed) -> dict[str, Any]:
            return {"drafts": [d.json() for d in svc.store.drafts()]}

        @router.get("/paperwork/drafts/{draft_id}")
        async def get_draft(draft_id: str, device: Authed) -> dict[str, Any]:
            return {"draft": errors(lambda: svc.draft(draft_id)).json()}

        @router.patch("/paperwork/drafts/{draft_id}")
        async def patch_draft(draft_id: str, request: Request, device: Authed) -> dict[str, Any]:
            data = await read_json(request, 16 * 1024)
            return {"draft": errors(lambda: svc.update(draft_id, data)).json()}

        @router.post("/paperwork/drafts/{draft_id}/save")
        async def save_draft(draft_id: str, request: Request, device: Authed) -> dict[str, Any]:
            data = await read_json(request, 16 * 1024)
            fields = data.get("fields") if isinstance(data.get("fields"), dict) else None
            return {"ok": True, "letter": errors(lambda: svc.commit(draft_id, fields)).json()}

        @router.post("/paperwork/letters/{letter_id}/unfile")
        async def unfile_letter(letter_id: int, device: Authed) -> dict[str, Any]:
            """Undo of an auto-filed scan: the letter goes back to the confirm queue as a draft."""
            draft = errors(lambda: svc.unfile(letter_id)).json()
            if (auto := autonomy()) is not None:  # the "Jarvis did" row must not stay "done"
                auto.log.mark_undone_for(KIND, "letter_id", letter_id)
            return {"ok": True, "draft": draft}

        @router.delete("/paperwork/drafts/{draft_id}")
        async def delete_draft(draft_id: str, device: Authed) -> dict[str, Any]:
            errors(lambda: svc.discard(draft_id))
            return {"ok": True}

        @router.get("/paperwork/letters")
        async def get_letters(
            device: Authed,
            q: str = "",
            type: str | None = None,
            month: int | None = None,
            year: int | None = None,
        ) -> dict[str, Any]:
            return {"letters": [x.json() for x in svc.find(q, type, month, year)]}

        @router.post("/paperwork/letters/{letter_id}/done")
        async def post_done(letter_id: int, device: Authed) -> dict[str, Any]:
            if not svc.mark_done(letter_id):
                raise HTTPException(404, "no such letter")
            return {"ok": True}

        @router.get("/paperwork/deadlines")
        async def get_deadlines(device: Authed, days: int = 60) -> dict[str, Any]:
            today = svc.today()
            from datetime import timedelta

            return {"deadlines": svc.deadlines(today, today + timedelta(days=max(1, min(days, 366))))}

    async def close(self) -> None:
        if self.svc is not None:
            self.svc.store.close()
