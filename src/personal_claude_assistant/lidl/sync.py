"""The nightly Lidl sync: new receipts -> lidl.db, kitchen stock (unknown names to a review list) and a
household-expense confirm card. No model call; only the card text (amount, date, store) reaches a chat.

Any `LidlError` stops the run for this night and posts ONE admin card per distinct reason (the next night
tries again; a success clears it)."""

from __future__ import annotations

import json
import logging
import re
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

from ..core.actions import durable_choices, register_action
from ..core.interfaces import Card
from ..core.notice import make_notice
from .match import Decision, decide, put_in_stock, reprocess_review, stock_row
from .normalize import CATEGORIES_ALL, Norm, normalize
from .parse import Item, LidlError, Receipt, parse_list, parse_ticket
from .prices import PriceBook
from .store import LidlStore, name_key

log = logging.getLogger("assistant")

NS = uuid.UUID("6f1b8a52-3c1e-4d0a-9a51-2f0c1d7e4b11")  # ledger uuid = uuid5(NS, "lidl:<receipt id>")
STOPPED = "Lidl sync stopped: {reason}. Until fixed, share the receipt screenshot as 'Lidl receipt'"

Post = Callable[..., Awaitable[Any]]


def ledger_uuid(receipt_id: str) -> str:
    return str(uuid.uuid5(NS, f"lidl:{receipt_id}"))


class LidlSync:
    def __init__(
        self,
        cfg: Any,
        store: LidlStore,
        make_client: Callable[[], Any],
        *,
        kitchen: Any = None,
        expenses: Any = None,
        say_admin: Post | None = None,
        post_card: Post | None = None,
        quiet: Callable[[], bool] = lambda: False,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        on_ok: Callable[[str], None] | None = None,
        oneshot: Callable[[str], Awaitable[str | None]] | None = None,
        blocked: Callable[[], str | None] | None = None,
        say_note: Post | None = None,
    ) -> None:
        self.say_note = say_note  # (text) -> a quiet, low-tier note (price jumps)
        self.prices = PriceBook(store, lambda: self.clock().date())
        self.blocked = blocked  # -> a reason when another Jarvis syncs this Lidl account (lidl/accounts.py)
        self.last: dict[str, int] = {}  # result of the latest run_once (the app's Sync now answer)
        self.oneshot = oneshot  # bare-name model fallback (lidl.model_normalize)
        self.on_ok = on_ok  # e.g. connections.touch("lidl", summary): last_sync in GET /connections
        self.cfg, self.store, self.make_client = cfg, store, make_client
        self.kitchen, self.expenses = kitchen, expenses
        self.say_admin, self.post_card, self.quiet, self.clock = say_admin, post_card, quiet, clock
        self.register_actions()

    # -- fetch ---------------------------------------------------------------------------------------
    async def _fetch(self, client: Any) -> list[Receipt]:
        first = self.store.count() == 0
        since = (self.clock().date() - timedelta(days=self.cfg.first_days)).isoformat() if first else ""
        new: list[str] = []
        for page in range(1, self.cfg.max_pages + 1):
            ids, more = parse_list(await client.tickets(page))
            stop = False
            for tid, day in ids:
                if self.store.has(tid) or (since and day < since):
                    stop = True
                    break
                new.append(tid)
            if stop or not more:
                break
        return [parse_ticket(await client.ticket(tid)) for tid in reversed(new)]  # oldest first

    async def run_once(self) -> str:
        """One sync. Returns a short status line (also the /lidl sync answer)."""
        self.last = {}
        if self.blocked is not None and (reason := self.blocked()):
            self.last = {
                "new_receipts": 0,
                "proposed": 0,
                "to_stock": 0,
                "to_review": 0,
                "skipped": "duplicate",
            }
            log.warning("lidl: %s", reason)
            return reason
        self.attach_receipts()
        try:
            client = self.make_client()
        except LidlError as e:
            return await self._fail(str(e))
        first = self.store.count() == 0
        try:
            receipts = await self._fetch(client)
        except LidlError as e:
            return await self._fail(str(e))
        finally:
            await client.aclose()
        added = 0
        new: list[Receipt] = []
        cutoff = (self.clock().date() - timedelta(days=self.cfg.first_sync_days)).isoformat()
        for r in receipts:
            status = "pending" if self._expenses_on() else "off"
            if first and r.date < cutoff:
                status = "off"  # old receipts: stock only, no expense card
            if not self.store.add(r, status):
                continue  # already imported: never twice
            added += 1
            new.append(r)
            if status == "pending" and self.cfg.auto_confirm_expenses:
                self.save_expense(r.id)
            elif status == "pending":
                await self._auto_expense(r)
        self.attach_receipts()
        await self._price_history(new)
        stocked, reviewed = await self._kitchen(new)
        self.store.set_meta("last_ok", self.clock().isoformat(timespec="seconds"))
        self.store.set_meta("last_error", None)
        self.store.set_meta("failure_posted", None)
        if self.on_ok is not None:
            self.on_ok(f"{added} new receipt(s)")
        proposed = await self.propose_pending()
        self.last = {"new_receipts": added, "proposed": proposed, "to_stock": stocked, "to_review": reviewed}
        log.info("lidl: sync ok, %d new receipt(s)", added)
        return f"Lidl sync ok: {added} new receipt(s)."

    async def _fail(self, reason: str) -> str:
        log.warning("lidl: sync stopped for tonight: %s", reason)
        self.store.set_meta("last_error", reason)
        if self.store.meta("failure_posted") != reason and self.say_admin is not None:
            text = STOPPED.format(reason=reason)
            card = Card(title="Lidl sync stopped", subtitle=reason, accent="attention", footer=text)
            try:
                await self.say_admin(text, card)
                self.store.set_meta("failure_posted", reason)
            except Exception:
                log.exception("lidl: could not post the failure card")
        return STOPPED.format(reason=reason)

    # -- price history -------------------------------------------------------------------------------
    def price_name(self, it: Item) -> str:
        """The product a receipt line is filed under in the price history ('' = not food / ignored)."""
        d = self.decide(it.name)
        if d.kind in ("product", "new"):
            return d.name
        return normalize(it.name).name if d.kind == "review" else ""

    async def _price_history(self, receipts: list[Receipt]) -> None:
        """Record unit prices of new receipts; a jump of a usual item (>15% over its 90-day median) gets one
        quiet note per product and week. Local only."""
        try:
            self.prices.backfill(self.price_name)
            today = self.clock().date()
            for r in receipts:
                self.prices.record(r, self.price_name)
            for r in receipts:
                if (today - date.fromisoformat(r.date)).days > 7:
                    continue  # an old receipt: history only
                for j in self.prices.jump_for(r, self.price_name):
                    if self.say_note is None or not self.prices.due(j.product):
                        continue
                    await self.say_note(j.text())
                    self.prices.mark(j.product)
        except Exception:
            log.exception("lidl: price history failed")

    # -- kitchen -------------------------------------------------------------------------------------
    def _skip(self, it: Item) -> bool:
        key = name_key(it.name)
        return it.price_cents < 0 or any(w in key for w in self.cfg.skip_words)

    def decide(self, name: str) -> Decision:
        return decide(name, self.store, getattr(self.kitchen, "store", None), self.cfg)

    async def _ask_model(self, names: list[str]) -> dict[str, tuple[str, str]]:
        """Optional fallback: bare unclear names only -> {name: (clean name, category)}."""
        if not names or self.oneshot is None:
            return {}
        cats = ", ".join(CATEGORIES_ALL)
        prompt = (
            "Grocery receipt abbreviations (German discounter). For each name give a clean product name and "
            f"one category of: {cats}. Answer ONLY a JSON object name -> [clean name, category].\n"
            + "\n".join(f"- {n}" for n in names)
        )
        try:
            data = json.loads(re.search(r"\{.*\}", await self.oneshot(prompt) or "", re.S).group(0))  # type: ignore[union-attr]
        except Exception:
            log.warning("lidl: model normalize gave no usable answer")
            return {}
        out: dict[str, tuple[str, str]] = {}
        for k, v in data.items():
            if k in names and isinstance(v, list | tuple) and len(v) == 2 and v[1] in CATEGORIES_ALL and v[0]:
                out[k] = (str(v[0]).strip(), v[1])
        return out

    async def _kitchen(self, receipts: list[Receipt]) -> tuple[int, int]:
        """Put the new receipts' lines into stock. Returns (lines stocked, lines sent to review)."""
        stocked = reviewed = 0
        if self.kitchen is None or not self.cfg.kitchen:
            return 0, 0
        rows = [(r, it, self.decide(it.name)) for r in receipts for it in r.items if not self._skip(it)]
        by_hand = getattr(getattr(self.kitchen, "store", None), "storage_only", False)
        if by_hand:  # receipts only tick off the shopping list: nothing to stock, nothing to ask about
            rows = [x for x in rows if x[2].kind == "product"]
        if self.cfg.model_normalize:
            unclear = sorted({it.name for _, it, d in rows if d.kind == "review"})
            guesses = await self._ask_model(unclear)
            kstore = getattr(self.kitchen, "store", None)
            for i, (r, it, d) in enumerate(rows):
                if d.kind == "review" and it.name in guesses:
                    clean, cat = guesses[it.name]
                    n = Norm(clean, cat)
                    rows[i] = (r, it, decide(it.name, self.store, kstore, self.cfg, norm=n))
        stockable = [(it, d) for _, it, d in rows if d.kind not in ("review", "ignore")]
        auto = await self._auto_stock([stock_row(d, it) for it, d in stockable]) if stockable else ""
        if (
            auto
        ):  # autonomy took the lines over (or is off: then nothing is stocked); review lines still go below
            stocked = 0 if auto == "off" else len(stockable)
            rows = [x for x in rows if x[2].kind == "review"]
        for r, it, d in rows:
            try:
                if d.kind == "review":
                    self.store.review_add(r.id, it)
                    reviewed += 1
                elif d.kind != "ignore":
                    await put_in_stock(self.kitchen, d, it)
                    stocked += 1
            except Exception:
                log.exception("lidl: kitchen import of one line failed; kept for review")
                self.store.review_add(r.id, it)
                reviewed += 1
        return (0 if by_hand else stocked), reviewed

    async def _auto_stock(self, rows: list[dict[str, Any]]) -> str:
        """One autonomy action for the sync's stock lines (kitchen/automations.py): "done" / "pending" / "off"
        (autonomy is off for receipts: stock nothing); "": stock directly."""
        from ..kitchen.automations import propose_receipt

        try:
            return await propose_receipt(self.kitchen, rows, source="lidl")
        except Exception:
            log.exception("lidl: autonomy hand-off failed; stocking directly")
            return ""

    async def reprocess_review(self) -> dict[str, int]:
        return await reprocess_review(self.store, self.kitchen, self.cfg)

    def review_items(self) -> list[dict[str, Any]]:
        """The review list grouped by receipt name, each with a clean name
        guess and similar stock products."""
        from .match import strong_suggestion, suggest_scored

        kstore = getattr(self.kitchen, "store", None)
        products = kstore.products() if kstore is not None else []
        out = []
        for g in self.store.review_groups():
            n = normalize(g["name"])
            scored = suggest_scored(g["name"], products)
            out.append(
                {
                    **g,
                    "clean": n.name,
                    "suggestions": [k for k, _ in scored],
                    "strong": strong_suggestion(scored),
                }
            )
        return out

    def bulk_candidates(self) -> list[dict[str, str]]:
        """Review names with exactly one strong suggestion: [{name, product}] (nothing is changed)."""
        return [{"name": g["name"], "product": g["strong"]} for g in self.review_items() if g["strong"]]

    async def map_all_suggested(self) -> list[dict[str, str]]:
        """Map every `bulk_candidates` name to its suggestion (the caller confirmed). Returns the pairs."""
        pairs = self.bulk_candidates()
        for p in pairs:
            await self.map_item(p["name"], p["product"])
        return pairs

    async def map_item(self, name: str, product: str, new: bool = False) -> int:
        """Learn `name` -> `product` ("" = ignore) and put the open review lines into stock. Returns count.
        `new`: the product does not exist yet; it is created, category guessed from the receipt name."""
        self.store.map(name, product)
        lines = self.store.review_take(name)
        if product and self.kitchen is not None:
            d = Decision("new", product, normalize(name).category) if new else Decision("product", product)
            for ln in lines:
                await put_in_stock(self.kitchen, d, Item(ln["name"], ln["qty"] or 1, ln["unit"]))
        return len(lines)

    # -- expenses ------------------------------------------------------------------------------------
    def _expenses_on(self) -> bool:
        return self.expenses is not None and self.cfg.expenses

    def save_expense(self, receipt_id: str) -> dict[str, Any] | None:
        """Book the receipt once (status + a stable ledger uuid guard against doubles)."""
        r = self.store.receipt(receipt_id)
        if (
            r is None
            or self.expenses is None
            or self.store.expense_status(receipt_id) in ("saved", "discarded")
        ):
            return None
        e = self.expenses.add(
            self.cfg.payee,
            r.total_cents,
            day=date.fromisoformat(r.date),
            category=self.cfg.category,
            source="lidl",
            uuid_=ledger_uuid(r.id),
            import_ref=f"lidl:{r.id}",
        )
        self.store.set_expense(receipt_id, "saved")
        self.attach_receipts()
        return e

    def attach_receipts(self) -> int:
        """Put each booked receipt into the shared ledger folder (text + json twin for the app's card), so
        the partner sees it too (the record itself lives only in this instance's lidl.db). Idempotent."""
        if self.expenses is None:
            return 0
        from ..expenses import receipts

        n = 0
        try:
            for rid in self.store.receipt_ids():
                r = self.store.receipt(rid)
                e = self.expenses.store.entry(ledger_uuid(rid)) if r is not None else None
                if r is None or e is None:
                    continue
                names = receipts.names_of(e)
                if names and not (f"receipt-{r.date}.txt" in names and f"receipt-{r.date}.json" not in names):
                    continue  # a photo/PDF/own file, or both twins already there
                args = (r.store, r.date, r.total_cents, r.items, e["currency"])
                if not names and receipts.attach(
                    self.expenses.store,
                    e["id"],
                    f"receipt-{r.date}.txt",
                    receipts.receipt_text(*args).encode(),
                ):
                    n += 1
                receipts.attach(
                    self.expenses.store,
                    e["id"],
                    f"receipt-{r.date}.json",
                    receipts.receipt_json(*args).encode(),
                )
        except Exception:  # noqa: BLE001 - a missing receipt copy must never stop a sync
            log.exception("lidl: could not copy receipts to the shared ledger")
        return n

    async def _auto_expense(self, r: Receipt) -> None:
        """A06: the receipt becomes a shared expense through autonomy (expenses/automations.py). When it
        acts or asks itself, the Save/Discard card below is not posted; otherwise nothing changes."""
        from ..expenses.automations import propose_receipt_expense

        try:
            state = await propose_receipt_expense(
                self.cfg.payee, r.total_cents, day=r.date, category=self.cfg.category, source="lidl",
                uuid=ledger_uuid(r.id), import_ref=f"lidl:{r.id}",
            )  # fmt: skip
        except Exception:
            log.exception("lidl: autonomy hand-off of the expense failed; asking as before")
            return
        if state == "done":
            self.store.set_expense(r.id, "saved")
        elif state == "pending":
            self.store.set_expense(r.id, "proposed")

    def card(self, r: Receipt) -> tuple[str, Card]:
        from ..expenses.service import money

        cur = getattr(self.expenses, "currency", "EUR")
        text = f"Receipt: {self.cfg.payee} {money(r.total_cents, cur)}"
        card = Card(
            title=text,
            subtitle=f"{r.date} · {self.cfg.category} · {r.store}",
            accent="attention",
            footer="Save this expense?",
        )
        return text, card

    async def propose_pending(self) -> int:
        """Post a Save/Discard card per pending receipt (not in quiet hours: the gate would drop buttons)."""
        if self.post_card is None or not self._expenses_on() or self.quiet():
            return 0
        n = 0
        for rid in self.store.with_expense("pending"):
            r = self.store.receipt(rid)
            if r is None:
                continue
            text, card = self.card(r)
            actions = durable_choices(
                {"Save": ("lidl.save", {"receipt": rid}), "Discard": ("lidl.discard", {"receipt": rid})}
            )
            notice = make_notice("needs_you", open="money", inbox="money")
            await self.post_card(text + "\nSave this expense?", actions, card, notice)
            self.store.set_expense(rid, "proposed")
            n += 1
        return n

    async def save_and_confirm(self, receipt_id: str) -> None:
        """The Save button: book the receipt, post the saved-entry card (durable: works after a restart)."""
        e = self.save_expense(receipt_id)
        if e is not None and self.post_card is not None:
            from ..expenses.tools import entry_card

            saved_text, saved_card = entry_card(self.expenses, e)
            await self.post_card(saved_text, None, saved_card, make_notice("nudge", open="money"))

    def discard_expense(self, receipt_id: str) -> None:
        """The Discard button: a saved receipt stays saved."""
        if self.store.expense_status(receipt_id) != "saved":
            self.store.set_expense(receipt_id, "discarded")

    def register_actions(self) -> None:
        """Durable Save / Discard handlers (core/actions.py): the card's buttons survive a restart."""

        async def save(p: dict[str, Any]) -> None:
            await self.save_and_confirm(str(p.get("receipt", "")))

        async def discard(p: dict[str, Any]) -> None:
            self.discard_expense(str(p.get("receipt", "")))

        register_action("lidl.save", save)
        register_action("lidl.discard", discard)

    def repost(self) -> int:
        """Unanswered cards (e.g. lost in a restart) become pending again."""
        ids = self.store.with_expense("proposed")
        for rid in ids:
            self.store.set_expense(rid, "pending")
        return len(ids)

    def wipe(self) -> None:
        """Disconnect: delete every stored receipt, review line, learned name and state."""
        self.store.clear()

    # -- status --------------------------------------------------------------------------------------
    def health(self, has_token: bool) -> tuple[bool, str]:
        err, last = self.store.meta("last_error"), self.store.meta("last_ok")
        if err:
            return False, f"stopped: {err}"
        if not has_token:
            return False, "not logged in"
        if not last:
            return True, "no sync yet"
        age = self.clock() - datetime.fromisoformat(last)
        ok = age <= timedelta(hours=self.cfg.stale_hours)
        return ok, f"last ok {last}" + ("" if ok else " (stale)")
