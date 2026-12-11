"""The answers to a settings change: "set X to Y; undo?" with a durable Undo, an "Open settings" deep link
in the app (a plain path elsewhere), a Yes/No confirm card for ``ask`` settings and the restart offer.

Undo, Yes/No and Restart are durable actions (core/actions.py, kinds ``usersettings.*``): the payload holds
the key and values, so the buttons work after a restart."""

from __future__ import annotations

import logging
from typing import Any

from ..core.actions import durable_choices, register_action
from ..core.interfaces import Card, CardButton, Channel, OutgoingMessage, send_with_actions
from . import catalog
from .catalog import Setting
from .service import FAILED, INVALID, OFFLINE, REFUSED, UNAVAILABLE, Change, SettingsService

log = logging.getLogger(__name__)
ICON = "⚙"


def _t(lang: str, en: str, de: str) -> str:
    return de if lang == "de" else en


def is_app(channel: Any) -> bool:
    return getattr(channel, "name", "") == "app"


def open_button(s: Setting, lang: str) -> CardButton | None:
    """'Open settings → Notifications' deep link (app only; None when the setting has no app page)."""
    if not s.page:
        return None
    where = (s.path_de if lang == "de" else s.path_en)[-1]
    return CardButton(_t(lang, f"Open settings → {where}", f"Einstellungen öffnen → {where}"), url=s.link)


def where_line(s: Setting, lang: str, app: bool) -> str:
    """Where to change `s` by hand: the path (Discord and as plain text)."""
    if not s.page:
        return _t(lang, f"Where: {s.path('en')}", f"Wo: {s.path('de')}")
    if app:
        return _t(lang, f"In the app: {s.path('en')}", f"In der App: {s.path('de')}")
    return _t(lang, f"In the app: {s.path('en')}", f"In der App: {s.path('de')}")


def change_text(ch: Change, lang: str, app: bool, can_restart: bool) -> str:
    s = ch.setting
    name = s.label(lang)
    new = catalog.show(ch.new, lang)
    line = _t(lang, f"{ICON} Set {name} to {new}; undo?", f"{ICON} {name}: {new}. Rückgängig?")
    if ch.restart:
        line += " " + (
            _t(lang, "Takes effect after a restart.", "Gilt nach einem Neustart.")
            if can_restart
            else _t(lang, "Takes effect after the next restart (the admin restarts).",
                    "Gilt nach dem nächsten Neustart (macht der Admin).")
        )  # fmt: skip
    if not app and s.page:
        line += "\n" + where_line(s, lang, app)
    return line


def failure_text(ch: Change, lang: str, svc: SettingsService | None = None, app: bool = True) -> str:
    """A refused / offline / invalid change, with the pointer where useful."""
    s = ch.setting
    name = s.label(lang)
    if ch.state == OFFLINE:
        return _t(
            lang,
            f"The phone app is offline, so I can't change {name} now. {where_line(s, 'en', app)}",
            f"Die App ist gerade offline, deshalb kann ich {name} nicht ändern. {where_line(s, 'de', app)}",
        )
    if ch.state == REFUSED:
        why = svc.why_refer(s, lang) if svc is not None else ""
        return _t(
            lang,
            f"I can't change {name} from chat ({why}). {where_line(s, 'en', app)}",
            f"{name} kann ich nicht aus dem Chat ändern ({why}). {where_line(s, 'de', app)}",
        )
    if ch.state == INVALID:
        return _t(
            lang,
            f"That value doesn't fit {name}: {ch.message}",
            f"Der Wert passt nicht zu {name}: {ch.message}",
        )
    if ch.state == UNAVAILABLE:
        return _t(
            lang, f"{name} isn't available here ({ch.message}).", f"{name} gibt es hier nicht ({ch.message})."
        )
    if ch.state == FAILED:
        return _t(
            lang, f"Changing {name} failed: {ch.message}", f"{name} ändern hat nicht geklappt: {ch.message}"
        )
    return ch.message


def _payload(ch_or_s: Change | Setting, channel: Channel, chat_id: str, lang: str, chat_key: str) -> dict:
    s = ch_or_s.setting if isinstance(ch_or_s, Change) else ch_or_s
    return {"key": s.key, "channel": getattr(channel, "name", ""), "chat_id": chat_id, "lang": lang,
            "chat_key": chat_key}  # fmt: skip


async def post_change(
    svc: SettingsService, channel: Channel | None, chat_id: str, ch: Change, lang: str, chat_key: str
) -> str:
    """Post the confirmation with Undo (and Restart / Open settings); returns the text."""
    app = is_app(channel)
    can_restart = svc.restart is not None and svc.role != "user"
    text = change_text(ch, lang, app, can_restart)
    if channel is None or not chat_id:
        return text
    s = ch.setting
    base = _payload(ch, channel, chat_id, lang, chat_key)
    undo = {**base, "value": ch.old, "remove": s.store == "overlay" and not ch.had_override}
    choices: dict[str, Any] = {"undo": ("usersettings.undo", undo)}
    buttons = [CardButton(_t(lang, "Undo", "Rückgängig"), "undo")]
    if ch.restart and can_restart:
        choices["restart"] = ("usersettings.restart", base)
        buttons.append(CardButton(_t(lang, "Restart now", "Jetzt neu starten"), "restart"))
    if app and (b := open_button(s, lang)) is not None:
        buttons.append(b)
    card = Card(
        title=f"{s.label(lang)}: {catalog.show(ch.new, lang)}",
        subtitle=_t(lang, f"was {catalog.show(ch.old, lang)}", f"vorher {catalog.show(ch.old, 'de')}"),
        accent="ok",
        buttons=buttons,
        footer=_t(lang, "Restart needed", "Neustart nötig")
        if ch.restart
        else _t(lang, "Saved", "Gespeichert"),
    )
    actions = durable_choices(choices)
    try:
        await send_with_actions(channel, chat_id, text, actions, card=card, once=True, importance="low")
    except Exception:  # noqa: BLE001 - the change is done; the card is a bonus
        log.exception("settings: could not post the card")
    return text


async def post_ask(
    channel: Channel | None, chat_id: str, s: Setting, value: Any, lang: str, chat_key: str
) -> str:
    """The Yes/No confirm card of an ``ask`` setting; the change runs on Yes."""
    shown = catalog.show(value, lang)
    text = _t(
        lang, f"{ICON} Change {s.label(lang)} to {shown}?", f"{ICON} {s.label(lang)} auf {shown} stellen?"
    )
    if channel is None or not chat_id:
        return text
    payload = {**_payload(s, channel, chat_id, lang, chat_key), "value": value}
    actions = durable_choices({
        "yes": ("usersettings.apply", payload),
        "no": ("usersettings.cancel", payload),
    })  # fmt: skip
    card = Card(
        title=text.removeprefix(f"{ICON} "),
        accent="warn",
        buttons=[CardButton(_t(lang, "Yes", "Ja"), "yes"), CardButton(_t(lang, "No", "Nein"), "no")],
    )
    await send_with_actions(channel, chat_id, text, actions, card=card, once=True)
    return text


async def post_where(channel: Channel | None, chat_id: str, s: Setting, lang: str, extra: str = "") -> str:
    """The pointer for a refer-only setting: a deep-link button in the app, the plain path elsewhere."""
    app = is_app(channel)
    text = " ".join(p for p in (extra, where_line(s, lang, app)) if p)
    b = open_button(s, lang) if app else None
    if channel is None or not chat_id or b is None:
        return text
    card = Card(title=s.label(lang), subtitle=s.path(lang), buttons=[b])
    try:
        await channel.send(OutgoingMessage(chat_id, text, card=card))
    except Exception:  # noqa: BLE001
        log.exception("settings: could not post the pointer")
    return text


def register_handlers(svc: SettingsService, channels: dict[str, Channel]) -> None:
    """The durable button kinds; called once when the feature is built."""

    def ch_of(p: dict[str, Any]) -> tuple[Channel | None, str, str, str]:
        return (channels.get(str(p.get("channel", ""))), str(p.get("chat_id", "")), str(p.get("lang", "en")),
                str(p.get("chat_key", "")))  # fmt: skip

    async def say(p: dict[str, Any], text: str) -> None:
        channel, chat_id, _, _ = ch_of(p)
        if channel is not None and chat_id:
            await channel.send(OutgoingMessage(chat_id, text))

    async def undo(p: dict[str, Any]) -> None:
        s = catalog.get(str(p.get("key", "")))
        if s is None:
            return
        _, _, lang, chat_key = ch_of(p)
        ch = await svc.set(s, p.get("value"), chat_key, actor="undo", confirmed=True,
                           remove_override=bool(p.get("remove")))  # fmt: skip
        if ch.ok:
            shown = catalog.show(ch.new, lang)
            en = f"{ICON} Undone: {s.label(lang)} is {shown} again."
            await say(p, _t(lang, en, f"{ICON} Zurückgesetzt: {s.label(lang)} ist wieder {shown}."))
        else:
            await say(p, failure_text(ch, lang, svc, is_app(ch_of(p)[0])))

    async def apply(p: dict[str, Any]) -> None:
        s = catalog.get(str(p.get("key", "")))
        if s is None:
            return
        channel, chat_id, lang, chat_key = ch_of(p)
        ch = await svc.set(s, p.get("value"), chat_key, actor="chat", confirmed=True)
        if ch.ok:
            await post_change(svc, channel, chat_id, ch, lang, chat_key)
        else:
            await say(p, failure_text(ch, lang, svc, is_app(channel)))

    async def cancel(p: dict[str, Any]) -> None:
        await say(p, _t(str(p.get("lang", "en")), "Left as it is.", "Bleibt, wie es ist."))

    async def restart(p: dict[str, Any]) -> None:
        if svc.restart is None or svc.role == "user":
            return
        await say(p, svc.restart())

    register_action("usersettings.undo", undo)
    register_action("usersettings.apply", apply)
    register_action("usersettings.cancel", cancel)
    register_action("usersettings.restart", restart)
