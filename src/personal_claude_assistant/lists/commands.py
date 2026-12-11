"""Direct command `/list`: show, create, add, tick, remove, rename, archive, delete, share. Local, no model.

Item arguments follow a colon: ``/list add Packing: socks, passport``."""

from __future__ import annotations

import re

from ..core.interfaces import CommandHandler, IncomingMessage
from .service import ListError, ListsService

USAGE = (
    "`/list` all lists · `/list <name>` show · `/list new <name>` · `/list add <name>: a, b` · "
    "`/list tick|untick|remove <name>: item` · `/list rename <name> -> <new>` · `/list archive <name>` · "
    "`/list delete <name> yes` · `/list share|unshare <name>`"
)
_YES = {"yes", "ja", "confirm"}


def split_items(s: str) -> list[str]:
    return [p.strip() for p in re.split(r"\s*[,;\n]\s*", s) if p.strip()]


def split_item_arg(s: str) -> tuple[str, str]:
    name, sep, rest = s.partition(":")
    return (name.strip(), rest.strip()) if sep else (s.strip(), "")


def ref_of(svc: ListsService, name: str) -> str:
    ref = svc.find(name)
    if ref is None:
        raise ListError(f"No list called '{name}'.")
    return ref


def list_command(svc: ListsService) -> CommandHandler:
    async def cmd(msg: IncomingMessage, arg: str) -> str:
        arg = arg.strip()
        verb, _, rest = arg.partition(" ")
        verb, rest = verb.lower(), rest.strip()
        try:
            if not arg:
                return svc.render_all()
            if verb in ("help", "?"):
                return USAGE
            if verb in ("new", "create"):
                v = svc.create(rest)
                return f"Created list '{v['name']}'."
            if verb in ("add", "tick", "untick", "remove", "rm") and rest:
                name, items = split_item_arg(rest)
                ref = ref_of(svc, name)
                if not items:
                    return f"Usage: `/list {verb} <list>: <item>`."
                if verb == "add":
                    added = svc.add(ref, split_items(items))
                    return f"Added {', '.join(i['text'] for i in added)} to {name}."
                if verb in ("remove", "rm"):
                    return f"Removed {svc.remove(ref, items)}."
                it = svc.tick(ref, items, verb == "tick")
                return f"{'Ticked' if it['done'] else 'Unticked'} {it['text']}."
            if verb == "rename" and "->" in rest:
                old, new = (p.strip() for p in rest.split("->", 1))
                return f"Renamed to '{svc.rename(ref_of(svc, old), new)['name']}'."
            if verb in ("archive", "unarchive") and rest:
                v = svc.archive(ref_of(svc, rest), verb == "archive")
                return f"{'Archived' if v['archived'] else 'Restored'} '{v['name']}'."
            if verb in ("delete", "del") and rest:
                words = rest.split()
                confirmed = len(words) > 1 and words[-1].lower() in _YES
                ref = ref_of(svc, " ".join(words[:-1]) if confirmed else rest)
                if not confirmed:
                    v = svc.view(ref)
                    return (
                        f"Delete '{v['name']}' with {v['count']} items? "
                        f"Repeat with `yes`: `/list delete {v['name']} yes`."
                    )
                return f"Deleted '{svc.delete(ref)}'."
            if verb in ("share", "unshare") and rest:
                v = svc.set_shared(ref_of(svc, rest), verb == "share")
                state = f"shared with {svc.partner() or 'your partner'}" if v["shared"] else "private"
                return f"'{v['name']}' is now {state}."
            ref = svc.find(arg)
            return svc.render(ref) if ref else f"No list called '{arg}'. {USAGE}"
        except ListError as e:
            return str(e)

    return cmd
