"""Light group aliases from chat: "call Lamp A and Lamp B together TV lights" -> ``smarthome.aliases`` in the
instance overrides overlay (instances/overrides.py; a restart applies it from config) and live in the running
service, with an Undo card. Admin instance only (the home is shared; a user instance may not regroup it)."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

from ..core.actions import durable_choices, register_action
from ..core.interfaces import Card, CardButton, Channel, Notice, OutgoingMessage, send_with_actions
from ..instances import overrides
from .hue import HueError
from .service import HomeService, alias_members, norm

log = logging.getLogger("assistant")

KEY = "smarthome.aliases"
UNDO_KIND = "smarthome.alias_undo"
NAMES = ["mcp__homegroups__light_group"]
GROUPS_PROMPT = (
    'Light groups: when the user says two or more lights belong together under a name ("call Lamp A and '
    'Lamp B together TV lights"), call `light_group` (action set): saves the alias, posts an Undo card; '
    'afterwards "TV lights" works everywhere (light_set, the fast path, the app). Reply in one line.'
)


def _t(lang: str, en: str, de: str) -> str:
    return de if lang == "de" else en


class AliasManager:
    def __init__(self, svc: HomeService, base_dir: Path, role: str, channels: dict[str, Channel]) -> None:
        self.svc, self.base_dir, self.role, self.channels = svc, Path(base_dir), role, channels

    def _store(self, aliases: dict[str, list[str]]) -> None:
        """Overlay: the full alias map (config.yaml's included); an empty map removes the key."""
        if aliases:
            overrides.set_values(self.base_dir, {KEY: aliases})
        else:
            overrides.set_values(self.base_dir, {}, remove=(KEY,))
        self.svc.aliases = dict(aliases)

    async def change(
        self, action: str, name: str, members: list[str], channel: Channel | None, chat_id: str, lang: str
    ) -> str:
        name = " ".join(name.split())
        if self.role == "user":
            return _t(
                lang,
                "Only the admin can group the lights of the shared home.",
                "Nur der Admin kann die Lichter des gemeinsamen Zuhauses gruppieren.",
            )
        if not name:
            return _t(lang, "The group needs a name.", "Die Gruppe braucht einen Namen.")
        before = {k: list(v) for k, v in self.svc.aliases.items()}
        after = {k: v for k, v in before.items() if norm(k) != norm(name)}
        if action == "remove":
            if len(after) == len(before):
                return _t(lang, f"No light group '{name}'.", f"Keine Lichtgruppe '{name}'.")
            done = _t(lang, f"Group {name} removed.", f"Gruppe {name} entfernt.")
        else:
            members = [m.strip() for m in members if m and m.strip()]
            if not members:
                return _t(lang, "Which lights belong to it?", "Welche Lichter gehören dazu?")
            try:
                home = await self.svc.home()
            except HueError as e:
                return str(e)
            missing = [m for m in members if not alias_members(home, [m])]
            if missing:
                return _t(
                    lang,
                    "No light or room matches: " + ", ".join(missing),
                    "Kein Licht oder Raum passt zu: " + ", ".join(missing),
                )
            after[name] = members
            done = _t(
                lang,
                f"{name} is now a group: {', '.join(members)}.",
                f"{name} ist jetzt eine Gruppe: {', '.join(members)}.",
            )
        had = KEY in overrides.load(self.base_dir)
        self._store(after)
        await self._card(channel, chat_id, lang, done, {"old": before, "remove": not had})
        return done

    async def _card(
        self, channel: Channel | None, chat_id: str, lang: str, text: str, undo: dict[str, Any]
    ) -> None:
        if channel is None or not chat_id:
            return
        payload = {**undo, "channel": getattr(channel, "name", ""), "chat_id": chat_id, "lang": lang}
        actions = durable_choices({"undo": (UNDO_KIND, payload)})
        card = Card(
            title=_t(lang, "Light group", "Lichtgruppe"),
            subtitle=text,
            accent="ok",
            buttons=[CardButton(_t(lang, "Undo", "Rückgängig"), "undo")],
        )
        info = Notice(inbox_ask=False)  # a confirmation with Undo: chat only, not the action inbox
        try:
            await send_with_actions(
                channel, chat_id, text, actions, card=card, once=True, importance="low", notice=info
            )
        except Exception:  # noqa: BLE001 - the change is saved; the card is a bonus
            log.exception("smarthome: could not post the group card")

    def register(self) -> None:
        async def undo(p: dict[str, Any]) -> None:
            old = {str(k): list(v) for k, v in (p.get("old") or {}).items()}
            if p.get("remove"):
                overrides.set_values(self.base_dir, {}, remove=(KEY,))
                self.svc.aliases = old
            else:
                self._store(old)
            lang = str(p.get("lang", "en"))
            channel = self.channels.get(str(p.get("channel", "")))
            if channel is not None and p.get("chat_id"):
                text = _t(
                    lang, "Undone: light groups are as before.", "Zurückgesetzt: Lichtgruppen wie vorher."
                )
                await channel.send(OutgoingMessage(str(p["chat_id"]), text))

        register_action(UNDO_KIND, undo)


def parse_group_arg(arg: str) -> tuple[str, list[str]]:
    """``TV lights = Lamp A, Lamp B`` (also ``and``/``und``) -> (name, members); no members without ``=``."""
    name, sep, rest = arg.partition("=")
    if not sep:
        return arg.strip(), []
    parts = [rest]
    for word in (",", " and ", " und ", "+"):
        parts = [q for p in parts for q in p.split(word)]
    return name.strip(), [p.strip() for p in parts if p.strip()]


def group_tools(mgr: AliasManager, channel: Channel | None, chat_id: str, lang: str) -> list[Any]:
    @tool(
        "light_group",
        "Create/replace (action set) or delete (action remove) a light group alias: lights or rooms that are "
        "always switched together under one name, e.g. name 'TV lights', members ['Lamp A', 'Lamp B']. "
        "Admin only; posts an Undo card.",
        {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["set", "remove"]},
                "name": {"type": "string"},
                "members": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["name"],
        },
    )
    async def light_group(args: dict[str, Any]) -> dict[str, Any]:
        raw = args.get("members") or []
        members = [str(m) for m in raw] if isinstance(raw, list) else []
        action = "remove" if str(args.get("action") or "set") == "remove" else "set"
        text = await mgr.change(action, str(args.get("name") or ""), members, channel, chat_id, lang)
        return {"content": [{"type": "text", "text": text}]}

    return [light_group]


def create_group_server(
    mgr: AliasManager, channel: Channel | None, chat_id: str, lang: str
) -> tuple[McpSdkServerConfig, list[str]]:
    return create_sdk_mcp_server(name="homegroups", tools=group_tools(mgr, channel, chat_id, lang)), list(
        NAMES
    )
