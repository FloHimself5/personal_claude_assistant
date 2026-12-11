"""The nightly Lidl sync: new receipts -> lidl.db, kitchen stock (unknown names to a review list) and a
household-expense confirm card. No model call; only the card text (amount, date, store) reaches a chat.

Any `LidlError` stops the run for this night and posts ONE admin card per distinct reason (the next night
tries again; a success clears it)."""

from __future__ import annotations

import logging
import re
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

from ..core.interfaces import Card
from ..core.notice import make_notice
from .parse import Item, LidlError, Receipt, parse_list, parse_ticket
from .store import LidlStore, name_key

log = logging.getLogger("assistant")

NS = uuid.UUID("6f1b8a52-3c1e-4d0a-9a51-2f0c1d7e4b11")  # ledger uuid = uuid5(NS, "lidl:<receipt id>")
STOPPED = "Lidl sync stopped: {reason}. Until fixed, share the receipt screenshot as 'Lidl receipt'"

Post = Callable[..., Awaitable[Any]]


def clean_name(name: str) -> str:
    """'Bio Vollmilch 3,8% 1l' -> 'Bio Vollmilch' (drops tokens with digits / %)."""
    return " ".join(t for t in name.split() if not re.search(r"[\d%]", t))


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
    ) -> None:
        self.on_ok = on_ok  # e.g. connections.touch("lidl", summary): last_sync in GET /connections
        self.cfg, self.store, self.make_client = cfg, store, make_client
        self.kitchen, self.expenses = kitchen, expenses
        self.say_admin, self.post_card, self.quiet, self.clock = say_admin, post_card, quiet, clock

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
        try:
            client = self.make_client()
        except LidlError as e:
            return await self._fail(str(e))
        try:
            receipts = await self._fetch(client)
        except LidlError as e:
            return await self._fail(str(e))
        finally:
            await client.aclose()
        added = 0
        for r in receipts:
            status = "pending" if self._expenses_on() else "off"
            if not self.store.add(r, status):
                continue  # already imported: never twice
            added += 1
            await self._kitchen(r)
            if status == "pending" and self.cfg.auto_confirm_expenses:
                self.save_expense(r.id)
        self.store.set_meta("last_ok", self.clock().isoformat(timespec="seconds"))
        self.store.set_meta("last_error", None)
        self.store.set_meta("failure_posted", None)
        if self.on_ok is not None:
            self.on_ok(f"{added} new receipt(s)")
        await self.propose_pending()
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

    # -- kitchen -------------------------------------------------------------------------------------
    def _skip(self, it: Item) -> bool:
        key = name_key(it.name)
        return it.price_cents < 0 or any(w in key for w in self.cfg.skip_words)

    def product_for(self, name: str) -> str | None:
        """Kitchen product name for a receipt line; "" = ignore it; None = unknown (review list)."""
        learned = self.store.mapped(name)
        if learned is not None:
            return learned
        conf = {name_key(k): v for k, v in self.cfg.item_map.items()}
        if (hit := conf.get(name_key(name))) is not None:
            return hit
        store = getattr(self.kitchen, "store", None)
        if store is None:
            return None
        for cand in dict.fromkeys((name, clean_name(name))):
            if cand and (p := store.find_product(cand)) is not None:
                return p.name
        return None

    async def add_to_kitchen(self, product: str, it: Item) -> None:
        qty: Any = it.qty if it.unit else (int(it.qty) if float(it.qty).is_integer() else it.qty)
        try:
            await self.kitchen.purchases_add([{"name": product, "qty": qty, "unit": it.unit}])
        except ValueError:  # unit clash (kg vs pieces): count it once instead of dropping it
            await self.kitchen.purchases_add([{"name": product}])

    async def _kitchen(self, r: Receipt) -> None:
        if self.kitchen is None or not self.cfg.kitchen:
            return
        for it in r.items:
            if self._skip(it):
                continue
            try:
                product = self.product_for(it.name)
                if product is None:
                    self.store.review_add(r.id, it)
                elif product:
                    await self.add_to_kitchen(product, it)
            except Exception:
                log.exception("lidl: kitchen import of one line failed; kept for review")
                self.store.review_add(r.id, it)

    async def map_item(self, name: str, product: str) -> int:
        """Learn `name` -> `product` ("" = ignore) and put the open review lines into stock. Returns count."""
        self.store.map(name, product)
        lines = self.store.review_take(name)
        if product and self.kitchen is not None:
            for ln in lines:
                await self.add_to_kitchen(product, Item(ln["name"], ln["qty"] or 1, ln["unit"]))
        return len(lines)

    # -- expenses ------------------------------------------------------------------------------------
    def _expenses_on(self) -> bool:
        return self.expenses is not None and self.cfg.expenses

    def save_expense(self, receipt_id: str) -> dict[str, Any] | None:
        """Book the receipt once (status + a stable ledger uuid guard against doubles)."""
        r = self.store.receipt(receipt_id)
        if r is None or self.expenses is None or self.store.expense_status(receipt_id) == "saved":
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
        return e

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

            async def save(rid: str = rid) -> None:
                e = self.save_expense(rid)
                if e is not None and self.post_card is not None:
                    from ..expenses.tools import entry_card

                    saved_text, saved_card = entry_card(self.expenses, e)
                    await self.post_card(saved_text, None, saved_card, make_notice("nudge", open="money"))

            async def discard(rid: str = rid) -> None:
                if self.store.expense_status(rid) != "saved":
                    self.store.set_expense(rid, "discarded")

            notice = make_notice("needs_you", open="money", inbox="money")
            await self.post_card(
                text + "\nSave this expense?", {"Save": save, "Discard": discard}, card, notice
            )
            self.store.set_expense(rid, "proposed")
            n += 1
        return n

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
