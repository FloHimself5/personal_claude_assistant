"""Lists service: private lists (own db) plus lists shared with the partner (share point ``us``).

A list is addressed by a ref: ``l<id>`` (private, this instance only) or ``s<id>`` (shared, both instances).
Sharing copies the list into the shared db and removes the private copy; unsharing (owner only) moves it
back. Private lists are never written to the shared db. Every method raises ``ListError`` with a
user-readable message; nothing here calls a model."""

from __future__ import annotations

import re
from typing import Any

from .store import Item, ListRow, ListStore, norm


class ListError(ValueError):
    """A problem the user can read (unknown list, empty text, not allowed)."""


def parse_ref(ref: str) -> tuple[str, int]:
    m = re.fullmatch(r"([ls])(\d+)", str(ref).strip().lower())
    if m is None:
        raise ListError("Unknown list.")
    return m[1], int(m[2])


class ListsService:
    def __init__(
        self,
        local: ListStore,
        shared: ListStore | None = None,
        me: str = "me",
        names: dict[str, str] | None = None,
    ) -> None:
        self.local, self.shared, self.me = local, shared, me
        self.names = names or {}

    # -- helpers -------------------------------------------------------------------------------
    @property
    def can_share(self) -> bool:
        return self.shared is not None

    def who(self, inst: str | None) -> str | None:
        return None if inst is None else self.names.get(inst, inst)

    def partner(self) -> str | None:
        others = [n for n in self.names if n != self.me]
        return self.names[others[0]] if others else None

    def _store(self, kind: str) -> ListStore:
        if kind == "s":
            if self.shared is None:
                raise ListError("Sharing is not set up on this instance.")
            return self.shared
        return self.local

    def _row(self, ref: str) -> tuple[ListStore, ListRow, str]:
        kind, lid = parse_ref(ref)
        store = self._store(kind)
        row = store.get(lid)
        if row is None:
            raise ListError("Unknown list.")
        return store, row, f"{kind}{lid}"

    def _summary(self, store: ListStore, row: ListRow, kind: str) -> dict[str, Any]:
        total, done = store.counts(row.id)
        return {
            "id": f"{kind}{row.id}",
            "name": row.name,
            "emoji": row.emoji,
            "archived": row.archived,
            "shared": kind == "s",
            "owner": row.owner,
            "owner_name": self.who(row.owner),
            "mine": row.owner == self.me,
            "count": total,
            "done": done,
        }

    def _item(self, i: Item) -> dict[str, Any]:
        d = i.as_dict()
        d["added_by_name"] = self.who(i.added_by)
        d["done_by_name"] = self.who(i.done_by)
        return d

    # -- reading -------------------------------------------------------------------------------
    def all(self, archived: bool = False) -> list[dict[str, Any]]:
        out = [self._summary(self.local, r, "l") for r in self.local.lists(archived)]
        if self.shared is not None:
            out += [self._summary(self.shared, r, "s") for r in self.shared.lists(archived)]
        return out

    def find(self, name: str) -> str | None:
        """Ref of the list with this (normalised) name, active before archived, private before shared."""
        hits: list[tuple[bool, int, str]] = []
        for kind, store in (("l", self.local), ("s", self.shared)):
            if store is None:
                continue
            n = norm(name)
            hits += [
                (r.archived, 0 if kind == "l" else 1, f"{kind}{r.id}")
                for r in store.lists(False) + store.lists(True)
                if n and norm(r.name) == n
            ]
        return min(hits)[2] if hits else None

    def view(self, ref: str) -> dict[str, Any]:
        store, row, r = self._row(ref)
        d = self._summary(store, row, r[0])
        d["items"] = [self._item(i) for i in store.items(row.id)]
        return d

    def render(self, ref: str) -> str:
        v = self.view(ref)
        head = f"{v['emoji'] + ' ' if v['emoji'] else ''}{v['name']}"
        if v["shared"]:
            head += " (shared)"
        if not v["items"]:
            return f"{head}: empty."
        lines = [f"{head} ({v['done']}/{v['count']} done)"]
        for it in v["items"]:
            tail = ""
            if v["shared"]:
                tail = f" - {it['added_by_name']}" + (
                    f", ticked by {it['done_by_name']}" if it["done"] else ""
                )
            lines.append(f"{'[x]' if it['done'] else '[ ]'} {it['text']}{tail}")
        return "\n".join(lines)

    def render_all(self) -> str:
        rows = self.all()
        if not rows:
            return "No lists yet."
        return "\n".join(
            f"{r['emoji'] + ' ' if r['emoji'] else ''}{r['name']}: {r['count'] - r['done']} open, "
            f"{r['done']} done" + (" (shared)" if r["shared"] else "")
            for r in rows
        )

    # -- writing -------------------------------------------------------------------------------
    def create(self, name: str, emoji: str = "", shared: bool = False) -> dict[str, Any]:
        try:
            if self.find(name) is not None:
                raise ListError(f"A list called '{name}' already exists.")
            kind = "s" if shared else "l"
            row = self._store(kind).create(name, emoji, owner=self.me)
        except ValueError as e:
            raise ListError(str(e)) from e
        return self._summary(self._store(kind), row, kind)

    def add(self, ref: str, texts: list[str], client_id: str | None = None) -> list[dict[str, Any]]:
        store, row, _ = self._row(ref)
        texts = [t for t in texts if str(t).strip()]
        if not texts:
            raise ListError("Empty text.")
        if len(texts) > 50:
            raise ListError("Too many items at once.")
        try:
            return [
                self._item(store.add(row.id, t, by=self.me, client_id=client_id if len(texts) == 1 else None))
                for t in texts
            ]
        except ValueError as e:
            raise ListError(str(e)) from e

    def upsert_item(
        self, ref: str, client_id: str, text: str | None = None, done: bool | None = None
    ) -> dict[str, Any]:
        """The phone's offline item by ``client_id``: added once (needs ``text``), then ``done`` applied.
        Repeating the call changes nothing more, so a replayed outbox entry is harmless."""
        store, row, _ = self._row(ref)
        it = store.by_client(row.id, client_id)
        if it is None:
            if not text or not str(text).strip():
                raise ListError("Empty text.")
            try:
                it = store.add(row.id, str(text), by=self.me, client_id=client_id)
            except ValueError as e:
                raise ListError(str(e)) from e
        if done is not None and it.done != done:
            store.set_done(row.id, it.id, done, by=self.me)
        return self._item(store.item(row.id, it.id))  # type: ignore[arg-type]

    def _pick(self, store: ListStore, list_id: int, item: int | str) -> Item:
        found = store.item(list_id, item) if isinstance(item, int) else store.find_item(list_id, str(item))
        if found is None:
            raise ListError(f"No unique item matching '{item}'.")
        return found

    def match_item(self, ref: str, query: str) -> dict[str, Any] | None:
        """The one item a phrase names (exact, else the unique partial match), or None."""
        store, row, _ = self._row(ref)
        it = store.find_item(row.id, query)
        return self._item(it) if it else None

    def tick(self, ref: str, item: int | str, done: bool = True) -> dict[str, Any]:
        store, row, _ = self._row(ref)
        it = self._pick(store, row.id, item)
        store.set_done(row.id, it.id, done, by=self.me)
        return self._item(store.item(row.id, it.id))  # type: ignore[arg-type]

    def edit_item(self, ref: str, item: int | str, text: str) -> dict[str, Any]:
        store, row, _ = self._row(ref)
        it = self._pick(store, row.id, item)
        try:
            store.set_text(row.id, it.id, text)
        except ValueError as e:
            raise ListError(str(e)) from e
        return self._item(store.item(row.id, it.id))  # type: ignore[arg-type]

    def remove(self, ref: str, item: int | str) -> str:
        store, row, _ = self._row(ref)
        it = self._pick(store, row.id, item)
        store.remove(row.id, it.id)
        return it.text

    def reorder(self, ref: str, order: list[int]) -> None:
        store, row, _ = self._row(ref)
        store.reorder(row.id, order)

    def rename(self, ref: str, name: str | None = None, emoji: str | None = None) -> dict[str, Any]:
        store, row, r = self._row(ref)
        if name is not None:
            other = self.find(name)
            if other is not None and other != r:
                raise ListError(f"A list called '{name}' already exists.")
        try:
            store.update(row.id, name=name, emoji=emoji)
        except ValueError as e:
            raise ListError(str(e)) from e
        return self._summary(store, store.get(row.id), r[0])  # type: ignore[arg-type]

    def archive(self, ref: str, archived: bool = True) -> dict[str, Any]:
        store, row, r = self._row(ref)
        store.update(row.id, archived=archived)
        return self._summary(store, store.get(row.id), r[0])  # type: ignore[arg-type]

    def delete(self, ref: str) -> str:
        store, row, r = self._row(ref)
        if r[0] == "s" and row.owner != self.me:
            raise ListError(f"Only {self.who(row.owner)} can delete this shared list.")
        store.delete(row.id)
        return row.name

    def set_shared(self, ref: str, on: bool) -> dict[str, Any]:
        """Share a private list with the partner (explicit), or take a shared one back (owner only)."""
        store, row, r = self._row(ref)
        if on:
            if r[0] == "s":
                return self._summary(store, row, "s")
            shared = self._store("s")
            if any(norm(x.name) == norm(row.name) for x in shared.lists(False) + shared.lists(True)):
                raise ListError(f"The partner already has a shared list called '{row.name}'.")
            new = store.copy_to(row.id, shared)
            store.delete(row.id)
            return self._summary(shared, new, "s")
        if r[0] == "l":
            return self._summary(store, row, "l")
        if row.owner != self.me:
            raise ListError(f"Only {self.who(row.owner)} can stop sharing this list.")
        new = store.copy_to(row.id, self.local)
        store.delete(row.id)
        return self._summary(self.local, new, "l")

    def close(self) -> None:
        self.local.close()
        if self.shared is not None:
            self.shared.close()
